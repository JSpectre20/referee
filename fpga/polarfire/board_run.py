#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A guided evidence run on the PolarFire board: load, capture, traffic, dump, check.

    python fpga/polarfire/board_run.py --port COM13 --experiment eeprom fpga/runs/2026-12-20_pf_eeprom --pullups "4.7 kohm to 3.3 V"

It does fpga/polarfire/README.md steps 5 and 6 in one go, in the order that protects the
capture's short recording window (8192 entries; an idle bus alone fills them in about 9 s):

  1. (DIP1 off) identify the chip, load the Referee and the Player (load2 --fresh --run: the counts
     and replies the program before left in the chip are printed into session.txt and cleared, its
     queued commands discarded, so no reset is needed between runs), record the Referee's image
     CRC load2 prints, empty the verdict queue, clear the stats.
  2. (DIP1 on) arm the capture on the first SCL fall: nothing is stored until the traffic starts,
     however long DIP1 takes to flip.
  3. (DIP1 off) the traffic at once, then drain, stats and status into verdicts.txt.
  4. (DIP1 on) capture status, stop, dump into the run folder (cap.txt, ila.csv).
  5. run.json (firmware, the image CRC load2 printed, clocks, skew from ila_info.txt, the SHA-256
     of build.tcl's programming job, the whole I2C write), then tools/ila_check.py --strict, which
     also decodes that write from the pads (every byte, ACK and the STOP). It must say PASSED.

The script stops at the first thing that makes the run unusable as evidence: no chip answer, a
chip older than the freeze RTL (load2 cannot read its four missed-edge flags, e.g. the 19
December bitstream: both engines are halted again before any bus traffic), a refused RUN, a sticky verdict
overflow (records were lost), a capture that never triggered or dumped badly. Everything it sent and received is kept in the run folder's session.txt; a
refused run's folder is kept too, with the capture of the attempt if it was armed (failed
attempts are part of the record). --referee takes another Referee program (the CAN'T TELL /
VIOLATION demo in fpga/polarfire/demo/); its `.bound 0` limit goes into run.json. DIP1 is flipped by
hand when the script asks (Enter to go on); nothing is sent while it waits.
"""

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "tools" / "referee_host.py"
CAP = ROOT / "fpga" / "polarfire" / "cap_dump.py"
CHECK = ROOT / "tools" / "ila_check.py"
INFO = ROOT / "fpga" / "polarfire" / "build" / "ila_info.txt"
JOB = ROOT / "fpga" / "polarfire" / "build" / "referee_pf.job"  # build.tcl's FlashPro Express job, exported by the build

REFEREE_FW = "firmware/engine/i2c_setup_referee_raw.s"
PLAYER_FW = "firmware/engine/i2c_controller.s"
# load2 --fresh prints the Referee's four missed-edge flags ("missed flags 0000"): only a chip with the freeze RTL
# can read them. Anything else (no such line, "unknown", any other words) is taken as an older chip.
MISSED_FLAGS = re.compile(r"\bmissed flags ([01]{4})\b")

# The four board experiments (fpga/polarfire/README.md step 6). "eeprom" is an interoperability
# run against a real 24C02 at the I2C Fast-mode limit tSU;DAT >= 100 ns: the address must be
# ACKed. The three "limit" runs send identical traffic to 0x40, where nothing answers (NACK
# expected), and differ only in the Referee's limit: they demonstrate the chip's three answers
# on one waveform with a programmable threshold; 1320 ns and 1500 ns are not I2C requirements,
# so their CAN'T TELL / VIOLATION verdicts are not I2C specification violations.
EXPERIMENTS = {
    "eeprom": dict(referee=REFEREE_FW, write=["50", "10", "a5", "3c"], ack=True, expect="pass",
                   claim="interoperability: a real I2C target (24C02 at 0x50) ACKs; every SCL rise "
                         "judged against the Fast-mode limit tSU;DAT >= 100 ns (an I2C specification limit)"),
    "limit100": dict(referee=REFEREE_FW, write=["40", "00", "00"], ack=False, expect="pass",
                     claim="programmable-threshold demonstration, reference point: limit 100 ns (the Fast-mode "
                           "value) on traffic to 0x40, where nothing answers"),
    "limit1320": dict(referee="fpga/polarfire/demo/tsu_1320ns_raw.s", write=["40", "00", "00"], ack=False,
                      expect="cant_tell",
                      claim="programmable-threshold demonstration: limit 1320 ns, near the bus's ~1.32 us data "
                            "setup; not an I2C requirement, so CAN'T TELL here is not an I2C violation"),
    "limit1500": dict(referee="fpga/polarfire/demo/tsu_1500ns_raw.s", write=["40", "00", "00"], ack=False,
                      expect="violation",
                      claim="programmable-threshold demonstration: limit 1500 ns, above the bus's ~1.32 us data "
                            "setup; not an I2C requirement, so VIOLATION here is not an I2C violation"),
}


class RunError(Exception):
    pass


class Session:
    def __init__(self, run_dir, port):
        self.dir, self.port = run_dir, port
        self.log = open(run_dir / "session.txt", "a", encoding="utf-8")

    def note(self, text):
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3]
        self.log.write(f"[{stamp}] {text}\n")
        self.log.flush()
        print(text)

    def call(self, script, *args):
        cmd = [sys.executable, str(script), *args]
        self.note("$ " + " ".join([Path(script).name, *args]))
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
        out = (r.stdout + r.stderr).strip()
        for line in out.splitlines():
            self.note("  " + line)
        if r.returncode != 0:
            raise RunError(f"{Path(script).name} {' '.join(args)} failed: {out.splitlines()[-1] if out else r.returncode}")
        return r.stdout

    def host(self, *args):
        return self.call(HOST, "--port", self.port, *args)

    def cap(self, *args):
        return self.call(CAP, "--port", self.port, *args)

    def ask(self, what):
        self.note(f">>> {what}, then press Enter")
        input()
        self.note("    (Enter)")


def referee_bound_ns(path):
    """The `.bound 0, min, <n>ns` line of a Referee program (the rule run.json describes)."""
    for line in Path(path).read_text().splitlines():
        m = re.match(r"\s*\.bound\s+0\s*,\s*min\s*,\s*([0-9.]+)\s*ns\b", line)
        if m:
            return float(m.group(1))
    raise ValueError("no '.bound 0, min, <n>ns' line (this script checks the min rule of slot 0)")


def shown(path):
    """A path as the run's notes show it: from the repository root when it is inside it."""
    try:
        return Path(path).relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def job_identity(s):
    """The build's identity for run.json: the SHA-256 and time of the FlashPro Express job build.tcl exported in
    this checkout. It names what the board holds only if the board was programmed from this build (with that job
    or with program.tcl on the same project; fpga/polarfire/README.md, step 3)."""
    if not JOB.exists():
        s.note(f"note: {shown(JOB)} not found: run.json records no bitstream identity")
        return {"bitstream_file": None, "bitstream_sha256": None}
    digest = hashlib.sha256(JOB.read_bytes()).hexdigest()
    when = datetime.fromtimestamp(JOB.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M")
    s.note(f"bitstream {shown(JOB)}: sha256 {digest} (written {when} UTC)")
    return {"bitstream_file": shown(JOB), "bitstream_sha256": digest,
            "bitstream_written_utc": when}


def status_dict(text):
    m = re.search(r"\{.*\}", text)
    if not m:
        raise RunError(f"no status in {text!r}")
    return ast.literal_eval(m.group(0))  # the host prints a plain dict


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run_dir", help="new folder for this run, e.g. fpga/runs/2026-12-20_polarfire_i2c")
    ap.add_argument("--port", required=True, help="the board's fabric UART (FTDI interface D), e.g. COM13")
    ap.add_argument("--pullups", required=True, help='the pull-up network as wired, e.g. "4.7 kohm to 3.3 V"')
    ap.add_argument("--experiment", required=True, choices=sorted(EXPERIMENTS),
                    help="eeprom (ACK at 0x50, 100 ns), then limit100 / limit1320 / limit1500 (the same traffic "
                         "to 0x40, NACK expected, three limits)")
    ap.add_argument("--device", default="none", help='the I2C device on the bus, e.g. "24C02 at 0x50"')
    ap.add_argument("--note", default="", help="anything else about the set-up, kept in run.json")
    a = ap.parse_args(argv)
    x = EXPERIMENTS[a.experiment]
    a.referee, a.write = x["referee"], x["write"]
    try:
        bound_ns = referee_bound_ns(ROOT / a.referee)
    except (OSError, ValueError) as e:
        sys.exit(f"--referee {a.referee}: {e}")

    run_dir = Path(a.run_dir).resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        sys.exit(f"{run_dir} is not empty: every run gets a new folder")
    run_dir.mkdir(parents=True, exist_ok=True)
    s = Session(run_dir, a.port)
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                               text=True, cwd=ROOT).stdout.strip()
    except OSError:  # no git on PATH
        rev, dirty = "", ""
    s.note(f"board run {run_dir.name}, repository {rev or '?'}{' (modified)' if dirty else ''}, port {a.port}")
    s.note(f"experiment {a.experiment}: {x['claim']}")
    s.note(f"pull-ups: {a.pullups}; device: {a.device}; Referee {a.referee} (bound 0: min {bound_ns:g} ns); "
           f"traffic i2c-write {' '.join(a.write)}, {'ACK' if x['ack'] else 'NACK'} expected")
    armed = False
    crc, bus = None, None
    try:
        # 1. the chip: load and run both engines, record the image identity
        s.ask("DIP1 OFF (the PC talks to the chip)")
        if "Referee" not in s.host("id"):
            raise RunError("the chip did not answer 'Referee' (DIP1 off? the right port? the Referee bitstream?)")
        # --fresh: the IN / OUT queues and the counts survive HALT, a load and RUN; without it a
        # command left by a stopped run would go out as this run's first bus traffic
        out = s.host("load2", a.referee, PLAYER_FW, "--pin1", "2:od,3:od", "--fresh", "--run")
        if not MISSED_FLAGS.search(out):
            # load2 has started both engines; stop them (nothing has gone out on the bus yet)
            for engine in ("1", "0"):
                try:
                    s.host("--engine", engine, "halt")
                except (RunError, OSError) as e2:
                    s.note(f"(engine {engine} could not be halted: {e2})")
            raise RunError("load2 did not read the four missed-edge flags: this bitstream's chip is older than the "
                           "freeze RTL (e.g. the 19 December build). Both engines halted (HALT keeps the pins' "
                           "levels: the idle Player leaves both lines released), nothing sent on the bus. "
                           "Build and program this checkout first (fpga/polarfire/README.md, steps 2-3)")
        m = re.search(r"image crc16 referee ([0-9a-f]{4})", out)
        if not m or "running" not in out:
            raise RunError("load2 did not report the Referee's image CRC and a running chip")
        crc = m.group(1)
        # --fresh cleared the chip before RUN; the record must also start with nothing judged since
        s.host("drain")
        st = status_dict(s.host("status"))
        if not st.get("running"):
            raise RunError(f"the Referee is not running: {st}")
        s.host("stats-clear", "0")

        # 2. the capture, armed on the first SCL fall
        s.ask("DIP1 ON (the PC talks to the capture)")
        s.cap("arm", "--on-scl-fall")
        armed = True
        if "waiting for SCL" not in s.cap("status"):
            raise RunError("the capture is not waiting for SCL to fall (DIP1 on? the Referee bitstream?)")

        # 3. the traffic at once, then the chip's side of the record
        s.ask("DIP1 OFF")
        t0 = time.time()
        bus = s.host("--engine", "1", "i2c-write", *a.write).strip()
        verdicts = [s.host("drain"), s.host("stats", "0"), s.host("status")]
        s.note(f"traffic and read-out took {time.time() - t0:.2f} s")
        (run_dir / "verdicts.txt").write_text("".join(verdicts))
        st = status_dict(verdicts[2])
        acked = bus.splitlines()[-1].strip() == "ACK" if bus else False
        nacked_addr = bool(re.search(r"NACK after 0 bytes", bus))
        if x["ack"] and not acked:
            raise RunError(f"the EEPROM did not ACK the whole write ({bus!r}): check its wiring, power, A0-A2 to "
                           f"GND and the pull-ups before the interoperability run counts")
        if not x["ack"] and not nacked_addr:
            raise RunError(f"0x40 was expected to NACK its address, the host saw {bus!r}: something answers at 0x40")
        if st.get("verdict_ovf"):
            raise RunError("VERDICT_OVF is set: verdict records were lost (more non-PASS records than the "
                           "queue holds between drains); shorten the traffic")
        s.host("--engine", "1", "status")

        # 4. the capture's side
        s.ask("DIP1 ON")
        s.cap("status")
        s.cap("stop")
        s.cap("dump", str(run_dir))
        armed = False
        hdr = (run_dir / "cap.txt").read_text(errors="replace")
        hm = re.search(r"^CAP \S+ \S+ \S+ (\S+) (\S+)", hdr, re.M)
        if hm and int(hm.group(2), 16) & 1:
            s.note("note: the capture buffer filled up after the trigger; ila_check decides whether every "
                   "judged edge is inside it")

        # 5. the record and the check
        cfg = {
            "board": "PolarFire SoC Discovery Kit (MPFS095T)",
            "revision": rev + (" (modified)" if dirty else ""),
            "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "ila_clock_hz": 240000000, "chip_clock_hz": 60000000,
            "skew_ns": 3.0, "aperture_ns": 0.25, "ppm": 100,
            "firmware": a.referee, "image_crc16": crc, "player_firmware": PLAYER_FW,
            "push": "nonpass",
            "rule": {"name": "tSU;DAT", "trigger": "scl", "trigger_edge": "rise", "ref": "sda",
                     "ref_edge": "last", "kind": "min", "bound_ns": bound_ns, "slot": 0},
            "files": {"csv": "ila.csv", "verdicts": "verdicts.txt"},
            "experiment": a.experiment, "claim": x["claim"],
            "i2c": {"address": a.write[0], "rw": 0, "data": a.write[1:], "ack": x["ack"], "host_saw": bus},
            "expected_outcome": x["expect"],
            "pullups": a.pullups, "device": a.device, "traffic": "i2c-write " + " ".join(a.write),
            "note": a.note,
        }
        if INFO.exists():
            shutil.copy(INFO, run_dir / "ila_info.txt")
            for line in INFO.read_text().splitlines():  # the build's identity, cross-checked by ila_check
                k, _, v = line.partition(" ")
                if k == "build_args":
                    cfg["build_args"] = v.strip()
        else:
            s.note(f"note: {shown(INFO)} not found (build first): --strict will fail without it")
        cfg.update(job_identity(s))
        (run_dir / "run.json").write_text(json.dumps(cfg, indent=2) + "\n")
        sm = re.search(r"\{.*\}", verdicts[1])
        stt = ast.literal_eval(sm.group(0)) if sm else {}
        seen = {"pass": stt.get("viol", 1) == 0 and stt.get("indet", 1) == 0,
                "cant_tell": stt.get("indet", 0) > 0 and stt.get("viol", 1) == 0,
                "violation": stt.get("viol", 0) > 0}[x["expect"]]
        s.note(f"stats {stt}: the expected outcome ({x['expect']}) " + ("is seen" if seen else "is NOT seen"))
        r = subprocess.run([sys.executable, str(CHECK), str(run_dir), "--strict"], capture_output=True, text=True, cwd=ROOT)
        (run_dir / "ila_check.txt").write_text(r.stdout + r.stderr)
        for line in (r.stdout + r.stderr).strip().splitlines():
            s.note("  " + line)
        s.note("RESULT: ila_check " + ("PASSED" if r.returncode == 0 else "FAILED") +
               f"; expected outcome {x['expect']} " + ("seen" if seen else "NOT seen") + f" (everything is in {run_dir})")
        return r.returncode if seen else max(r.returncode, 3)
    except (RunError, OSError) as e:
        s.note(f"STOPPED: {e}")
        if not (run_dir / "run.json").exists():  # the configuration of a failed attempt is kept too
            (run_dir / "run.json").write_text(json.dumps({
                "attempt": f"failed: {e}", "experiment": a.experiment, "claim": x["claim"],
                "revision": rev + (" (modified)" if dirty else ""),
                "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                "firmware": a.referee, "image_crc16": crc, "player_firmware": PLAYER_FW,
                "rule_bound_ns": bound_ns, "i2c": {"address": a.write[0], "rw": 0, "data": a.write[1:], "ack": x["ack"],
                                                   "host_saw": bus},
                "pullups": a.pullups, "device": a.device, "traffic": "i2c-write " + " ".join(a.write),
                "note": a.note}, indent=2) + "\n")
        if armed:  # keep the trace of a failed attempt too
            try:
                s.ask("DIP1 ON, to save the capture of this attempt")
                s.cap("stop")
                s.cap("dump", str(run_dir))
            except (RunError, OSError) as e2:
                s.note(f"(the capture could not be saved: {e2})")
        s.note(f"the folder {run_dir} keeps what was recorded")
        return 2


if __name__ == "__main__":
    sys.exit(main())
