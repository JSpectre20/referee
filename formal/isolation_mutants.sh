#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Each experiment gets a private copy. A tool error, timeout or induction
# inconclusive result cannot stand in for a violated safety assertion.
set -eu
cd -- "$(dirname -- "$0")"

python3 - <<'PY'
from pathlib import Path
from shutil import copyfile
from subprocess import run, STDOUT, PIPE
from tempfile import TemporaryDirectory

# Exact matches guard against stale patches and unintended extra changes.
mutants = [
    ("prove", "verdict to Player input",
     ".in_sync({et_level, sync2}),\n      .et_rise",
     ".in_sync({et_level, sync2} ^ {15'd0, g_viol}),\n      .et_rise",
     "assert(`P0.in_sync == `P1.in_sync)"),
    ("prove", "Referee check halts Player",
     ".h_halt(h_halt && e1)", ".h_halt((h_halt && e1) || checking[0])",
     "assert(player_equal)"),
    ("prove", "Referee RUN history to output enable",
     "assign uio_oe[p] = ", "assign uio_oe[p] = (p == 0 && ran[0]) || ",
     "assert(pads_equal)"),
    ("prove", "Referee blocks a Player image write",
     ".h_we(h_we && e1)", ".h_we(h_we && e1 && !running[0])",
     "assert(same_write)"),
    ("memory", "previous read address corrupts the next write",
     "mem[addr] <= din;", "mem[addr] <= din ^ {15'd0, f_raddr[0]};",
     "assert(va == vb)"),
]

for task, name, old, new, prop in mutants:
    with TemporaryDirectory(prefix="isolation-") as root:
        src, formal = Path(root, "src"), Path(root, "formal")
        src.mkdir()
        formal.mkdir()
        for file in ("isolation.sby", "isolation_formal.sv"):
            copyfile(file, formal / file)
        for file in ("edge_ts.v", "snapshot.v", "verdict.v", "pmem.v", "engine.v", "engine_sys.v"):
            copyfile(Path("../src", file), src / file)
        dut = src / ("pmem.v" if task == "memory" else "engine_sys.v")
        body = dut.read_text()
        before = marker = ""
        if task == "prove":
            before, marker, body = body.partition(") u_eng1 (")
        if body.count(old) != 1:
            raise SystemExit(f"{name}: patch site moved")
        dut.write_text(before + marker + body.replace(old, new))
        lines = Path("isolation_formal.sv").read_text().splitlines()
        target, = [i for i, line in enumerate(lines, 1) if prop in line]
        top = "isolation_memory" if task == "memory" else "isolation_formal"
        result = run(["sby", "-d", "run", "isolation.sby", task], cwd=formal,
                     stdout=PIPE, stderr=STDOUT, text=True, timeout=300)
        failures = [line for line in result.stdout.splitlines()
                    if f"Assert failed in {top}" in line and
                    f"isolation_formal.sv:{target}." in line and "basecase" in line]
        if result.returncode != 2 or "DONE (FAIL" not in result.stdout or not failures:
            print(result.stdout[-2600:])
            raise SystemExit(f"{name}: expected a base-case failure of {prop}")
        print(f"Caught {name}: {failures[0]}", flush=True)
PY
