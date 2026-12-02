# PA2 Analysis

## Our profile and how we measured

```
profile for tgannod42: one-way delay 25 ms, bottleneck rate 1500 kbit/s, queue 100 datagrams, seed 2703271797
```

`etpt_measure.py --user tgannod42` measured commit `44f7360489` across all 72 runs (windows `1, 2, 4, 8, 16, 32, 64, 128`, loss `0, 0.01, 0.05` in both directions, 3 runs each, 256 KiB per transfer). Every transfer completed with `ok=True`.

## Facts

```etpt-facts
profile_delay_ms: 25
profile_rate_kbps: 1500
d_trans_ms: 5.55
sw_predicted_kbps: 147.48
w_fill_segments: 10.01
sw_measured_kbps: 125.70
plateau_kbps: 1424.60
plateau_window: 16
```

## Q1. Your segments on the wire

From `evidence/pa2-capture.pcap` (16 KiB transfer through the no-loss relay with `--window 4` on UDP port 7000):

- **Frame 1 (SYN, `53517 -> 7000`)**: `01 01 00 00 00 00 00 00 00 00 00 00 00 00 fe fe` — `VERSION=1`, `FLAGS=0x01` (`SYN`), `RESERVED=0`, `SEQ=0`, `ACK=0`, `LENGTH=0`, `CHECKSUM=0xfefe`.
- **Frame 2 (ACK answering SYN, `7000 -> 53517`)**: `01 02 00 00 00 00 00 01 00 00 00 01 00 00 fe fb` — `VERSION=1`, `FLAGS=0x02` (`ACK`), `RESERVED=0`, `SEQ=1`, `ACK=1`, `LENGTH=0`, `CHECKSUM=0xfefb`.
- **Frame 3 (first data segment, `53517 -> 7000`)**: `01 02 00 00 00 00 00 01 00 00 00 01 04 00 b6 56` — `VERSION=1`, `FLAGS=0x02` (`ACK`), `RESERVED=0`, `SEQ=1`, `ACK=1`, `LENGTH=1024`, `CHECKSUM=0xb656`.
- **Frame 3 checksum verification**: With `CHECKSUM` set to zero, the eight 16-bit header words are `0x0102 + 0x0000 + 0x0000 + 0x0001 + 0x0000 + 0x0001 + 0x0400 + 0x0000 = 0x0504`. Summing the 1024-byte payload as 16-bit big-endian words with end-around carry (computed with our Python script) yields `0x44a5`. Combining them gives `0x0504 + 0x44a5 = 0x49a9`, and its one's complement is `~0x49a9 & 0xffff = 0xb656`, matching the captured header.
- **Why ETP-T needs its own checksum**: The relay sits at the application layer in user space, receiving UDP datagrams and intentionally flipping bits before re-sending them in a brand-new UDP datagram. The OS recalculates a valid UDP checksum on the corrupted bytes, so only ETP-T's end-to-end checksum detects corruption introduced inside the relay.

## Q2. The window and the bandwidth-delay product

Comparing the loss-0 median goodput against $\min(W \times \text{goodput}_{\text{sw}}, R \times 1024 / 1040)$ where $R \times 1024 / 1040 = 1476.92\text{ kbit/s}$:

- $W = 1$: $125.70$ vs $125.70\text{ kbit/s}$ (baseline).
- $W = 2$: $251.90$ vs $251.40\text{ kbit/s}$ (scales $2\times$).
- $W = 4$: $519.00$ vs $502.80\text{ kbit/s}$ (scales slightly above $4 \times 125.70$ because handshake/teardown overhead amortizes).
- $W = 8$: $1083.90$ vs $1005.60\text{ kbit/s}$ (approaching the link fill).
- $W = 16$: $1424.60$ vs $1476.92\text{ kbit/s}$ (hits the plateau just past $W_{\text{fill}} = 10.01$ segments).
- $W = 32$: $1423.00$ vs $1476.92\text{ kbit/s}$ (flat at plateau).
- $W = 64$: $1423.30$ vs $1476.92\text{ kbit/s}$ (flat at plateau).
- $W = 128$: drops to $549.20\text{ kbit/s}$ due to queue overflow (queue capacity is 100 datagrams).

