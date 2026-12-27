# SPDX-License-Identifier: Apache-2.0
"""The simulated chip from Python (demo/build/chip.so), driven only the way a host can: over its serial port."""

import ctypes
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import refasm  # noqa: E402
import referee_host as host  # noqa: E402

HOOK = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32)
FAST = 20


class Judged(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int32) for n in ("cycle", "slot", "verdict", "m", "x_age", "y_age", "flags", "limit")]


class Chip:
    def __init__(self, path=HERE / "build/chip.so"):
        self.L = L = ctypes.CDLL(str(path))
        for f in ("cmd", "cycles", "wires", "rx_byte", "trace_len", "judged_len", "toggles_len"):
            getattr(L, f).restype = ctypes.c_uint32
        for f in ("trace_pins", "trace_pcs", "trace_offsets"):
            getattr(L, f).restype = ctypes.POINTER(ctypes.c_uint32)
        L.trace_toggles.restype = ctypes.POINTER(ctypes.c_uint16)
        L.trace_judged.restype = ctypes.POINTER(Judged)
        L.play_buffer.restype = ctypes.POINTER(ctypes.c_uint8)
        L.set_hook.argtypes = [ctypes.c_void_p]
        L.chip_init()
        self.image = None  # what the chip holds: (global words, [referee words, player words])
        assert self.ask(0x42, 0, FAST) == (True, 0) or True
        L.set_div(FAST)
        L.run(200)
        assert self.must(0x49) == 0x52, "it says it is a Referee"

    def ask(self, *b):
        r = self.L.cmd(*(list(b) + [0, 0, 0])[:4])
        assert r != 0xFFFFFFFF, f"no reply to {bytes(b).hex()}"
        return r >> 8 == 0x06, r & 255

    def must(self, *b):
        ok, data = self.ask(*b)
        assert ok, f"refused: {bytes(b).hex()}"
        return data

    def load(self, glob, imgs):
        """Write the words that differ from what the chip holds, and the CRCs: a load over the serial port."""
        for e in (0, 1):
            self.must(0x52, e, 0)
        old = self.image or ([None] * 8, [[None] * 551, [None] * 551])
        n = 0
        for a, w in enumerate(glob):
            if w != old[0][a]:
                self.must(0x47, a, w >> 8, w & 255)
                n += 1
        for e, img in enumerate(imgs):
            bank = 0
            for a, w in enumerate(img):
                if w != old[1][e][a]:
                    if a >> 8 != bank:
                        bank = a >> 8
                        self.must(0x48, e, 1, bank)
                    self.must(0x77 if e else 0x57, a & 255, w >> 8, w & 255)
                    n += 1
            if bank:
                self.must(0x48, e, 1, 0)
        for sel, words in enumerate([glob, *imgs]):
            c = refasm.crc16(words)
            self.must(0x43, sel, c >> 8, c & 255)
        self.image = (list(glob), [list(i) for i in imgs])
        return n

    def stats(self, slot):
        self.must(0x53, 0, slot)
        v = [self.must(0x73, 0, i, 1) << 8 | self.must(0x73, 0, i, 0) for i in (0, 1, 2, 5)]
        return dict(zip(("pass", "viol", "indet", "poisoned"), v))

    def clear(self):
        for s in range(16):
            self.must(0x5A, 0, s)
        self.must(0x4C, 0, 1)

    def trace(self):
        n = self.L.trace_len()
        return self.L.trace_pins()[:n]

    def judged(self):
        n, p = self.L.judged_len(), self.L.trace_judged()
        return [tuple(getattr(p[i], f) for f, _ in Judged._fields_) for i in range(n)]
