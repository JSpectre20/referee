# SPDX-License-Identifier: Apache-2.0
"""What the page plays: every protocol pair of protocols.yaml (and SPI, I2C, UART) as a list of host actions, run here on
the simulated chip with the device models of the repository's own tests, and checked with the tests' own decoders.

The page repeats the same host actions on the same chip. What most outside devices (a servo's
answer, a CAN node's acknowledge) drove in this run is recorded and played back cycle by cycle. The I2C and SMBus target is
live: a small model in sim/chip.cpp, which reacts. Everything the chip does is computed in the page."""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path[:0] = [str(HERE / "tools"), str(ROOT / "test/tools"), str(ROOT / "test"), str(ROOT / "tools"), str(ROOT / "spike")]
import contract  # noqa: E402
import refasm  # noqa: E402
import yaml  # noqa: E402
import referee_host as host  # noqa: E402
from bench import set_equ  # noqa: E402
from chip import HOOK, Chip  # noqa: E402

HZ = 60_000_000
ENG, PRO = ROOT / "firmware/engine", ROOT / "firmware/protocols"
SETTLE = 640  # cycles after a RUN: its image check takes 559


class Scenario:
    """One run. Actions are kept as the page needs them: ["run", engine] ["wait", cycles] ["push", byte] ["pop"] ["trace"]."""

    def __init__(self, chip, spec):
        self.chip, self.s, self.actions, self.out = chip, spec, [], []
        path = spec["program"]
        text = set_equ(path.read_text(), spec.get("equ"))
        asm = refasm.Assembler(HZ, engine=1)
        words = asm.assemble(text)
        img1 = asm.image(words)
        self.prog = contract.Program(contract.Contract((ROOT / "contracts" / f"{spec['contract']}.yaml").read_text()), words=512, report="none")
        pins = {int(p): {"pp": 1, "od": 2}[m] for p, m in (x.split(":") for x in spec["pins"].split(","))}
        self.glob = refasm.global_image({p: (2, m) for p, m in pins.items()}, host.mux_config(spec["mux"]))
        self.imgs = [self.prog.asmb.image(self.prog.words), img1]
        self.words = [len(self.prog.words), len(words)]
        self.source = [self.prog.asm, text]
        self.listing = [[(a, n) for a, _, n, _ in x.listing] for x in (self.prog.asmb, asm)]
        self.nets = spec["nets"]  # {name: (uio, pull)}
        self.failed = None
        self.devices, self.ext, self.last = spec.get("devices", []), [], (0, 0)

    # ---- the actions, done and written down
    def do(self, *a):
        self.actions.append(list(a))
        c, k = self.chip, a[0]
        if k == "run":
            assert c.ask(0x52, a[1], 1)[0], f"{self.s['id']}: RUN of engine {a[1]} refused"
        elif k == "halt":
            c.must(0x52, a[1], 0)
        elif k == "wait":
            c.L.run(a[1])
        elif k == "push":
            for _ in range(4000):
                if c.ask(0x50, 1, a[1])[0]:
                    return
                c.L.run(300)
            raise AssertionError("IN stayed full")
        elif k == "pop":
            for _ in range(4000):
                ok, v = c.ask(0x70, 1)
                if ok:
                    self.out.append(v)
                    return v
                c.L.run(300)
            raise AssertionError(f"{self.s['id']}: no byte in OUT")
        elif k == "trace":
            c.L.trace_start(1)
        elif k == "clear":
            c.clear()

    def hook(self, cycle, wires):
        try:
            return self.devices_step(cycle, wires)
        except Exception as e:  # (ctypes would only print it)
            self.failed = self.failed or e
            return 0

    def devices_step(self, cycle, wires):
        level = {n: wires >> b & 1 for n, (b, _) in self.nets.items()}
        c = cycle - 1
        for d in self.devices:
            if c >= 0:
                d.sample(c, level)
        drv = val = 0
        for d in self.devices:
            for n, v in d.drive(cycle).items():
                if v is not None and n in self.nets:
                    b = self.nets[n][0]
                    drv |= 1 << b
                    val = val & ~(1 << b) | v << b
        for b in range(8):
            now, was = (drv >> b & 1, val >> b & 1), (self.last[0] >> b & 1, self.last[1] >> b & 1)
            if now != was:
                self.ext.append([cycle, b, *now])
        self.last = (drv, val)
        return drv | val << 8

    def run(self):
        c, s = self.chip, self.s
        c.L.set_hook(None)
        c.L.ext_now(0, 0)
        c.L.patch_clear()
        self.pull = 0xFF
        for b, p in self.nets.values():
            self.pull = self.pull & ~(1 << b) | p << b
        c.L.set_pull(self.pull)
        c.L.set_ui(0xF0)
        self.loaded = c.load(self.glob, self.imgs)
        c.clear()
        while c.ask(0x70, 1)[0]:
            pass
        c.L.set_cycle(0)
        cb = HOOK(self.hook)
        if self.devices:
            c.L.set_hook(ctypes_ptr(cb))
        (s.get("start") or start_player_first)(self)
        s["act"](self)
        self.actions.append(["end"])
        c.L.trace_stop()
        c.L.set_hook(None)
        if self.failed:
            raise self.failed
        pins = c.trace()
        self.waves = {n: [p >> (8 + b) & 1 for p in pins] for n, (b, _) in self.nets.items()}
        self.judged = c.judged()
        self.counts = {r.name: c.stats(self.prog.idx[r.name]) for r in self.prog.rules}
        self.lost = c.must(0x4C, 0, 0)
        for e in (0, 1):
            c.must(0x52, e, 0)
        assert self.lost == 0, f"{s['id']}: {self.lost} events lost"
        bad = {r: k for r, k in self.counts.items() if k["viol"]}
        assert not bad, f"{s['id']}: {bad}"
        assert sum(k["pass"] for k in self.counts.values()) > 0
        if "check" in s:
            s["check"](self)

    def thumb(self):
        """Some edges of the busiest line, for the list: [level at the start, edge, edge, ...] in thousandths."""
        best = max((w for n, w in self.waves.items() if n not in self.s.get("hide", [])), key=lambda w: sum(a != b for a, b in zip(w, w[1:])))
        edges = [t for t in range(1, len(best)) if best[t] != best[t - 1]]
        n = min(17, len(edges))  # where it talks, not where it waits for the host
        k = min(range(len(edges) - n + 1), key=lambda i: (edges[i + n - 1] - edges[i], i))
        edges = edges[k:k + n]
        a, z = edges[0], edges[-1]
        pad = (z - a) * 0.04
        return [best[a - 1]] + [round(1000 * (t - a + pad) / (z - a + 2 * pad)) for t in edges]

    def json(self):
        ch = {}
        for x in self.s["mux"].split(","):
            k, src = x.split(":")
            ch[int(src[3:])] = int(k)
        lines = list(self.prog.c.lines)
        ch = {b: k for b, k in ch.items() if k < len(lines)}  # (a second line may be routed and have no rule)
        rules = []
        for r in self.prog.cert["rules"]:
            rr = next(x for x in self.prog.c.rules if x.name == r["rule"])
            rules.append({"name": r["rule"], "doc": r["doc"], "from": r["from"], "to": r["to"], "kind": r["kind"], "limit": r["limit"],
                          "ns": float(self.prog.asmb.cycles(rr.time)) * 1e9 / HZ, "slot": r.get("bound", -1), "judged": r["judged"],
                          "plain": plain(self.s["id"], r["rule"]),
                          "can": bool(r.get("can_violate")), "sure": [r.get("violation_ns"), r.get("pass_ns")]})
        rel = lambda p: str(p.relative_to(ROOT))  # noqa: E731
        return {"id": self.s["id"], "name": self.s["name"], "rate": self.s["rate"], "what": self.s["what"], "sent": self.s["sent"],
                "decode": self.s.get("decode"), "contract": f"contracts/{self.s['contract']}.yaml", "contractName": self.prog.c.name,
                "source": SOURCES.get(self.s["contract"]) or yaml.safe_load((ROOT / "contracts" / f"{self.s['contract']}.yaml").read_text())["source"], "skips": skips(self.s, self.prog),
                "note": self.s.get("note", ""), "replay": bool(self.ext),
                "program": rel(self.s["program"]), "glob": self.glob, "imgs": [rle(i) for i in self.imgs], "words": self.words,
                "text": [t.split("\n") for t in self.source], "lines": [runs(x) for x in self.listing],
                "nets": [{"name": n, "bit": b, "ch": ch.get(b, -1), "line": lines[ch[b]] if b in ch else None} for n, (b, _) in self.nets.items()],
                "pull": self.pull, "actions": self.actions, "ext": self.ext, "rules": rules,
                "thumb": self.thumb(),
                "expect": {"counts": self.counts, "judged": len(self.judged), "cycles": len(next(iter(self.waves.values()))), "out": self.out,
                           "hash": fnv(self.chip)}}


