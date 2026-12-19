# SPDX-License-Identifier: Apache-2.0
"""Host-side helpers of tools/referee_host.py for the bit-serial firmware (CP4).

- the marker / byte protocol against a bit-level model of what the firmware does with SRO
  and SRI (sho msb then shi msb, once per bit), for every byte;
- set_equ (the SPI mode's CPOL override) and its error for an unknown name;
- the real-hardware sequences (Referee.i2c_write, i2c_read, spi_frame) against a fake
  chip that speaks the firmware's IN / OUT protocol, with a byte-level EEPROM and an
  SPI echo target behind it. The firmware itself is tested on the RTL (test/test.py);
  this checks the host code that only real hardware would otherwise exercise.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import referee_host as host  # noqa: E402


def firmware_bits(tx, rx_bits):
    """What i2c_controller.s / spi_cpha*.s do for one byte (ISA v1 A): `pull hi` puts it in
    SRO[15:8]; per bit, `sho msb` (the bit out is SRO[15]; SRO shifts left, 1 in) then `shi msb`
    (SRI shifts left, the sample in); `push` sends SRI[7:0]. Returns (bits sent, OUT byte)."""
    sro, sri, sent = tx << 8, 0xA5C3, []
    for s in rx_bits:
        sent.append(sro >> 15 & 1)
        sro = (sro << 1 | 1) & 0xFFFF
        sri = (sri << 1 | s) & 0xFFFF
    return sent, sri & 0xFF


def test_full_duplex_every_byte():
    assert host.SPI_DATA != host.SPI_END
    for t in range(256):
        for r in (0x00, 0xFF, 0xA5, t ^ 0x5A):
            sent, got = firmware_bits(t, [r >> (7 - k) & 1 for k in range(8)])
            assert sum(b << (7 - k) for k, b in enumerate(sent)) == t, "MSB first, every data bit"
            assert got == r


def test_set_equ():
    src = ".equ CPOL 0   ; idle level\n.equ HALF 500ns\n        set 4, CPOL\n"
    out = host.set_equ(src, {"CPOL": 1})
    assert ".equ CPOL 1   ; idle level" in out and ".equ HALF 500ns" in out
    with pytest.raises(host.HostError):
        host.set_equ(src, {"CPHA": 1})
    for f in ("spi_cpha0.s", "spi_cpha1.s"):
        text = (Path(__file__).resolve().parents[2] / "firmware" / "engine" / f).read_text()
        for cpol in (0, 1):
            glob, img, _ = host.build(text, host.pin_config("4:pp,5:pp,6:pp"), equ={"CPOL": cpol})
            assert img[host.refasm.claims_addr(0)] == (1 << 4 | 1 << 5 | 1 << 6), "claims SCK, MOSI, CS"


class FakeChip(host.Referee):
    """The firmware's IN / OUT protocol with a byte-level bus behind it (no serial port)."""

    def __init__(self, i2c_addr=0x50, stuck_at=None):
        """stuck_at: the controller halts (a target held SCL low) when this command comes."""
        self.inq, self.outq, self.stuck_at, self.halted = [], [], stuck_at, False
        self.mem, self.ptr, self.addr = bytearray(range(256)), 0, i2c_addr
        self.phase = "idle"  # I2C: idle | addr | ack_due | write | read
        self.spi_frames, self.spi_cur = [], None

    def transact(self, pkt, extra=0):
        if pkt[0] == 0x50:  # push
            if len(self.inq) >= 4:
                return False, 0, b""
            self.inq.append(pkt[2])
            self._run()
            return True, 0, b""
        if pkt[0] == 0x70:  # pop
            return (True, self.outq.pop(0), b"") if self.outq else (False, 0, b"")
        if pkt[0] == 0x51:  # status: bit 7 = running
            return True, 0 if self.halted else 0x80, b""
        raise AssertionError(f"unexpected packet {pkt.hex()}")

    def _run(self):
        while self.inq and not self.halted:
            c = self.inq[0]
            if c == self.stuck_at:
                self.halted = True
                return
            if c in (host.I2C_START, host.I2C_STOP):
                self.inq.pop(0)
                self.phase = "addr" if c == host.I2C_START else "idle"
                if c == host.I2C_STOP:
                    self.outq.append(0x00)
            elif c == host.I2C_XFER:
                if len(self.inq) < 2:
                    return
                _, t = self.inq.pop(0), self.inq.pop(0)
                if self.phase == "read":  # open drain: SDA is the AND of both ends
                    s = t & self.mem[self.ptr]
                    self.ptr = (self.ptr + 1) & 0xFF
                else:
                    s = t
                    if self.phase == "addr":
                        self.rw, self.ours = t & 1, (t >> 1) == self.addr
                        self.first = True
                    elif self.phase == "write":
                        if self.first:
                            self.ptr, self.first = t, False
                        else:
                            self.mem[self.ptr] = t
                            self.ptr = (self.ptr + 1) & 0xFF
                    self.ack_from = self.phase
                self.outq.append(firmware_bits(t, [s >> (7 - k) & 1 for k in range(8)])[1])
            elif c in (host.I2C_ACK, host.I2C_NACK):
                self.inq.pop(0)
                if self.phase == "addr":
                    sample = 0 if self.ours else 1
                    self.phase = ("read" if self.rw else "write") if self.ours else "idle"
                elif self.phase == "write":
                    sample = 0
                else:  # read: the controller's own ACK / NACK
                    sample = 0 if c == host.I2C_ACK else 1
                self.outq.append(0xFE | sample)
            else:  # SPI frames (marker + byte / end marker): an echo target, one byte late
                if c == host.SPI_END:
                    self.inq.pop(0)
                    self.spi_frames.append(self.spi_cur or [])
                    self.spi_cur = None
                    continue
                if len(self.inq) < 2:
                    return
                assert self.inq.pop(0) == host.SPI_DATA
                t = self.inq.pop(0)
                if self.spi_cur is None:
                    self.spi_cur = []
                r = self.spi_cur[-1] if self.spi_cur else 0xEE
                self.spi_cur.append(t)
                self.outq.append(firmware_bits(t, [r >> (7 - k) & 1 for k in range(8)])[1])


