#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Host side of Referee's UART command port v2 (src/host_port.v, docs/isa-timing.md section 7).

Packets are 4 bytes, CMD A B C; every reply starts STATUS DATA (ACK 0x06 / NAK 0x15).
A NAK's DATA is always the command byte (docs/isa-timing.md 0b, diff 23).
The packet builders here are shared by the cocotb chip tests (test/test.py) and
the command-line tool, so the two can't drift apart.

    python3 tools/referee_host.py --port /dev/ttyUSB0 id
    python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/uart_tx.s --pin 0:pp --run
    python3 tools/referee_host.py --port /dev/ttyUSB0 status
    python3 tools/referee_host.py --port /dev/ttyUSB0 drain
    python3 tools/referee_host.py --port /dev/ttyUSB0 stats 0
    python3 tools/referee_host.py --port /dev/ttyUSB0 stats-clear 0       # RUN does not clear stats
    python3 tools/referee_host.py --port /dev/ttyUSB0 halt
    python3 tools/referee_host.py --port /dev/ttyUSB0 --engine 1 status       # the Player
    python3 tools/referee_host.py --port /dev/ttyUSB0 readback --source firmware/engine/uart_tx.s

Engine images are up to 551 words (format 6: 512 program words + 39), so the image address is
10 bits: 'H' e 1 bank sets engine e's bank (the top 2 bits) for the following 'W' / 'w' / 'r'
of that engine, and the packet carries the low 8 bits. Every load here sets the bank itself
(bank 0 first, then 1, 2 as the address grows) and leaves it at 0; the engine's computed CRC
is read at image address 1023 (bank 3, 'r' address 0xFF).

Two engines at once (engine 0 = the Referee, engine 1 = the Player): the Player speaks a
bus, and the Referee judges it through the judge-channel mux (channel ch on uio_in[k]):

    python3 tools/referee_host.py --port /dev/ttyUSB0 load2 firmware/engine/i2c_setup_referee.s \
        firmware/engine/i2c_controller.s --pin1 2:od,3:od --mux 0:uio3,1:uio2 --run
    python3 tools/referee_host.py --port /dev/ttyUSB0 --engine 1 i2c-write 50 10 a5
    python3 tools/referee_host.py --port /dev/ttyUSB0 stats 0

A timing contract is the Referee's program too (compiled by tools/contract.py; its lines are judge
channels 0, 1, ... in order):

    python3 tools/referee_host.py --port /dev/ttyUSB0 load2 contracts/can_500k.yaml \
        firmware/protocols/can_tx.s --pin1 0:od,1:pp --mux 0:uio0 --run

`load2 --run` starts the Player first, waits until its pins have settled, then starts the Referee: a
push-pull pin is high for one clock before the program's first `set`, and a Referee that already watched
that pin would be blinded by it (tools/health.py). protocols.yaml has the order for each shipped pair;
--start-order overrides it, for a Player that sends its first edges by itself. A contract streams only
verdicts that are not PASS (--report nonpass); the counters (`stats`) are complete either way.
The counters keep counting across a load and a RUN, so a slot may still hold the counts of the program before:
`load2 --fresh` prints them, LOST and the missed flags (and logs them with --log) before it clears anything. It
then parks both engines (a tiny program with no pins: it discards the queued IN bytes, which a new program would
take as its own commands, and pops the OUT bytes, printed and logged), clears every slot and LOST and drains the
verdicts the program before left queued, and only then loads the pair. The IN / OUT FIFOs survive HALT, a load and
RUN (only a reset clears them), so without --fresh, old bytes reach the new program. A pair listed in protocols.yaml with this contract
and this Player is assembled with that entry's `equ` (SMBus: TLOW, THIGH, TSU); any other pair, e.g. the I2C
contracts with the same Player, gets the source's own values. --equ overrides a value. load2 names both programs it
loaded and their image CRCs.
If either RUN fails, load2 attempts to halt both engines and release their pins by rewriting the
first global word unchanged. If communication fails, check the reported state before using the bus.

Is a line blinded? `health` reads it and changes nothing; `recover` halts and re-runs the Referee and logs
the gap (only when you ask; the counters go on):

    python3 tools/referee_host.py --port /dev/ttyUSB0 health contracts/spi.yaml
    python3 tools/referee_host.py --port /dev/ttyUSB0 recover contracts/spi.yaml --log referee.jsonl

The optional `health --probe` consumes verdicts and clears counters. With --log, probe_start records
the counts before any clear and probe records the beginning and ending flag readings. Incomplete FIFO
sampling is reported. If the selected image bank makes the run state ambiguous, neither probe nor
recover changes the chip.

Bit-serial controllers (load the firmware first, then talk to the bus through it):

    python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/i2c_controller.s --pin 2:od,3:od --run
    python3 tools/referee_host.py --port /dev/ttyUSB0 i2c-write 50 10 a5 3c      # addr, pointer, data (hex)
    python3 tools/referee_host.py --port /dev/ttyUSB0 i2c-read 50 10 2           # addr, pointer, count
    python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/spi_cpha0.s --pin 4:pp,5:pp,6:pp --run
    python3 tools/referee_host.py --port /dev/ttyUSB0 spi 9f 00 00 00            # one CS-low frame

The chip's UART starts at 115200 8N1 (ui_in[3] RX, uo_out[4] TX) at the project clock in
info.yaml; `--fast` switches both ends to clock / 20 first (3 Mbaud at 60 MHz).
"""

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refasm  # noqa: E402

ACK, NAK, ID = 0x06, 0x15, 0x52


def _clock_hz():
    """The project clock: info.yaml is the single source (the demo board sets the clock from it)."""
    import re

    text = (Path(__file__).resolve().parent.parent / "info.yaml").read_text()
    return int(re.search(r"^\s*clock_hz:\s*(\d+)", text, re.M).group(1))


CLOCK_HZ = _clock_hz()
BAUD = 115200
POWER_UP_DIV = round(CLOCK_HZ / BAUD)  # the chip's power-up bit period (src/project.v CLKS_PER_BIT)
FAST_DIV = 20  # clock / 20: 3 Mbaud at 60 MHz
REFEREE, PLAYER = refasm.REFEREE, refasm.PLAYER  # engine numbers e
ENGINE_CRC = 1023  # engine image address of the CRC its last RUN check computed: bank 3, 'r' 0xFF (format 6;
#                   0xFF in format 5, 0x80 before)
BANK_WORDS = 256  # image words per bank: the packet's 8-bit address
GLOBAL_CRC = 0x80  # 'r' global address 0x80 + e: the global CRC engine e's last check computed


def engine_words(e):
    """Engine e's image words (format 6: P + 39; 551 at the default 512-word size)."""
    return refasm.image_words(e)
