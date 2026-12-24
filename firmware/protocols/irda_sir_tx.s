; IrDA SIR transmitter (physical layer), 115.2 kbit/s, 60 MHz Player. uio0
; push-pull drives the IR LED driver's input: high = light. Each UART bit
; (start, 8 data LSB first, stop) is a cell of 521 clocks (115,163 bit/s,
; -0.03 %); a zero is a pulse of 98 clocks (3/16 of a bit, 1.63 us) from 7/16
; of its cell, a one is no pulse. Idle and stop: no light.
;
; Host: each byte INVERTED (~b): the Player shifts it out LSB first with
; `sho`, so a data zero drives the pulse without a branch. Bytes may come at
; any pace; between them the line idles. The host builds any IrLAP framing
; (XBOFs, BOF 0xC0, escapes, FCS, EOF 0xC1). No receive, no rate change.
; Start the Player first: the pad can be high for one clock at RUN.
.clock_hz 60e6
.equ TX 0
.equ CELL 521
.equ OFF 228                    ; 7/16 of a cell
.equ PULSE 98                   ; 3/16 of a cell

        set  TX, 0
idle:   pull
        je   idle
        mark
        waitd 2
.exact
start:  set  TX, 1              ; start bit: a pulse
        waitd PULSE
        set  TX, 0
        ldrc 7
tail:   waitd CELL-PULSE
bit:    sho  TX                 ; ~data bit: 1 = pulse
        waitd PULSE
        set  TX, 0
        loop tail
        waitd CELL-PULSE        ; the stop bit's slot: no pulse
        pull
        je   stop
        waitd CELL              ; the next start bit, back to back
        set  TX, 1
        waitd PULSE
        set  TX, 0
        ldrc 7
        jmp  tail
.endexact
stop:   waitd CELL              ; finish the stop cell before idling: a byte that
        jmp  idle               ; comes now must not cut the stop bit short
