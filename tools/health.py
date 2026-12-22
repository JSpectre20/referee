#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Can the Referee still judge? What the host can find out, and the recovery a person asks for.

A pulse that only one clock sample sees sets a sticky `missed` flag of its judge channel (src/edge_ts.v).
From then on nothing that needs that channel is judged until the Referee's next RUN. That is safe, no
verdict is wrong, but the monitor is partly blind and its counters may look healthy: rules on other lines
go on with PASS, rules that look at the line answer CAN'T TELL, or nothing at all.

States:

    OK          the chip says no judge channel this contract uses is blinded. It covers this one kind of
                blindness only: a pulse between two samples is seen by no part of the chip.
    BLIND       the chip says which line. Measurements that need it are not reliable until a RUN. (Some
                rules may still answer CAN'T TELL.)
    SUSPECTED   the chip cannot say (no 'Q' 0 3: a chip without post-tag diff 7) and the counters or the
                verdicts look like a blinded line. Evidence, not proof.
    UNKNOWN     the chip cannot report the flags or the selected image bank makes RUN status ambiguous.
                If RUN status is ambiguous, probe and recover leave the chip alone.
    STOPPED     the Referee is not running: nothing is judged.

`check` reads the flags and changes nothing in the chip. `probe` can find signs on a chip without the flags,
but it drains verdicts and clears counters, so it runs only when asked for by name. The CLI prints the counts
and saves them if logging is enabled, before clearing. Verdicts between the read and clear are in no count.
Both drains have a packet limit. A busy FIFO can leave sampling incomplete, which the probe reports.
`recover` halts and re-runs the
Referee, only when asked for. Nothing here restarts anything by itself: healthy traffic exactly at a limit
gives CAN'T TELL for ever too, and restarting would interrupt a working monitor.

Used by tools/referee_host.py (commands `health` and `recover`)."""

import datetime
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MIN_VERDICTS = 8  # fewer new CAN'T TELL than this are no sign: a line that was idle for long gives a few
DRAIN_PACKETS = 8  # per phase, even if the FIFO refills faster than the UART
COUNTERS = ("pass", "viol", "indet", "min", "max", "poisoned")


class Watched:
    """What the Referee runs: line names by channel and rule names by bound (from a contract, if there is one)."""

    def __init__(self, contract_path=None, clock_hz=None):
        self.name, self.lines, self.rules, self.rule_lines = None, {ch: f"channel {ch}" for ch in range(4)}, {}, {}
        self.own_line = set()  # bounds of rules that measure only the line whose edge asks for the verdict
        if contract_path is not None:
            import contract
            import referee_host as host
            c = contract.Contract(Path(contract_path).read_text(), clock_hz=clock_hz or host.CLOCK_HZ)
            prog = contract.Program(c, words=host.refasm.program_words(host.REFEREE))
            self.name = c.name
            self.lines = dict(enumerate(c.lines))
            for r in prog.rules:
                b = prog.idx[r.name]
                self.rules[b] = r.name
                self.rule_lines[b] = sorted({r.frm.line, r.to.line, r.at.line} | {ln for ln, _ in r.levels} |
                                            {e.line for k in r.conds for e in (k.a, k.b)})
                if r.frm.line == r.to.line == r.at.line:
                    self.own_line.add(b)
        else:
            self.rules = {b: f"bound {b}" for b in range(16)}
            self.rule_lines = {b: [] for b in range(16)}


class Log:
    """One JSON object per line. A measurement session is the time from one RUN of the Referee to the next:
    the counters go on across a RUN, so the log says which counts belong to which session."""

    def __init__(self, path):
        self.path = Path(path) if path else None
        self.session = 0
        if self.path and self.path.exists():
            for line in self.path.read_text().splitlines():
                try:
                    self.session = max(self.session, int(json.loads(line).get("session", 0)))
                except (ValueError, AttributeError):
                    continue  # (a cut-off last line: keep it, count the others)

    def write(self, event, **fields):
        entry = {"time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
                 "event": event, "session": self.session, **fields}
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")
        return entry


def running(ref):
    """True, False, or None if we cannot identify a valid read without changing banks.

    Status reads clear sticky bits. An image read is refused while running, but also
    for a nonexistent word on a smaller chip. Bank 0 always has word 0 and bank 3
    always has the computed CRC. In banks 1 and 2 only an ACK is conclusive.
    """
    import referee_host as host
    ok, bank, _ = ref.transact(host.pkt_bank(host.REFEREE))
    if not ok or bank not in range(4):
        return None
    address = host.ENGINE_CRC & 0xff if bank == 3 else 0
    if ref.transact(host.pkt_read(1 + host.REFEREE, address, 0))[0]:
        return False
    return True if bank in (0, 3) else None


def counters(ref, watched):
    """{rule: {pass, viol, ...}} of every rule's bound. Latching copies the counters: nothing is cleared."""
    import referee_host as host
    out = {}
    for b, name in watched.rules.items():
        ref.must(host.pkt_stats_latch(b))
        out[name] = {n: ref.must(host.pkt_stats_read(i, 1)) << 8 | ref.must(host.pkt_stats_read(i, 0)) for i, n in enumerate(COUNTERS)}
    return out


def check(ref, watched):
    """-> {state, lines, reason}. Changes nothing in the chip."""
    active = running(ref)
    if active is None:
        return {"state": "UNKNOWN", "lines": [], "running": None,
                "reason": "cannot confirm the Referee is running in the current image bank"}
    if not active:
        return {"state": "STOPPED", "lines": [], "running": False, "reason": "the Referee is not running"}
    flags = ref.missed()
    if flags is None:
        return {"state": "UNKNOWN", "lines": [], "running": True, "flags": None,
                "reason": "this chip cannot report blinded lines (no 'Q' 0 3)"}
    blind = [name for ch, name in watched.lines.items() if flags >> ch & 1]
    if blind:
        return {"state": "BLIND", "lines": blind, "running": True, "flags": flags,
                "reason": "a pulse only one clock sample long: measurements that need "
                f"{' and '.join(blind)} are not reliable until the Referee runs again"}
    return {"state": "OK", "lines": [], "running": True, "flags": flags,
            "reason": "no judge channel in use is blinded (this kind of blindness only)"}


def signs(watched, before, new, headers):
    """What the verdicts since the counters were cleared (`new`, and their `headers`) say, against the counts
    before that (`before`) -> (signs, notes): [(rule, what)] each. A sign is evidence of a blinded line; a note
    has an ordinary explanation too, and does not change the state.

    Invalid timestamps alone prove little: a line that has not moved (constant data) gives them as well. They
    are a sign only for a rule that measures the line whose own edge caused the verdict, which did move. A
    rule that stops is a sign only if, at its earlier rate against a rule that goes on, it would have given
    several verdicts by now."""
    found, notes = [], []

    def total(c):
        return c["pass"] + c["viol"] + c["indet"] + c["poisoned"]
    for b, name in watched.rules.items():
        c = new[name]
        got = [h for h in headers if h["b"] == b]
        what = None
        if len(got) >= MIN_VERDICTS and all(h["FX"] or h["FY"] for h in got):
            what = f"all {len(got)} new verdicts carry an invalid timestamp"
        elif b < 4 and c["indet"] >= MIN_VERDICTS and not (c["pass"] or c["viol"] or c["min"] or c["max"]):
            what = f"{c['indet']} new CAN'T TELL and not one valid measurement"
        if what and b in watched.own_line:
            found.append((name, what))
        elif what:
            notes.append((name, f"{what}: {' or '.join(watched.rule_lines[b]) or 'a line'} is blinded, or has just not moved"))
    alive = max(new, key=lambda n: total(new[n]))
    for name, c in new.items():
        if not total(c) and total(before[alive]) and total(before[name]) * total(new[alive]) >= MIN_VERDICTS * total(before[alive]):
            found.append((name, f"no verdict any more, while {alive} goes on (before: {total(before[name])} for {total(before[alive])} of {alive})"))
    return found, notes


def _drain(ref):
    """Return slots and whether we actually saw the FIFO empty."""
    import referee_host as host
    slots = []
    for _ in range(DRAIN_PACKETS):
        n, data = ref.must(host.pkt_drain())
        if n > 8 or len(data) != 2 * n:
            raise host.HostError("incomplete or malformed verdict drain")
        if not n:
            return slots, True
        slots.extend(data[i] << 8 | data[i + 1] for i in range(0, len(data), 2))
    return slots, False


def probe(ref, watched, seconds=1.0, sleep=time.sleep, before_clear=None):
    """DESTRUCTIVE. Save counts before clearing, then sample between two health checks.
    The result includes both checks, both counter snapshots and any sampling gaps."""
    import referee_host as host
    if not math.isfinite(seconds) or seconds < 0:
        raise host.HostError("probe duration must be finite and nonnegative")
    start = check(ref, watched)
    if not start["running"]:
        return start
    before = counters(ref, watched)
    if before_clear is not None:
        before_clear(start, before)
    for b in watched.rules:
        ref.must(host.pkt_stats_clear(b))
    _, emptied = _drain(ref)
    sleep(seconds)
    slots, finished = _drain(ref)
    # Without an empty FIFO, no header can safely be called new.
    headers = [h for h, _ in host.split_verdicts(slots)] if emptied else []
    after = counters(ref, watched)
    end = check(ref, watched)
    state = dict(end, start=start, end=end, incomplete=not (emptied and finished))
    if start["state"] == "BLIND" and end["state"] != "BLIND":
        state.update(state="BLIND", lines=start["lines"], reason="blind at probe start; final state " + end["state"])
    found, notes = signs(watched, before, after, headers)
    if not emptied:
        notes.append(("FIFO", "incomplete sampling: initial drain reached its limit; ignoring headers"))
    if not finished:
        notes.append(("FIFO", "incomplete sampling: final drain reached its limit"))
    if state["incomplete"] and state["state"] == "OK":
        state.update(state="UNKNOWN", reason="incomplete FIFO sampling; no missed flags at the two reads")
    state.update(signs=[f"{r}: {w}" for r, w in found], notes=[f"{r}: {w}" for r, w in notes], before=before, after=after)
    if found and state["state"] in ("UNKNOWN", "OK"):
        what = "looks like a blinded line" if state["state"] == "UNKNOWN" else "the chip reports no blinded line: look for another cause"
        lines = sorted({ln for b, r in watched.rules.items() for f, _ in found if f == r for ln in watched.rule_lines[b]})
        state.update(state="SUSPECTED", lines=lines, reason=f"monitoring may be degraded ({what})")
    elif state["state"] == "UNKNOWN" and end["running"] and not state["incomplete"]:
        state["reason"] += ("; no sign of it in the new verdicts" if any(c["pass"] or c["viol"] or c["indet"] for c in after.values())
                            else "; no new verdict to judge by")
    return state


def recover(ref, watched, log, clock=time.monotonic):
    """Halt the Referee, run it again, and log what was lost. The counters go on (RUN does not clear them); a
    RUN does clear the sticky status bits, so they are read and logged first. -> the state afterwards."""
    import referee_host as host
    was = check(ref, watched)
    if was["running"] is None:
        raise host.HostError(was["reason"])
    if was["state"] == "STOPPED":
        raise host.HostError("the Referee is not running: load it and start it with --run")
    log.write("recover_start", contract=watched.name, was=was, counters=counters(ref, watched),
              status=host.decode_status(ref.must(host.pkt_status())))
    t0 = clock()
    ref.must(host.pkt_run(False))
    if not ref.transact(host.pkt_run(True))[0]:
        st = host.decode_status(ref.must(host.pkt_status()))
        log.write("recover_failed", contract=watched.name, status=st, reason="RUN refused: the Referee stays halted")
        raise host.HostError(f"the RUN after the halt was refused, the Referee is stopped: {st}. Load it again")
    gap = clock() - t0
    log.session += 1
    now = check(ref, watched)
    if now["state"] == "BLIND":
        now["reason"] = "blinded again at once: look at the line itself (noise, a floating pin), another RUN will not help"
    log.write("recovered", contract=watched.name, now=now, not_monitored_s=round(gap, 6))
    return dict(now, not_monitored_s=gap)
