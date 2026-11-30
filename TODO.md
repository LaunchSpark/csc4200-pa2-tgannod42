# PA2 TODOs

Source: the supplied PA2 brief and ETP-T Specification, plus GitHub [issue #1](https://github.com/tgannod42/csc4200-pa2-tgannod42/issues/1) and [issue #2](https://github.com/tgannod42/csc4200-pa2-tgannod42/issues/2). An unchecked box means the requirement has **not yet been verified against this specification**; some code already exists.

## Shared transport foundation (issues #1 and #2)

- [ ] Use one datagram-or-timer event loop in `src/transport_etpt.py` from `accept`, `connect`, `send_all`, `recv_exact`, and `close`. Handle ACKs and incoming SYN/data/FIN independently, regardless of which call is waiting (§6.1, §9).
- [ ] Keep one connection per acceptor and separate send and receive sequence state for each direction. Only `transport*` files may use the socket interface; leave the supplied `etpt-send` and `etpt-recv` programs unchanged (§2, §9–§10).
- [ ] Use Table 2 constants exactly: payload 1024 bytes; initial/min/max RTO 0.5/0.1/2.0 s; max retries 8; linger 2 s; peer FIN wait 10 s; idle timeout 30 s; window 1–1024, default 8.
- [ ] Make `stats(conn)` match Table 4: `segments_sent` counts SYN/data/FIN transmissions, including retries, but excludes pure ACKs; `acks_sent` counts pure ACKs; `segments_received` counts valid SYN/data/FIN, including duplicates and out-of-order, but excludes pure ACKs. Report retransmissions, timeouts, RTT samples, SRTT/RTO in ms, duplicates, out-of-order, checksum failures, and invalid datagrams.

## Part 1: codec, receiver, and lifecycle ([issue #1](https://github.com/tgannod42/csc4200-pa2-tgannod42/issues/1))

### Segment codec and validation (§3–§4, §6.1, §11)

- [ ] Encode the exact 16-byte big-endian header (`!BBHIIHH`) and 0–1024-byte payload. Send VERSION 1, RESERVED 0, only SYN/ACK/FIN flag bits, and LENGTH equal to the payload length. Ignore unknown flag bits and RESERVED on receipt.
- [ ] Implement the RFC 1071 one's-complement checksum over the whole segment, padding an odd payload byte and using no pseudo-header. Verify a received segment by the full-segment checksum equaling zero.
- [ ] Verify the worked example: the 19-byte data segment has checksum `4c3b`; reproduce all eight §11 packets byte for byte, including SYN, pure ACKs, data, and both FINs.
- [ ] Read each UDP datagram into at least a 65,536-byte buffer so an oversized datagram is not silently truncated. Apply §6.1 checks in order: under 16 bytes → `invalid`; checksum failure → `checksum_failures`; wrong VERSION or LENGTH above 1024 or mismatched to datagram size → `invalid`; wrong peer address/port → silent discard. Never ACK a discarded datagram.
- [ ] Carry checksum and invalid counts from the listener into the accepted connection, and keep counting through linger. Update the idle timer only for a datagram from the peer that passes §6.1 checks.

### Opening, receiving, and closing (§5, §6.2, §7, §9)

- [ ] Open with connector SYN `SEQ=0`, `ACK=0`, ACK flag clear. The acceptor sends **pure ACK 1**, not SYN-ACK, and sends it again for a repeated SYN. The acceptor sends no SYN; its first data or FIN uses SEQ 1. Ignore valid non-SYN packets before the first SYN without counting them as received.
- [ ] Number segments, not bytes. Every segment after SYN has ACK set and carries the current cumulative receive value; pure ACKs use the sender's next SEQ, consume no sequence number, and are never retransmitted or acknowledged. Re-encode every retransmission so its ACK stays current (§3, §5).
- [ ] For in-order SYN/data/FIN, deliver the payload once and advance `rcv_next` by one. Discard duplicates and out-of-order segments, count each correctly, and immediately send a pure cumulative ACK for all three cases. Count the first and repeated SYN as received (§6.2).
- [ ] Make `recv_exact(n)` return exactly `n` bytes, preserve extra buffered bytes for later calls, report `ConnectionClosed(clean=True)` if FIN comes before any requested byte and `clean=False` if it comes part-way through, and fail after 30 s without a valid datagram from the peer (§9).
- [ ] Send FIN after all local data at the next SEQ, with ACK set. Retransmit until its ACK arrives or retries are exhausted; ACK peer FIN, including duplicates during linger. After both FINs, linger 2 s; wait at most 10 s for peer FIN after our FIN is ACKed. `close` always returns without reporting an error (§7.2).
- [ ] Verify receiver tests: R01 (64 KiB, stats, own FIN), R02 (5% loss and duplicates), R03 (10% corruption and exact counts), R04 (out-of-order and repeated packets with cumulative ACKs), R05 (repeated SYN), R06 (FIN retry and linger re-ACK), and R07 (malformed datagrams). Use the correct self-check files once provided.

## Part 2: sender, timer, and end-to-end behavior ([issue #2](https://github.com/tgannod42/csc4200-pa2-tgannod42/issues/2))

- [ ] Fill each data packet with up to 1024 waiting bytes and send immediately while fewer than W segments are outstanding; never exceed W. `send_all` returns only after every byte is ACKed (§6.3).
- [ ] Track `base` and `snd_next` in segment numbers. An ACK advances `base` only when `base < ACK <= snd_next`; ignore old and impossible ACKs. Keep one timer for the oldest outstanding segment, restarting it on progress and stopping it when none remain (§6.3).
- [ ] On timeout, retransmit **all** outstanding segments in order (Go-Back-N), refresh their ACK fields, back off RTO, and restart the timer. After 8 consecutive timeouts with no ACK progress, count the final expiry and fail without a tenth transmission; reset the timeout count whenever `base` advances (§6.3–§6.4).
- [ ] Take an RTT sample when an advancing ACK covers a segment that was never retransmitted, including the SYN's ACK; apply Karn's rule after any retransmission. Take the sample before restarting the timer (§6.4).
- [ ] Implement RFC 6298 with `SRTT=R`, `RTTVAR=R/2` for the first sample; later update RTTVAR before SRTT using β=1/4 and α=1/8; set `RTO=clamp(SRTT+4×RTTVAR, 0.1, 2.0)` s. Start at 0.5 s; double RTO on each timeout up to 2.0 s until a new sample replaces it (§6.4).
- [ ] Verify sender tests: S01 (64 KiB, stats, ACK peer FIN), S02 (256 KiB and 5% loss), S03 (reordering/jitter/duplicates), S04 (corrupted ACKs), S05 (exact W=4 and W=32), S06 (Go-Back-N/RTO/backoff), S07 (valid wire format), S08 (empty file), S09 (no receiver: 9 SYN transmissions, exit 2), S10 (600 ms RTT and Karn), and S11 (SRTT/RTO stats). Verify E01 (own sender to own receiver with 2% loss/reordering at 4 Mbit/s).
- [ ] Verify `make build` works on a fresh clone and leaves executable `./etpt-send` and `./etpt-recv`; the launchers print one correct statistics line, diagnostics to stderr, and exit 0 on success or 2 on failure (§3, §10).

## Evidence and analysis (PA2 brief §4)

- [ ] In Lab 0, capture a 16 KiB transfer through the no-loss relay using the owner's profile and `--window 4`. Capture only UDP port 7000 on the sender side; confirm source and copied file match and the pcap contains SYN, data, and both FINs. Save `evidence/pa2-capture.pcap` (pcapng is accepted).
- [ ] After the code is committed for the eventual submission, run `make measure` in Lab 0 using the owner's profile: 256 KiB, W=1/2/4/8/16/32/64/128, loss 0/1%/5% in each direction, three runs each (72 intact transfers). Keep `evidence/measurements.csv` and `evidence/throughput.svg`; fix and rerun any FAILED transfer. Do not start this step while working under the current no-commit instruction.
- [ ] Fill all eight `etpt-facts` values in `evidence/ANALYSIS.md`: the first five from the owner profile and `d_trans=8320/R`, `goodput_sw=8192/(2d+d_trans)`, `W_fill=(2d+d_trans)/d_trans`; the last three from the loss-0 CSV medians (tie for plateau: smaller W). Use at least two decimal places where computed.
- [ ] Answer Q1 from captured header fields and a checksum calculation; Q2 from the loss-0 curve versus `min(W×goodput_sw, R×1024/1040)`; Q3 from measured versus predicted stop-and-wait; Q4 from 1%/5% loss and W=128 queue drops/retransmissions; Q5 from measured SRTT/RTO, Karn's rule, and hypothetical fixed 20 ms and 2 s RTOs. Use the team's own capture, profile, and measurements.

## Documentation and submission (PA2 brief §5–§6)

- [ ] Complete `DESIGN.md` in one to two pages, with all eight template sections accurate to the finished code, including timer/window behavior, opening/closing weakness, project integration, and one real bug found and fixed.
- [ ] Complete `README.md`: team and profile; build/run instructions; exact self-check scores and known failures; contributions; file list; submitted commit SHA; and each author's own signature only after reviewing the statement.
- [ ] Complete `AI_USE.md` truthfully, including substantive AI interactions already used for TODO planning and code assistance, what was accepted or rejected, and how it was checked. Each author must be able to explain the submitted work.
- [ ] For eventual submission, include source, Makefile, launchers, all three documents, capture, CSV, SVG, and analysis. Each member submits the same repository URL and full 40-character SHA in Canvas. Keep the current work uncommitted until instructed otherwise.
