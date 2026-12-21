#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split the chip tests (test.py) into six parts for the parted gate-level jobs.

GitHub stops a job at 6 hours. Since SRAM step 2 (512-word programs: a full load is 551 words
per engine and the RUN check 559 cycles) the whole chip suite takes ~9 hours at gate level on a
normal runner: run 48928648703 (12 Dec 2026) lost Tiny Tapeout's single-job X-start gl_test to
the limit after 15 tests (360 min), and its power-up part d took up to 304 min. So every start
(X: the PDK's own models, every flop at X; 0; 1; random seeds 1 and 2026) runs in six jobs of
about 100-160 minutes each on a normal runner (power-up 0 minutes of that run, in the comments
below). There is no margin for a runner 2.5x slower any more (part f is one 161-minute test):
a part stopped at 6 hours on a slow runner is re-run. Tiny
Tapeout's own gl_test job keeps only the short tests (the slow ones are marked skip=SLOW_GL in
test.py).

Parts a-e are the explicit lists below; part f is every other test that runs at gate level, so a
new test always runs (in part f) and none can be dropped by the split. Tests marked `skip=GL`
never run at gate level and must not be named here (naming a test in COCOTB_TESTCASE makes
cocotb run it even when it is marked skip: run 47622201684 ran `variant_parameters_match_the_tools`
that way and it failed on the netlist). Tests marked `skip=SLOW_GL` run here.

Usage: python3 gl_parts.py a|b|c|d|e|f   -> prints a comma-separated list for COCOTB_TESTCASE
"""
import re
import sys
from pathlib import Path

# Balanced on the gate-level minutes of run 48928648703 (power-up 0 jobs, 512-word programs).
PARTS = {
    "a": ["reset_state", "no_pin_driven_before_first_run", "power_up_baud_matches_clock",   # 0, 30, 1
          "identify_and_fast_baud", "load_readback_and_run_check", "rejects_bad_commands"],  # 3, 73, 4 = 111
    "b": ["no_image_writes_around_run", "engine_uart_tx", "engine_uart_rx", "referee_oracle"],  # 35, 33, 29, 32 = 129
    "c": ["stats_slot15_through_the_host", "i2c_controller", "player_referee_instructions",  # 32, 33, 30
          "i2c_controller_clock_stretching"],                                               # 32 = 127
    "d": ["spi_controller_modes", "referee_judges_player_i2c"],                             # 59, 73 = 132
    "e": ["bank_command_and_pages", "referee_i2c_fast_mode_through_the_pins",               # 70, 31
          "pc_fault_halts_and_the_host_reads_it", "missed_flags_through_the_pins",          # 1, a few (no image load)
          "player_full_duplex_with_crc"],  # new in slice 11, about 33 (one Player image load) = 135
    # f: every other test (pin_ownership_two_engines 161, and any new one)
}


def tests():
    """-> (every test in test.py, the ones that run at gate level): each function right after a
    @cocotb.test(...) decorator; without the skip=GL ones (skip=SLOW_GL ones are in)."""
    src = (Path(__file__).resolve().parent / "test.py").read_text()
    found = re.findall(r"@cocotb\.test\(([^)]*)\)\s*\n\s*async def (\w+)", src)
    names = [name for _, name in found]
    gl = [name for args, name in found if not re.search(r"\bskip\s*=\s*GL\b", args)]
    return names, gl


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in "abcdef" or len(sys.argv[1]) != 1:
        sys.exit(__doc__)
    names, gl = tests()
    listed = [t for p in PARTS.values() for t in p]
    bad = [t for t in listed if t not in names]
    if bad:
        sys.exit(f"gl_parts.py: not in test.py: {bad}")
    bad = [t for t in listed if t not in gl]
    if bad:
        sys.exit(f"gl_parts.py: skipped at gate level, so not to be named: {bad}")
    if len(set(listed)) != len(listed):
        sys.exit("gl_parts.py: a test is in two parts")
    part = PARTS[sys.argv[1]] if sys.argv[1] in PARTS else [t for t in gl if t not in listed]
    if not part:
        sys.exit("gl_parts.py: empty part")
    print(",".join(part))


if __name__ == "__main__":
    main()
