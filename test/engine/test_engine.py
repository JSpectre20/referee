# SPDX-License-Identifier: Apache-2.0
"""pytest entry point for the engine lockstep tests.

    cd test && pytest engine -v          (WAVES=1 to dump waveforms; SEEDS=n for more programs)

The variant (docs/fallback.md) comes from the environment: REFEREE_WORDS, PLAYER_WORDS,
STATS_MINMAX (default isa.yaml's sizes, min / max on). The RTL is built with those
parameters and the model (tools/refasm.py) reads the same variables.
"""

import os
import sys
from pathlib import Path
from xml.etree import ElementTree

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
SRC = HERE.parent.parent / "src"
sys.path.insert(0, str(HERE.parent.parent / "tools"))
import refasm  # noqa: E402


def test_engine():
    waves = bool(os.getenv("WAVES"))
    params = {"REFEREE_WORDS": refasm.program_words(0), "PLAYER_WORDS": refasm.program_words(1),
              "STATS_MINMAX": refasm.stats_minmax()}
    build_dir = HERE / "sim_build" / "_".join(str(v) for v in params.values())  # one per variant
    runner = get_runner(os.getenv("SIM", "icarus"))
    runner.build(
        sources=[SRC / f for f in ("edge_ts.v", "verdict.v", "snapshot.v", "pmem.v", "engine.v", "engine_sys.v")]
        + [HERE.parent / "models" / f for f in ("RM_IHPSG13_1P_512x16_c2_bm_bist.v", "RM_IHPSG13_1P_core_behavioral_bm_bist.v")]
        + [HERE / "hdl" / "engine_tb.v"],
        defines={"FUNCTIONAL": 1},
        hdl_toplevel="engine_tb",
        parameters=params,
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        always=True,
        waves=waves,
    )
    results = runner.test(
        hdl_toplevel="engine_tb", test_module="tb_engine", test_dir=HERE, build_dir=build_dir,
        results_xml=str(build_dir / "results.xml"), waves=waves,
    )
    _, failed = get_results(results)
    # get_results counts the tests COCOTB_TEST_FILTER left out too (as <skipped/>): count the ones that ran
    ran = [t for t in ElementTree.parse(results).iter("testcase") if t.find("skipped") is None]
    assert ran, f"no cocotb test ran (COCOTB_TEST_FILTER={os.getenv('COCOTB_TEST_FILTER')!r}?), see {results}"
    assert failed == 0, f"{failed} cocotb test(s) failed, see {results}"
