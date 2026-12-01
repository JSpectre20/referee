# SPDX-License-Identifier: Apache-2.0
"""The tenth independent review's finding (1 Dec) as a regression test with a negative control (the model
switched back to the behaviour the review found, which must fail). From review script
t1_now_tag_epoch_reuse.py (referee-handoff/.../reviews/review10/, not in the repository).

N1: a `tnow Y` kept across four captures carries the same 2-bit epoch as the fourth capture, whose reuse
invalidates it (F = 1, bad). The NOW rule must refuse that tag: the TNOW came BEFORE X's capture, so
NOW - X is not the level after X (and wraps once X - Y > 2^15)."""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import asm_v1  # noqa: E402
from model_v1 import Model  # noqa: E402

VERD = ["INDET", "PASS", "VIOL"]

HEAD = """
.bound 0, max, 1000, 0ns, 0ns
.bound 1, min, 1000, 0ns, 0ns
        trig CH0, fall
"""
LOOP = """
        ldrc 2
l:      tmon 1023, x16
        waits
        jt   l
        rel                 ; consume events 1..3 (epochs 1, 2, 3)
        loop l
w4:     tmon 1023, x16
        waits
        jt   w4
        tsts 0, tfall       ; event 4: epoch 0 again
        resync
        tsget X, 0, fall
        mark
        waitd 200
"""
# N1: the TNOW is taken at the start (epoch 0) and kept across the four captures
STALE_NOW = HEAD + "        tnow Y\n" + LOOP + "        judge 0\n        judge 1\n        halt\n"
# positive control: the TNOW is taken after X's capture (the shipped SPI / UART pattern)
FRESH_NOW = HEAD + LOOP + "        waitd 1000\n        tnow Y\n        judge 0\n        judge 1\n        halt\n"


def load(src, words=64, depth=2):
    a = asm_v1.Assembler(60e6, words)
    img = a.image(a.assemble(src))
    md = Model(words, depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    return md


def run(src, fall4, depth):
    md = load(src, depth=depth)
    falls = [10000, 20000, 30000, fall4]
    lvl, out = 1, []
    for k in range(fall4 + 3000):
        if k in falls:
            lvl = 0
        elif any(k == f + 500 for f in falls[:3]):
            lvl = 1
        md.step(lvl << 4, 0)
        v = md.verdict_pop()
        while v is not None:
            out.append(((v >> 4) & 15, VERD[v >> 14]))
            v = md.verdict_pop()
        if md.state == "halted" and k > 1000:
            break
    return out


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("fall4", [31000, 34000, 40000, 50000])
def test_n1_tnow_kept_across_an_epoch_reuse_is_refused(depth, fall4):
    got = run(STALE_NOW, fall4, depth)
    assert got == [(0, "INDET"), (1, "INDET")], got


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_n1_positive_control_fresh_tnow_still_answers(depth):
    got = run(FRESH_NOW, 40000, depth)
    # one-sided long side: the level after X has lasted ~1200 cycles (> 1000) and is still going:
    # max 1000 VIOLATION, min 1000 PASS (at ~200 cycles both would correctly be CAN'T TELL)
    assert got == [(0, "VIOL"), (1, "PASS")], got


def test_n1_negative_control_ignoring_the_now_tag_gives_wrong_verdicts(monkeypatch):
    monkeypatch.setattr(Model, "NOW_TAG_VALID", False)
    got = run(STALE_NOW, 40000, 2)
    assert got == [(0, "VIOL"), (1, "PASS")], got