GLOBAL_WORDS = refasm.GLOBAL_WORDS  # 8
VERDICT = {0: "INDETERMINATE", 1: "PASS", 2: "VIOLATION", 3: "?"}


class HostError(Exception):
    pass


# ----------------------------------------------------------------------------
# Packets (one builder per command of src/host_port.v)
# ----------------------------------------------------------------------------


def _p(*b):
    return bytes(x & 0xFF for x in (list(b) + [0, 0, 0, 0])[:4])


def pkt_id():
    return _p(0x49)


def pkt_write_global(addr, word):
    return _p(0x47, addr, word >> 8, word)


def pkt_write_engine(addr, word, e=0):
    """'W' (0x57) writes the Referee's image, 'w' (0x77) the Player's; A = the low 8 bits of the
    image address (format 6: the engine's bank, set by pkt_bank, is the top 2 bits). `addr` must
    be 0..255 here; engine_write_packets() handles any address."""
    if e not in (REFEREE, PLAYER):
        raise HostError(f"no engine {e}")
    if not 0 <= addr < BANK_WORDS:
        raise HostError(f"'W' / 'w' address {addr} is 8 bits: set the bank (pkt_bank) and send addr % 256")
    return _p(0x77 if e else 0x57, addr, word >> 8, word)


def pkt_bank(e=0, bank=None):
    """'H' (0x48) e op bank (post-tag diff 4, SRAM step 2): op 1 sets engine e's bank (0..3: the top
    2 bits of its 10-bit image address for the following 'W' / 'w' / 'r'), op 0 (bank None) reads it.
    The ACK's data is the bank. Reset sets 0; RUN does not change it."""
    if bank is None:
        return _p(0x48, e, 0)
    return _p(0x48, e, 1, bank)


def engine_write_packets(e, start, words):
    """Packets that write `words` into engine e's image from address `start` (any 10-bit
    address): the bank is set before the first word and whenever it changes, and set back
    to 0 at the end (so a later single 'W' / 'w' / 'r' means bank 0, as before format 6)."""
    pkts, bank = [], None
    for k, w in enumerate(words):
        a = start + k
        if a >> 8 != bank:
            bank = a >> 8
            pkts.append(pkt_bank(e, bank))
        pkts.append(pkt_write_engine(a & 0xFF, w, e))
    if bank:
        pkts.append(pkt_bank(e, 0))
    return pkts


def engine_read_packets(e, addr):
    """(set bank, read low byte, read high byte) for engine e's image word `addr` (10 bits;
    ENGINE_CRC = the computed CRC). The bank stays at addr >> 8: set it back with pkt_bank(e, 0)."""
    return pkt_bank(e, addr >> 8), pkt_read(1 + e, addr & 0xFF, 0), pkt_read(1 + e, addr & 0xFF, 1)


def pkt_read(sel, addr, part):
    """sel 0 global / 1 + e engine e; for an engine, addr is the low 8 bits of the image address
    (the engine's bank is the top 2: engine_read_packets); image address ENGINE_CRC (1023: bank 3,
    0xFF) = the CRC that engine's last RUN check computed (global: GLOBAL_CRC + e, as computed by
    engine e); part 0 low / 1 high byte."""
    return _p(0x72, sel, addr, part)


def pkt_crc(sel, crc):
    """sel 0 global / 1 + e engine e."""
    return _p(0x43, sel, crc >> 8, crc)


def pkt_run(on, e=0):
    return _p(0x52, e, 1 if on else 0)


def pkt_push(byte, e=0):
    return _p(0x50, e, byte)


def pkt_pop(e=0):
    return _p(0x70, e)


def pkt_drain(maxn=8, e=0):
    return _p(0x44, e, maxn)


def pkt_stats_latch(slot, e=0):
    return _p(0x53, e, slot)


def pkt_stats_read(idx, part, e=0):
    return _p(0x73, e, idx, part)


def pkt_stats_clear(slot, e=0):
    return _p(0x5A, e, slot)


def pkt_lost(clear=False, e=0):
    return _p(0x4C, e, 1 if clear else 0)


def pkt_baud(div):
    return _p(0x42, div >> 8, div)


def pkt_status(port=False, e=0, fault=False):
    """'Q' e sel: sel 0 engine e's status (read-and-clear of its sticky bits), 1 the port status,
    2 engine e's fault status {PC_FAULT, 0000000} (read-and-clear of PC_FAULT; ISA-V1-DIFF 7, diff 3)."""
    return _p(0x51, e, 2 if fault else 1 if port else 0)


def pkt_missed():
    """'Q' 0 3 (post-tag diff 7): the four sticky `missed` flags, bit i = judge channel i. A pure read. A chip
    without it answers NAK: that means "cannot say", never "no flag" (Referee.missed)."""
    return _p(0x51, REFEREE, 3)


def decode_status(data):
    """DATA of 'Q' e 0 -> dict (reading it cleared the sticky bits)."""
    names = ["running", "S", "crc_fail", "pin_fault", "in_underrun", "verdict_ovf", "out_ovf", "ni"]
    return {n: bool(data >> (7 - i) & 1) for i, n in enumerate(names)}


def decode_verdict(hdr):
    """A VERDICT header slot -> dict (src/engine.v `vhdr`)."""
    msat = hdr & 7
    return {
        "verdict": VERDICT[hdr >> 14], "FX": hdr >> 13 & 1, "FY": hdr >> 12 & 1, "TAG": hdr >> 11 & 1,
        "P": hdr >> 10 & 1, "NI": hdr >> 9 & 1, "raw": hdr >> 8 & 1, "b": hdr >> 4 & 0xF,
        "ORD": hdr >> 3 & 1, "m3": msat - 8 if msat & 4 else msat,
    }


