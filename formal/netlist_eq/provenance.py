#!/usr/bin/env python3
"""The frozen inputs of a hardening artifact are this checkout's, file by file.

    provenance.py <repo root> <unzipped tt_submission artifact> [--plant F | --extra F] [--json OUT]

Every file git tracks under src/, and info.yaml, must be in the artifact with
the same bytes. The artifact may hold only these files under src/, plus the two
that Tiny Tapeout's flow writes there itself (GENERATED below). The result is
one line per file: SHA-256, then 'same', 'DIFFERS' or 'MISSING'. Unexpected
extra files (and any symlinked directory) are listed too. --json OUT also
writes {"inputs": {file: sha256}, "generated": {file: sha256}} when every
input matches.

The controls, which from_run.sh uses to show that the comparison can fail:
    --plant F   change one byte of F's checkout content (in memory only),
                then compare: F must be reported as DIFFERS
    --extra F   pretend the artifact also holds F: it must be reported
Exit: 0 when everything matches, 1 on any difference, 2 on an error.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

GENERATED = {"src/config_merged.json", "src/user_config.json"}  # written by the flow, not inputs


class Usage(Exception):
    pass


def tracked(root):
    out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--", "src", "info.yaml"],
                         capture_output=True, check=True).stdout
    names = sorted(n for n in out.decode().split("\0") if n)
    if "info.yaml" not in names or not any(n.startswith("src/") for n in names):
        raise RuntimeError("no tracked src/ or info.yaml in " + root)
    return names


def artifact_files(art):
    found = set()
    for d, dirs, files in os.walk(os.path.join(art, "src")):
        # os.walk does not descend into a symlinked directory: list it, so nothing hides behind it
        for f in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            found.add(os.path.relpath(os.path.join(d, f), art).replace(os.sep, "/"))
    if os.path.lexists(os.path.join(art, "info.yaml")):
        found.add("info.yaml")
    return found


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main(argv):
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("root")
    ap.add_argument("art")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--plant")
    g.add_argument("--extra")
    ap.add_argument("--json")
    try:
        a = ap.parse_args(argv[1:])
    except SystemExit:
        raise Usage("usage: " + __doc__.strip().splitlines()[2].strip())
    names = tracked(a.root)
    if a.plant is not None and a.plant not in names:
        raise RuntimeError(f"--plant {a.plant}: not a tracked input")
    if a.extra is not None and (a.extra in names or a.extra in GENERATED):
        raise RuntimeError(f"--extra {a.extra}: must not be an input or a generated file")
    have = artifact_files(a.art)
    if a.extra is not None:
        have.add(a.extra)
    bad, inputs = 0, {}
    for n in names:
        data = open(os.path.join(a.root, n), "rb").read()
        if n == a.plant:
            data = data[:-1] + bytes([data[-1] ^ 1]) if data else b"x"
        h = sha(data)
        if n not in have:
            state = "MISSING"
        else:
            state = "same" if open(os.path.join(a.art, n), "rb").read() == data else "DIFFERS"
        bad += state != "same"
        inputs[n] = h
        print(f"{h}  {state:7}  {n}")
    for n in sorted(have - set(names) - GENERATED):
        print(f"{'-' * 64}  EXTRA    {n}")
        bad += 1
    print(f"{len(names)} inputs, {bad} problems")
    if a.json and not bad:
        gen = {n: sha(open(os.path.join(a.art, n), "rb").read()) for n in sorted(GENERATED & have)}
        with open(a.json, "w") as f:
            json.dump({"inputs": inputs, "generated": gen}, f, indent=2)
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Usage as e:
        print(e)
        sys.exit(2)
    except Exception as e:  # any failure of the check itself is an error, never a pass or a caught difference
        print(f"provenance.py: error: {e}")
        sys.exit(2)
