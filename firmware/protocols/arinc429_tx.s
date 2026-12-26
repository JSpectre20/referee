; ARINC 429 high-speed transmitter, logic side, 60 MHz Player. Two push-pull
; rails ahead of a line driver: A (uio0) high = HI, B (uio1) high = LO, both
; low = NULL. 100 kbit/s: each cell is 5 us active, 5 us NULL; 32 cells per
; word, then at least four cells of NULL.
;
; Host: 8 bytes per word, in transmission order. Each byte carries four cells,
; least significant pair first: bit 2k = A, bit 2k+1 = B of a cell (one-hot,
; so a byte is never 0xFF). The host orders the label (bit 1 = its most
; significant bit) and sets the odd parity of bit 32; the test's decoder
; checks both. OUT 0 after each word and its gap. A byte missing when its
; four cells are due: OUT 1, both rails NULL, halt (flush and restart).
; The host must keep up inside a word: at least one byte per 40 us (two
; bytes per eight cells); at one byte per 20 us it stays ahead.
; Start the Player first: a pad can be high for one clock at RUN.
.clock_hz 60e6
.equ A 0
.equ B 1
.equ HALF 300                   ; 5 us
.equ CELL 600                   ; 10 us
.equ GAP 4*CELL                 ; four NULL cells after the last one

        set  A, 0
        set  B, 0
idle:   pull
        je   idle
hi1:    pull hi
        je   hi1
        ldrc 31                 ; 32 cells
        mark
.exact
tail:   waitd CELL-HALF
cell:   sho  A                  ; A <- SRO[0]: HI for a one
        sho  B                  ; B <- the next host bit (one-hot: the host sends the complement)
        waitd HALF
        set  A, 0               ; NULL half (only the active rail falls)
        set  B, 0
        loop more
        jmp  done
more:   cmp  0xFF, o            ; 16 shifts refill SRO with ones; data bytes are never 0xFF
        jnc  tail
        pull
        je   late
        pull hi
        je   late
        jmp  tail
.endexact
done:   waitd CELL-HALF+GAP
        ldsr 0
        push o
        jmp  idle

late:   ldsr 1
        push o
        halt