def split_verdicts(slots):
    """Drained 16-bit slots -> list of (header dict, raw m or None), pairing raw slots."""
    out, i = [], 0
    while i < len(slots):
        h = decode_verdict(slots[i])
        m = None
        if h["raw"] and i + 1 < len(slots):
            m = slots[i + 1] - 0x10000 if slots[i + 1] & 0x8000 else slots[i + 1]
            i += 1
        out.append((h, m))
        i += 1
    return out


# ----------------------------------------------------------------------------
# Bit-serial firmware (i2c_controller.s, spi_cpha0.s, spi_cpha1.s)
# ----------------------------------------------------------------------------
# ISA v1 A (RTL v1 slice 11): the firmware sends from SRO and samples into SRI, so a byte
# goes in and comes out as itself. Each byte to send follows a marker: 'X' for the I2C
# controller, SPI_DATA for the SPI ones (whose frame ends with SPI_END); the 8 samples come
# back as one OUT byte.

I2C_START, I2C_STOP, I2C_XFER, I2C_ACK, I2C_NACK = 0x53, 0x50, 0x58, 0x4B, 0x41  # 'S' 'P' 'X' 'K' 'A'
SPI_DATA, SPI_END = 0x00, 0xFF  # a data byte follows / end of frame: CS high


def pin_config(spec, e=REFEREE):
    """'0:pp,1:od' -> {pin: (owner e + 1, mode 1 push-pull / 2 open-drain)}."""
    import re

    modes = {"pp": 1, "od": 2}
    pins = {}
    for item in filter(None, (spec or "").split(",")):
        m = re.fullmatch(r"(\d+):(pp|od)", item.strip())
        if not m or int(m[1]) > 15:
            raise HostError(f"pin {item!r}: expected PIN:MODE with PIN 0-15 and MODE pp or od, e.g. 2:od")
        pins[int(m[1])] = (e + 1, modes[m[2]])
    return pins


def mux_config(spec):
    """'0:uio3,1:uio2' -> the 4 judge-channel sources (0 = ui_in[4 + ch], 1 + k = uio_in[k])."""
    import re

    mux = [0, 0, 0, 0]
    for item in filter(None, (spec or "").split(",")):
        m = re.fullmatch(r"([0-3]):(ui|uio[0-7])", item.strip())
        if not m:
            raise HostError(f"--mux {item!r}: expected CHANNEL:SOURCE with CHANNEL 0-3 and SOURCE ui or uio0-uio7, e.g. 0:uio3")
        mux[int(m[1])] = 0 if m[2] == "ui" else 1 + int(m[2][3:])
    return mux


def _check_sizes(glob, imgs):
    if glob is not None and len(glob) != GLOBAL_WORDS:
        raise HostError(f"global image is {len(glob)} words, expected {GLOBAL_WORDS}")
    for e, img in imgs.items():
        if len(img) != engine_words(e):
            raise HostError(f"engine {e} image is {len(img)} words, expected {engine_words(e)}")


def load_system_packets(glob, imgs):
    """Halt BOTH engines (the global config is written only while both are halted), write
    the global config and each image in imgs ({e: image}), and the expected CRCs."""
    _check_sizes(glob, imgs)
    pkts = [pkt_run(False, e) for e in (REFEREE, PLAYER)]
    pkts += [pkt_write_global(a, w) for a, w in enumerate(glob)]
    for e, img in imgs.items():
        pkts += engine_write_packets(e, 0, img)
    pkts.append(pkt_crc(0, refasm.crc16(glob)))
    pkts += [pkt_crc(1 + e, refasm.crc16(img)) for e, img in imgs.items()]
    return pkts


def load_packets(glob, img, e=REFEREE):
    """Halt both engines, write the global config and engine e's image, and both CRCs."""
    return load_system_packets(glob, {e: img})


def load_engine_packets(img, e):
    """Halt engine e only and write its image and expected CRC; the global config (and the
    other engine, which may keep running) are untouched."""
    _check_sizes(None, {e: img})
    pkts = [pkt_run(False, e)]
    pkts += engine_write_packets(e, 0, img)
    pkts.append(pkt_crc(1 + e, refasm.crc16(img)))
    return pkts


def parse_equ(items):
    """['NAME=value', ...] (--equ) -> {NAME: value}; a malformed item is a HostError (a clean message), before any
    packet is sent."""
    import re

    bad = [x for x in items if not re.fullmatch(r"[A-Za-z_]\w*=\S+", x)]
    if bad:
        raise HostError(f"--equ {bad[0]!r}: expected NAME=value (one word, no spaces), e.g. TLOW=5100ns")
    return dict(x.split("=", 1) for x in items)


def set_equ(source_text, equ):
    """Override `.equ NAME value` lines, e.g. {"CPOL": 1} (each name must be defined)."""
    import re

    for name, value in (equ or {}).items():
        pat = re.compile(rf"^(\s*\.equ\s+{re.escape(name)}\s+)\S+", re.M)
        if not pat.search(source_text):
            raise HostError(f".equ {name} is not defined in the source")
        source_text = pat.sub(lambda m: m.group(1) + str(value), source_text, count=1)
    return source_text


def build(source_text, pins=None, mux=None, clock_hz=CLOCK_HZ, equ=None, engine=REFEREE):
    """Assemble firmware for engine `engine` -> (global image, engine image, notes).
    pins: {pin: (owner, mode)} with owner = engine + 1 (see pin_config)."""
    img, notes = assemble(source_text, clock_hz, equ, engine)
    return refasm.global_image(pins or {}, mux), img, notes


def assemble(source_text, clock_hz=CLOCK_HZ, equ=None, engine=REFEREE):
    """Firmware -> (engine image, notes) for engine `engine`."""
    a = refasm.Assembler(clock_hz, engine)
    words = a.assemble(set_equ(source_text, equ))
    return a.image(words), a.notes


START_ORDERS = ("player-first", "referee-first")
SETTLE_S = 0.001  # from the first RUN to the second: the first program sets its pins in well under this


