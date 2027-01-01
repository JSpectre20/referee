; DShot300 transmitter, 60 MHz Player, one push-pull output (uio0), idle low.
; Profile: Betaflight's DSHOT guide (nominal bit 3.333 us, high 1.25 us for a
; zero and 2.5 us for a one, 16 bits MSB first). The guide gives nominal
; targets only; contracts/dshot.yaml states this fixture's tolerances.
;
; Host: two bytes per frame, value >> 4 then (value & 15) << 4, where value =
; throttle << 1 | telemetry request (12 bits; 0 = disarmed, 1..47 commands,
; 48..2047 throttle). The Player appends the 4-bit checksum itself: the XOR
; of the three nibbles is the remainder of value * x^4 by x^4 + 1, so the CRC
; unit with POLY = x^4 + 1 computes it. OUT 0 after each frame and its gap.
; No bidirectional (inverted) mode, no telemetry wire. Start the Player first:
; the pad can be high for one clock at RUN.
.clock_hz 60e6
.equ TX 0
.equ BIT 200                   ; 3.333 us
.equ T0H 75                    ; 1.25 us
.equ T1H 150                   ; 2.5 us
.equ GAP 20us                  ; low after the last bit before the next frame
.equ POLYHI 0x10

        set  TX, 0
        crcp 0x00
        crcp POLYHI, hi        ; x^4 + 1 without its top term, left-aligned: 0x1000
idle:   pull hi
        je   idle
low:    pull
        je   low
        bsc  sho, zeros
        ldrc 11                ; 12 value bits
        mark
.exact
dtail:  waitd BIT-T1H          ; loop and ldrc fit in the low tail
dbit:   set  TX, 1
        waitd T0H
        sho  TX, msb           ; a zero falls here, a one stays high
        waitd T1H-T0H
        set  TX, 0
        loop dtail
        ldrc 3                 ; 4 checksum bits
ctail:  waitd BIT-T1H
cbit:   set  TX, 1
        waitd T0H
        sho  TX, crc
        waitd T1H-T0H
        set  TX, 0
        loop ctail
        waitd BIT-T1H          ; complete the last bit period
.endexact
        waitd GAP
        ldsr 0
        push o
        jmp  idle
