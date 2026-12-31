#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cd "$(dirname "$0")"
python=${PYTHON:-python3}
lake build
lake env lean --run Replay.lean Referee
"$python" -B - <<'PY'
import re
import subprocess
from pathlib import Path

declared = set()
for path in [Path("Referee.lean"), *Path("Referee").rglob("*.lean")]:
    src = path.read_text()
    if re.search(r"\b(sorry|admit|axiom|native_decide|set_option|unsafe|implemented_by|extern)\b", src):
        raise SystemExit(f"untrusted proof construct in {path}")
    declared.update(re.findall(r"^theorem (\w+)", src, re.M))
report = subprocess.check_output(["lake", "env", "lean", "Referee.lean"], text=True)
seen = set()
for name, deps in re.findall(r"'Referee\.(\w+)' depends on axioms: \[(.*?)\]", report):
    extra = set(deps.split(", ")) - {"propext", "Classical.choice", "Quot.sound"}
    if extra:
        raise SystemExit(f"{name}: unexpected axioms {extra}")
    seen.add(name)
if not declared or declared != seen:
    raise SystemExit(f"axiom audit mismatch: {declared ^ seen}")
print(f"Audited {len(seen)} theorems")
PY
"$python" -B check_bounds.py
"$python" -B check_catalog.py
