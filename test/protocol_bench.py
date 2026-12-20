# SPDX-License-Identifier: Apache-2.0
"""What the protocol tests share: a Player program on the reference model with a bus and a device around
it (spike/bench.py), the same bus judged by a contract's Referee program, and sigrok's decoders as the
outside opinion.

sigrok-cli comes from the PATH, or from a Debian package unpacked into ~/sigrok (no root needed). In CI
(SIGROK_REQUIRED=1) a missing sigrok is an error; elsewhere the tests that need it are skipped."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import asm_v1  # noqa: E402
import capture  # noqa: E402
import contract  # noqa: E402
import refasm  # noqa: E402
from bench import MODES, Bench, out_pin, set_equ  # noqa: E402

FW = ROOT / "firmware" / "protocols"
WORDS = 512


def player(b, program, pins, modes, equ=None):
    """A Player engine on bench `b`, assembled by the chip's own assembler (tools/refasm.py: it refuses
    what the chip does not have). pins {pad: net}, modes {pad: "pp" | "od"}."""
    e = b.engine("player", pins, words=WORDS)
    asm = refasm.Assembler(b.clock_hz, engine=refasm.PLAYER)
    text = set_equ((FW / program).read_text(), equ)  # (an absolute path stays itself)
    try:
        words = asm.assemble(text)
    except refasm.AsmError as err:
        if "holds" in str(err) and refasm.program_words(refasm.PLAYER) < WORDS:
            import pytest
            pytest.skip(f"{program} does not fit this variant's Player ({refasm.program_words(refasm.PLAYER)} words): {err}")
        raise
    img = asm_v1.Assembler(b.clock_hz, WORDS).image(words, size=WORDS)
    e.words, e.notes, e.modes = len(words), asm.notes, {p: MODES[m] for p, m in modes.items()}
    glob = asm_v1.global_image({out_pin(p): (1, m) for p, m in e.modes.items()})
    for i, w in enumerate(glob):
        e.model.write_global(i, w)
    for i, w in enumerate(img):
        e.model.write_engine(i, w)
    e.model.set_crc(0, asm_v1.crc16(glob))
    e.model.set_crc(1, asm_v1.crc16(img))
    assert e.model.run()
    e.forbid = ("PIN_FAULT", "OUT_OVF")
    return e


def judged(name, *waves):
    """The contract contracts/<name>.yaml on these waves (one level per clock cycle and line; None =
    released and not pulled, read as 0) -> {rule: {PASS, VIOL, CANT, counter}}."""
    prog = contract.Program(contract.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()))
    n = max(map(len, waves))
    verdicts, lost = capture.judge(prog, [[w[0]] * 40 + [v or 0 for v in w] + [w[-1]] * (n - len(w) + 400) for w in waves])
    assert lost == 0, f"{lost} events lost"
    return capture.table(prog, verdicts)


def _sigrok():
    if shutil.which("sigrok-cli"):
        return ["sigrok-cli"], {}
    home = Path.home() / "sigrok" / "usr"
    if (home / "bin" / "sigrok-cli").exists():
        libs = sorted({str(p.parent) for p in home.rglob("*.so*")})
        return [str(home / "bin" / "sigrok-cli")], {"LD_LIBRARY_PATH": ":".join(libs),
                                                    "SIGROKDECODE_DIR": str(home / "share" / "libsigrokdecode" / "decoders")}
    return None, {}


def have_sigrok():
    found = _sigrok()[0] is not None
    assert found or os.environ.get("SIGROK_REQUIRED") != "1", "sigrok-cli is required here and not installed"
    return found


def sigrok(decoder, annotations, waves, every=6, clock_hz=60_000_000):
    """Decode `waves` ({channel name: one level per clock cycle}) with a sigrok decoder stack, e.g.
    sigrok("can:can_rx=CAN:nominal_bitrate=500000", "can", {"CAN": wave}) -> the annotation lines.
    every: how many clock cycles one sample stands for."""
    cmd, env = _sigrok()
    names = list(waves)
    n = min(map(len, waves.values()))
    data = bytes(sum((waves[ch][c] or 0) << k for k, ch in enumerate(names)) for c in range(0, n, every))
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(cmd + ["-I", f"binary:numchannels={len(names)}:samplerate={clock_hz // every}", "-i", f.name,
                                    "-C", ",".join(f"{k}={ch}" for k, ch in enumerate(names)), "-P", decoder, "-A", annotations],
                             capture_output=True, text=True, env={**os.environ, **env, "PYTHONWARNINGS": "ignore"}, check=True)
    assert "rror" not in out.stderr, out.stderr[-500:]
    return out.stdout.splitlines()