# What a rule is called on the page when its name in the contract is not one from a data sheet (tLOW, tSU ...).
NAMES = {
    "low_min": "shortest low", "low_max": "longest low", "high_min": "shortest high", "high_max": "longest high", "reset": "reset gap",
    "recovery": "gap between bits", "idle": "gap after a frame", "idle_min": "gap between bytes", "delimiter": "break delimiter", "sync_max": "longest sync high",
    "uart.run_min": "every level", "uart.bit_max": "a single low bit", "can.dom_min": "shortest low", "can.dom_max": "longest low",
    "usb_ls.k_min": "shortest K", "usb_ls.k_max": "longest K", "usb_ls.j_min": "shortest J", "usb_ls.j_max": "longest J",
    "onewire.one_max": "low for a one", "onewire.zero_min": "low for a zero", "dht22.zero_max": "high for a zero", "dht22.one_min": "high for a one",
    "ps2.setup_min": "data before clock", "ps2.setup_max": "data before clock", "ps2.hold_min": "data after clock",
    "sent.nibble_high_min": "shortest nibble", "sent.nibble_high_max": "longest nibble", "sent.sync_high_min": "shortest sync", "sent.sync_high_max": "longest sync",
    "dmx512.break_min": "break", "dmx512.mab_min": "mark after break", "dshot.zero_high_max": "high for a zero", "dshot.one_high_min": "high for a one",
    "dshot.zero_low_max": "longest low", "dshot.gap_min": "gap between frames",
    "arinc429.a_high_min": "A high", "arinc429.a_high_max": "A high", "arinc429.b_high_min": "B high", "arinc429.b_high_max": "B high",
    "arinc429.ab_bit_min": "bit, A to B", "arinc429.ab_bit_max": "bit, A to B", "arinc429.ba_bit_min": "bit, B to A", "arinc429.ba_bit_max": "bit, B to A",
    "arinc429.a_gap_min": "word gap, A", "arinc429.b_gap_min": "word gap, B",
    "j1850vpw.active_min": "shortest active", "j1850vpw.active_short_max": "active, short", "j1850vpw.active_long_min": "active, long",
    "j1850vpw.active_max": "longest active", "j1850vpw.passive_min": "shortest passive", "j1850vpw.passive_short_max": "passive, short",
    "j1850vpw.passive_long_min": "passive, long", "irda_sir.pulse_min": "shortest pulse", "irda_sir.pulse_max": "longest pulse", "irda_sir.dark_min": "dark time",
    "dynamixel.stop_kept": "stop bit kept", "dynamixel.reply": "wait before reply", "flexray.tss_min": "start sequence", "flexray.fes_min": "end sequence",
    "flexray.fes_max": "end sequence", "vga_sync.hs_min": "sync pulse", "vga_sync.hs_max": "sync pulse", "vga_sync.low_min": "rest of the line", "vga_sync.low_max": "rest of the line",
}


