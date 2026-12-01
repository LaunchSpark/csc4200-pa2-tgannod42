"""Reliable ETP-T transport over UDP (Specification sections 5 through 10)."""
from __future__ import annotations

import socket
import time
from dataclasses import dataclass, field

import etpt

_WINDOW = 8
_COUNTERS = (
    "segments_sent", "retransmissions", "timeouts", "acks_sent", "rtt_samples",
    "segments_received", "duplicates", "out_of_order", "checksum_failures", "invalid",
)


class ConnectionClosed(Exception):
    """The peer sent FIN before recv_exact could return all requested bytes."""

    def __init__(self, clean):
        super().__init__("connection closed by peer")
        self.clean = clean


class TransportError(ConnectionError):
    """The peer stopped responding or a transport operation failed."""


@dataclass
class _Segment:
    seq: int
    flags: int
    payload: bytes = b""
    sent_at: float = 0.0
    retransmitted: bool = False


@dataclass
class _Endpoint:
    sock: socket.socket
    peer: tuple | None = None
    window: int = 8
    counters: dict = field(default_factory=lambda: dict.fromkeys(_COUNTERS, 0))
    base: int = 0
    snd_next: int = 0
    rcv_next: int = 1
    outstanding: dict = field(default_factory=dict)
    timer_started: float | None = None
    consecutive_timeouts: int = 0
    srtt: float | None = None
    rttvar: float | None = None
    rto: float = etpt.INIT_RTO
    last_valid_peer: float = field(default_factory=time.monotonic)
    incoming: bytearray = field(default_factory=bytearray)
    peer_fin: bool = False
    established: bool = False


def set_window(w):
    """Set the window for connections opened or accepted afterward."""
    global _WINDOW
    value = int(w)
    if not 1 <= value <= 1024:
        raise ValueError("window must be 1..1024")
    _WINDOW = value


def _send_ack(conn):
    """Pure ACKs consume no sequence number and are never retransmitted."""
    try:
        conn.sock.sendto(etpt.encode(etpt.ACK, conn.snd_next, conn.rcv_next), conn.peer)
    except OSError as exc:
        raise TransportError("could not send ACK") from exc
    conn.counters["acks_sent"] += 1


def _transmit(conn, segment, retransmission=False):
    """Encode afresh so even a retransmission carries the current ACK."""
    ack = 0 if segment.flags == etpt.SYN else conn.rcv_next
    try:
        conn.sock.sendto(
            etpt.encode(segment.flags, segment.seq, ack, segment.payload), conn.peer
        )
    except OSError as exc:
        raise TransportError("could not send segment") from exc
    now = time.monotonic()
    conn.counters["segments_sent"] += 1
    if retransmission:
        segment.retransmitted = True
        conn.counters["retransmissions"] += 1
    else:
        segment.sent_at = now
        conn.outstanding[segment.seq] = segment
        conn.snd_next = segment.seq + 1
        if conn.timer_started is None:
            conn.timer_started = now


def _sample_rtt(conn, elapsed):
    if conn.srtt is None:
        conn.srtt = elapsed
        conn.rttvar = elapsed / 2
    else:
        conn.rttvar = ((1 - etpt.BETA) * conn.rttvar
                       + etpt.BETA * abs(conn.srtt - elapsed))
        conn.srtt = (1 - etpt.ALPHA) * conn.srtt + etpt.ALPHA * elapsed
    conn.rto = min(max(conn.srtt + etpt.K * conn.rttvar, etpt.MIN_RTO),
                   etpt.MAX_RTO)
    conn.counters["rtt_samples"] += 1


def _process_ack(conn, value):
    if not conn.base < value <= conn.snd_next:
        return
    sample_segment = conn.outstanding.get(value - 1)
    now = time.monotonic()
    if sample_segment is not None and not sample_segment.retransmitted:
        _sample_rtt(conn, now - sample_segment.sent_at)
    for seq in list(conn.outstanding):
        if seq < value:
            del conn.outstanding[seq]
    conn.base = value
    conn.consecutive_timeouts = 0
    conn.timer_started = now if conn.outstanding else None
    if conn.base >= 1:
        conn.established = True


def _timeout(conn):
    """Handle the one retransmission timer, including its final expiry."""
    conn.counters["timeouts"] += 1
    if conn.consecutive_timeouts >= etpt.MAX_RETRIES:
        raise TransportError("maximum consecutive retransmission timeouts")
    conn.consecutive_timeouts += 1
    conn.rto = min(2 * conn.rto, etpt.MAX_RTO)
    for segment in conn.outstanding.values():
        _transmit(conn, segment, retransmission=True)
    conn.timer_started = time.monotonic()


