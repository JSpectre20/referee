#!/usr/bin/env python3
"""Planted faults for the netlist equivalence check (its negative controls).

Each mutant is the hardened netlist with ONE small change of the kind a broken
flow or a wrong edit could make. run.sh requires the equivalence proof to fail on
every one of them AND a bounded search to find an input sequence that makes the
netlist and the RTL differ; a mutant that passes means the check is broken.

    mutate.py <netlist.v> <outdir>     writes <outdir>/<name>.v, prints the names

  pins_swap   the drivers of two output pins swapped (uo_out[4], the UART reply,
              and uio_oe[3]): a wiring fault at the pads
  gate_type   the NAND2 / NOR2 / INV nearest to engine 0's program-memory address
              bit 0 (in its combinational cone) becomes its complement (NAND2 -> AND2, NOR2 ->
              OR2, INV -> BUF): a logic fault in the engine's read-address logic,
              which is live right after reset (the output pins are constant until
              the host configures the chip, too late for a short search)
  sram_addr   engine 1's program-memory address bit 0 and its memory-enable pin
              swapped at the SRAM macro: a fault on the macro interface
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


MUTANTS = [("pins_swap", pins_swap), ("gate_type", gate_type), ("sram_addr", sram_addr)]


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    src, outdir = sys.argv[1], sys.argv[2]
    with open(src) as f:
        text = f.read()
    cs = cells(text)
    os.makedirs(outdir, exist_ok=True)
    for name, fn in MUTANTS:
        mutant = fn(text, cs)
        assert mutant != text
        with open(os.path.join(outdir, name + ".v"), "w") as f:
            f.write(mutant)
        print(name)


if __name__ == "__main__":
    main()