# The three pairs that are older than protocols.yaml.
SKIPS = {"uart": ["bit boundaries inside a longer level", "byte contents"], "spi": ["clock period", "byte contents"], "i2c": ["clock period", "byte contents and acknowledges"]}
# Where a limit is this project's own, the page says so in these words.
SOURCES = {"uart": "8N1 framing, with a 2% bit tolerance chosen by this project", "spi": "example values in the range of a 2 MHz SPI EEPROM data sheet",
           "can_500k": "Bosch CAN Specification 2.0, part A, with a 7% tolerance chosen by this project",
           "dshot": "nominal times from the Betaflight DSHOT guide, tolerances chosen by this project",
           "sent": "Freescale AN4852 Rev. 0, section 2.1, and this project's own transmitter profile"}


def skips(s, prog):
    """What the Referee does not check here, in the repository's own words (protocols.yaml, and rules it compiled to nothing)."""
    index = {p["id"].replace("_", "-"): p for p in yaml.safe_load((ROOT / "protocols.yaml").read_text())["protocols"]}
    key = s["id"].replace("_", "-")
    listed = SKIPS.get(s["id"]) or [x["rule"] for x in index[key]["not_judged"]]
    return listed + [r["doc"] or r["rule"] for r in prog.cert["rules"] if not r["judged"]]


def plain(scenario, rule):
    got = NAMES.get(f"{scenario.replace('can-rx', 'can')}.{rule}", NAMES.get(rule))
    assert got or rule[0] == "t", f"{scenario}: {rule} needs a name for the page"
    return got or rule.replace("_", " ")


def ctypes_ptr(cb):
    import ctypes
    return ctypes.cast(cb, ctypes.c_void_p)


def fnv(chip):
    """A hash of every pin in every cycle of the trace: the page's run must give the same."""
    h = 0x811C9DC5
    for w in chip.trace():
        h = ((h ^ w) * 0x01000193) & 0xFFFFFFFF
    return h


def rle(words):
    n = len(words)
    out, k = [], 0
    while k < n:
        j = k
        while j < n and words[j] == words[k]:
            j += 1
        if j - k > 3:
            out.append([j - k, words[k]])
        else:
            out += words[k:j]
        k = j
    return out


def runs(listing):
    """address -> source line, one number per word"""
    size = max(a for a, _ in listing) + 1
    out = [0] * size
    for a, n in listing:
        out[a] = n
    return out


def start_player_first(x):
    x.do("run", 1)
    x.do("wait", SETTLE + 400)
    x.do("run", 0)
    x.do("wait", SETTLE)
    x.do("trace")
    x.do("wait", 300)


def start_uart(x):
    """The UART sends one byte (a line feed) before the trace starts, so that the Referee knows every edge the page shows."""
    x.do("run", 1)
    x.do("wait", SETTLE + 400)
    x.do("run", 0)
    x.do("wait", SETTLE)
    x.do("push", 0x0A)
    x.do("wait", 5210 + 600)
    x.do("trace")
    x.do("wait", 300)