def catalog_entry(referee_source, player_source, index=None, exact=False):
    """-> protocols.yaml's entry for this pair of programs (the Player's source, and the contract if more than one
    entry speaks that source), or None. exact: both files must BE the repository's files of one entry (resolved paths,
    for the entry's `equ`): the only entry that speaks a Player must not lend its timings to another contract, nor to
    a copy of its files kept elsewhere, which keeps its own values."""
    import yaml

    root = Path(__file__).resolve().parent.parent
    entries = yaml.safe_load((root / "protocols.yaml").read_text())["protocols"] if index is None else index
    if exact:
        mine = Path(referee_source).resolve(), Path(player_source).resolve()
        found = [p for p in entries if ((root / p["contract"]).resolve(), (root / p["speaks"]).resolve()) == mine]
        return found[0] if found else None
    names = Path(referee_source).name, Path(player_source).name
    found = [p for p in entries if Path(p["speaks"]).name == names[1]]
    found = [p for p in found if Path(p["contract"]).name == names[0]] or (found if len(found) == 1 else [])
    return found[0] if found else None


def catalog_twins(referee_source, player_source, index=None):
    """-> the protocols.yaml entries with `equ` whose two file names are these programs' names, when the programs are
    not that entry's own files (a copy kept elsewhere): load2 says their catalog timings were not applied."""
    import yaml

    if catalog_entry(referee_source, player_source, index, exact=True):
        return []
    root = Path(__file__).resolve().parent.parent
    entries = yaml.safe_load((root / "protocols.yaml").read_text())["protocols"] if index is None else index
    names = Path(referee_source).name, Path(player_source).name
    return [p for p in entries if p.get("equ") and (Path(p["contract"]).name, Path(p["speaks"]).name) == names]


def start_order(referee_source, player_source, index=None):
    """-> (order, why) for a pair of programs: protocols.yaml's `start` if the pair is listed there, else the
    Player first."""
    found = catalog_entry(referee_source, player_source, index)
    if found and "start" in found:
        return found["start"]["order"], f"protocols.yaml, {found['id']}: {found['start']['why']}"
    return "player-first", ("not a pair in protocols.yaml: the Player first, so that its start cannot blind the Referee. "
                            "If this Player sends by itself, its first edges are not judged (--start-order referee-first)")


def read_stats(ref, slot):
    """-> {pass, viol, indet, min, max, poisoned} of one of the Referee's stats slots (min / max read 0 for slots 4..15)."""
    ref.must(pkt_stats_latch(slot))
    names = ["pass", "viol", "indet", "min", "max", "poisoned"]
    return {n: ref.must(pkt_stats_read(i, 1)) << 8 | ref.must(pkt_stats_read(i, 0)) for i, n in enumerate(names)}


FRESH_DRAIN_PACKETS = 8  # drains of up to 8 verdicts each; the engines are halted, so the FIFO cannot refill
FIFO_BYTES = 4  # each engine's IN and OUT FIFO (src/engine.v); they survive HALT, a load and RUN: only a reset clears them
# Parks an engine: 4 pulls empty its IN FIFO (`pull` never stalls: on an empty FIFO it sets E and IN_UNDERRUN), then
# it waits. Loaded with no pin assigned to either engine, so it can drive nothing.
PARK_SOURCE = "        pull\n        pull\n        pull\n        pull\npark:   jmp  park\n"


def park_engines(ref, out=None):
    """Discard both engines' queued IN bytes (old commands a new program would take as its own) and save their OUT
    bytes (old replies it would hand back as its first): load the parking program into both engines with no pins
    assigned, RUN and HALT each, then pop OUT until NAK. The caller has halted both and loads the real programs after.
    `out` ({}) is filled byte by byte as they are popped, so a caller still has the bytes popped before a link failure.
    -> ({engine: [OUT bytes]}, the parking global config)."""
    glob = refasm.global_image()  # no pin has an owner: nothing is driven while parked
    imgs = {e: assemble(PARK_SOURCE, engine=e)[0] for e in (REFEREE, PLAYER)}
    for p in load_system_packets(glob, imgs):
        ref.must(p)
    for e in (PLAYER, REFEREE):
        if not ref.transact(pkt_run(True, e))[0]:
            raise HostError(f"RUN of the parking program on engine {e} refused: {decode_status(ref.must(pkt_status(e=e)))}")
        ref.must(pkt_run(False, e))
    out = {} if out is None else out
    for e in (REFEREE, PLAYER):
        out[e] = []
        for _ in range(FIFO_BYTES + 1):
            ok, byte, _ = ref.transact(pkt_pop(e))
            if not ok:
                break
            out[e].append(byte)
        else:
            raise HostError(f"engine {e}'s OUT FIFO gave more than {FIFO_BYTES} bytes while halted")
    return out, glob


def fresh_session(ref, log_path=None):
    """A new measurement session, before the new programs are loaded. Halt both engines; read every stats slot of the
    Referee, LOST and the missed flags (a Referee RUN clears them) and print them (and log them if there is a log)
    BEFORE clearing anything; park both engines (park_engines: queued IN bytes discarded, OUT bytes popped, printed and
    logged); then clear every slot and LOST and drain the verdicts left queued (bounded). If a step fails: both engines
    halted, pins released, HostError (the caller loads and starts nothing); OUT bytes popped before a failure are in
    the error and the log (event previous_out, partial). -> (drained verdict slots, FIFO seen empty)."""
    glob = refasm.global_image()
    log = None
    if log_path:
        import health

        log = health.Log(log_path)
    step, out = "halt", {}
    try:
        for e in (PLAYER, REFEREE):
            ref.must(pkt_run(False, e))
        step = "read the counts"
        before = {k: c for k in range(refasm.BOUNDS) if any((c := read_stats(ref, k)).values())}
        lost, missed = ref.must(pkt_lost()), ref.missed()
        print("fresh session: the counts before: " + ("; ".join(f"slot {k} {c}" for k, c in before.items()) or "all 0")
              + f"; LOST {lost}; missed flags " + ("unknown (this chip cannot report them)" if missed is None
                                                    else f"{missed:04b}"), flush=True)
        if log:
            log.write("previous_counts", slots={str(k): c for k, c in before.items()}, lost=lost, missed=missed)
        step = "park both engines"
        glob = park_engines(ref, out)[1]
        print("fresh session: queued IN bytes discarded (pending commands); OUT bytes left by the program before: "
              + ("; ".join(f"engine {e} {bytes(b).hex(' ') or 'none'}" for e, b in out.items())), flush=True)
        if log:
            log.write("previous_out", out={str(e): b for e, b in out.items()})
        step = "clear the counts"
        for k in range(refasm.BOUNDS):
            ref.must(pkt_stats_clear(k))
        ref.must(pkt_lost(clear=True))
        drained, empty = 0, False
        for _ in range(FRESH_DRAIN_PACKETS):
            n, _rest = ref.must(pkt_drain())
            drained += n
            if not n:
                empty = True
                break
    except (HostError, OSError, KeyboardInterrupt) as exc:
        saved = ""
        if step == "park both engines" and any(out.values()):
            # popped before the failure: these bytes are no longer in the chip, so print and log them now
            saved = "; OUT bytes popped before the failure (no longer in the chip): " + "; ".join(
                f"engine {e} " + (bytes(out[e]).hex(" ") or "none" if e in out else "not reached (still in the chip)")
                for e in (REFEREE, PLAYER))
            if log:
                log.write("previous_out", out={str(e): out.get(e) for e in (REFEREE, PLAYER)}, partial=True)  # None: not reached
        result = _stop_pair(ref, glob)
        raise HostError(f"fresh session failed ({step}): {str(exc) or 'interrupted'}{saved}. {result}; "
                        "the new programs were not loaded or started") from exc
    return drained, empty


