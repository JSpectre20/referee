# Post-layout characterization scripts

They measure one hardening run's layout and never change it. The method and the results are in
[docs/characterization.md](../../docs/characterization.md). GitHub runs them in
[characterize.yaml](../../.github/workflows/characterize.yaml).

| File | What it does |
|---|---|
| `fetch_run.sh` | Downloads a gds run's `tt_submission` artifact, or takes a kept copy. Checks its digest, the frozen inputs, the built commit's `macro/` and the pinned flow, PDK and tooling. Fetches the PDK files. Writes `inputs.json` with every hash |
| `netlist_json.sh` | Yosys reads the gate-level netlist as it is and writes it as JSON |
| `netgraph.py` | The netlist as a graph: liberty cell functions, forward and backward traversal, ternary simulation, block assignment |
| `cdc.py` | The asynchronous-input, clock, reset and cell audit (exit 1 on a finding) |
| `placement.py` | SRAM macro placement, halo, pins, cell areas, wire estimates from the SPEF, the floorplan image |
| `sta_env.py` | Rebuilds one corner's STA inputs from `resolved.json`: liberty files in the flow's order, and the variables of LibreLane's fallback SDC |
| `sta_setup.tcl`, `sta.tcl` | OpenSTA, set up as LibreLane 3.1.0's sign-off STA, then the characterization reports |
| `sta_report.py` | Compares with the flow's metrics (1 ps target; exit 1 if not reproduced), maps paths to RTL names, computes the input skew |
| `power.tcl`, `power_report.py` | Power from a VCD: annotation coverage, split by block, SRAM share |
| `requirements.txt` | The Python packages, pinned |

Tests, including negative controls with planted defects:
`cd test && pytest tools/test_characterize_cdc.py tools/test_characterize_sta.py`. The first needs Yosys.