def send(data, reply=1, tail=600):
    def act(x):
        for b in data:
            x.do("push", b)
        for _ in range(reply):
            assert x.do("pop") in (0, 1), x.out
        x.do("wait", tail)
    return act


def mod(name):
    return __import__(f"test_proto_{name}")


def i2c_write(x, addr, data):
    x.do("push", 0x53)
    for b in [addr << 1, *data]:
        x.do("push", 0x58)
        x.do("push", b)
        assert x.do("pop") == b
        x.do("push", 0x41)
        assert x.do("pop") & 1 == 0, "acknowledged"
    x.do("push", 0x50)
    assert x.do("pop") == 0


def i2c_read(x, addr, ptr, n):
    x.do("push", 0x53)
    for b in (addr << 1, ptr):
        x.do("push", 0x58); x.do("push", b); x.do("pop"); x.do("push", 0x41); x.do("pop")
    x.do("push", 0x53)
    x.do("push", 0x58); x.do("push", addr << 1 | 1); x.do("pop"); x.do("push", 0x41); x.do("pop")
    got = []
    for k in range(n):
        x.do("push", 0x58); x.do("push", 0xFF); got.append(x.do("pop"))
        x.do("push", 0x4B if k < n - 1 else 0x41); x.do("pop")
    x.do("push", 0x50)
    x.do("pop")
    return got


def i2c_bytes(sda, scl):
    """-> [[(byte, acknowledged), ...] per START]: a plain I2C decoder."""
    out, bits = [], None
    for t in range(1, len(scl)):
        if scl[t] and scl[t - 1] and sda[t] != sda[t - 1]:
            bits = None if sda[t] else []
            if bits is not None:
                out.append([])
        elif scl[t] and not scl[t - 1] and bits is not None:
            bits.append(sda[t])
            if len(bits) == 9:
                out[-1].append((int("".join(map(str, bits[:8])), 2), bits[8] == 0))
                bits = []
    return out


def pulse_bytes(w, split):
    """-> bytes of a wire on which a long high is a one (WS2812)."""
    rises = [t for t in range(1, len(w)) if w[t] and not w[t - 1]]
    falls = [t for t in range(1, len(w)) if w[t - 1] and not w[t]]
    bits = [int(f - r > split) for r, f in zip(rises, falls)]
    assert len(bits) % 8 == 0
    return [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]


def same(got, want):
    assert got == want, (got, want)


def both(act, check):
    return {"act": act, "check": check}