def test_i2c_write_read_and_nack():
    chip = FakeChip(0x50)
    assert chip.i2c_write(0x50, 0x10, [0xA5, 0x3C]) == [0, 0, 0, 0]
    assert chip.mem[0x10:0x12] == bytes([0xA5, 0x3C])
    assert chip.i2c_read(0x50, 0x10, 2) == [0xA5, 0x3C]
    assert chip.i2c_write(0x51, 0x00, [0x55]) == [1], "a wrong address is NACKed and the write stops"
    with pytest.raises(host.HostError):
        chip.i2c_read(0x51, 0x00, 1)


def test_spi_frame():
    chip = FakeChip()
    assert chip.spi_frame([0x9F, 0x01, 0x02]) == [0xEE, 0x9F, 0x01], "full duplex: the echo comes one byte late"
    assert chip.spi_frames == [[0x9F, 0x01, 0x02]]


def test_cli_parses():
    with pytest.raises(SystemExit):  # --port is required; the subcommands exist
        host.main(["i2c-write", "50", "10", "a5"])


def test_two_engine_packets():
    """Engine numbers in the packets (src/host_port.v): 'W' writes the Referee's image and
    'w' the Player's, with the low 8 bits of the 10-bit image address in A (format 6; the
    bank 'H' gives the top 2); r / C take sel 1 + e; loading the global config halts both
    engines first; an engine-only load halts only that engine and leaves the config alone."""
    assert host.pkt_write_engine(5, 0x1234, e=1) == bytes([0x77, 0x05, 0x12, 0x34])
    assert host.pkt_write_engine(150, 0xABCD, e=0) == bytes([0x57, 150, 0xAB, 0xCD])
    with pytest.raises(host.HostError):
        host.pkt_write_engine(0, 0, e=2)
    with pytest.raises(host.HostError, match="8 bits"):
        host.pkt_write_engine(256, 0, e=0)  # a 10-bit address needs the bank
    assert host.pkt_run(True, host.PLAYER) == bytes([0x52, 1, 1, 0])
    assert host.engine_words(0) == host.refasm.program_words(0) + 39
    with pytest.raises(host.HostError):
        host.load_packets(host.refasm.global_image(), [0] * (host.engine_words(0) + 1), e=1)
    img = [0] * host.engine_words(1)
    pk = host.load_packets(host.refasm.global_image(), img, e=1)
    assert pk[:2] == [host.pkt_run(False, 0), host.pkt_run(False, 1)], "the config needs both halted"
    assert pk[-1] == host.pkt_crc(2, host.refasm.crc16(img)), "sel 2 = engine 1"
    pe = host.load_engine_packets(img, 1)
    assert pe[0] == host.pkt_run(False, 1) and not any(p[0] == 0x47 for p in pe), "no global writes"
    assert host.pin_config("2:od,3:od", 1) == {2: (2, 2), 3: (2, 2)}
    assert host.mux_config("0:uio3,1:uio2") == [4, 3, 0, 0]


