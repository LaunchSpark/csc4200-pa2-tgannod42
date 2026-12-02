# PA2 Design — ETP-T

## 1. Architecture

- `src/etpt.py` implements the ETP-T wire format (`HEADER = struct.Struct("!BBHIIHH")`, protocol constants from Specification Table 2, RFC 1071 `checksum`, `encode`, `decode`, and `Invalid`).
- `src/transport_etpt.py` implements the reliable UDP transport (`listen`, `accept`, `connect`, `send_all`, `recv_exact`, `close`, `stats`, `set_window`, `ConnectionClosed`, `TransportError`). `src/transport.py` re-exports `transport_etpt` as the single-line seam used by `src/etpt_send.py` and `src/etpt_recv.py`.
- All blocking calls (`accept`, `connect`, `send_all`, `recv_exact`, `close`) share a single datagram-or-timer event loop, `_event(conn, deadline=None, idle=False)`.
- Each `_Endpoint` keeps separate send state (`base`, `snd_next`, `outstanding`, `timer_started`, `consecutive_timeouts`, `srtt`, `rttvar`, `rto`, `window`) and receive state (`rcv_next`, `incoming`, `peer_fin`, `last_valid_peer`), plus `counters` for `stats(conn)`.

## 2. Segments and the checksum

- `encode(flags, seq, ack, payload)` validates `len(payload) <= 1024` and allowed flag bits (`SYN | ACK | FIN`), packs the 16-byte big-endian header with `VERSION=1`, `RESERVED=0`, and `CHECKSUM=0`, computes `checksum(header + payload)`, and repacks the header with the computed checksum.
- `checksum(data)` copies `data` to `bytes` (so callers' `bytearray`s are never mutated), pads an odd length with a trailing `0x00` byte, sums 16-bit big-endian words with end-around carry folding, and returns the 16-bit one's complement.
- `_event` + `etpt.decode` enforce Specification §6.1 validation in order: (1) `len(datagram) < 16` → `Invalid("short")` (`invalid += 1`); (2) `checksum(datagram) != 0` → `Invalid("checksum")` (`checksum_failures += 1`); (3) `version != 1`, `length > 1024`, or `length != len(datagram) - 16` → `Invalid("header")` (`invalid += 1`); (4) wrong peer `(addr, port)` → silent discard. Unknown flag bits and `RESERVED` are ignored on receipt.
- Checksum correctness was verified against the §11 19-byte data example (`0x4c3b`), odd/even payloads, and full-segment zero-sum verification.

## 3. The sender: window, timer, Go-Back-N

- `send_all` slices data into up to `MAX_PAYLOAD` (1024) bytes and transmits segments immediately while `len(conn.outstanding) < conn.window`, never exceeding `window`.
- `base` tracks the oldest unacknowledged sequence number and `snd_next` tracks the next sequence number to assign. `_process_ack` accepts an ACK only when `base < ack <= snd_next`, ignoring old, duplicate, or out-of-range ACKs (and corrupted ACKs are dropped before reaching `_process_ack`).
- A single retransmission timer (`timer_started`) tracks the oldest outstanding segment: it starts when `outstanding` becomes non-empty, restarts whenever `base` advances with segments still outstanding, and stops when `outstanding` is empty.
- On timeout (`now >= timer_started + rto`), `_timeout` increments `timeouts`, checks `consecutive_timeouts >= 8` (raising `TransportError` without a 10th transmission), increments `consecutive_timeouts`, doubles `rto` up to `MAX_RTO` (2.0 s), and retransmits all `outstanding` segments in order (Go-Back-N), re-encoding each with the current `rcv_next`.

## 4. The retransmission timeout

- On an advancing ACK (`base < ack <= snd_next`), `_process_ack` inspects `segment = outstanding.get(ack - 1)`. If `segment.retransmitted` is `False` (Karn's rule), `_sample_rtt` updates RFC 6298 estimators before restarting the timer:
  - First sample `R`: `SRTT = R`, `RTTVAR = R / 2`.
  - Subsequent samples: `RTTVAR = (1 - 1/4) * RTTVAR + (1/4) * |SRTT - R|`, `SRTT = (1 - 1/8) * SRTT + (1/8) * R`.
  - `RTO = clamp(SRTT + 4 * RTTVAR, 0.1, 2.0)` s.
- `SYN` is included in RTT sampling if not retransmitted; any segment retransmitted by `_timeout` has `retransmitted = True` so it never produces an RTT sample.
- `rto` starts at `INIT_RTO = 0.5` s, doubles on each timeout (capped at `2.0` s), and is replaced once a new valid RTT sample arrives.

## 5. The receiver

- `_process_segment` handles incoming `SYN`, data, and `FIN` segments using `rcv_next` (initialized to `1` after `SYN` at `seq=0`).
- In-order segments (`seq == rcv_next`, when `not peer_fin`) append `payload` to `incoming`, advance `rcv_next` by `1`, and set `peer_fin = True` if `FIN` is set.
- Duplicates (`seq < rcv_next`) and out-of-order segments (`seq > rcv_next`) are discarded rather than buffered, incrementing `duplicates` or `out_of_order` respectively. We discard out-of-order segments to match Go-Back-N's simple cumulative-ACK model without per-segment reassembly buffers.
- Every valid `SYN`, data, or `FIN` segment (in-order, duplicate, or out-of-order) immediately triggers a pure cumulative `ACK` (`flags=ACK, seq=snd_next, ack=rcv_next`).

## 6. Opening and closing

- `connect` sends `SYN` (`seq=0, ack=0`, `ACK` bit clear) and waits for `ACK 1`. `accept` ignores valid non-`SYN` packets before the first `SYN`, then sets `peer`, `base = snd_next = 1`, and replies with pure `ACK 1` (and re-ACKs any repeated `SYN`).
- `close` transmits `FIN | ACK` at `snd_next`, waits for its `ACK` (retransmitting on timeout up to `MAX_RETRIES`), waits up to `PEER_FIN_WAIT` (10 s) for the peer's `FIN`, and if received, lingers for `LINGER` (2 s) to re-ACK any retransmitted peer `FIN`. `close` suppresses `TransportError`/`OSError` per §7.2.
- If `SYN`, `FIN`, or the final `ACK` is lost, retransmission timers recover `SYN`/`FIN`, and `LINGER` absorbs retransmitted peer `FIN`s after a lost final `ACK`.
- **Weakness of starting at sequence 0**: An off-path attacker or delayed duplicate segment from a prior session on the same `(host, port)` 4-tuple can predict `seq=0`/`seq=1` and inject forged `SYN`, data, or `FIN` segments without needing to guess an initial sequence number.

## 7. Toward the project

- Because `_Endpoint` maintains independent send and receive sequence numbers and `_process_segment` processes ACKs and incoming payloads independently inside `_event`, bidirectional request/response traffic over the `transport.py` seam already works.
- To integrate PA1 ETP/1 over ETP-T: (1) `recv_exact` raises `ConnectionClosed(clean=...)` on EOF rather than returning a short/empty read like a TCP socket wrapper might expect, and (2) `listen`/`accept` currently binds one UDP socket per connection (`accept` returns `(listener, peer)`), so a multi-client server would either serve one client sequentially or need a demultiplexed listener if concurrent connections on one port are required.

## 8. Testing

- Beyond `make check` (`etpt_selfcheck.py`, 30/30 execution tests), we tested unknown flag bits on `SYN`, immutable `bytearray` checksums, empty-file CLI transfers, Karn's rule on a retransmitted `SYN` followed by a delayed data ACK, and the 9-`SYN` no-receiver timeout (`S09`, exit 2).
- **Bug found and fixed**: In `_process_segment`, the pre-connection `SYN` guard initially checked `flags != etpt.SYN`, which would silently drop a `SYN` carrying reserved/unknown flag bits (violating §3's rule to ignore unknown flag bits on receipt). We caught this during codec/flag testing and changed the check to `(flags & (etpt.SYN | etpt.ACK | etpt.FIN)) != etpt.SYN`.
