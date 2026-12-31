#!/usr/bin/env python3
"""The frozen inputs of a hardening artifact are this checkout's, file by file.

    provenance.py <repo root> <unzipped tt_submission artifact> [--plant F | --extra F]

Every file git tracks under src/, and info.yaml, must be in the artifact with
the same bytes. The artifact may hold only these files under src/, plus the two
that Tiny Tapeout's flow writes there itself (GENERATED below). The result is
one line per file: SHA-256, then 'same', 'DIFFERS' or 'MISSING'. Unexpected
extra files are listed too.

The controls, which run.sh-style callers use to show that the comparison can
fail:
    --plant F   change one byte of F's checkout content (in memory only),
                then compare: F must be reported as DIFFERS
    --extra F   pretend the artifact also holds F: it must be reported
Exit: 0 when everything matches, 1 on any difference, 2 on an error.
"""
import hashlib
import os
import subprocess
import sys

GENERATED = {"src/config_merged.json", "src/user_config.json"}  # written by the flow, not inputs


def tracked(root):
    out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--", "src", "info.yaml"],
                         capture_output=True, check=True).stdout
    names = sorted(n for n in out.decode().split("\0") if n)
    if "info.yaml" not in names or not any(n.startswith("src/") for n in names):
        raise RuntimeError("no tracked src/ or info.yaml in " + root)
    return names


def artifact_files(art):
    found = set()
    for top in ("src",):
        for d, _, files in os.walk(os.path.join(art, top)):
            for f in files:
                found.add(os.path.relpath(os.path.join(d, f), art).replace(os.sep, "/"))
    if os.path.isfile(os.path.join(art, "info.yaml")):
        found.add("info.yaml")
    return found


def main(argv):
    if len(argv) not in (3, 5) or (len(argv) == 5 and argv[3] not in ("--plant", "--extra")):
        print(__doc__.strip().splitlines()[2].strip())
        return 2
    root, art = argv[1], argv[2]
    plant = argv[4] if len(argv) == 5 and argv[3] == "--plant" else None
    extra = argv[4] if len(argv) == 5 and argv[3] == "--extra" else None
    names = tracked(root)
    if plant is not None and plant not in names:
        raise RuntimeError(f"--plant {plant}: not a tracked input")
    if extra is not None and (extra in names or extra in GENERATED):
        raise RuntimeError(f"--extra {extra}: must not be an input or a generated file")
    have = artifact_files(art)
    if extra is not None:
        have.add(extra)
    bad = 0
    for n in names:
        data = open(os.path.join(root, n), "rb").read()
        if n == plant:
            data = data[:-1] + bytes([data[-1] ^ 1]) if data else b"x"
        h = hashlib.sha256(data).hexdigest()
        if n not in have:
            state = "MISSING"
        else:
            state = "same" if open(os.path.join(art, n), "rb").read() == data else "DIFFERS"
        bad += state != "same"
        print(f"{h}  {state:7}  {n}")
    for n in sorted(have - set(names) - GENERATED):
        print(f"{'-' * 64}  EXTRA    {n}")
        bad += 1
    print(f"{len(names)} inputs, {bad} problems")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as e:  # any failure of the check itself is an error, never a pass or a caught difference
        print(f"provenance.py: error: {e}")
        sys.exit(2)
