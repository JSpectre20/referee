# SPDX-License-Identifier: Apache-2.0
"""The README's catalog of protocol examples is what tools/catalog.py generates, and the count on the
README's first screen is the catalog's."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import catalog  # noqa: E402


def test_the_readme_catalog_is_generated():
    assert catalog.main(["--check", str(ROOT / "README.md")]) == 0


def test_the_first_screen_count_is_the_catalogs():
    text = (ROOT / "README.md").read_text()
    n = len(catalog.entries())
    head = text[:text.find(catalog.BEGIN)]
    claimed = {int(m) for m in re.findall(r"(\d+) protocol examples", head)}
    assert claimed == {n}, (claimed, n)


def test_every_program_and_contract_is_in_the_catalog():
    es = catalog.entries()
    programs = {p for e in es for p, _ in e["programs"]}
    contracts = {c for e in es for c, _ in e["contracts"]}
    assert {f"firmware/protocols/{f.name}" for f in (ROOT / "firmware" / "protocols").glob("*.s")} <= programs
    assert {f"contracts/{f.name}" for f in (ROOT / "contracts").glob("*.yaml")} == contracts
