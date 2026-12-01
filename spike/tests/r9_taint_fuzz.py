# SPDX-License-Identifier: Apache-2.0
# Copied from review 9 (t4_taint_fuzz.py) into the repository as a regression harness (27 Nov); SHORT is image
# configuration now (`.tshort`), so only the constant-SHORT mode exists. Review 9, claim 4: the S2 hardware form of the short-level taint (AGE / SHB / snapshot SHB + OPEN / tag SHB + OPEN)
# against a FROM-SCRATCH definition: the timestamp's edge (ch, kind, abs report cycle q) is tainted iff
#   before = q - (previous report on ch, any kind; reset = cycle 0 if none) <= SHORT, or
#   after  = min(next report on ch after q, JUDGE issue cycle j) - q <= SHORT,
# with SHORT = the channel's threshold (constant in mode 'const'; in mode 'tshort' the program changes it and the
# definition uses SHORT at the JUDGE, as the old history did).
# Random straight-line programs (waits / rel / tsget X|Y ch rise|fall|last / tsts / judge / mark+waitd / rel rel),
# 4 channels with bursty levels (1..8-cycle bursts > 16 edges, levels SHORT-2..SHORT+2, long levels), depths 1/2/4.
# Usage: python3 t4_taint_fuzz.py N SEED [mode]
import sys, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import asm_v1
from model_v1 import Model
from collections import defaultdict


class Chk(Model):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rep = defaultdict(list)  # ch -> [abs report cycles]
        self.kinds = defaultdict(list)
        self.diffs = []
        self.ncmp = 0
        self.ntaint = 0

    def step(self, ui, uio):
        p = self.edge.pulses()
        for ch in range(4):
            for e in (0, 1):
                if p[ch][e]:
                    self.rep[ch].append(self.abs_now)
                    self.kinds[ch].append(e)
        return super().step(ui, uio)

    def mine(self, tag):
        ch, kind, val = tag[3]
        j = self.abs_now
        idx = [i for i, (q, e) in enumerate(zip(self.rep[ch], self.kinds[ch])) if e == kind and (q & 0xFFFF) == val and q < j]
        if not idx:
            return None  # never latched (reset value)
        i = idx[-1]
        q = self.rep[ch][i]
        S = self.short[ch]
        before = q - (self.rep[ch][i - 1] if i > 0 else 0)
        nxt = self.rep[ch][i + 1] if i + 1 < len(self.rep[ch]) else None
        after = (min(nxt, j) if nxt is not None else j) - q
        return int(before <= S or after <= S), (q, before, after, S)

    def _judge(self, f):
        for reg in ("X", "Y"):
            t = self.tag[reg]
            if t[3] is not None and t[4] is not None and not t[4].get("now"):
                r = self.mine(t)
                if r is None:
                    continue
                hw = self._tainted(t)
                self.ncmp += 1
                self.ntaint += r[0]
                if hw != r[0]:
                    self.diffs.append((reg, t[3], "hw", hw, "def", r[0], r[1], "j", self.abs_now, "depth", self.depth))
        return super()._judge(f)


def program(rng, mode, S=5):
    L = ["        trig CH0|CH1|CH2|CH3, any" if False else "        trig CH0, any"]
    L[0] = "        trig " + "|".join(f"CH{c}" for c in range(4) if rng.random() < 0.7 or c == 0) + ", any"
    L.append("top:")
    for _ in range(rng.randint(6, 22)):
        k = rng.random()
        if k < 0.18:
            L += ["        tmon 200", "        waits"]
        elif k < 0.30:
            L.append("        rel")
        elif k < 0.55:
            L.append(f"        tsget {rng.choice('XY')}, {rng.randrange(4)}, {rng.choice(['rise', 'fall', 'last'])}")
        elif k < 0.75:
            L.append("        judge 0" + rng.choice(["", ", flag", ", none"]))
        elif k < 0.85:
            L += ["        mark", f"        waitd {rng.randint(1, 90)}"]
        elif k < 0.92:
            L.append(f"        tsts {rng.randrange(4)}, level")
        else:
            L.append("        nop")
    L.append("        jmp top")
    cfg = "".join(f".tshort {c}, {S}\n" for c in range(4))  # image configuration (review 9 F3)
    return ".bound 0, min, 10, 0ns, 0ns\n" + cfg + "\n".join(L) + "\n"


def levels(rng, S, n):
    out = []
    while len(out) < n:
        k = rng.random()
        if k < 0.25:
            out += [rng.randint(1, 8) for _ in range(rng.randint(10, 30))]  # burst > 16 edges
        elif k < 0.6:
            out.append(max(1, S + rng.randint(-2, 2)))
        elif k < 0.75:
            out.append(rng.choice([61, 62, 63, 64, 65]))
        else:
            out.append(rng.randint(9, 300))
    return out


def run(seed, mode):
    rng = random.Random(seed)
    S = rng.choice([0, 1, 5, 7, 20, 37, 61, 62, rng.randint(0, 62)])
    depth = rng.choice([1, 2, 4])
    words = 64
    src = program(rng, mode, S)
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(src), size=words)
    md = Chk(words, depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g)); md.set_crc(1, asm_v1.crc16(img))
    ncyc = 6000
    wav = []
    for ch in range(4):
        lv, seq, t = 1, [], 0
        lens = levels(rng, S, 400)
        start = rng.choice([0, 30, 120, 300])  # edges before / during the RUN check too
        cur = [1] * start
        for ln in lens:
            lv ^= 1
            cur += [lv] * ln
            if len(cur) > ncyc:
                break
        wav.append(cur + [lv] * max(0, ncyc - len(cur)))
    assert md.run()
    for k in range(ncyc):
        ui = sum(wav[ch][k] << (4 + ch) for ch in range(4))
        md.step(ui, 0)
        md.verdict_pop()
    return md, S, depth, src


if __name__ == '__main__':
    n, s0 = int(sys.argv[1]), int(sys.argv[2])
    mode = sys.argv[3] if len(sys.argv) > 3 else 'const'
    tot = dict(runs=0, cmp=0, taint=0, diff=0, runs_diff=0)
    for i in range(n):
        md, S, depth, src = run(s0 + i, mode)
        tot['runs'] += 1; tot['cmp'] += md.ncmp; tot['taint'] += md.ntaint; tot['diff'] += len(md.diffs)
        if md.diffs:
            tot['runs_diff'] += 1
            print("DIFF seed", s0 + i, "S", S, "depth", depth, md.diffs[:3], flush=True)
    print(mode, tot, flush=True)