def test_bank_packets_and_banked_load():
    """Post-tag diff 4 (SRAM step 2): 'H' e op bank; a banked load sets bank 0 first, the next
    bank at every 256th word, and bank 0 again at the end; every image word is written exactly
    once at its own 10-bit address; the engine CRC is read at 1023 = bank 3, 'r' 0xFF."""
    assert host.pkt_bank(1) == bytes([0x48, 1, 0, 0])
    assert host.pkt_bank(0, 3) == bytes([0x48, 0, 1, 3])
    for e in (0, 1):
        img = [(0x1000 * e + a) & 0xFFFF for a in range(551)]  # a 512-word engine's image
        pk = host.engine_write_packets(e, 0, img)
        banks = [p for p in pk if p[0] == 0x48]
        assert banks == [host.pkt_bank(e, 0), host.pkt_bank(e, 1), host.pkt_bank(e, 2), host.pkt_bank(e, 0)]
        bank, seen = None, {}
        for p in pk:  # replay the packets as the chip would address them
            if p[0] == 0x48:
                bank = p[3]
            else:
                assert p[0] == (0x77 if e else 0x57)
                seen[bank * 256 + p[1]] = p[2] << 8 | p[3]
        assert seen == dict(enumerate(img)) and bank == 0
        small = host.engine_write_packets(e, 0, img[:151])  # a 112-word image: bank 0 only
        assert [p for p in small if p[0] == 0x48] == [host.pkt_bank(e, 0)] and len(small) == 152
        b, lo, hi = host.engine_read_packets(e, host.ENGINE_CRC)
        assert (b, lo, hi) == (host.pkt_bank(e, 3), bytes([0x72, 1 + e, 0xFF, 0]), bytes([0x72, 1 + e, 0xFF, 1]))
        assert host.engine_read_packets(e, 300)[0] == host.pkt_bank(e, 1)
        assert host.engine_read_packets(e, 300)[1] == bytes([0x72, 1 + e, 44, 0])


class FakeBankedChip(host.Referee):
    """The host port's banked image addressing (no serial port): 'H', 'W' / 'w', 'r'."""

    def __init__(self, n):
        self.e, self.n, self.bank = 0, n, [0, 0]
        self.img = [[0] * n, [0] * n]
        self.crc = [0x1234, 0xBEEF]

    def transact(self, pkt, extra=0):
        c, a, b, d = pkt
        if c == 0x48:
            if a > 1 or b > 1 or (b == 1 and d > 3):
                return False, c, b""
            if b == 1:
                self.bank[a] = d
            return True, self.bank[a], b""
        if c in (0x57, 0x77):
            e = int(c == 0x77)
            addr = self.bank[e] * 256 + a
            if addr >= self.n:
                return False, c, b""
            self.img[e][addr] = b << 8 | d
            return True, a, b""
        if c == 0x72:
            e = a - 1
            addr = self.bank[e] * 256 + b
            w = self.crc[e] if addr == 1023 else self.img[e][addr] if addr < self.n else None
            return (False, c, b"") if w is None else (True, (w >> 8) if d else (w & 0xFF), b"")
        raise AssertionError(pkt.hex())


