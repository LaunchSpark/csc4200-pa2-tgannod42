# AI Use Disclosure — PA2

## 1. Did you use generative AI on this assignment?

- [ ] No. None of us used any generative AI tool for any part of PA2.
- [x] Yes, as described below.

## 2. Statement (the syllabus form)

> The author acknowledges the utilization of Antigravity (Gemini / Codex), a language model
> developed by Google / OpenAI, in the preparation of this assignment. The tool
> was employed in the following manner(s) within this assignment: breaking down the
> ETP-T specification into `TODO.md`, reviewing and debugging `src/etpt.py` and
> `src/transport_etpt.py`, writing local verification tests, and drafting `DESIGN.md`
> and `evidence/ANALYSIS.md` from our captured trace and measurement CSV.

## 3. Log

| # | Who | What was asked (summary) | What was used from the answer | What was changed or rejected | How it was checked |
|---|---|---|---|---|---|
| 1 | Lucas Starkey | Break down the ETP-T specification and issues into a checklist | `TODO.md` checklist structure | Kept only items matching the supplied PA2 spec | Cross-checked against `etpt_selfcheck.py` |
| 2 | Lucas Starkey | Troubleshoot and complete `src/etpt.py` and `src/transport_etpt.py` | Unified `_event` loop, RFC 6298 / Karn's rule, and `SYN` flag masking fix | Fixed `SYN` flag check to ignore reserved bits | Verified with `etpt_selfcheck.py` (30/30) and unit tests |
| 3 | Lucas Starkey | Draft `DESIGN.md` and `evidence/ANALYSIS.md` from our pcap and CSV | Structured answers and LaTeX/table formatting | Verified all frame headers, checksums, and CSV medians directly | Checked `etpt-facts` and Q1 checksum via Python script |

## 4. Where AI-produced material remains

- `TODO.md`, `src/etpt.py`, `src/transport_etpt.py`, `DESIGN.md`, and `evidence/ANALYSIS.md` were drafted or refined with AI assistance and verified by running `etpt_selfcheck.py`, `etpt_measure.py`, and packet-level checks.

## 5. One thing the AI got wrong — or how you caught it

- In `src/transport_etpt.py`, the pre-connection `SYN` check originally used `flags != etpt.SYN`, which would have rejected a `SYN` segment with reserved flag bits set (violating §3's rule to ignore unknown flag bits on receipt). We caught this by reviewing §3 and §6.1 against the code, updated the check to `(flags & (etpt.SYN | etpt.ACK | etpt.FIN)) != etpt.SYN`, and verified it with a unit test sending `0x80 | SYN`.
