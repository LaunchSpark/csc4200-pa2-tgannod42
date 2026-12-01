"""ETP-T segment format: constants, encoding, decoding, checksum.

CSC 4200/5200 PA2 starter (Python). The constants are copied from the ETP-T
Specification v1.0; the functions are yours to write.
"""
import struct

VERSION = 1
HEADER = struct.Struct("!BBHIIHH")    # VERSION, FLAGS, RESERVED, SEQ, ACK, LENGTH, CHECKSUM
HEADER_SIZE = HEADER.size              # 16
MAX_PAYLOAD = 1024

# FLAGS bits (Specification, Section 3)
SYN, ACK, FIN = 0x01, 0x02, 0x04

# Timer and protocol constants (Specification, Section 6.4 and Table 2), seconds
INIT_RTO = 0.5
MIN_RTO = 0.1
MAX_RTO = 2.0
ALPHA = 1 / 8
BETA = 1 / 4
K = 4
MAX_RETRIES = 8
LINGER = 2.0
PEER_FIN_WAIT = 10.0
IDLE_TIMEOUT = 30.0


def checksum(data):
    """RFC 1071 Internet checksum of `data` (bytes): the one's complement of the
    one's-complement sum of its 16-bit big-endian words, padding an odd byte with 0.
    Chapter 5, Section 5.3.2 works one by hand."""
    data = bytes(data)  # Padding must not alter a caller's bytearray.
    if len(data) & 1:
        data += b"\x00"
    total = sum((data[i] << 8) | data[i + 1] for i in range(0, len(data), 2))
    while total >> 16:
        total = (total & 0xffff) + (total >> 16)
    return (~total) & 0xffff


def encode(flags, seq, ack, payload=b""):
    """Return one complete segment: the 16-byte header (CHECKSUM computed over the
    header with CHECKSUM zero, plus the payload) followed by the payload."""
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload exceeds one segment")
    if flags & ~(SYN | ACK | FIN):
        raise ValueError("invalid flags")
    header = HEADER.pack(VERSION, flags, 0, seq, ack, len(payload), 0)
    value = checksum(header + payload)
    return HEADER.pack(VERSION, flags, 0, seq, ack, len(payload), value) + payload


class Invalid(Exception):
    """Raised by decode. `reason` is "short", "checksum" or "header"."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def decode(datagram):
    """Return (flags, seq, ack, payload) for a valid segment. Otherwise raise
    Invalid with the reason, applying the checks of Specification Section 6.1
    in that order."""
    if len(datagram) < HEADER_SIZE:
        raise Invalid("short")
    if checksum(datagram) != 0:
        raise Invalid("checksum")
    version, flags, _reserved, seq, ack, length, _ = HEADER.unpack_from(datagram)
    # §3 reserves the other flag bits and RESERVED for future use. A receiver
    # ignores them; §6.1 rejects only VERSION and LENGTH after the checksum.
    if version != VERSION or length > MAX_PAYLOAD or length != len(datagram) - HEADER_SIZE:
        raise Invalid("header")
    return flags, seq, ack, bytes(datagram[HEADER_SIZE:])
