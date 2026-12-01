# SPDX-License-Identifier: Apache-2.0
# Copied from review 9 (t9_mux_j_fuzz.py) into the repository as a regression harness (27 Nov; SHORT 0 is now
# `.tshort` image configuration). Review 9, claim 1: flag JUDGEs (J) across RUNs with judge-channel MUX CHANGES (12 sources: ui_in[4..7], uio_in[0..7]),
# RUN with and without a mux change, re-RUN, mux write in the same gap as RUN, edges during the RUN check, random gaps,
# whole-cycle sources (the true edge time = its report cycle - 2 exactly). Truth per JUDGE: the CURRENT source's last edge of
# each kind reported up to the end of r + 1 (never: -inf). Every C/A answer (PASS / VIOLATION) is checked against it.
# python3 t9_mux_j_fuzz.py N SEED
import sys, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import asm_v1
from model_v1 import Model, s16
INF = float('inf')

PROG = """
.tshort 0, 0
.tshort 1, 0
.tshort 2, 0
.tshort 3, 0
.bound 0, min, B0, 0ns, 0ns
.bound 1, max, B1, 0ns, 0ns
        trig CH0|CH1|CH2|CH3, any
top:    tmon 1023, x16
        waits
        jt   top
        tsget X, CX, EX
        tsget Y, CY, EY
        judge 0, flag
        judge 1, flag
        nop
        rel
        jmp  top
"""


class Chk(Model):
    # no taint (.tshort 0 in PROG): whole-cycle sources are their own truth
    log = None

    def _judge(self, f):
        super()._judge(f)
        sn = self.snap
        self.j_pend['rec'] = (f['b'], self.tag['X'][3], self.tag['Y'][3], sn['r'] if sn else None, self.j_pend['mside'], self.j_pend['m'])

    def _judge2(self, jp):
        c, a = super()._judge2(jp)
        if jp['push'] == 3 and jp['rec'][3] is not None:
            self.log.append((jp['rec'], c, a, self.abs_now, self.cur_mux))
        return c, a


def run(seed):
    rng = random.Random(seed)
    nsrc = 12
    T = 9000
    # sources: index 0..3 = ui_in[4..7] (mux value 0 for channel = its own ui_in[4+ch]), 4..11 = uio_in[0..7] (mux 1..8)
    lv = [[1] * T for _ in range(nsrc)]
    for s in range(nsrc):
        v, k = 1, rng.randint(0, 200)
        while k < T:
            L = rng.choice([rng.randint(2, 20), rng.randint(20, 150), rng.randint(150, 1500)])
            for i in range(k, min(T, k + L)):
                lv[s][i] = v
            v ^= 1
            k += L
    B0, B1 = rng.choice([1, 5, 30, 60, 62, 63, 64, 66, 100, 300]), rng.choice([1, 5, 30, 60, 62, 64, 66, 100, 300])
    prog = (PROG.replace("B0", str(B0)).replace("B1", str(B1)).replace("CX", str(rng.randrange(4))).replace("CY", str(rng.randrange(4)))
            .replace("EX", rng.choice(["rise", "fall", "last"])).replace("EY", rng.choice(["rise", "fall", "last"])))
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(prog), size=64)
    md = Chk(64, rng.choice([1, 2, 4]))
    md.log = []

    def load_g(mux):
        g = asm_v1.global_image({}, mux=mux)
        for i, w in enumerate(g):
            assert md.write_global(i, w)
        md.set_crc(0, asm_v1.crc16(g))
    mux = [rng.randrange(9) for _ in range(4)]
    load_g(mux)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(1, asm_v1.crc16(img))
    # schedule: RUN at 0, then HALT / (mux change?) / RUN a few times
    events = {}
    t = rng.randint(0, 400)
    events[t] = 'run'
    while t < T - 600:
        t += rng.randint(150, 2500)
        events[t] = 'halt'
        t += rng.randint(1, 300)
        events[t] = rng.choice(['mux+run', 'mux+run', 'mux_then_run', 'run'])
    src_of = lambda m, ch: ch if m[ch] == 0 else 3 + m[ch]  # noqa: E731
    md.cur_mux = list(mux)
    hist = [[] for _ in range(nsrc)]  # report cycles per source: (cycle, kind)
    for s in range(nsrc):
        for k in range(1, T):
            if lv[s][k] != lv[s][k - 1]:
                hist[s].append((k + 2, 0 if lv[s][k] else 1))
    pend_run = None
    for k in range(T):
        ev = events.get(k)
        if ev == 'halt':
            md.halt()
        elif ev in ('mux+run', 'mux_then_run'):
            mux = [rng.randrange(9) if rng.random() < 0.7 else mux[c] for c in range(4)]
            load_g(mux)
            if ev == 'mux+run':
                assert md.run(); md.cur_mux = list(mux)
            else:
                pend_run = k + rng.randint(1, 40)
        elif ev == 'run':
            assert md.run(); md.cur_mux = list(mux)
        if pend_run == k:
            assert md.run(); md.cur_mux = list(mux); pend_run = None
        ui = sum(lv[ch][k] << (4 + ch) for ch in range(4))
        uio = sum(lv[4 + i][k] << i for i in range(8))
        md.step(ui, uio)
    probs, n = [], 0
    for (b, tx, ty, r, mside, m), c, a_, now, mx in md.log:
        if a_ or tx is None or ty is None:
            continue
        n += 1

        def truth(tag):
            ch, kind, val = tag
            s = src_of(mx, ch)
            cand = [q for q, e in hist[s] if e == kind and q <= (r + 1 if r is not None else now)]
            # r is 16-bit: map to the abs window (runs are < 65536 cycles)
            return cand[-1] if cand else -INF
        rr = None
        # recompute with abs r: the 16-bit r of the snapshot -> abs (T < 65536)
        tX, tY = truth(tx), truth(ty)
        mt = (tY - tX) if not (tX == -INF and tY == -INF) else None
        N = B0 if b == 0 else B1
        is_max = b == 1
        if mt is None:
            probs.append(('BOTH NEVER', b, c)); continue
        ok = (mt >= N) if not is_max else (mt <= N)
        if c and not ok or (not c) and ok:
            probs.append(('WRONG', 'max' if is_max else 'min', N, 'PASS' if c else 'VIOL', 'true', mt, 'm', m, 'mside', mside, tx, ty, now))
    return n, probs, (B0, B1)


if __name__ == '__main__':
    N, s0 = int(sys.argv[1]), int(sys.argv[2])
    tot, bad = 0, 0
    for i in range(N):
        n, probs, bb = run(s0 + i)
        tot += n
        if probs:
            bad += 1
            print('FAIL seed', s0 + i, bb, probs[:3], flush=True)
    print('runs', N, 'J answers checked', tot, 'failing runs', bad)