def _stop_pair(ref, glob):
    """Best effort after an unsuccessful load2 start. HALT alone retains push-pull levels."""
    result = []
    for engine, name in ((PLAYER, "Player"), (REFEREE, "Referee")):
        try:
            ref.must(pkt_run(False, engine))
            result.append(f"{name} halted")
        except (HostError, OSError) as exc:
            result.append(f"{name} state unknown ({exc})")
    try:
        # Accepted only when BOTH are halted. The same word preserves the image
        # and its CRC, and clears both has-run bits (post-tag diff 5).
        ref.must(pkt_write_global(0, glob[0]))
    except (HostError, OSError) as exc:
        return ", ".join(result) + f"; pin release unconfirmed ({exc})"
    return "Player halted, Referee halted, engine pins released"


def start_both(ref, order, settle_s=SETTLE_S, *, glob):
    """Start a newly loaded pair, or halt both and release their pins on failure."""
    import time

    if order not in START_ORDERS:
        raise HostError(f"start order {order!r}: one of {', '.join(START_ORDERS)}")
    first, second = (PLAYER, REFEREE) if order == "player-first" else (REFEREE, PLAYER)
    if not math.isfinite(settle_s) or settle_s < 0:
        raise HostError("settling time must be finite and nonnegative")
    try:
        for e in (first, second):
            if e == second:
                time.sleep(settle_s)
            if not ref.transact(pkt_run(True, e))[0]:
                raise HostError(f"RUN of engine {e} refused: {decode_status(ref.must(pkt_status(e=e)))}")
    except (HostError, OSError, OverflowError, KeyboardInterrupt) as exc:
        result = _stop_pair(ref, glob)
        raise HostError(f"{str(exc) or 'interrupted'}. Startup failed: {result}. "
                        "HALT alone retains push-pull levels.") from exc


def contract_image(path, clock_hz=None, report="all"):
    """A timing contract (contracts/*.yaml) -> (the Referee's image, notes). `report`: which verdicts it streams
    (all, nonpass, none); every verdict is counted in any case. tools/contract.py writes
    its program for spike/asm_v1.py (it needs `.bus`, `.line` and the guard bands, which this
    module's assembler does not have), so the image comes from there; the size is the chip's."""
    import contract

    clock = clock_hz or CLOCK_HZ
    try:
        prog = contract.Program(contract.Contract(Path(path).read_text(), clock_hz=clock), report=report, words=refasm.program_words(REFEREE))
    except contract.ContractError as exc:
        raise HostError(f"{path}: {exc}") from None
    img = prog.asmb.image(prog.words)
    _check_sizes(None, {REFEREE: img})
    lines = ", ".join(f"channel {k} = {ln}" for k, ln in enumerate(prog.c.lines))
    notes = [f"{prog.c.name}: {len(prog.words)} words, {lines}"]
    notes += [f"WARNING: {w}" for w in prog.cert["warnings"]]
    return img, notes


# ----------------------------------------------------------------------------
# Serial transport (real hardware)
# ----------------------------------------------------------------------------