def specs():
    """Fresh device models each time (they hold state)."""
    can, onewire, usb, ps2, dht, sent, smbus = map(mod, ("can", "onewire", "usb_ls", "ps2", "dht22", "sent", "smbus"))
    lin, dshot, arinc, j1850, irda, qspi, hdlc, dxl, flexray, vga = map(mod, (
        "lin", "dshot", "arinc429", "j1850vpw", "irda_sir", "qspi", "hdlc", "dynamixel", "flexray", "vga_sync"))
    dmx512, modb = mod("dmx512"), mod("modbus")
    import experiment_stop_bit as stop
    import test_can_rx as cr

    def bytes_are(net, want, bit):
        def check(x):
            got = stop.uart_bytes(x.waves[net] + [1] * 12 * bit, bit)
            assert [b for b, _ in got] == list(want) and all(ok for _, ok in got), got
        return check

    def spi_act(x):
        for frame in ((0x06,), (0x9F, 0x35, 0xC2)):  # (two frames: the time from CS to the first clock is judged from the second on)
            for b in frame:
                x.do("push", 0)
                x.do("push", b)
                x.do("pop")
            x.do("push", 0xFF)
        x.do("wait", 1500)

    def spi_check(x):
        bits = [m for c0, c1, m, s in zip(x.waves["SCK"], x.waves["SCK"][1:], x.waves["MOSI"][1:], x.waves["CS"][1:]) if c1 > c0 and not s]
        assert int("".join(map(str, bits)), 2) == 0x069F35C2

    def ws(x):
        for b in (2, 0x30, 0xFF, 0x10, 0x20, 0x00, 0xFF):
            x.do("push", b)
        x.do("pop")
        x.do("wait", 300)

    def usb_check(x):
        w = list(zip(x.waves["D+"], x.waves["D-"]))
        usb.check_wire(w, usb.data0([0x52]))
    usb_packet = usb.data0([0x52])

    can_node = can.CanRx("can", can.BIT, tol=can.GRID)

    def can_check(x):
        assert can_node.errors == [] and can_node.frames == [(0x123, [0x11, 0x22, 0x33])]
    frame = cr.Frame(0x123)
    levels, _ = cr.Wire(frame).render()
    source = cr.Source(6000, levels)

    def rx_start(x):
        x.do("run", 0); x.do("wait", SETTLE); x.do("run", 1); x.do("wait", SETTLE); x.do("trace")

    def rx_act(x):
        out = [x.do("pop") for _ in range(5)]
        assert cr.records(out) == [(cr.OK, frame)]
        x.do("wait", 600)

    ow = onewire.Target(1, [0xA5])

    def ow_start(x):
        x.do("run", 1); x.do("wait", SETTLE)
        x.do("push", onewire.RESET)
        assert x.do("pop") == 1
        x.do("run", 0); x.do("wait", SETTLE); x.do("trace")

    def ow_act(x):
        x.do("push", onewire.X); x.do("push", 0x33)
        assert x.do("pop") == 0x33
        x.do("wait", 300)

    PS2_KEYS = [0x15, 0xF0, 0x15]

    def ps2_act(x):
        x.do("wait", 3600)
        for v in PS2_KEYS:
            x.do("push", v)
        for _ in PS2_KEYS:
            assert x.do("pop") == 0
        x.do("wait", 600)

    dht_data = dht.packet(658, -123)
    dht_peer = dht.Host()

    def dht_start(x):
        x.do("run", 1)
        for b in dht_data:
            x.do("push", b)
        x.do("wait", dht_peer.release + 130 * dht.US - x.chip.L.cycles())
        x.do("run", 0)
        x.do("trace")

    def dht_act(x):
        ones = sum(bin(v).count("1") for v in dht_data)
        end = dht_peer.release + (190 + 40 * 76 + 44 * ones) * dht.US
        x.do("wait", end + 5 * dht.US - x.chip.L.cycles())
        assert dht_peer.read() == dht_data

    def smb_act(x):
        i2c_write(x, 0x2C, [0x10, 0xA5, 0x50])
        x.do("wait", 400)

    def smb_check(x):
        want = [0x58, 0x10, 0xA5]
        assert smbus.pec(want) == 0x50 and x.chip.L.target_mem(0x10) == 0xA5
        same(i2c_bytes(x.waves["sda"], x.waves["scl"]), [[(b, True) for b in [*want, 0x50]]])

    lin_data = lin.prepare(0x12, [1])
    ar_words = [arinc.word(0o310, 0, 0x12345, 3), arinc.word(0o205, 2, 0x55555, 2)]
    j_frame = bytes.fromhex("F20183")
    ir_wire = irda.frame(irda.PAYLOADS[0], 2)[:6]
    servo = dxl.Servo()

    def irda_act(x):
        for v in ir_wire:
            x.do("push", ~v & 0xFF)
        x.do("wait", 60 * 521)

    def qspi_act(x):
        for tr in (qspi.wren(), qspi.page_program(0x000100, qspi.DATA)):
            for v in (v for pair in tr for v in pair):
                x.do("push", v)
            assert x.do("pop") == 0
        x.do("wait", 300)

    def qspi_check(x):
        assert qspi.decode(x.waves).mem == {0x100 + i: d for i, d in enumerate(qspi.DATA)}

    def hdlc_act(x):
        x.do("wait", 6 * 600)
        for v in hdlc.host_frame(hdlc.LCP, [0x01, 0x7E, 0xFF, 0x00]):
            x.do("push", v)
        assert x.do("pop") == 0
        x.do("wait", 10 * 600)

    def dxl_act(x):
        for v in dxl.host(dxl.PING_1):
            x.do("push", v)
        got = [x.do("pop") for _ in range(2 * len(dxl.STATUS_1) + 1)]
        assert got == [v for b in dxl.STATUS_1 for v in (0, b)] + [1]
        assert servo.errors == []

    def fr_act(x):
        for _ in range(2):
            x.do("push", 0)
            assert x.do("pop") == 0
        x.do("wait", 40 * 24)

    def vga_act(x):
        x.do("wait", 14 * 1584)

    def vga_check(x):
        hs = x.waves["HSYNC"]
        rises, falls = vga.edges(hs, 1), vga.edges(hs, 0)
        assert len(rises) >= 13 and {b - a for a, b in zip(rises, rises[1:])} == {1584} and {f - r for r, f in zip(rises, [f for f in falls if f > rises[0]])} == {192}

    fw = {k: PRO / f"{k}.s" for k in ("can_tx", "can_rx", "ws2812_tx", "onewire_master", "usb_ls_tx", "ps2_device", "dht22", "sent_tx", "midi_tx",
                                      "dmx512_tx", "lin_master", "modbus_tx", "dshot_tx", "arinc429_tx", "j1850vpw_tx", "irda_sir_tx", "qspi_tx",
                                      "hdlc_tx", "dynamixel", "flexray_tx", "vga_sync")}
    modbus = bytes.fromhex("010300000002")
    dframes = [(1046, 1), (48, 0)]
    dbytes = [b for th, te in dframes for b in ((th << 1 | te) >> 4, ((th << 1 | te) & 15) << 4)]
    sframes = [(0, [1, 2, 3, 4, 5, 6])]
    snib = [n for s, d in sframes for n in sent.frame(s, d)]
    midi = [0x90, 60, 100]
    dmx = [0x55, 0xAA, 0, 255]
    J = j1850
    return [
        dict(id="uart", name="UART", rate="115.2 kbit/s", what="Asynchronous serial, 8N1, transmit", sent="Hi!", program=ENG / "uart_tx.s",
             contract="uart", pins="0:pp", mux="0:uio0", nets={"TX": (0, 1)}, decode={"kind": "uart", "net": "TX", "bit": 521, "ascii": 1}, start=start_uart,
             **both(send(b"Hi!", 0, 3 * 5210 + 1200), bytes_are("TX", b"Hi!", 521))),
        dict(id="i2c", name="I²C", rate="392 kbit/s", what="Fast-mode controller writing to an EEPROM", sent="Write 3C to register 10 of the EEPROM at address 50",
             program=ENG / "i2c_controller.s", contract="i2c_fast", pins="2:od,3:od", mux="0:uio3,1:uio2", nets={"SDA": (3, 1), "SCL": (2, 1)},
             target=[3, 2, 0x50], decode={"kind": "i2c", "sda": "SDA", "scl": "SCL"},
             note="The Player’s SCL low time is 1.35 µs against a 1.3 µs minimum: in spec, but inside the guard band, so the Referee does not pass it.",
             act=lambda x: (i2c_write(x, 0x50, [0x10, 0x3C]), x.do("wait", 400)),
             check=lambda x: same(i2c_bytes(x.waves["SDA"], x.waves["SCL"]), [[(0xA0, True), (0x10, True), (0x3C, True)]])),
        dict(id="spi", name="SPI", rate="1 MHz", what="Mode 0 controller, MSB first", sent="06, then 9F 35 C2", program=ENG / "spi_cpha0.s",
             contract="spi", pins="4:pp,5:pp,6:pp", mux="0:uio6,1:uio4,2:uio5", nets={"CS": (6, 1), "SCK": (4, 0), "MOSI": (5, 0)},
             decode={"kind": "spi", "cs": "CS", "sck": "SCK", "data": "MOSI"}, **both(spi_act, spi_check)),
        dict(id="ws2812", name="WS2812", rate="800 kbit/s", what="Addressable LED data line, transmit", sent="two pixels", program=fw["ws2812_tx"], contract="ws2812",
             pins="0:pp", mux="0:uio0", nets={"DIN": (0, 0)}, decode={"kind": "pulse", "net": "DIN", "split": 36, "bits": 8, "pixels": 1}, act=ws, check=lambda x: same(pulse_bytes(x.waves["DIN"], 36), [0x30, 0xFF, 0x10, 0x20, 0x00, 0xFF])),
        dict(id="can", name="CAN", rate="500 kbit/s", what="Classical CAN, transmit", sent="ID 123, data 11 22 33", program=fw["can_tx"], contract="can_500k",
             pins="0:od,1:pp", mux="0:uio0", nets={"can": (0, 1), "s": (1, 1)}, label={"can": "CAN"}, hide=["s"], devices=[can_node],
             act=send(can.host_bytes(0x123, [0x11, 0x22, 0x33]), 1, 12 * can.BIT), check=can_check),
        dict(id="can-rx", name="CAN, receiving", rate="500 kbit/s", what="Classical CAN, receive and acknowledge", sent="ID 123, from a simulated node",
             program=fw["can_rx"], contract="can_500k", pins="0:od", mux="0:uio0", nets={"can": (0, 1)}, label={"can": "CAN"}, devices=[source], start=rx_start, act=rx_act),
        dict(id="usb_ls", name="USB low speed", rate="1.5 Mbit/s", what="Low-speed packet, transmit, digital side only", sent="DATA0 packet with one byte, 52", program=fw["usb_ls_tx"],
             contract="usb_ls", pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"D+": (0, 0), "D-": (1, 1)}, **both(send([len(usb_packet), *usb_packet], 1, 300), usb_check)),
        dict(id="onewire", name="1-Wire", rate="14.3 kbit/s", what="Standard-speed master", sent="33, the Read ROM command", program=fw["onewire_master"],
             contract="onewire", pins="0:od", mux="0:uio0", nets={"dq": (0, 1)}, label={"dq": "DQ"}, devices=[ow], start=ow_start, act=ow_act, check=lambda x: same(ow.written, onewire.bits([0x33]))),
        dict(id="ps2", name="PS/2", rate="13.7 kbit/s", what="Keyboard side of the link", sent="key Q make and break: 15, F0 15", program=fw["ps2_device"], contract="ps2",
             pins="0:od,1:od", mux="0:uio0,1:uio1", nets={"CLK": (0, 1), "DATA": (1, 1)},
             start=lambda x: (x.do("run", 0), x.do("run", 1), x.do("wait", SETTLE), x.do("trace")), act=ps2_act,
             check=lambda x: ps2.check_tx([1, *x.waves["CLK"]], [1, *x.waves["DATA"]], PS2_KEYS)),
        dict(id="dht22", name="DHT22", rate="about 10 kbit/s", what="Humidity sensor link, sensor side", sent="65.8 %, −12.3 °C", program=fw["dht22"], contract="dht22",
             pins="0:od", mux="0:uio0", nets={"dq": (0, 1)}, label={"dq": "DATA"}, devices=[dht_peer], start=dht_start, act=dht_act),
        dict(id="sent", name="SENT", rate="3 µs ticks", what="Automotive sensor link, fast channel, transmit", sent="Nibbles 1 2 3 4 5 6", program=fw["sent_tx"],
             contract="sent", pins="0:pp", mux="0:uio0", nets={"SENT": (0, 1)}, act=send(snib, 1, 200),
             check=lambda x: (lambda got: None)(sent.decode(x.waves["SENT"]) == sframes or 1 / 0)),
        dict(id="smbus", name="SMBus", rate="99 kbit/s", what="Controller, Write Byte with PEC", sent="Write A5 to register 10, with its checksum",
             program=ENG / "i2c_controller.s", equ=smbus.TIMING, contract="smbus", pins="2:od,3:od", mux="0:uio3,1:uio2", nets={"sda": (3, 1), "scl": (2, 1)},
             label={"sda": "SMBDAT", "scl": "SMBCLK"}, target=[3, 2, 0x2C], decode={"kind": "i2c", "sda": "sda", "scl": "scl"}, act=smb_act, check=smb_check),
        dict(id="midi", name="MIDI", rate="31.25 kbit/s", what="MIDI 1.0 DIN, transmit", sent="Note on: middle C, velocity 100", program=fw["midi_tx"],
             contract="midi", pins="0:pp", mux="0:uio0", nets={"TX": (0, 1)}, decode={"kind": "uart", "net": "TX", "bit": 1920},
             **both(send(midi, 0, 3 * 19200 + 1200), bytes_are("TX", midi, 1920))),
        dict(id="dmx512", name="DMX512", rate="250 kbit/s", what="Stage lighting control, transmit", sent="24 channels: 55 AA 00 FF, six times", program=fw["dmx512_tx"], contract="dmx512",
             pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"DMX": (0, 1), "tag": (1, 0)}, act=send([0] + dmx * 6, 1, 200),
             check=lambda x: dmx512.inspect(x.waves["DMX"], x.waves["tag"], dmx * 6)),
        dict(id="lin", name="LIN", rate="19.2 kbit/s", what="LIN 2.2A master", sent="Header 12, one byte", program=fw["lin_master"], contract="lin",
             pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"LIN": (0, 1), "tag": (1, 0)}, act=send(lin_data, 1, 200),
             check=lambda x: lin.inspect(x.waves["LIN"], x.waves["tag"], lin.prepare(0x12, [1]))),
        dict(id="modbus", name="Modbus RTU", rate="19.2 kbit/s", what="RTU over a serial line, request", sent="Read two registers of device 1", program=fw["modbus_tx"],
             contract="modbus", pins="0:pp,1:pp", mux="0:uio0", nets={"TX": (0, 1), "DE": (1, 0)}, act=send(list(modb.host(modbus)), 1, 200),
             check=lambda x: modb.inspect(x.waves["TX"], x.waves["DE"], [modbus])),
        dict(id="dshot", name="DShot300", rate="300 kbit/s", what="Motor controller commands, transmit", sent="Throttle 1046, then 48", program=fw["dshot_tx"], contract="dshot",
             pins="0:pp", mux="0:uio0", nets={"DSHOT": (0, 0)}, act=send(dbytes, 2, 500),
             check=lambda x: None if dshot.decode(x.waves["DSHOT"]) == dframes else 1 / 0),
        dict(id="arinc429", name="ARINC 429", rate="100 kbit/s", what="Avionics data bus, high speed, transmit", sent="Labels 310 and 205", program=fw["arinc429_tx"], contract="arinc429",
             pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"A": (0, 0), "B": (1, 0)}, act=send([b for w in ar_words for b in arinc.host(w)], 2, 300),
             check=lambda x: None if arinc.decode(x.waves["A"], x.waves["B"]) == ar_words else 1 / 0),
        dict(id="j1850vpw", name="J1850 VPW", rate="10.4 kbit/s", what="Automotive bus, variable pulse width, transmit", sent="F2 01 83", program=fw["j1850vpw_tx"], contract="j1850vpw",
             pins="0:pp,1:pp", mux="0:uio0", nets={"J1850": (0, 0), "tag": (1, 0)}, act=send(list(J.host(j_frame)), 1, 300),
             check=lambda x: None if J.decode(x.waves["J1850"]) == [j_frame + bytes([J.crc8(j_frame)])] else 1 / 0),
        dict(id="irda_sir", name="IrDA SIR", rate="115.2 kbit/s", what="Infrared serial, LED drive, transmit", sent="Start of an IrLAP frame", program=fw["irda_sir_tx"], contract="irda_sir",
             pins="0:pp", mux="0:uio0", nets={"LED": (0, 0)}, act=irda_act, check=lambda x: same(irda.uart(x.waves["LED"]), list(ir_wire))),
        dict(id="qspi", name="Quad SPI", rate="4 lanes", what="Flash page program on four data lines, write only", sent="Page program at 000100", program=fw["qspi_tx"], contract="qspi",
             pins="0:pp,1:pp,2:pp,3:pp,4:pp,5:pp", mux="0:uio0,1:uio1,2:uio2,3:uio3", nets={n: (k, 0) for k, n in enumerate(qspi.NETS)},
             label={n: n.upper() for n in qspi.NETS}, **both(qspi_act, qspi_check)),
        dict(id="hdlc", name="HDLC", rate="100 kbit/s", what="Synchronous HDLC for PPP (RFC 1662), line driver", sent="One PPP frame: FF 03 C0 21 01 7E FF 00", program=fw["hdlc_tx"], contract="hdlc",
             pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"CLK": (0, 0), "DATA": (1, 0)}, act=hdlc_act,
             check=lambda x: same(hdlc.decode(x.waves["CLK"], x.waves["DATA"]), ([bytes.fromhex("FF03C021017EFF00")], 0))),
        dict(id="dynamixel", name="DYNAMIXEL", rate="57.6 kbit/s", what="Protocol 2.0 servo bus, controller", sent="Ping servo 1 and read its answer", program=fw["dynamixel"], contract="dynamixel",
             pins="0:pp,1:pp", mux="0:uio4,1:uio1", nets={"tx": (0, 1), "dir": (1, 0), "bus": (4, 1)}, label={"tx": "TX", "dir": "DIR", "bus": "BUS"},
             devices=[dxl.Buffer(), servo], act=dxl_act),
        dict(id="flexray", name="FlexRay", rate="2.5 Mbit/s", what="Static frame, transmit", sent="Two static frames", program=fw["flexray_tx"], contract="flexray",
             pins="0:pp,1:pp", mux="0:uio0,1:uio1", nets={"TxD": (0, 1), "TxEN": (1, 1)}, act=fr_act, check=lambda x: same(flexray.decode(x.waves["TxD"], x.waves["TxEN"]), [((3, 0, 7, 0, 0), [])] * 2)),
        dict(id="vga_sync", name="VGA sync", rate="800 × 600", what="800 × 600 at 60 Hz, sync timing only", sent="14 lines of a shortened frame", program=fw["vga_sync"], equ=vga.SHORT,
             contract="vga_hsync", pins="0:pp,1:pp", mux="0:uio0", nets={"HSYNC": (0, 0), "VSYNC": (1, 0)}, act=vga_act, check=vga_check),
    ]


