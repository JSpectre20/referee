#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Builds the browser demo from this repository's own files.

    python3 demo/build.py native     build/chip.so: the chip for the tests (needs verilator, g++)
    python3 demo/build.py wasm       build/chip.wasm + chip.js: the chip for the page (needs verilator, em++)
    python3 demo/build.py data       build/data.json: programs, contracts, scenarios (needs native)
    python3 demo/build.py page       dist/referee-demo.html: everything in one file
    python3 demo/build.py            all four

The Verilog is src/*.v as it is. Only the two SRAM macros, which are layouts and not Verilog, are replaced by
fpga/rtl/sram_512x16_fpga.v, the behavioural model the FPGA build uses."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD, DIST = HERE / "build", HERE / "dist"
RTL = ["project", "uart_rx", "uart_tx", "host_port", "engine_sys", "engine", "edge_ts", "snapshot", "verdict", "pmem"]


def sh(*cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode:
        sys.exit(f"{' '.join(map(str, cmd))[:400]}\n{r.stdout[-3000:]}\n{r.stderr[-6000:]}")
    return r.stdout


def verilate():
    out = BUILD / "v"
    out.mkdir(parents=True, exist_ok=True)
    sh("verilator", "--cc", "--no-timing", "-O3", "--x-assign", "fast", "--x-initial", "fast", "--noassert", "-Wno-fatal", "-Wno-lint",
       "-DSYNTHESIS", "--output-split", "12000", "--top-module", "tt_um_shreyansh_referee", "--prefix", "Vchip", "--Mdir", out,
       *[ROOT / "src" / f"{n}.v" for n in RTL], ROOT / "fpga/rtl/sram_512x16_fpga.v")
    inc = Path(sh("verilator", "--getenv", "VERILATOR_ROOT").strip()) / "include"
    return sorted(out.glob("*.cpp")) + [HERE / "sim/chip.cpp", inc / "verilated.cpp", inc / "verilated_threads.cpp"], [
        "-std=c++17", "-DVL_IGNORE_UNKNOWN_ARCH", f"-I{out}", f"-I{inc}", f"-I{inc}/vltstd", f"-I{HERE / 'sim'}",
        f"-ffile-prefix-map={inc.parent}=verilator", f"-ffile-prefix-map={ROOT}=."]  # (no path of this computer in the page)


def compile_all(cxx, files, flags, where, jobs):
    where.mkdir(parents=True, exist_ok=True)
    objs = [where / (f.stem + ".o") for f in files]
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(lambda fo: sh(cxx, *flags, "-c", fo[0], "-o", fo[1]), zip(files, objs)))
    return objs


def native():
    files, flags = verilate()
    flags = flags + ["-O2", "-fPIC", "-fvisibility=hidden"]
    sh("g++", "-shared", "-o", BUILD / "chip.so", *compile_all("g++", files, flags, BUILD / "native", 4), "-lpthread")


def wasm():
    files, flags = verilate()
    opt = ["-O3", "-fno-exceptions"]
    objs = compile_all("em++", files, flags + opt, BUILD / "wasm", 4)
    sh("em++", *opt, "-o", BUILD / "chip.wasm", *objs, "--no-entry", "-sSTANDALONE_WASM", "-sINITIAL_MEMORY=64MB", "-sFILESYSTEM=0",
       "-sSTACK_SIZE=1MB")


def data():
    sys.path.insert(0, str(HERE / "tools"))
    import scenarios
    scenarios.write(BUILD / "data.json")


def page():
    sys.path.insert(0, str(HERE / "tools"))
    import pack
    DIST.mkdir(exist_ok=True)
    pack.write(HERE / "web", BUILD, DIST / "referee-demo.html")


if __name__ == "__main__":
    os.environ["PATH"] += os.pathsep + str(Path.home() / "oss-cad-suite/bin")
    BUILD.mkdir(exist_ok=True)
    for step in sys.argv[1:] or ["native", "wasm", "data", "page"]:
        {"native": native, "wasm": wasm, "data": data, "page": page}[step]()
        print(step, "done")
