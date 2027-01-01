; SAE J1850 VPW transmitter at 10.4 kbit/s, 60 MHz Player, logic side (the
; transceiver input): uio0 TX push-pull, high = active, low = passive.
; uio1 is a logic tag (not J1850): each symbol puts its bit there and reads it
; back, because a bit's level length depends on its value and the Player can
; only branch on a pin or a flag. Every bit is one level, levels alternate:
; passive short (64 us) = 0, passive long (128 us) = 1, active short = 1,
; active long = 0 (SAE J1850 MAY2001, 8.6.2.1, Figure 14). SOF is active 200 us. After the CRC: passive for EOD, EOF
; and IFS (300 us) before the next frame. No IFR, no arbitration (exclusive
; use of the line), no break.
;
; Host: for each byte of the frame (header and data, at most 11): the byte,
; then a flag, 0 = more follow, 1 = the last. The Player appends the CRC
; (SAE J1850 CRC-8: x^8+x^4+x^3+x^2+1, initial all ones, sent inverted).
; OUT 0 after each frame and its IFS. A byte or flag missing when due: OUT 1,
; TX passive, halt (flush and restart). Start the Player first.
.clock_hz 60e6
.equ TX 0
.equ TAG 1
.equ SHORTK 239                 ; 64 us = 240 x 16 clocks; K = DUR/16 - 1 (below)
.equ LONGK 479                  ; 128 us
.equ SOFK 749                   ; 200 us
.equ RB 13                      ; the tag reads back 3 clocks after SHO; 13 aligns the 16s
.equ POLYHI 0x1D

        set  TX, 0
        set  TAG, 0
        crcp 0x00
        crcp POLYHI, hi         ; x^4+x^3+x^2+1 below x^8, left-aligned: 0x1D00
idle:   pull hi                 ; first byte
        je   idle
f1:     pull                    ; its flag
        je   f1
        bsc  sho, ones          ; L <- 0xFF.., the CRC follows the data SHOs
        ldrc 3                  ; four symbol pairs per byte
        set  TX, 1              ; SOF
        mark
        waitd RB
        tmo  SOFK, x16
        waits
        jmp  dp

; Every symbol: TX changes at T, MARK at T+1 (DL), the bit goes to the tag and
; is read back at T+1+RB; the bit picks `tmo DUR/16-1, x16`, so TO = T+1+RB+
; DUR-16 = T+DUR-2 whatever the path; WAITS ends then, the JMP after it issues
; at T+DUR-1 and the next SET at exactly T+DUR (WAITS on the Player is a pure
; timeout; the bookkeeping in between only has to finish before TO).
dp:     set  TX, 0              ; data, passive: a 0 is short, a 1 long
        mark
        sho  TAG, msb
        waitd RB
        tstp TAG
        jnc  dp1
        tmo  LONGK, x16
        jmp  dpw
dp1:    tmo  SHORTK, x16
dpw:    waits
        jmp  da

da:     set  TX, 1              ; data, active: a 1 is short, a 0 long
        mark
        sho  TAG, msb
        waitd RB
        tstp TAG
        jnc  da1
        tmo  SHORTK, x16
        jmp  dab
da1:    tmo  LONGK, x16
dab:    loop dan                ; more pairs in this byte (TO is set: the rest is free)
        cmp  1, hi, o           ; byte done: its flag is now in SRO[15:8]
        jc   dac
        pull hi
        je   late
        pull
        je   late
        ldrc 3
dan:    waits
        jmp  dp
dac:    ldrc 3
        waits
        jmp  cp

; CRC symbols: `sho crc` puts L[15] on the tag; the CRC is sent inverted, so a
; tag of 0 is a CRC bit of 1 (on the wire).
cp:     set  TX, 0              ; CRC, passive: a 0 (tag 1) is short
        mark
        sho  TAG, crc
        waitd RB
        tstp TAG
        jc   cp1
        tmo  LONGK, x16
        jmp  cpw
cp1:    tmo  SHORTK, x16
cpw:    waits
        jmp  ca

ca:     set  TX, 1              ; CRC, active: a 1 (tag 0) is short
        mark
        sho  TAG, crc
        waitd RB
        tstp TAG
        jc   ca1
        tmo  SHORTK, x16
        jmp  cab
ca1:    tmo  LONGK, x16
cab:    loop can
        waits
        jmp  eod
can:    waits
        jmp  cp

eod:    set  TX, 0              ; EOD, EOF and IFS: 300 us or more
        set  TAG, 0
        mark
        tmo  1023, x16
        waits
        tmon 103, x16
        waits
        ldsr 0
        push o
        jmp  idle

late:   waits                   ; finish the symbol in progress (TO is set), so no runt
        nop                     ; at T+DUR, as a next symbol would
        set  TX, 0
        set  TAG, 0
        ldsr 1
        push o
        halt
