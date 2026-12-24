# SPDX-License-Identifier: Apache-2.0
"""protocols.yaml: the files exist, nothing in it is in the sealed held-out pool, the limits it calls
out of range are, and each entry of what is not judged reads as written (a ", " in a flow mapping splits it)."""

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import refasm  # noqa: E402
import referee_host  # noqa: E402

INDEX = yaml.safe_load((ROOT / "protocols.yaml").read_text())["protocols"]
RANGE_US = 2**14 / 60


def test_files_exist():
    for p in INDEX:
        for k in ("speaks", "contract", "test"):
            assert (ROOT / p[k]).is_file(), (p["id"], k)


def test_every_program_is_listed_and_fits_the_player():
    """Assembled for the chip's Player: the assembler refuses instructions the chip does not have."""
    found = {str(f.relative_to(ROOT)) for f in (ROOT / "firmware" / "protocols").glob("*.s")}
    listed = {p["speaks"] for p in INDEX}
    shared = {p["speaks"] for p in INDEX if not p["speaks"].startswith("firmware/protocols/")}
    assert shared <= {"firmware/engine/i2c_controller.s"}  # reused programs are named here, one by one
    assert found | shared == listed
    for p in INDEX:  # every indexed configuration, with its .equ overrides, at the chip's 512-word Player
        a = refasm.Assembler(60e6, engine=refasm.PLAYER)
        a.words_max = 512
        a.assemble(referee_host.set_equ((ROOT / p["speaks"]).read_text(), p.get("equ")))


def test_nothing_is_from_the_held_out_pool():
    pool = {x["id"] for x in json.loads((ROOT / "heldout" / "pool.json").read_text())["protocols"]}
    ids = [p["id"] for p in INDEX]
    assert len(pool) == 24 and len(ids) == len(set(ids)) and not pool & set(ids)


def test_what_is_called_out_of_range_is():
    for p in INDEX:
        for r in p["beyond_range"]:
            assert r["us"] > RANGE_US, (p["id"], r)


def test_what_is_not_judged_reads_as_written():
    for p in INDEX:
        for r in p.get("not_judged", []):
            assert set(r) == {"rule", "why"} and all(isinstance(v, str) for v in r.values()), (p["id"], r)