class Referee:
    e = REFEREE  # the engine push_in / pop_out (and the bus helpers) talk to

    def __init__(self, port, baud=BAUD, timeout=0.5, engine=REFEREE):
        import serial  # pyserial; only needed for real hardware

        self.ser = serial.Serial(port, baud, timeout=timeout)
        self.ser.reset_input_buffer()
        self.e = engine

    def transact(self, pkt, extra=0):
        self.ser.write(pkt)
        reply = self.ser.read(2)
        if len(reply) != 2 or reply[0] not in (ACK, NAK) or (reply[0] == NAK and reply[1] != pkt[0]):
            # (a NAK echoes the command byte: anything else is a reply to another packet)
            raise HostError(f"bad reply {reply.hex() or 'nothing'} to {pkt.hex()}")
        rest = b""
        if reply[0] == ACK and pkt[0] == 0x44:
            rest = self.ser.read(2 * reply[1])
        return reply[0] == ACK, reply[1], rest

    def must(self, pkt):
        ok, data, rest = self.transact(pkt)
        if not ok:
            raise HostError(f"NAK for {pkt.hex()}")
        return (data, rest) if pkt[0] == 0x44 else data

    def fast(self):
        self.must(pkt_baud(FAST_DIV))
        self.ser.baudrate = CLOCK_HZ // FAST_DIV

    def missed(self):
        """The sticky `missed` flags (bit i = judge channel i), or None: this chip cannot report them."""
        ok, flags, _ = self.transact(pkt_missed())
        return flags if ok else None

    def read_engine(self, addr, e=None):
        """One word of engine e's image (10-bit address; ENGINE_CRC = its computed CRC) while
        it is halted. Leaves the bank at 0."""
        e = self.e if e is None else e
        bank, lo, hi = engine_read_packets(e, addr)
        self.must(bank)
        word = self.must(hi) << 8 | self.must(lo)
        if addr >> 8:
            self.must(pkt_bank(e, 0))
        return word

    def read_image(self, e=None):
        """Engine e's whole image (banked) and the CRC its last RUN check computed."""
        e = self.e if e is None else e
        words = []
        for a in range(engine_words(e)):
            if a % BANK_WORDS == 0:
                self.must(pkt_bank(e, a >> 8))
            words.append(self.must(pkt_read(1 + e, a & 0xFF, 1)) << 8 | self.must(pkt_read(1 + e, a & 0xFF, 0)))
        self.must(pkt_bank(e, ENGINE_CRC >> 8))
        crc = self.must(pkt_read(1 + e, ENGINE_CRC & 0xFF, 1)) << 8 | self.must(pkt_read(1 + e, ENGINE_CRC & 0xFF, 0))
        self.must(pkt_bank(e, 0))
        return words, crc

    # -- bit-serial firmware (i2c_controller.s, spi_cpha0.s, spi_cpha1.s) --------
    # The same sequences as the chip tests (test/test.py: push_in, pop_out, serial_byte,
    # i2c_write, i2c_read), for a real chip.

    def push_in(self, byte, timeout=1.0):
        """Push one byte into IN, retrying while it is full."""
        import time

        t0 = time.monotonic()
        while not self.transact(pkt_push(byte, self.e))[0]:
            if time.monotonic() - t0 > timeout:
                raise HostError("IN stayed full: is the firmware running?")
            time.sleep(0.001)

    def pop_out(self, timeout=1.0):
        """Pop one byte from OUT, waiting until the firmware has pushed it."""
        import time

        t0 = time.monotonic()
        while True:
            ok, byte, _ = self.transact(pkt_pop(self.e))
            if ok:
                return byte
            if time.monotonic() - t0 > timeout:
                raise HostError("no byte in OUT: is the firmware running?")
            time.sleep(0.001)

    def serial_byte(self, byte, cmd=SPI_DATA):
        """One byte through the firmware: its marker (SPI_DATA or I2C_XFER) and the byte in,
        the 8 samples out."""
        self.push_in(cmd)
        self.push_in(byte)
        return self.pop_out()

    def _i2c(self, step):
        """Run one step of the I2C controller; if it gives no answer, say why (i2c_controller.s HALTS
        when a target holds SCL low for more than 273 us)."""
        try:
            return step()
        except HostError:
            st = decode_status(self.must(pkt_status(e=self.e)))  # (this read clears the sticky bits: they are in the message)
            if not st["running"]:
                raise HostError("the I2C controller is not running. It halts when SCL is held low for more than "
                                "1023 x 16 clock cycles (273 us at 60 MHz: a stuck bus), with both lines released; it was "
                                f"also not running if it was never started, halted by the host or faulted. Status: {st}") from None
            raise

    def i2c_xfer(self, byte):
        """'X': one byte on the bus -> the 8 SDA samples."""
        return self._i2c(lambda: self.serial_byte(byte, I2C_XFER))

    def i2c_stop(self):
        """'P': STOP, and wait for the controller to say it is done."""
        self.push_in(I2C_STOP)
        if self._i2c(self.pop_out) != 0:
            raise HostError("unexpected answer to STOP: is i2c_controller.s the firmware?")

    def i2c_bit(self, cmd):
        """I2C_NACK (SDA released, sampled) or I2C_ACK (SDA low): one clock; the SDA sample."""
        self.push_in(cmd)
        return self._i2c(self.pop_out) & 1

    def i2c_write(self, addr, ptr, data):
        """START, address + W, pointer, data, STOP -> the target's ACK bits (0 = ACK)."""
        acks = []
        self.push_in(I2C_START)
        for b in [addr << 1, ptr] + list(data):
            if self.i2c_xfer(b) != b:
                raise HostError(f"SDA did not read back {b:#04x}: another controller, or a stuck bus")
            acks.append(self.i2c_bit(I2C_NACK))
            if acks[-1]:
                break
        self.i2c_stop()
        return acks

    def i2c_read(self, addr, ptr, n):
        """START, address + W, pointer, repeated START, address + R, n bytes, STOP."""
        self.push_in(I2C_START)
        for b in (addr << 1, ptr):
            self.i2c_xfer(b)
            if self.i2c_bit(I2C_NACK):
                self.i2c_stop()
                raise HostError(f"no ACK for {b:#04x}")
        self.push_in(I2C_START)
        self.i2c_xfer(addr << 1 | 1)
        if self.i2c_bit(I2C_NACK):
            self.i2c_stop()
            raise HostError("no ACK for the read address")
        got = []
        for k in range(n):
            got.append(self.i2c_xfer(0xFF))
            self.i2c_bit(I2C_ACK if k < n - 1 else I2C_NACK)
        self.i2c_stop()
        return got

    def spi_frame(self, data):
        """One CS-low frame, full duplex -> the bytes received."""
        got = [self.serial_byte(b) for b in data]
        self.push_in(SPI_END)
        return got


def log_start(path, contract_path, **fields):
    """A RUN of the Referee begins a measurement session: say so in the log, if there is one."""
    if path:
        import health

        log = health.Log(path)
        log.session += 1
        log.write("start", contract=health.Watched(contract_path).name, **fields)


def prepare_load2(args):
    """load2's arguments -> the images, notes, global config and start order, or a HostError: nothing is sent first."""
    if not math.isfinite(args.settle_ms) or args.settle_ms < 0:
        raise HostError(f"--settle-ms {args.settle_ms:g}: must be finite and nonnegative")
    is_contract = args.referee_source.endswith((".yaml", ".yml"))
    if is_contract:
        img0, n0 = contract_image(args.referee_source, report=args.report or "nonpass")
        n0.append(f"verdicts streamed: {args.report or 'nonpass'} (every verdict is counted: `stats`)")
    elif args.report:
        raise HostError("--report is for a contract; a .s program says in each `judge` what it streams")
    else:
        img0, n0 = assemble(Path(args.referee_source).read_text(), engine=REFEREE)
    entry = catalog_entry(args.referee_source, args.player_source, exact=True)
    listed = dict((entry or {}).get("equ") or {})
    equ = {**listed, **parse_equ(args.equ)}
    img1, n1 = assemble(Path(args.player_source).read_text(), equ=equ, engine=PLAYER)
    if equ:
        whence = ([f"protocols.yaml, {entry['id']}"] if listed else []) + (["--equ"] if args.equ else [])
        n1.append("Player .equ " + ", ".join(f"{k}={v}" for k, v in equ.items()) + f" ({' and '.join(whence)})")
    for twin in catalog_twins(args.referee_source, args.player_source):
        n1.append(f"not the repository's {twin['id']} files: its catalog timings were not applied")
    pins = {**pin_config(args.pin0, REFEREE), **pin_config(args.pin1, PLAYER)}
    glob = refasm.global_image(pins, mux_config(args.mux))
    order, why = (args.start_order, "--start-order") if args.start_order else start_order(args.referee_source, args.player_source)
    return dict(is_contract=is_contract, img0=img0, img1=img1, n0=n0, n1=n1, glob=glob, order=order, why=why)


