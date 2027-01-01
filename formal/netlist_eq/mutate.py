#!/usr/bin/env python3
"""Planted faults for the netlist equivalence check (its negative controls).

Each mutant is the hardened netlist with ONE small change of the kind a broken
flow or a wrong edit could make. A mutant that passes means the check is broken.

    mutate.py <netlist.v> <outdir>     writes <outdir>/<name>.v and prints one line
                                       per mutant: '<kind> <name> <min_frame> <reason>'
                                       (reason: for 'structure', the words the
                                       structural check must report, '_' for ' ')

Kind 'logic': run.sh requires the equivalence proof to fail AND a bounded search
to find an input sequence that makes the netlist and the RTL differ, in cycle
<min_frame> or later (so a fault meant to show only after the state has moved
really does). Kind 'structure': the structural check of clocks and asynchronous
resets (clocks.py) must report it; the proof itself cannot see these, because
the conversion to AIGER gives every flip-flop the one implicit clock.

  pins_swap   the drivers of two output pins swapped (uo_out[4], the UART reply,
              and uio_oe[3]): a wiring fault at the pads
  gate_type   the NAND2 / NOR2 / INV nearest to engine 0's program-memory address
              bit 0 (in its combinational cone) becomes its complement (NAND2 -> AND2, NOR2 ->
              OR2, INV -> BUF): a logic fault in the engine's read-address logic,
              which is live right after reset (the output pins are constant until
              the host configures the chip, too late for a short search)
  sram_addr   engine 1's program-memory address bit 0 and its memory-enable pin
              swapped at the SRAM macro: a fault on the macro interface
  delayed     the NAND2 / NOR2 / INV nearest to the D input of the host port's
              read address bit 0 (h_raddr[0], a flip-flop that holds its value
              every cycle and feeds engine 0's program-memory address) becomes
              its complement, choosing a gate outside the address pin's
              combinational cone: a fault that can only show a cycle later,
              after the flip-flop has taken the value
  clock_pin   one flip-flop of engine 0's bounds storage clocked by ui_in[0]
              instead of the clock (structure)
  reset_pin   that flip-flop's asynchronous reset input wired to rst_n instead
              of its tie cell (structure)
"""
import os
import re
import sys


def once(text, old, new):
    if text.count(old) != 1:
        raise SystemExit(f"mutate.py: expected exactly one '{old[:60]}' (found {text.count(old)})")
    return text.replace(old, new)


def cells(text):
    out = []
    for m in re.finditer(r"^\s*(sg13cmos5l_\w+|RM_\w+)\s+(\S+)\s*\((.*?)\);", text, re.S | re.M):
        pins = dict((p, n.strip()) for p, n in re.findall(r"\.(\w+)\(([^()]*?)\s*\)", m.group(3)))
        out.append((m, pins))
    return out


def driver_of(cs, net):
    for m, pins in cs:
        for p in ("X", "Y", "Q", "L_HI", "L_LO"):
            if pins.get(p) == net:
                return m, pins
    return None


def pins_swap(text, cs):
    a = driver_of(cs, "uo_out[4]")
    b = driver_of(cs, "uio_oe[3]")
    if not a or not b or "buf" not in a[0].group(1) or "buf" not in b[0].group(1):
        raise SystemExit("mutate.py: uo_out[4] / uio_oe[3] are not driven by buffers")
    ia, ib = a[1]["A"], b[1]["A"]
    ta = a[0].group(0).replace(f".A({ia}", f".A({ib}", 1)
    tb = b[0].group(0).replace(f".A({ib}", f".A({ia}", 1)
    text = once(text, a[0].group(0), ta)
    return once(text, b[0].group(0), tb)


COMPLEMENT = {
    "sg13cmos5l_nand2_1": "sg13cmos5l_and2_1",
    "sg13cmos5l_nor2_1": "sg13cmos5l_or2_1",
    "sg13cmos5l_inv_1": "sg13cmos5l_buf_1",
}


def gate_type(text, cs):
    i = text.index("RM_IHPSG13_1P_512x16_c2_bm_bist \\u_sys.u_eng0.u_pmem.u_sram ")
    blk = text[i:text.index(");", i)]
    adr = re.search(r"\.A_ADDR\(\{(.*?)\}\)", blk, re.S)
    net = adr.group(1).split(",")[-1].strip()  # bit 0 (the list is MSB first)
    drv = {}
    for m, pins in cs:
        for p in ("X", "Y"):
            if p in pins:
                drv[pins[p]] = (m, pins)
    queue, seen = [net], set()  # breadth-first through the combinational cone
    while queue:
        net = queue.pop(0)
        if net in seen or net not in drv:
            continue
        seen.add(net)
        m, pins = drv[net]
        typ = m.group(1)
        if typ in COMPLEMENT:
            new = m.group(0).replace(typ, COMPLEMENT[typ], 1).replace(".Y(", ".X(", 1)
            return once(text, m.group(0), new)
        queue += [v for k, v in pins.items() if k not in ("X", "Y")]
    raise SystemExit("mutate.py: no NAND2 / NOR2 / INV in the cone of engine 0's SRAM address bit 0")