def _process_segment(conn, address, flags, seq, ack, payload):
    if conn.peer is None:
        # Before opening, valid non-SYN packets are silently ignored.
        if (flags & (etpt.SYN | etpt.ACK | etpt.FIN)) != etpt.SYN or seq != 0 or ack != 0 or payload:
            return
        conn.peer = address
        conn.window = _WINDOW
        conn.base = conn.snd_next = 1
        conn.established = True
        conn.counters["segments_received"] += 1
        _send_ack(conn)
        return

    # ACK and receive processing are independent: data and FIN also carry ACK.
    if flags & etpt.ACK:
        _process_ack(conn, ack)

    if not (flags & (etpt.SYN | etpt.FIN) or payload):
        return  # pure ACK or an empty segment with no sequence-consuming content
    conn.counters["segments_received"] += 1
    if seq < conn.rcv_next:
        conn.counters["duplicates"] += 1
    elif seq > conn.rcv_next:
        conn.counters["out_of_order"] += 1
    elif not conn.peer_fin:
        conn.incoming.extend(payload)
        conn.rcv_next += 1
        if flags & etpt.FIN:
            conn.peer_fin = True
    _send_ack(conn)


def _event(conn, deadline=None, idle=False):
    """Wait for a datagram or timer, then handle one event.

    Returns False only if the optional caller deadline expires. A receive or a
    retransmission returns True. Invalid and wrong-peer datagrams are ignored.
    """
    while True:
        now = time.monotonic()
        if conn.outstanding and now >= conn.timer_started + conn.rto:
            _timeout(conn)
            return True
        if idle and now - conn.last_valid_peer >= etpt.IDLE_TIMEOUT:
            raise TransportError("peer idle timeout")
        if deadline is not None and now >= deadline:
            return False

        limits = []
        if conn.outstanding:
            limits.append(conn.timer_started + conn.rto)
        if idle:
            limits.append(conn.last_valid_peer + etpt.IDLE_TIMEOUT)
        if deadline is not None:
            limits.append(deadline)
        conn.sock.settimeout(max(0, min(limits) - now) if limits else None)
        try:
            datagram, address = conn.sock.recvfrom(65536)
        except socket.timeout:
            continue
        except OSError as exc:
            raise TransportError("could not receive datagram") from exc

        # Section 6.1 prescribes this order: size, checksum, header, peer.
        try:
            flags, seq, ack, payload = etpt.decode(datagram)
        except etpt.Invalid as exc:
            key = "checksum_failures" if exc.reason == "checksum" else "invalid"
            conn.counters[key] += 1
            continue
        if conn.peer is not None and address != conn.peer:
            continue
        conn.last_valid_peer = time.monotonic()
        _process_segment(conn, address, flags, seq, ack, payload)
        return True


def listen(addr, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((addr, port))
    except BaseException:
        sock.close()
        raise
    return _Endpoint(sock)


def accept(listener):
    while not listener.established:
        _event(listener)
    return listener, listener.peer


def connect(host, port):
    peer = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
    conn = _Endpoint(socket.socket(socket.AF_INET, socket.SOCK_DGRAM),
                     peer=peer, window=_WINDOW)
    try:
        _transmit(conn, _Segment(0, etpt.SYN))
        while not conn.established:
            _event(conn)
        return conn
    except BaseException:
        conn.sock.close()
        raise


def send_all(conn, data):
    view = memoryview(data)
    offset = 0
    while offset < len(view) or conn.outstanding:
        while offset < len(view) and len(conn.outstanding) < conn.window:
            payload = bytes(view[offset:offset + etpt.MAX_PAYLOAD])
            _transmit(conn, _Segment(conn.snd_next, etpt.ACK, payload))
            offset += len(payload)
        if conn.outstanding:
            _event(conn)


def recv_exact(conn, n):
    if n < 0:
        raise ValueError("n must be nonnegative")
    while len(conn.incoming) < n and not conn.peer_fin:
        _event(conn, idle=True)
    if len(conn.incoming) < n:
        raise ConnectionClosed(clean=len(conn.incoming) == 0)
    result = bytes(conn.incoming[:n])
    del conn.incoming[:n]
    return result


def close(conn):
    """Close both directions; Section 7.2 never reports a failure."""
    if conn.sock.fileno() < 0:
        return
    try:
        # send_all has already waited for all data ACKs.
        if not conn.outstanding:
            _transmit(conn, _Segment(conn.snd_next, etpt.FIN | etpt.ACK))
        fin_end = conn.snd_next
        while conn.base < fin_end:
            _event(conn)
        deadline = time.monotonic() + etpt.PEER_FIN_WAIT
        while not conn.peer_fin and _event(conn, deadline=deadline):
            pass
        if conn.peer_fin:
            deadline = time.monotonic() + etpt.LINGER
            while _event(conn, deadline=deadline):
                pass
    except (TransportError, OSError):
        pass
    finally:
        conn.sock.close()


def stats(conn):
    return {
        **conn.counters,
        "srtt_ms": round((conn.srtt or 0) * 1000, 1),
        "rto_ms": round(conn.rto * 1000, 1),
    }