def prepare_load(args):
    """load's arguments -> {img, notes, pkts}, or a HostError: nothing is sent first."""
    e = args.engine
    equ = parse_equ(args.equ)
    if args.source.endswith((".yaml", ".yml")):
        if e != REFEREE or equ:
            raise HostError("a contract is a program for the Referee (engine 0), without --equ")
        img, notes = contract_image(args.source, report=args.report or "nonpass")
        notes.append(f"verdicts streamed: {args.report or 'nonpass'} (every verdict is counted: `stats`)")
    elif args.report:
        raise HostError("--report is for a contract; a .s program says in each `judge` what it streams")
    else:
        img, notes = assemble(Path(args.source).read_text(), equ=equ, engine=e)
    if args.keep_global:
        pkts = load_engine_packets(img, e)
    else:
        pkts = load_packets(refasm.global_image(pin_config(args.pin, e), mux_config(args.mux)), img, e)
    return dict(img=img, notes=notes, pkts=pkts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", required=True)
    ap.add_argument("--fast", action="store_true", help="switch to clock / 20 baud first")
    ap.add_argument("--engine", type=int, choices=(REFEREE, PLAYER), default=REFEREE,
                    help="0 = the Referee (default), 1 = the Player: for status, halt, load and the bus commands")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("id")
    sub.add_parser("status")
    sub.add_parser("halt")
    sub.add_parser("drain")
    st = sub.add_parser("stats")
    st.add_argument("slot", type=int)
    sc = sub.add_parser("stats-clear", help="clear one stats slot (RUN and load do not)")
    sc.add_argument("slot", type=int)
    ld = sub.add_parser("load", help="assemble firmware, load it with a pin config, optionally run")
    ld.add_argument("source", help="firmware (.s), or a timing contract (.yaml: the Referee's program)")
    ld.add_argument("--pin", default="", help="owned output pins, e.g. 0:pp,1:od")
    ld.add_argument("--run", action="store_true")
    ld.add_argument("--equ", action="append", default=[], help="override a .equ, e.g. CPOL=1 (SPI modes 2/3)")
    ld.add_argument("--mux", default="", help="judge channels, e.g. 0:uio3,1:uio2 (default: all on ui_in)")
    ld.add_argument("--keep-global", action="store_true",
                    help="write only this engine's image (the other engine keeps running and the config stays)")
    l2 = sub.add_parser("load2", help="load both engines: the Referee and the Player, one global config")
    l2.add_argument("referee_source", help="the Referee's firmware, or a timing contract (contracts/*.yaml)")
    l2.add_argument("player_source")
    l2.add_argument("--pin0", default="", help="the Referee's output pins, e.g. 0:pp")
    l2.add_argument("--pin1", default="", help="the Player's output pins, e.g. 2:od,3:od")
    l2.add_argument("--mux", default="", help="judge channels, e.g. 0:uio3,1:uio2")
    l2.add_argument("--run", action="store_true", help="start both engines, in the pair's order (see --start-order)")
    l2.add_argument("--start-order", choices=START_ORDERS, help="default: protocols.yaml's order for this pair, else player-first")
    l2.add_argument("--settle-ms", type=float, default=1000 * SETTLE_S, help="time between the two starts (default %(default)s ms)")
    l2.add_argument("--equ", action="append", default=[],
                    help="override a .equ of the Player, after protocols.yaml's for this pair, e.g. TLOW=5100ns")
    l2.add_argument("--fresh", action="store_true",
                    help="a new measurement session, before loading: print (and --log) the Referee's counts, LOST and missed "
                         "flags; park both engines (DISCARDS pending IN commands; prints and logs the OUT bytes); "
                         "clear the counts and drain the queued verdicts")
    for p in (ld, l2):
        p.add_argument("--report", choices=("all", "nonpass", "none"),
                       help="which verdicts a contract streams (default nonpass; the counters are complete in any case)")
        p.add_argument("--log", help="append the start to this log (JSON lines), as `recover` does")
    he = sub.add_parser("health", help="is a judged line blinded? Reads only; changes nothing in the chip")
    he.add_argument("contract", nargs="?", help="the contract the Referee runs, for the names of its lines and rules")
    he.add_argument("--probe", action="store_true",
                    help="DESTRUCTIVE: drain verdicts and clear counters after printing them (also saved with --log)")
    he.add_argument("--seconds", type=float, default=1.0, help="how long --probe watches")
    he.add_argument("--log", help="append the result to this log (JSON lines)")
    rc = sub.add_parser("recover", help="halt and re-run the Referee (after a line was blinded), and log it. The counters go on")
    rc.add_argument("contract", nargs="?", help="as for health")
    rc.add_argument("--log", default="referee_log.jsonl", help="the log (default %(default)s)")
    hexb = lambda x: int(x, 16)  # noqa: E731
    iw = sub.add_parser("i2c-write", help="through i2c_controller.s: write data at a pointer")
    iw.add_argument("addr", type=hexb)
    iw.add_argument("ptr", type=hexb)
    iw.add_argument("data", type=hexb, nargs="+")
    ir = sub.add_parser("i2c-read", help="through i2c_controller.s: read n bytes from a pointer")
    ir.add_argument("addr", type=hexb)
    ir.add_argument("ptr", type=hexb)
    ir.add_argument("n", type=int)
    rb = sub.add_parser("readback", help="read engine --engine's image (halted) and its computed CRC")
    rb.add_argument("--source", help="compare with this firmware's image")
    sp = sub.add_parser("spi", help="through spi_cpha0.s / spi_cpha1.s: one CS-low frame")
    sp.add_argument("data", type=hexb, nargs="+")
    args = ap.parse_args(argv)

    try:  # every argument checked and every image built BEFORE the port is opened and anything is sent
        prep = prepare_load2(args) if args.cmd == "load2" else prepare_load(args) if args.cmd == "load" else None
    except (HostError, refasm.AsmError) as exc:
        sys.exit(str(exc))
    except OSError as exc:  # a missing or unreadable firmware or contract file
        sys.exit(f"{exc.filename or 'file'}: {exc.strerror or exc}")
    ref = Referee(args.port, engine=args.engine)
    e = args.engine
    try:
        if args.fast:
            ref.fast()
        if args.cmd == "id":
            print("Referee" if ref.must(pkt_id()) == ID else "unexpected id")
        elif args.cmd == "status":
            st = decode_status(ref.must(pkt_status(e=e)))
            print(st)
            if st["verdict_ovf"]:
                print("verdicts were dropped: the FIFO was full. The counters (`stats`) are complete; stream less "
                      "(--report nonpass or none) or drain more often")
        elif args.cmd == "halt":
            ref.must(pkt_run(False, e))
        elif args.cmd == "drain":
            n, rest = ref.must(pkt_drain())
            slots = [rest[2 * i] << 8 | rest[2 * i + 1] for i in range(n)]
            for h, m in split_verdicts(slots):
                print(h, "" if m is None else f"m = {m}")
            if n == 8:
                print("the FIFO was full: later verdicts may have been dropped (`status` says so; the counters are complete)")
        elif args.cmd in ("health", "recover"):
            import health

            watched, log = health.Watched(args.contract), health.Log(args.log)
            if args.cmd == "recover":
                r = health.recover(ref, watched, log)
                print(f"re-run: nothing was judged for {1000 * r['not_monitored_s']:.1f} ms; measurement session {log.session} (log: {args.log})")
            elif args.probe:
                def save_before_clear(start, before):
                    log.write("probe_start", contract=watched.name, start=start, before=before)
                    print("counters to be cleared by the probe:", json.dumps(before), flush=True)

                r = health.probe(ref, watched, args.seconds, before_clear=save_before_clear)
                log.write("probe", contract=watched.name, **r)
            else:
                r = health.check(ref, watched)
                log.write("health", contract=watched.name, **r)
            print(f"{r['state']}{': ' + ', '.join(r['lines']) if r['lines'] else ''}\n  {r['reason']}")
            for s in r.get("signs", []):
                print(f"  sign: {s}")
            for s in r.get("notes", []):
                print(f"  note: {s}")
            if r["state"] == "BLIND" and args.cmd == "health":
                print("  `recover` re-runs the Referee and logs the gap; the counters go on")
        elif args.cmd == "i2c-write":
            acks = ref.i2c_write(args.addr, args.ptr, args.data)
            print("ACK" if not any(acks) else f"NACK after {len(acks) - 1} bytes")
        elif args.cmd == "i2c-read":
            print(" ".join(f"{b:02x}" for b in ref.i2c_read(args.addr, args.ptr, args.n)))
        elif args.cmd == "spi":
            print(" ".join(f"{b:02x}" for b in ref.spi_frame(args.data)))
        elif args.cmd == "readback":
            words, crc = ref.read_image(e)
            print(" ".join(f"{w:04x}" for w in words))
            print(f"computed crc16 {crc:04x} (of the image the last RUN check read); image now {refasm.crc16(words):04x}")
            if args.source:
                img, _ = assemble(Path(args.source).read_text(), engine=e)
                bad = [a for a, (x, y) in enumerate(zip(words, img)) if x != y]
                print("matches the source" if not bad else f"{len(bad)} words differ, first at {bad[0]}")
        elif args.cmd == "stats":
            print({"slot": args.slot, **read_stats(ref, args.slot)})
        elif args.cmd == "stats-clear":
            ref.must(pkt_stats_clear(args.slot))  # the Referee's stats, as `stats`
            print(f"stats slot {args.slot} cleared")
        elif args.cmd == "load2":
            is_contract, img0, img1, n0, n1, glob = (prep[k] for k in ("is_contract", "img0", "img1", "n0", "n1", "glob"))
            if args.fresh:
                drained, empty = fresh_session(ref, args.log)
                n1.append(f"fresh session: both engines parked, every stats slot and LOST cleared; {drained} queued "
                          "verdict slots drained" + ("" if empty else f" (the FIFO was not seen empty after "
                                                                       f"{FRESH_DRAIN_PACKETS} drains: `drain` before RUN)"))
            else:
                n1.append("the stats slots keep their counts and the IN / OUT FIFOs their queued bytes across this "
                          "load: the new program takes old bytes as its own (--fresh starts from 0 and empty)")
            for p in load_system_packets(glob, {REFEREE: img0, PLAYER: img1}):
                ref.must(p)
            n1.append(f"loaded: Referee {args.referee_source}, Player {args.player_source}; "
                      f"image crc16 referee {refasm.crc16(img0):04x} player {refasm.crc16(img1):04x}")
            if args.run:
                order, why = prep["order"], prep["why"]
                start_both(ref, order, args.settle_ms / 1000, glob=glob)
                n1.append(f"started {order} ({why})")
                log_start(args.log, args.referee_source if is_contract else None, order=order, crc=refasm.crc16(img0))
            print("\n".join(n0 + n1) + ("\nloaded, running" if args.run else "\nloaded"))
        else:
            img, notes, pkts = prep["img"], prep["notes"], prep["pkts"]
            for p in pkts:
                ref.must(p)
            if args.run:
                ok, _, _ = ref.transact(pkt_run(True, e))
                if not ok:
                    raise HostError(f"RUN refused: {decode_status(ref.must(pkt_status(e=e)))}")
                if e == REFEREE:
                    log_start(args.log, args.source if args.source.endswith((".yaml", ".yml")) else None, crc=refasm.crc16(img))
            notes = notes + [f"image crc16 {refasm.crc16(img):04x}"]
            print("\n".join(notes) + ("\nloaded, running" if args.run else "\nloaded"))
    except (HostError, refasm.AsmError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
