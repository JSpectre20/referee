# SPDX-License-Identifier: Apache-2.0
"""VGA sync, 800 x 600 at 60 Hz, sync timing only, no video (VESA DMT 1.0 Rev. 13, DMT ID 09h, adopted as VESA
#900602: pixel clock 40.000 MHz +-0.5 %; line 1056 pixels, HSYNC 128 from pixel 840; 628 lines, VSYNC 4 from line
601; both syncs positive). The decoder below counts lines and pixels from those numbers; it shares no code with
the firmware. HSYNC and VSYNC are judged by two contracts: VSYNC's edges come with HSYNC's."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

PX = 1.5            # 60 MHz cycles per pixel
LINE, HSW = 1056, 128
SETTLED = 1000
SHORT = {"A": 2, "B": 2, "C": 2}  # a frame of 9 + 4 + 23 lines: the same code, fewer lines before VSYNC


def run(lines, equ=None):
    b = Bench()
    b.net("hs", pull=0)
    b.net("vs", pull=0)
    player(b, "vga_sync.s", {"uio0": "hs", "uio1": "vs"}, {"uio0": "pp", "uio1": "pp"}, equ)
    b.run(SETTLED + int(lines * LINE * PX))
    return b.wave("hs")[SETTLED:], b.wave("vs")[SETTLED:]


def edges(w, v):
    return [t for t in range(1, len(w)) if w[t] == v and w[t - 1] != v]


def decode(hs, vs):
    """-> per whole frame (VSYNC rise to VSYNC rise): (lines, VSYNC lines), checking every HSYNC period and width."""
    rises, falls = edges(hs, 1), edges(hs, 0)
    assert {b - a for a, b in zip(rises, rises[1:])} == {LINE * PX}, "line period"
    assert {f - r for r, f in zip(rises, [f for f in falls if f > rises[0]])} == {HSW * PX}, "HSYNC width"
    vr, vf = edges(vs, 1), edges(vs, 0)
    frames = []
    for a, b in zip(vr, vr[1:]):
        lines = sum(1 for r in rises if a - 1 <= r < b - 1)
        down = next(f for f in vf if f > a)
        frames.append((lines, sum(1 for r in rises if a - 1 <= r < down - 1)))
    for r in vr + vf:  # VSYNC changes with HSYNC's leading edge, one cycle later
        assert r - 1 in rises, f"VSYNC edge at {r} not with HSYNC"
    return frames


def test_dmt_numbers_at_60_mhz_are_whole_cycles():
    assert LINE * PX == 1584 and HSW * PX == 192 and (LINE - HSW) * PX == 1392
    assert abs(60e6 / 1584 - 37.879e3) < 1 and abs(60e6 / (1584 * 628) - 60.317) < 0.001  # the table's 37.879 kHz, 60.317 Hz


def test_a_whole_frame_decoded_and_judged():
    hs, vs = run(628 * 2 + 10)
    assert decode(hs, vs) == [(628, 4)]
    rises = edges(hs, 1)
    assert sum(1 for r in rises if r < edges(vs, 1)[0] - 1) == 601  # VSYNC begins with the 602nd line from the start
    th, tv = judged("vga_hsync", hs), judged("vga_vsync", vs)
    assert all(v["VIOL"] == 0 for v in list(th.values()) + list(tv.values())), (th, tv)
    assert th["low_min"]["PASS"] > 1000 and th["low_max"]["PASS"] > 1000
    assert th["hs_min"]["PASS"] == 0 and th["hs_min"]["CANT"] > 1000  # +-0.5 % of 3.2 us is inside the guard band
    assert tv["vs_min"]["PASS"] == 2 and tv["vs_max"]["PASS"] == 2 and tv["vs_low"]["PASS"] == 1


def test_literal_line_no_decoder():
    """One line, cell by cell from the DMT table: HSYNC 128 pixels high, 928 low; VSYNC low."""
    hs, vs = run(4, SHORT)
    r = edges(hs, 1)[1]
    assert hs[r:r + 1584] == [1] * 192 + [0] * 1392 and hs[r + 1584] == 1
    assert vs[r:r + 1584] == [0] * 1584


def test_vsync_coincident_with_hsync_still_gets_its_verdict():
    """VSYNC's edges come one cycle after HSYNC's: its own contract must still give PASS for each pulse."""
    hs, vs = run(80, SHORT)
    for t in edges(vs, 1) + edges(vs, 0):
        assert hs[t - 1] == 0 and hs[t] == 1 or hs[t - 2] == 0 and hs[t - 1] == 1  # with HSYNC's rise
    tv = judged("vga_vsync", vs)
    assert tv["vs_min"]["PASS"] == len(edges(vs, 0)) >= 2 and tv["vs_max"]["PASS"] == tv["vs_min"]["PASS"], tv


def test_short_frames_decode():
    hs, vs = run(80, SHORT)
    assert decode(hs, vs)[:1] == [(36, 4)]


@pytest.mark.parametrize("equ,contract,rule", [
    ({"HSYNC": 180}, "vga_hsync", "hs_min"), ({"HSYNC": 204}, "vga_hsync", "hs_max"),
    ({"LINE": 1560}, "vga_hsync", "low_min"), ({"LINE": 1610}, "vga_hsync", "low_max"),
    ({"VSL": 2}, "vga_vsync", "vs_min"), ({"VSL": 4}, "vga_vsync", "vs_max"),
    ({"A": 0, "B": 0, "C": 0, "BACK": 0}, "vga_vsync", "vs_low"),  # 3 + 1 lines between VSYNCs: 106 us
])
def test_timing_mutants(equ, contract, rule):
    hs, vs = run(80, {**SHORT, **equ})
    t = judged(contract, hs if contract == "vga_hsync" else vs)
    assert t[rule]["VIOL"] > 0, t


def test_a_wrong_line_count_is_caught_by_the_decoder_not_the_referee():
    hs, vs = run(80, {**SHORT, "BACK": 21})  # 22 lines after VSYNC instead of 23: every timing rule still passes
    assert decode(hs, vs)[:1] == [(35, 4)] != [(36, 4)]
    assert judged("vga_vsync", vs)["vs_min"]["VIOL"] == 0 and judged("vga_hsync", hs)["low_min"]["VIOL"] == 0
