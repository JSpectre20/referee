# Freeze record

This file names the frozen hardware and the one build of it that we submit. It also lists the evidence for both. You can recompute every hash below from this repository and from the CI artifacts it names.

## When, and why the record is late

We planned to write this record on 30 December 2026. We wrote it on **31 December 2026**, one day late. The hardware did not change in that time. The dates below come from GitHub, not from us:

- The RTL commit `609cd9f` dates from 21 December 2026, 21:38 UTC.
- The first hardening run of that commit (run 50905303570) began on GitHub at 21:38 UTC on 21 December.
- The submission build (run 51928981314) began at 09:35 UTC on 26 December. Its source tree is the same.
- `src/` and `info.yaml` are unchanged from `609cd9f` to the `integration` head on 31 December (`cae8e70`). `git log 609cd9f..cae8e70 -- src info.yaml` prints nothing.

The tags that point at these commits were created on 31 December. Their dates say so. Nothing in this record is backdated. The held-out pool sealed on 11 December (`heldout/`, tag `heldout-seal-2026-12-11`) is unchanged, and the draw is on 5 January 2027 as planned.

## The frozen hardware

| Item | Value |
|---|---|
| RTL commit | `609cd9f86b9a0babe179afd8a3dc83de488ae921` |
| `src/` tree | `1b41e720374a9929832faa1735a3f59cc55235de` |
| `info.yaml` blob | `d48631054dd9c08076db68d4965ff183033b77b1` |
| `cat src/*.v \| sha256sum` | `15c998853d81caebc3260e3c062030a9c3d623a6219555942572a04f92af1297` |
| Process, size, clock | IHP SG13CMOS5L, 8x4 Tiny Tapeout tiles, 60 MHz (16.6 ns clock period set in the flow) |
| PDK | IHP-Open-PDK `ihp-sg13cmos5l` at `e73adb4045731ddec21634146d536380057f6a26` |
| Tag | `rtl-freeze` on `609cd9f` |

To check these on a clone:

```bash
git rev-parse 609cd9f:src 609cd9f:info.yaml
git diff --stat 609cd9f origin/integration -- src info.yaml
```

The first command prints the tree and the blob above. The second prints nothing.

## The submission build

**Build B, CI run [51928981314](https://github.com/JSpectre20/referee/actions/runs/51928981314), LibreLane 3.1.0.** Tiny Tapeout's action built the merge commit `0011c57d369a89d28c5301ec83a55f356c2d4d56`: `main` merged with `integration` at `d2b85b3`, for pull request #51. That merge commit has the `src/` tree and the `info.yaml` blob above. The tag `submission-build` points at it, so the commit stays reachable.

| Item | Value |
|---|---|
| Artifact `tt_submission`, SHA-256 of the zip (GitHub's digest; checked on a downloaded copy) | `09c23fb4789ccd30e3ebc2ff9c3e6232b890589968bfbe49eb1b2dcf6b4a97d6` |
| `tt_submission/tt_um_shreyansh_referee.gds` | `ee82c2d2e4e3302f3ce5f06161bc9883eb480da67b399e89ed232ce9499faaa8` |
| `tt_submission/tt_um_shreyansh_referee.oas` | `c2b169784593354ed0b936696199c9cd7bda1aabcf5368460efcc67bb8de99f1` |
| `tt_submission/tt_um_shreyansh_referee.v` (gate-level netlist) | `a96f34b84b968ef8550629ea99d47553cc8bf972dfe9d3b32b52c040bffd956b` |
| `tt_submission/tt_um_shreyansh_referee.lef` | `9c5e8a9f226843b498b515ae8306efbfda76237a2a29d80f14841542ff8a3b70` |
| Artifact `precheck_reports`, SHA-256 of the zip | `06e1262125a9332601737a2aeff8366823ef32aedfa9d897d087def47e7f4181` |
| Setup slack, slow corner (`nom_slow_1p08V_125C`) | +2.0987 ns |
| Hold slack, fast corner (`nom_fast_1p32V_m40C`) | +0.13452 ns |
| Setup / hold / max-slew / max-cap violations | 0 / 0 / 0 / 0 |
| Routing DRC, LVS, antenna (nets / pins) | 0, 0, 0 / 0 |
| Core utilisation | 57.0% |
| Precheck | pass |
| Gate-level tests | All 31 gate-level jobs pass: five power-up starts (all X, all 0, all 1 and two random seeds), each in six parts (a to f), plus Tiny Tapeout's own `gl_test`. All 34 jobs in the run succeed. Part f (the longest) of three starts hit GitHub's 6-hour job limit and passed when rerun in the same run. |

The timing and sign-off figures come from `stats/metrics.csv` in the artifact. GitHub keeps the CI artifacts until 26 March 2027. We also keep our own copies of the two zips above, checked against these digests.

### The other build of the same RTL

Build A, run [50905303570](https://github.com/JSpectre20/referee/actions/runs/50905303570), LibreLane 3.1.0rc1, built `609cd9f` itself. It is supporting evidence only:

- Its gate-level netlist is the same file, byte for byte (`a96f34b8...`).
- Its layout is different: GDS `b957b3a9b264bd23d1786f3b29005517a39bf4f556f9f6ef42906a14526ef135`, `tt_submission` zip `e4ffbb0f48b5b02dbbf9ce5c13291e5e7ed4b31e264da62e03181a43e1cc9420`.
- Its sign-off is equally clean: setup +2.0976 ns, hold +0.13454 ns, all violation counts 0, 57.0%.

Timing figures belong to the build they were measured on. We do not mix A's and B's.

## Evidence on the frozen design

| Evidence | How to rerun | Result |
|---|---|---|
| The netlist above is the RTL: sequential equivalence from reset on every output pin and every pin of the two SRAM macros. Clocks and asynchronous resets are checked structurally, and seven planted faults or wrong invariants act as controls. | `formal/netlist_eq/run.sh` ([limits](../formal/netlist_eq/README.md#what-it-does-not-cover)) | 11 of 11 steps pass on this netlist (27 December) |
| Chip tests through the pins (57) | CI `test`: run 51928981292 on `d2b85b3`, run 52162470400 on `cae8e70` | 57 of 57 pass in both |
| RTL lockstep against the reference model; unit tests | CI `engine`, run 51928981287 on `d2b85b3` | pass |
| Hardcaml twins equivalent; verdict proofs | CI `hardcaml` 51928981289 and `verdict` 51928981259 on `d2b85b3` | pass |
| Docs build | CI `docs`: run 51928981303 on `d2b85b3`, run 52162466948 on `cae8e70` | pass in both |
| Hardening and gate-level tests | CI `gds` 51928981314 (above) | pass |

The netlist does not need a new hardening run on `cae8e70`. Only `formal/netlist_eq/` and README text changed after `d2b85b3`; `src/` and `info.yaml` did not.

## Tools

- LibreLane 3.1.0 (build B) and LibreLane 3.1.0rc1 (build A).
- Tiny Tapeout's GDS action, `ttihp27a`.
- Icarus Verilog for the gate-level tests.
- Yosys and ABC from the OSS CAD Suite for the equivalence check.

## After the freeze

Nothing under `src/` or in `info.yaml` changes. Firmware, timing contracts, host tools, proofs, FPGA wrappers, documentation and tests can still change. All of them run on this chip as frozen.

The held-out round writes firmware for this frozen chip only. If we find a hardware defect, the original results stay published, the defect is disclosed, and any changed chip is reported as a separate design with its own evidence.
