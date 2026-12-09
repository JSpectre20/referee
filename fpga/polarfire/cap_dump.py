#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Talk to the PolarFire build's capture core (fpga/rtl/cap_core.v) and convert its dump.

The capture shares the board's USB-UART with the chip: DIP1 on = the capture, DIP1 off = the
chip. Flip DIP1 only while nothing is being sent.

    python3 fpga/polarfire/cap_dump.py --port COM5 arm            # record from now on
    python3 fpga/polarfire/cap_dump.py --port COM5 arm --on-scl-fall
    python3 fpga/polarfire/cap_dump.py --port COM5 status
    python3 fpga/polarfire/cap_dump.py --port COM5 stop
    python3 fpga/polarfire/cap_dump.py --port COM5 dump RUN_DIR   # writes RUN_DIR/cap.txt and ila.csv
    python3 fpga/polarfire/cap_dump.py convert cap.txt ila.csv     # no board: just the conversion

ila.csv has the layout of a Vivado ILA export (fpga/sim/ila_model.v writes the same), with the
same probe names as the Zynq build, so tools/ila_check.py checks a PolarFire run exactly as a
ZedBoard run. The capture's dump format is in the header of fpga/rtl/cap_core.v.
"""

import argparse
import sys
import time
from pathlib import Path

# probe bit layout of pf_top's capture (the same as fpga/rtl/fpga_top.v's ILA)
FIELDS = [  # (CSV column, low bit, width, radix)
    ("ila_scl", 0, 1, "BINARY"),
    ("ila_sda", 1, 1, "BINARY"),
    ("ila_scl_chip", 2, 1, "BINARY"),
    ("ila_sda_chip", 3, 1, "BINARY"),
    ("ila_uart_rx", 4, 1, "BINARY"),
    ("ila_uo_out[7:0]", 5, 8, "HEX"),
    ("ila_uio_in[7:0]", 13, 8, "HEX"),
    ("ila_uio_oe[7:0]", 21, 8, "HEX"),
    ("ila_rst_n", 29, 1, "BINARY"),
    ("ila_mark", 30, 1, "BINARY"),
]


class DumpError(Exception):
    pass


def parse_dump(text):
    """cap_core dump text -> (header dict, [(ts, probes)])."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    try:
        start = next(i for i, ln in enumerate(lines) if ln.startswith("CAP "))
    except StopIteration:
        raise DumpError("no 'CAP' header line in the dump") from None
    h = lines[start].split()
    if len(h) != 6:
        raise DumpError(f"bad header {lines[start]!r}")
    hdr = {"clk_hz": int(h[1], 16), "w": int(h[2], 16), "tsw": int(h[3], 16), "count": int(h[4], 16),
           "flags": int(h[5], 16)}
    rows = []
    for ln in lines[start + 1:]:
        if ln == "END":
            break
        t, pr = ln.split()
        rows.append((int(t, 16), int(pr, 16)))
    else:
        raise DumpError("the dump has no END line (cut off?)")
    if len(rows) != hdr["count"]:
        raise DumpError(f"the header says {hdr['count']} entries, the dump has {len(rows)}")
    if any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
        raise DumpError("timestamps are not strictly increasing")
    if hdr["flags"] & 2:
        raise DumpError("the capture was still waiting for its trigger: nothing was recorded")
    return hdr, rows


def to_csv(rows, out):
    """Write the Vivado-ILA-style CSV tools/ila_check.py reads. TRIGGER marks the first SCL fall."""
    names = ["Sample in Buffer", "Sample in Window", "TRIGGER"] + [f[0] for f in FIELDS] + ["ila_chg", "ila_ts[39:0]"]
    radix = ["Radix - UNSIGNED", "UNSIGNED", "UNSIGNED"] + [f[3] for f in FIELDS] + ["BINARY", "HEX"]
    lines = [",".join(names), ",".join(radix)]
    triggered, last_scl = False, None
    for n, (ts, pr) in enumerate(rows):
        scl = pr & 1
        trig = int(not triggered and last_scl == 1 and scl == 0)
        triggered = triggered or bool(trig)
        last_scl = scl
        vals = []
        for _, lo, w, rad in FIELDS:
            v = (pr >> lo) & ((1 << w) - 1)
            vals.append(format(v, "b") if rad == "BINARY" else format(v, "x"))
        lines.append(",".join([str(n), str(n), str(trig)] + vals + ["1", format(ts, "x")]))
    Path(out).write_text("\n".join(lines) + "\n")


def convert(src, dst):
    hdr, rows = parse_dump(Path(src).read_text())
    to_csv(rows, dst)
    full = " (buffer full: the capture stopped early)" if hdr["flags"] & 1 else ""
    print(f"{len(rows)} samples at {hdr['clk_hz'] / 1e6:g} MHz -> {dst}{full}")
    return hdr


def open_port(port, baud):
    try:
        import serial  # pyserial
    except ImportError:
        sys.exit("pip install pyserial")
    return serial.Serial(port, baud, timeout=0.5)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", help="the board's USB-UART (interface D of the FTDI), e.g. COM5 or /dev/ttyUSB3")
    ap.add_argument("--baud", type=int, default=115200)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("arm")
    a.add_argument("--on-scl-fall", action="store_true", help="start at the first SCL fall (else at once)")
    sub.add_parser("stop")
    sub.add_parser("status")
    d = sub.add_parser("dump")
    d.add_argument("run_dir")
    c = sub.add_parser("convert")
    c.add_argument("src")
    c.add_argument("dst")
    args = ap.parse_args(argv)

    if args.cmd == "convert":
        convert(args.src, args.dst)
        return 0
    if not args.port:
        ap.error("--port is required (DIP1 on: the USB-UART talks to the capture)")
    with open_port(args.port, args.baud) as ser:
        ser.reset_input_buffer()
        if args.cmd == "arm":
            ser.write(b"f" if args.on_scl_fall else b"a")
            print("armed" + (" (waiting for SCL to fall)" if args.on_scl_fall else ""))
        elif args.cmd == "stop":
            ser.write(b"x")
            print("stopped")
        elif args.cmd == "status":
            ser.write(b"?")
            line = ser.readline().decode(errors="replace").strip()
            if not line.startswith("S "):
                print(f"no answer ({line!r}): is DIP1 on, the port right, the bitstream loaded?")
                return 1
            state = ["idle", "waiting for SCL to fall", "recording", "dumping"][int(line.split()[1])]
            print(f"{state}, {int(line.split()[2], 16)} samples stored")
        elif args.cmd == "dump":
            out = Path(args.run_dir)
            out.mkdir(parents=True, exist_ok=True)
            ser.write(b"d")
            buf, t0 = bytearray(), time.time()
            while b"\nEND\n" not in buf:
                chunk = ser.read(4096)
                if chunk:
                    buf += chunk
                    t0 = time.time()
                elif time.time() - t0 > 3:
                    break
            (out / "cap.txt").write_bytes(bytes(buf))
            try:
                convert(out / "cap.txt", out / "ila.csv")
            except DumpError as e:
                print(f"dump failed: {e} (raw text in {out / 'cap.txt'})")
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