def comb_drivers(cs):
    drv = {}
    for m, pins in cs:
        for p in ("X", "Y"):
            if p in pins:
                drv[pins[p]] = (m, pins)
    return drv


def flops_by_q(cs):
    return {pins["Q"]: (m, pins) for m, pins in cs if "dfrbpq" in m.group(1)}


def eng0_addr0(text):
    i = text.index("RM_IHPSG13_1P_512x16_c2_bm_bist \\u_sys.u_eng0.u_pmem.u_sram ")
    blk = text[i:text.index(");", i)]
    adr = re.search(r"\.A_ADDR\(\{(.*?)\}\)", blk, re.S)
    return adr.group(1).split(",")[-1].strip()


def delayed(text, cs):
    drv, ffs = comb_drivers(cs), flops_by_q(cs)
    # the address pin's combinational cone (the gate must be outside it)
    cone, edge, queue = set(), [], [eng0_addr0(text)]
    while queue:
        n = queue.pop(0)
        if n in cone:
            continue
        cone.add(n)
        if n in ffs:
            edge.append(n)
        elif n in drv:
            queue += [v for k, v in drv[n][1].items() if k not in ("X", "Y")]
    q = "\\h_raddr[0]"
    if q not in edge:
        raise SystemExit("mutate.py: the host port's h_raddr[0] does not feed engine 0's SRAM address bit 0")
    queue, seen = [ffs[q][1]["D"]], set()
    while queue:
        n = queue.pop(0)
        if n in seen or n in cone or n not in drv:
            continue
        seen.add(n)
        m, pins = drv[n]
        if m.group(1) in COMPLEMENT:
            new = m.group(0).replace(m.group(1), COMPLEMENT[m.group(1)], 1).replace(".Y(", ".X(", 1)
            return once(text, m.group(0), new)
        queue += [v for k, v in pins.items() if k not in ("X", "Y")]
    raise SystemExit("mutate.py: no gate in front of h_raddr[0]")


def storage_flop(cs):
    for m, pins in cs:
        if "dfrbpq" in m.group(1) and pins["Q"].startswith("\\u_sys.u_eng0.bnd"):
            return m, pins
    raise SystemExit("mutate.py: no flip-flop of engine 0's bounds storage")


def clock_pin(text, cs):
    m, pins = storage_flop(cs)
    return once(text, m.group(0), m.group(0).replace(f".CLK({pins['CLK']}", ".CLK(ui_in[0]", 1))


def reset_pin(text, cs):
    m, pins = storage_flop(cs)
    return once(text, m.group(0), m.group(0).replace(f".RESET_B({pins['RESET_B']}", ".RESET_B(rst_n", 1))


def sram_addr(text, cs):
    i = text.index("RM_IHPSG13_1P_512x16_c2_bm_bist \\u_sys.u_eng1.u_pmem.u_sram ")
    j = text.index(");", i)
    blk = text[i:j]
    men = re.search(r"\.A_MEN\(([^()]*?)\)", blk)
    adr = re.search(r"\.A_ADDR\(\{(.*?)\}\)", blk, re.S)
    if not men or not adr or men.end(1) > adr.start(1):
        raise SystemExit("mutate.py: engine 1's SRAM pins are not where expected")
    bits = [b.strip() for b in adr.group(1).split(",")]
    a0, en = bits[-1], men.group(1).strip()  # {MSB, ..., LSB}
    bits[-1] = en
    new = blk[:men.start(1)] + a0 + blk[men.end(1):adr.start(1)] + ",\n    ".join(bits) + blk[adr.end(1):]
    return text[:i] + new + text[j:]


# (kind, name, function, earliest cycle the difference may show, what the
# structural check must report)
MUTANTS = [
    ("logic", "pins_swap", pins_swap, 0, "-"),
    ("logic", "gate_type", gate_type, 0, "-"),
    ("logic", "sram_addr", sram_addr, 0, "-"),
    ("logic", "delayed", delayed, 1, "-"),
    ("structure", "clock_pin", clock_pin, 0, "clocked_by"),
    ("structure", "reset_pin", reset_pin, 0, "asynchronous_reset/set_is"),
]


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    src, outdir = sys.argv[1], sys.argv[2]
    with open(src) as f:
        text = f.read()
    cs = cells(text)
    os.makedirs(outdir, exist_ok=True)
    for kind, name, fn, frame, reason in MUTANTS:
        mutant = fn(text, cs)
        assert mutant != text
        with open(os.path.join(outdir, name + ".v"), "w") as f:
            f.write(mutant)
        print(kind, name, frame, reason)


if __name__ == "__main__":
    main()
