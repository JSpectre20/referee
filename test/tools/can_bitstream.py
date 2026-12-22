# SPDX-License-Identifier: Apache-2.0
"""Independent Classical CAN source. Bosch CAN Specification 2.0, Part B,
Data Frame and Remote Frame diagrams, CRC Sequence and Message Coding.
No dependency on the assemblers, bench CAN helpers or Player programs.
"""

from dataclasses import dataclass


def remainder(bits):
    """Polynomial long division over GF(2), with the 15 zero bits appended."""
    dividend = int(bits, 2) << 15
    while dividend.bit_length() > 15:
        dividend ^= 0xc599 << (dividend.bit_length() - 16)
    return dividend


@dataclass(frozen=True)
class Frame:
    ident: int
    data: bytes = b""
    extended: bool = False
    request: int | None = None  # remote frame's requested DLC

    @property
    def dlc(self):
        return len(self.data) if self.request is None else self.request

    def body(self):
        ident = format(self.ident, "029b" if self.extended else "011b")
        if self.extended:
            ident = ident[:11] + "11" + ident[11:]  # SRR, IDE
        rtr = int(self.request is not None)
        assert not (rtr and self.data)
        return f"0{ident}{rtr}00{self.dlc:04b}" + "".join(f"{b:08b}" for b in self.data)


class Wire:
    """A transmitter releases the ACK slot. Keep physical offsets for fault injection."""

    def __init__(self, frame, corrupt_crc=False, body=None):
        body = frame.body() if body is None else body
        crc = remainder(body) ^ int(corrupt_crc)
        self.bits, self.stuff, self.real = [], [], []
        run = ""
        for b in body + format(crc, "015b"):
            self.real.append(len(self.bits))
            self.bits.append(int(b))
            run = (run + b) if run.endswith(b) else b
            if len(run) == 5:
                self.stuff.append(len(self.bits))
                run = "0" if b == "1" else "1"
                self.bits.append(int(run))
        self.delimiter = len(self.bits)
        self.ack = self.delimiter + 1
        self.bits += [1] * 13  # CRC delimiter, ACK, delimiter, EOF and intermission

    def render(self, ppm=0, phase=0):
        """Return waveform and bit boundaries. Phase in thousandths of a cycle.
        Quantize each absolute boundary independently, never round the period.
        """
        rate = 1_000_000 + ppm
        edges = [(i * 120_000_000 * 1000 + phase * rate) // (1000 * rate)
                 for i in range(len(self.bits) + 1)]
        levels = [v for v, start, end in zip(self.bits, edges, edges[1:]) for _ in range(end - start)]
        return levels, edges
