# SPDX-License-Identifier: Apache-2.0
"""One HTML file out of demo/web: styles, scripts, fonts, the picture of the die, the chip (WebAssembly) and its programs,
all inside. It loads nothing from anywhere, so it also works from a folder or a USB stick."""

import base64
import gzip
import html as markup
import json
import re
import subprocess
import sys
from pathlib import Path


def b64(data, squeeze=True):
    return base64.b64encode(gzip.compress(data, 9, mtime=0) if squeeze else data).decode()


def revision(root):
    """The commit that last changed the Verilog the page runs. The page prints it, so it must be right."""
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    rtl = ["src", "fpga/rtl/sram_512x16_fpga.v"]
    if git("rev-parse", "--is-shallow-repository") != "false":
        sys.exit("the page names the revision of src/: build it in a full clone, not in a download or a shallow one")
    if git("status", "--porcelain", "--", *rtl):
        sys.exit("src/ has changes that are not committed: the page would call it unchanged")
    return git("log", "-1", "--format=%h", "--", "src")


def write(web, build, out):
    root = web.parent.parent
    subprocess.run(["node", str(web.parent / "tools/boot.mjs")], check=True)
    rev = revision(root)
    if b"/home/" in (build / "chip.wasm").read_bytes():
        sys.exit("build/chip.wasm names a folder of this computer: see -ffile-prefix-map in build.py")
    data = json.loads((build / "data.json").read_text())
    for s in data["scenarios"]:
        s["expect"] = {"counts": s["expect"]["counts"]}
    parts = {
        "CSS": (web / "style.css").read_text(),
        "APP": (web / "app.js").read_text(),
        "ENGINE": (web / "engine.js").read_text(),
        "WORKER": (web / "worker.js").read_text(),
        "WASM": b64((build / "chip.wasm").read_bytes()),
        "BOOT": b64((build / "boot.bin").read_bytes()),
        "DATA": b64(json.dumps(data, separators=(",", ":")).encode()),
        "DIE": b64((web / "die.json").read_bytes()),
        "DIEIMG": b64((web / "die.webp").read_bytes(), False),
        "SANS": b64((web / "fonts/archivo.woff2").read_bytes(), False),
        "MONO": b64((web / "fonts/martian-mono.woff2").read_bytes(), False),
        "RTL": rev,
        "LICENSES": markup.escape((web / "licenses.txt").read_text()),
    }
    html = (web / "index.html").read_text()
    for _ in range(2):  # (the style sheet names the fonts)
        html = re.sub(r"\{\{(\w+)\}\}", lambda m: parts[m[1]], html)
    out.write_text(html)
    print(f"{out}: {out.stat().st_size / 1e6:.2f} MB")
