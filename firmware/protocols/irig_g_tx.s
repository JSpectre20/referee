; IRIG-G time code generator, DC level shift (IRIG Standard 200-04, 6.6:
; signal G001, 10,000 marks per second, one frame of 100 marks in 10 ms).
; uio0 OUT, push-pull, high = mark. Every 100 us a mark begins; its length
; is its value: 20 us a zero or an index marker, 50 us a one, 80 us the
; reference mark Pr (index 0) and the position marks P1..P9, P0 (index 9,
; 19, ... 99). The start of Pr is the time the frame names.
;
; Host: 19 bytes per frame, in the order of the wire, least significant bit
; first: one byte for index 1..8, then for each of the nine groups after a
; position mark a byte (eight marks) and a second byte: bit 0 the ninth
; mark, bit 1 set in the last group (P9 to P0) only, the rest 0. The host
; does the calendar; the Player adds Pr and the position marks.
; OUT 0 after each frame. With the next frame's first byte queued by then,
; the frames join without a gap; otherwise the line rests low. A byte
; missing inside a frame: OUT 1, the line stays low, and the cut frame is
; lost (flush IN before the next one). Two bytes per millisecond keep up.
; Start the Player first.
.clock_hz 60e6
.equ TC 0
.equ CELL 6000                  ; 100 us
.equ ZERO 1200                  ; 20 us
.equ ONE 3000                   ; 50 us
.equ POS 4800                   ; 80 us

        set  TC, 0
idle:   pull                    ; index 1..8
        je   idle
        mark
.exact
; Every mark begins one clock after DL (a LOOP or JMP issues at DL).
frame:  set  TC, 1              ; Pr
        waitd POS+1
        set  TC, 0
        ldrc 7
        waitd CELL-POS-1
        jmp  bit
bit:    set  TC, 1
        waitd ZERO+1
        sho  TC                 ; a zero ends here
        waitd ONE-ZERO
        set  TC, 0              ; a one ends here
        waitd CELL-ONE-1
        loop bit
        set  TC, 1              ; a position mark
        cmp  0x81, o            ; nine shifts leave the second byte's bit 1 here
                                ; (after index 1..8 it is 0 or 0xFF: not the last)
        waitd POS+1
        set  TC, 0
        jc   last
        pull
        je   late
        pull hi
        je   late
        ldrc 8
        waitd CELL-POS-1
        jmp  bit
last:   ldsr 0
        push o
        pull                    ; the next frame, if the host has it
        je   rest
        waitd CELL-POS-1
        jmp  frame
.endexact
rest:   waitd CELL-POS-1
        jmp  idle
late:   ldsr 1
        push o
        jmp  rest
