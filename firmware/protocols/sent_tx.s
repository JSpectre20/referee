; SENT fast channel, 60 MHz. One transmitter, uio0 push-pull into a logic
; input. No pause pulse. One byte per nibble, in wire order: status, six
; data, then the host's recommended CRC-4 (seed 5, data only, augmented).
; At one accepted byte per 20 us the 168 us sync fills IN, then the Player
; needs at most one byte per 36 us. Drain one OUT byte per frame.
;
; 00: CRC period sent. Its closing fall also starts the next sync. If
; no status is queued at the end of that low, idle high until a fresh
; burst. Empty polls can set IN_UNDERRUN. 01: missing byte within a frame
; or value > 15. Line high, HALT. Discard residual input before restarting.
.clock_hz 60e6
.equ TX 0
.equ TICK 3us
.equ SYNC 56*TICK
.equ LOW 6*TICK
.equ BASE 12*TICK

        set  TX, 1
idle:   pull
        je   idle
        mark
        waitd 2
        set  TX, 0
        waitd LOW
        set  TX, 1
.exact
sync:   ldrc 7
        waitd SYNC-LOW
        set  TX, 0
        waitd LOW
        set  TX, 1
; Each mismatch adds one tick to the absolute deadline. The comparisons
; and branches fit inside the waits, including the path for value zero.
encode: cmp  0, o
        jc   base
        waitd TICK
        cmp  1, o
        jc   base
        waitd TICK
        cmp  2, o
        jc   base
        waitd TICK
        cmp  3, o
        jc   base
        waitd TICK
        cmp  4, o
        jc   base
        waitd TICK
        cmp  5, o
        jc   base
        waitd TICK
        cmp  6, o
        jc   base
        waitd TICK
        cmp  7, o
        jc   base
        waitd TICK
        cmp  8, o
        jc   base
        waitd TICK
        cmp  9, o
        jc   base
        waitd TICK
        cmp  10, o
        jc   base
        waitd TICK
        cmp  11, o
        jc   base
        waitd TICK
        cmp  12, o
        jc   base
        waitd TICK
        cmp  13, o
        jc   base
        waitd TICK
        cmp  14, o
        jc   base
        waitd TICK
        cmp  15, o
        jnc  fault
base:   waitd BASE-LOW
        set  TX, 0
        waitd LOW
        set  TX, 1
        loop more
        ldsr 0
        push o
        pull
        je   idle
        jmp  sync
more:   pull
        jne  encode
.endexact
fault:  ldsr 1
        push o
        halt