def test_banked_readback_and_crc_read():
    n = host.engine_words(1)  # (551 at the default 512 words: three banks)
    chip = FakeBankedChip(n)
    img = [(a * 7 + 3) & 0xFFFF for a in range(n)]
    for p in host.engine_write_packets(1, 0, img):
        chip.must(p)
    assert chip.img[1] == img and chip.bank == [0, 0]
    words, crc = chip.read_image(1)
    assert words == img and crc == 0xBEEF and chip.bank == [0, 0]
    assert chip.read_engine(n - 1, 1) == img[n - 1] and chip.read_engine(host.ENGINE_CRC, 0) == 0x1234
    assert chip.bank == [0, 0], "the helpers leave the bank at 0"
    with pytest.raises(host.HostError):
        chip.must(host.pkt_bank(0, 4))  # bank 4 does not exist: NAK


def test_every_contract_loads_through_the_host_tool():
    """F3 of the review of 19 December: a compiled contract could not go through the host's assembler
    (`unknown directive .bus`). It now has its own path: the same image as the compiler's, and the chip's
    RUN check accepts it (on the reference model: the global words from the tool's packets, the image
    written word by word)."""
    import contract
    import refmodel

    names = sorted((ROOT / "contracts").glob("*.yaml"))
    assert len(names) >= 5
    for path in names:
        img, notes = host.contract_image(path)
        prog = contract.Program(contract.Contract(path.read_text()), words=host.refasm.program_words(0))
        assert img == prog.asmb.image(prog.words) and "channel 0" in notes[0], path.name
        m = refmodel.Model()
        glob = host.refasm.global_image({}, host.mux_config("0:uio0"))
        for p in host.load_system_packets(glob, {host.REFEREE: img}):
            if p[0] == ord("G"):
                assert m.write_global(p[1], p[2] << 8 | p[3])
        for a, w in enumerate(img):
            assert m.write_engine(a, w)
        assert m.set_crc(0, host.refasm.crc16(glob)) and m.set_crc(1, host.refasm.crc16(img))
        assert m.run(), path.name


def test_a_bad_contract_is_a_host_error(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nlines: {A: {rise: scope 5ns, fall: scope 5ns}}\nrules: {r: {from: A rise, to: A fall, min: 1us}}\n")  # no bus
    with pytest.raises(host.HostError, match="bad.yaml"):
        host.contract_image(bad)


@pytest.mark.parametrize("at", [host.I2C_XFER, host.I2C_NACK, host.I2C_STOP])
@pytest.mark.parametrize("op", ["write", "read"])
def test_a_stuck_bus_is_named_on_every_i2c_step(op, at, monkeypatch):
    """The controller halts when a target holds SCL low too long (i2c_controller.s): whichever step it
    happens in, on a write or a read, STOP included, the host says so instead of a bare timeout."""
    chip = FakeChip(0x50, stuck_at=at)
    monkeypatch.setattr(chip, "pop_out", lambda timeout=1.0: host.Referee.pop_out(chip, timeout=0.01))
    monkeypatch.setattr(chip, "push_in", lambda byte, timeout=1.0: host.Referee.push_in(chip, byte, timeout=0.01))
    with pytest.raises(host.HostError, match="stuck bus"):
        chip.i2c_write(0x50, 0x10, [1, 2]) if op == "write" else chip.i2c_read(0x50, 0x10, 2)
