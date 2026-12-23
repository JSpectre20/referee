# SPDX-License-Identifier: Apache-2.0
"""Write-only quad SPI into a simulated Winbond W25Q80BV (Revision C1), mode 0, on the Player bench. A decoder
written here from the datasheet samples IO0..IO3 at each CLK rise while /CS is low and plays the flash: Write
Enable (06h) sets WEL, Quad Page Program (32h) needs WEL and QE, takes a 24-bit address on IO0 and then two
clocks per byte on IO3..IO0 (IO3 = MSB), programs erased bits only (AND), wraps inside its 256-byte page and
clears WEL. Both pairs of data lanes are judged, one pass each (the Referee has four channels for six lines).
No code shared with the firmware."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import ROOT, Bench, capture, contract, judged, player  # noqa: E402

NETS = ["cs", "clk", "io0", "io1", "io2", "io3"]
TSHSL2 = 6  # 100 ns in 60 MHz cycles (rounded up)


def wren():
    return [(0x06, 1)]


def page_program(addr, data):
    head = [(0x32, 0), (addr >> 16 & 0xFF, 0), (addr >> 8 & 0xFF, 0), (addr & 0xFF, 0)]
    return head + [(d, 2) for d in data[:-1]] + [(data[-1], 3)]


def start(equ=None):
    b = Bench()
    for n in NETS:
        b.net(n, pull=0)
    pads = {f"uio{k}": n for k, n in enumerate(NETS)}
    e = player(b, "qspi_tx.s", pads, {p: "pp" for p in pads}, equ)
    b.run(1000)
    assert b.started() and b.wave("cs")[-1] == 1
    return b, e


def transmit(transactions, equ=None, every=1200, gap=0):
    """transactions: lists of (byte, flag). gap: cycles the host waits after each OUT byte (tPP)."""
    b, e = start(equ)
    e.host_every = every
    for t in transactions:
        n = len(e.out())
        e.send([x for pair in t for x in pair])
        b.run_until(lambda: len(e.out()) > n, len(t) * (8 * 600 + 4 * every) + 5000)
        b.run(gap)
    assert e.out() == [0] * len(transactions)
    b.run(1000)
    return {n: b.wave(n)[1000:] for n in NETS}


class Flash:
    """The W25Q80BV's write path, from the datasheet: QE preset, every location erased (FFh)."""

    def __init__(self):
        self.mem, self.wel, self.qe = {}, False, True

    def transaction(self, clocks):
        """clocks: [(io0, io1, io2, io3)] sampled at each CLK rise between /CS fall and rise."""
        bits = [c[0] for c in clocks]
        cmd = int("".join(map(str, bits[:8])), 2)
        if cmd == 0x06:
            assert len(clocks) == 8, "Write Enable is one byte"
            self.wel = True
            return
        assert cmd == 0x32, f"unknown command {cmd:#04x}"
        assert self.wel and self.qe, "Quad Page Program without WEL or QE"
        addr = int("".join(map(str, bits[8:32])), 2)
        quad = clocks[32:]
        assert quad and len(quad) % 2 == 0, "data is two clocks per byte"
        for i in range(0, len(quad), 2):
            hi = quad[i][3] << 3 | quad[i][2] << 2 | quad[i][1] << 1 | quad[i][0]
            lo = quad[i + 1][3] << 3 | quad[i + 1][2] << 2 | quad[i + 1][1] << 1 | quad[i + 1][0]
            a = (addr & ~0xFF) | ((addr + i // 2) & 0xFF)
            self.mem[a] = self.mem.get(a, 0xFF) & (hi << 4 | lo)
        self.wel = False


def decode(w):
    """Splits the wires into transactions, checks /CS stays high at least tSHSL2 between them, feeds the
    flash. -> the Flash."""
    f = Flash()
    cs, clk = w["cs"], w["clk"]
    assert cs[0] == 1
    clocks, low_since, high_since = None, None, 0
    for t in range(1, len(cs)):
        if cs[t - 1] and not cs[t]:
            assert t - high_since >= TSHSL2, f"/CS deselect {t - high_since} cycles"
            clocks = []
        elif not cs[t - 1] and cs[t]:
            f.transaction(clocks)
            clocks, high_since = None, t
        elif clocks is not None and not clk[t - 1] and clk[t]:
            clocks.append(tuple(w[f"io{k}"][t] for k in range(4)))
    assert clocks is None
    return f


def passes(w):
    """The two judge passes: lanes IO0 / IO1, then IO2 / IO3."""
    return [judged("qspi", w["cs"], w["clk"], w["io0"], w["io1"]), judged("qspi", w["cs"], w["clk"], w["io2"], w["io3"])]


DATA = [0x00, 0xFF, 0xA5, 0x5A, 0x12, 0x34, 0x80, 0x01]


def test_page_program_decoded_and_both_lane_pairs_judged():
    w = transmit([wren(), page_program(0x012345, DATA)])
    f = decode(w)
    assert {a: f.mem[a] for a in sorted(f.mem)} == {0x012345 + i: d for i, d in enumerate(DATA)}
    assert not f.wel
    # lanes change apart from each other by more than the certificate's 76.7 ns (5 cycles) window
    changes = sorted((t, n) for n in ("io0", "io1", "io2", "io3") for t in range(1, len(w[n])) if w[n][t] != w[n][t - 1])
    assert min(b[0] - a[0] for a, b in zip(changes, changes[1:]) if a[1] != b[1]) > 5
    for table in passes(w):
        assert all(v["VIOL"] == 0 and v["PASS"] > 0 for v in table.values()), table
        # CAN'T TELL only where nothing can be measured: the first /CS fall (no rise since RUN) and data setup
        # at rises before that lane has changed at all since RUN (the first data byte is 0x00).
        assert {r for r, v in table.items() if v["CANT"]} <= {"tSHSL", "tDVCH_A", "tDVCH_B"}, table
        assert table["tSHSL"]["CANT"] <= 1, table
    a, b = passes(w)
    assert b["tDVCH_A"]["PASS"] >= 2 * len(DATA) - 2 and b["tDVCH_B"]["PASS"] >= 2 * len(DATA) - 2, b


def test_page_wraps_and_a_late_host_only_pauses_the_clock():
    data = list(range(8))
    w = transmit([wren(), page_program(0x0000FC, data)], every=20000)  # a byte per 333 us: CLK waits low
    f = decode(w)
    assert {a: f.mem[a] for a in sorted(f.mem)} == {0xFC: 0, 0xFD: 1, 0xFE: 2, 0xFF: 3, 0x00: 4, 0x01: 5, 0x02: 6, 0x03: 7}
    for table in passes(w):
        assert all(v["VIOL"] == 0 for v in table.values()), table


def test_two_programs_with_the_host_waiting_out_tpp():
    w = transmit([wren(), page_program(0x000100, [0x0F, 0xF0]), wren(), page_program(0x000100, [0x3C, 0xC3])],
                 gap=60 * 4000)  # tPP max 4 ms after each program (no status read: write-only)
    f = decode(w)
    assert f.mem == {0x100: 0x0F & 0x3C, 0x101: 0xF0 & 0xC3}  # programming only clears bits


def test_program_without_write_enable_is_refused_by_the_flash():
    w = transmit([page_program(0x000000, [0x00])])
    with pytest.raises(AssertionError, match="without WEL"):
        decode(w)


def test_lane_order_fault_is_caught_by_the_flash_not_the_referee():
    w = transmit([wren(), page_program(0x000010, [0x81, 0x42])], {"IO2": 5, "IO3": 4})
    f = decode(w)
    assert f.mem != {0x10: 0x81, 0x11: 0x42}
    for table in passes(w):
        assert all(v["VIOL"] == 0 for v in table.values()), table


def rows(cs, clk, da, db):
    """Every verdict of the contract on these wires: [(rule, m cycles, result)], and the events lost (a burst
    of edges closer than the certificate's speed loses some: counted, never misjudged)."""
    prog = contract.Program(contract.Contract((ROOT / "contracts/qspi.yaml").read_text()))
    pad = lambda x: [x[0]] * 40 + x + [x[-1]] * 400  # noqa: E731
    verdicts, lost = capture.judge(prog, [pad(cs), pad(clk), pad(da), pad(db)])
    return [(name, m, result) for name, m, result, _ in verdicts], lost


def test_data_changed_next_to_the_rise_is_never_passed():
    """LAG 269: on quad clocks IO0 changes one cycle before the CLK rise (IO1 eleven). 16.7 ns is far above the
    2 ns setup, but two edges within two cycles cannot be ordered, and the burst is closer than the program's
    speed: those rises get no setup verdict at all (skipped, or lost and counted), never a PASS or a VIOLATION.
    The single-lane bits (31 cycles of setup) still pass."""
    w = transmit([wren(), page_program(0x000000, [0xF0, 0x0F, 0xA5])], {"LAG": 269})
    got, lost = rows(w["cs"], w["clk"], w["io0"], w["io1"])
    assert not [r for r in got if r[2] == "VIOL"], got
    setup = [r for r in got if r[0] == "tDVCH_A"]
    assert not [r for r in setup if r[1] <= 2], setup
    assert any(r[1] == 30 and r[2] == "PASS" for r in setup)
    up = [t for t in range(1, len(w["clk"])) if w["clk"][t] and not w["clk"][t - 1] and not w["cs"][t]]
    near = [t for t in up if any(w["io0"][k] != w["io0"][k - 1] for k in range(t - 2, t + 1))]
    assert near and len(setup) == len(up) - len(near) and lost > 0, (len(setup), len(up), len(near), lost)
    rises = len(up)
    nominal, lost0 = rows(*(transmit([wren(), page_program(0x000000, [0xF0, 0x0F, 0xA5])])[n] for n in ("cs", "clk", "io0", "io1")))
    assert lost0 == 0 and len([r for r in nominal if r[0] == "tDVCH_A"]) == rises  # every rise has one normally


def test_lane_zero_on_the_wrong_pin_is_caught_by_the_flash():
    # IO0 assembled as pad 3: the command and address never reach IO0
    w = transmit([wren()], {"IO0": 3})
    with pytest.raises(AssertionError, match="unknown command"):
        decode(w)


def test_literal_lanes_of_figure_17_no_decoder():
    """W25Q80BV Rev C1 Figure 17, written out by hand, no flash model: instruction 32h on IO0 most significant bit
    first (clocks 0-7), 24 address bits on IO0 (8-31), then a byte in two clocks with IO3, IO2, IO1, IO0 carrying
    bits 7, 6, 5, 4 and then 3, 2, 1, 0. A5 = 1010 0101."""
    w = transmit([wren(), page_program(0x000000, [0xA5])])
    cs, clk = w["cs"], w["clk"]
    falls = [t for t in range(1, len(cs)) if cs[t - 1] and not cs[t]]
    start = falls[1]  # the second transaction: 32h
    rises = [t for t in range(start, len(clk)) if clk[t] and not clk[t - 1] and not cs[t]]
    io0 = [w["io0"][t] for t in rises]
    assert io0[:8] == [0, 0, 1, 1, 0, 0, 1, 0] and io0[8:32] == [0] * 24
    quad = [tuple(w[f"io{k}"][t] for k in (3, 2, 1, 0)) for t in rises[32:34]]
    assert quad == [(1, 0, 1, 0), (0, 1, 0, 1)] and len(rises) == 34
