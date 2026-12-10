#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split the chip tests (test.py) into four parts for the gate-level power-up jobs.

GitHub stops a job at 6 hours. A gate-level run of all chip tests takes about 7 hours on a normal
runner (run 48285742617: 425 minutes of tests), and some runners are about 2.5 times slower (that
run lost three of its eight half-jobs to the limit, all passing on a re-run). So each power-up
start (0, 1, two random seeds) runs in four jobs of about 110 minutes each on a normal runner,
under 5 hours even on a slow one.

Parts a, b and c are the explicit lists below; part d is every other test that runs at gate
level, so a new test always runs (in part d) and none can be dropped by the split. Tests marked
`skip=GL` are left out (naming a test in COCOTB_TESTCASE makes cocotb run it even when it is
marked skip: run 47622201684 ran `variant_parameters_match_the_tools` that way and it failed on
the netlist), except those in POWERUP_ONLY: they are skipped in Tiny Tapeout's own X-start
`gl_test` job, which runs every test in ONE job and is already near the limit (306 minutes in
run 48285742617), and are named here so that they run in the four power-up starts.

Usage: python3 gl_parts.py a|b|c|d   -> prints a comma-separated list for COCOTB_TESTCASE
"""
import re
import sys
from pathlib import Path

# Balanced on the gate-level minutes of run 48285742617 on a normal runner (random seed 2026).
PARTS = {
    "a": ["reset_state", "no_pin_driven_before_first_run", "power_up_baud_matches_clock",   # 0, 18, 2
          "identify_and_fast_baud", "load_readback_and_run_check",                          # 5, 38
          "no_image_writes_around_run", "rejects_bad_commands", "engine_uart_tx"],          # 20, 5, 20 = 108
    "b": ["engine_uart_rx", "referee_oracle", "i2c_controller", "stats_slot15_through_the_host",  # 20, 24, 27, 23
          "player_referee_instructions"],                                                   # 18 = 112
    "c": ["i2c_controller_clock_stretching", "spi_controller_modes",                        # 27, 36
          "pc_fault_halts_and_the_host_reads_it", "referee_i2c_fast_mode_through_the_pins"],  # 32, ~25 = 120
    # d: every other test (pin_ownership_two_engines 71, referee_judges_player_i2c 41 = 112, and any new one)
}

# skip=GL in test.py (so not in the X-start job), but run in the power-up jobs
POWERUP_ONLY = ["referee_i2c_fast_mode_through_the_pins"]


def tests():
    """-> (every test in test.py, the ones that run in the power-up jobs): each function right
    after a @cocotb.test(...) decorator; without the skip=GL ones, except POWERUP_ONLY."""
    src = (Path(__file__).resolve().parent / "test.py").read_text()
    found = re.findall(r"@cocotb\.test\(([^)]*)\)\s*\n\s*async def (\w+)", src)
    names = [name for _, name in found]
    gl = [name for args, name in found if not re.search(r"\bskip\s*=\s*GL\b", args) or name in POWERUP_ONLY]
    return names, gl


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in "abcd" or len(sys.argv[1]) != 1:
        sys.exit(__doc__)
    names, gl = tests()
    listed = [t for p in PARTS.values() for t in p]
    bad = [t for t in listed + POWERUP_ONLY if t not in names]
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