The curve stops growing between $W = 8$ and $W = 16$, matching $W_{\text{fill}} = 10.01$ segments. The plateau ($1424.60\text{ kbit/s}$) reaches **96.46%** of the $1476.92\text{ kbit/s}$ data-capacity line; the remaining ~3.54% goes to the 1-RTT `SYN` handshake, `FIN` teardown, 8-byte length framing, and per-packet Python/relay processing.

## Q3. Stop-and-wait

`sw_measured_kbps` ($125.70\text{ kbit/s}$) is **85.2%** of `sw_predicted_kbps` ($147.48\text{ kbit/s}$). The idealized formula $8192 / (2d + d_{\text{trans}})$ omits: (1) `SYN` handshake RTT and `FIN` closing RTT, (2) the 8-byte length prefix and partial final segment, (3) Python `etpt-send`/`etpt-recv`/relay user-space serialization, socket, and scheduling overhead on every segment and ACK (roughly 5–8 ms per RTT, reflected in the measured median `srtt_ms = 63.1` ms vs the idealized $2d + d_{\text{trans}} = 55.55$ ms).

## Q4. Loss, Go-Back-N and the queue

- **1% and 5% loss**: At small windows ($W = 1, 2, 4$), loss reduces goodput modestly (at 1%: $122.20, 236.00, 460.00\text{ kbit/s}$; at 5%: $105.40, 193.70, 325.50\text{ kbit/s}$) because only 1–4 segments are in flight per timeout. At larger windows, Go-Back-N suffers severely: at 1% loss, goodput peaks at $W = 32$ ($1124.60\text{ kbit/s}$) and collapses to $320.20\text{ kbit/s}$ at $W = 64$ (median `retransmissions = 320`); at 5% loss, goodput peaks at $W = 8$ ($367.00\text{ kbit/s}$) and drops to $86.00\text{ kbit/s}$ at $W = 32$ (`retx = 514`) and $63.70\text{ kbit/s}$ at $W = 128$ (`retx = 1733`). Because Go-Back-N has no selective ACKs or fast retransmit, every single lost packet stalls `base` until `RTO` expires and forces retransmission of the entire window of up to $W$ segments.
- **Even at loss 0, $W = 128$**: Median goodput drops to $549.20\text{ kbit/s}$ with `fwd_dropped_queue = 50` and `retransmissions = 180`. Since $W = 128$ exceeds the relay's 100-datagram queue plus the ~10-segment pipe, the burst overflows the queue, causing tail drops, Go-Back-N timeouts, and repeated bursts. To avoid this, a sender needs congestion control (e.g., AIMD / slow start + congestion avoidance) or pacing so in-flight data stays below the bottleneck's BDP + queue capacity.

## Q5. The timer

- **SRTT and RTO vs window**: At small windows ($W = 1..8$), there is no queueing in the relay, so `srtt_ms` stays around $59\text{–}63\text{ ms}$ (2×25 ms propagation + 5.55 ms serialization + host overhead) and `rto_ms` clamps at `MIN_RTO = 100.0\text{ ms}$. At $W = 16$, the window slightly exceeds $W_{\text{fill}} = 10.01$, building a ~5–6 packet queue (`srtt_ms = 84.8\text{ ms}`, `rto_ms = 117.4\text{ ms}`). At $W = 32$ and $W = 64$, the extra segments sit in the bottleneck queue, adding $(W - W_{\text{fill}}) \times 5.55\text{ ms}$ of queueing delay: `srtt_ms` rises to $161.8\text{ ms}$ (`rto_ms = 285.1\text{ ms}$) at $W = 32$ and $318.1\text{ ms}$ (`rto_ms = 616.4\text{ ms}$) at $W = 64$.
- **Karn's rule**: Protects SRTT/RTTVAR from ambiguity when a segment is retransmitted—without it, an ACK arriving after a retransmission could be attributed to the original transmission (inflating SRTT/RTO) or the retry (underestimating SRTT/RTO).
- **Fixed 20 ms RTO**: Since the minimum RTT is ~56 ms, a 20 ms RTO would fire before *any* ACK could return, causing continuous spurious timeouts, Go-Back-N retransmissions, and eventual failure after 8 consecutive timeouts.
- **Fixed 2 s RTO**: At $W = 64$ with loss, every single packet loss would stall the sender for a full 2.0 s instead of ~100–616 ms, slashing goodput under 1% and 5% loss by ~3–10×.
