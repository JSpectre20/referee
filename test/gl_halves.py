#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split the chip tests (test.py) into two halves for the gate-level power-up jobs.

A gate-level run of all chip tests takes 3.4 to 6+ hours on GitHub's runners, and GitHub stops
a job at 6 hours (hardening runs 47125009922 and 47568288745 lost two jobs each that way). Each
power-up start therefore runs in two jobs. Half "a" is the explicit list below; half "b" is every
other test in test.py, so a new test always runs (in half b) and none can be dropped by the split.

Usage: python3 gl_halves.py a|b   -> prints a comma-separated list for COCOTB_TESTCASE
"""
import re
import sys
from pathlib import Path

# Balanced on the gate-level times of runs 47214949132 and 47568288745 (about half each).
HALF_A = [
    "reset_state", "no_pin_driven_before_first_run", "power_up_baud_matches_clock",
    "variant_parameters_match_the_tools", "identify_and_fast_baud", "load_readback_and_run_check",
    "no_image_writes_around_run", "rejects_bad_commands", "engine_uart_tx", "engine_uart_rx",
    "referee_oracle", "resync_after_partial_packet", "i2c_controller",
]


def all_tests():
    src = (Path(__file__).resolve().parent / "test.py").read_text()
    # every function right after a @cocotb.test(...) decorator
    return re.findall(r"@cocotb\.test\([^)]*\)\s*\n\s*async def (\w+)", src)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("a", "b"):
        sys.exit(__doc__)
    tests = all_tests()
    missing = [t for t in HALF_A if t not in tests]
    if missing:
        sys.exit(f"gl_halves.py: not in test.py: {missing}")
    half = HALF_A if sys.argv[1] == "a" else [t for t in tests if t not in HALF_A]
    if not half:
        sys.exit("gl_halves.py: empty half")
    print(",".join(half))


if __name__ == "__main__":
    main()
