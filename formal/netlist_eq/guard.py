#!/usr/bin/env python3
"""Guard the hardened netlist's one-hot state registers for the equivalence check.

Synthesis re-encoded four small state machines of the RTL as one-hot registers
(Yosys's fsm pass, "auto" encoding). In the RTL they are binary; the codes the
RTL never reaches (st == 3, and so on) and the one-hot codes the netlist never
reaches (no bit or two bits set) are where the two designs may differ, and a
sequential proof has to rule those states out before it can pair the registers.

This script writes a copy of the netlist in which every reader of such a
register sees a guarded value: the register itself if exactly one bit is set,
otherwise the code the register holds after reset. On a valid one-hot code the
guard is the identity, so the guarded netlist behaves exactly like the netlist
in every state where these registers are one-hot. run.sh proves separately, on
the netlist itself (unguarded), that they are one-hot in every state reachable
after reset; together the two proofs say the netlist equals the RTL.

    guard.py <netlist.v> <guarded.v>          write the guarded copy
    guard.py --check <netlist.v> <out.v>      write a copy with one more output,
                                              nleq_bad: 1 when any of the registers
                                              is not one-hot (nothing else changed)
    guard.py --check-control <netlist.v> <out.v>
                                              the same with a WRONG grouping
                                              (engine 0's run state read with
                                              engine 1's 'running'): run.sh's
                                              control, it must not be provable
    guard.py --list                           print the guarded registers

The registers are named by the netlist's own flip-flop outputs. Engine 0's RUN
bit carries the name u_snap.arm: the snapshot's 'arm' input is engine 0's
'running', and the flip-flop kept the name of that port.
"""
import re
import sys

# (what it is, [one-hot flip-flop outputs], index of the bit that is set after reset)
FSMS = [
    ("UART receiver state (IDLE, BREAK, DATA, START, STOP)",
     [f"u_rx.state[{i}]" for i in range(5)], 0),
    ("snapshot capture stage (idle, 2, 1)",
     [f"u_sys.u_eng0.g_snap.u_snap.cap_stage[{i}]" for i in range(3)], 0),
    ("engine 0 run state (halted, checking, running)",
     ["u_sys.u_eng0.halted", "u_sys.u_eng0.checking", "u_sys.u_eng0.g_snap.u_snap.arm"], 0),
    ("engine 1 run state (halted, checking, running)",
     ["u_sys.u_eng1.halted", "u_sys.u_eng1.checking", "u_sys.u_eng1.running"], 0),
]


def esc(name):
    """A netlist net name as Verilog writes it (escaped identifier + space)."""
    return f"\\{name} "


def onehot(k, nets):
    """Declaration and assign of a wire that is 1 when exactly one of nets is 1."""
    valid = esc(f"nleq_guard{k}_onehot")
    w = len(nets).bit_length()
    total = " + ".join(f"{{{w - 1}'d0, {r}}}" for r in nets)
    return valid, f" wire {valid};", f" assign {valid} = (({total}) == {w}'d1);"


# the invariant's negative control: engine 0's halted / checking with engine 1's
# running are not one-hot (engine 1 can run while engine 0 is halted)
CONTROL = FSMS[:2] + [("WRONG GROUP: engine 0 halted / checking with engine 1 running",
                       ["u_sys.u_eng0.halted", "u_sys.u_eng0.checking", "u_sys.u_eng1.running"], 0)]


def guard(text, check=False, fsms=FSMS):
    flops = list(re.finditer(r"^\s*(sg13cmos5l_dfrbpq_\d)\s+(\S+)\s*\((.*?)\);", text, re.S | re.M))
    q_of = {}
    for m in flops:
        q = re.search(r"\.Q\(([^()]*?)\s*\)", m.group(3))
        q_of[q.group(1).strip()] = m
    edits = []  # (start, end, replacement) inside flip-flop instances
    decls, assigns, valids = [], [], []
    for k, (what, bits, reset) in enumerate(fsms):
        raws = []
        for b in bits:
            net = "\\" + b
            if net not in q_of:
                raise SystemExit(f"guard.py: no flip-flop drives {b} ({what}): the netlist changed")
            if check:  # the flip-flop outputs themselves
                raws.append(esc(b))
                continue
            m = q_of[net]
            body = m.group(0)
            new = body.replace(f".Q({esc(b)})", f".Q({esc(b + '__raw')})", 1)
            if new == body:
                raise SystemExit(f"guard.py: cannot rename the output of the flip-flop driving {b}")
            edits.append((m.start(), m.end(), new))
            raws.append(esc(b + "__raw"))
            decls.append(f" wire {esc(b + '__raw')};")
        valid, decl, assign = onehot(k, raws)
        valids.append(valid)
        decls.append(decl)
        assigns.append(f" // guard {k}: {what}")
        assigns.append(assign)
        if check:
            continue
        for i, (b, r) in enumerate(zip(bits, raws)):
            assigns.append(f" assign {esc(b)} = {valid} ? {r} : 1'b{1 if i == reset else 0};")
    if check:
        # one more output; the module header lists the ports by name
        hdr = text.index(");", text.index("module "))
        text = text[:hdr] + ",\n    nleq_bad" + text[hdr:]
        decls.insert(0, " output nleq_bad;")
        assigns.append(f" assign nleq_bad = ~({' & '.join(valids)});")
    out = []
    pos = 0
    for s, e, rep in sorted(edits):
        out.append(text[pos:s])
        out.append(rep)
        pos = e
    out.append(text[pos:])
    text = "".join(out)
    # declarations right after the module header (before any use), assigns at the end
    head = text.index(");", text.index("module ")) + 2
    end = text.rindex("endmodule")
    return (text[:head] + "\n" + "\n".join(decls) + text[head:end]
            + "\n".join(assigns) + "\n" + text[end:])


def main():
    args = sys.argv[1:]
    if args == ["--list"]:
        for what, bits, reset in FSMS:
            print(" ".join(bits))
        return
    mode = args[0] if args and args[0].startswith("--") else None
    if mode not in (None, "--check", "--check-control"):
        raise SystemExit(__doc__)
    if mode:
        args = args[1:]
    if len(args) != 2:
        raise SystemExit(__doc__)
    src, dst = args
    with open(src) as f:
        text = f.read()
    with open(dst, "w") as f:
        f.write(guard(text, check=mode is not None,
                      fsms=CONTROL if mode == "--check-control" else FSMS))


if __name__ == "__main__":
    main()