def one(k):
    import time
    t = time.time()
    s = specs()[k]
    x = Scenario(Chip(), s)
    if s.get("target"):
        x.chip.L.target(1, *s["target"])
    x.run()
    j = x.json()
    j["target"] = s.get("target")
    j["hide"], j["label"] = s.get("hide", []), s.get("label", {})
    p = sum(c["pass"] for c in x.counts.values())
    print(f"{s['id']:10} {j['expect']['cycles']:7} cycles  {p:4} PASS  {sum(c['indet'] for c in x.counts.values()):3} CAN'T TELL  "
          f"{len(x.ext):4} outside events  {time.time() - t:.1f} s", flush=True)
    return j


LIMITS = range(100, 605, 5)  # ns: where the page's first limit can be dragged to


def pulse():
    """demo/contracts/pulse.yaml compiled once per limit: the first image, and which words differ for the others."""
    text = (HERE / "contracts/pulse.yaml").read_text()
    glob = refasm.global_image({})
    out, base = [], None
    for ns in [250, *LIMITS]:
        p = contract.Program(contract.Contract(text.replace("min: 250ns", f"min: {ns}ns")), words=512, report="none")
        img = p.asmb.image(p.words)
        base = base or img
        if ns != 250 or out:
            r = p.cert["rules"][0]
            out.append({"ns": ns, "d": [[a, w] for a, (w, b) in enumerate(zip(img, base)) if w != b], "pass": r["pass_ns"], "viol": r["violation_ns"]})
    return {"glob": glob, "img": rle(base), "limits": out, "first": list(LIMITS).index(250), "slot": p.idx["high"], "words": len(p.words),
            "asm": p.asm.split("\n")}


def write(path):
    from multiprocessing import Pool
    ids = [s["id"] for s in specs()]
    with Pool(4) as pool:
        out = pool.map(one, range(len(ids)), chunksize=1)
    Path(path).write_text(json.dumps({"scenarios": out, "pulse": pulse()}, separators=(",", ":")))


if __name__ == "__main__":
    ids = [s["id"] for s in specs()]
    for name in sys.argv[1:] or ids:
        one(ids.index(name))
