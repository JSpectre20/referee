; Synchronous HDLC line driver for PPP (RFC 1662), 60 MHz Player, 100 kHz.
; uio0 CLK and uio1 DATA, push-pull. The clock runs all the time; DATA
; changes LAG clocks after each falling edge and is sampled by the receiver
; on the rising edge (a Zilog Z85C30 with an external TRxC receive clock,
; NRZ). Bits leave least significant first.
;
; Host: the frame as (bits, n) pairs, n = 1..8 of the byte's low bits: the
; frame already stuffed (a 0 after five 1s), with its FCS and closing flag,
; as RFC 1662 builds it. Before its last pair, the host sends (any, 0): "the
; next pair ends the frame"; the Player then waits for that pair (CLK held
; low), sends it and gives OUT 0. Between frames the Player sends flags (7Eh)
; as time fill, so a frame opens after a whole flag. Inside a frame the next
; pair must already be in IN when a pair's bits are out (80 us for 8 bits):
; at one host byte per 20 us it is; slower than one per 40 us it is not, and
; the Player aborts the frame (eight ones), sends OUT 1 and returns to flags.
; After OUT 1 the host must stop sending that frame: its remaining pairs
; would go out as a new frame with a bad FCS and earn their own OUT 0,
; which is not a success.
; A late n only stretches one CLK low. The CRC register holds one bit of
; state, "the last pair": L = 0 (Z) normally, all ones after the marker.
; Start the Player first.
.clock_hz 60e6
.equ CLK 0
.equ DATA 1
.equ HALF 300                   ; 100 kHz
.equ LAG 20                     ; data change after a falling edge
.equ FLAG 0x7E                  ; time fill

        set  CLK, 0
        set  DATA, 0
        bsc  off, zeros         ; Z: not the last pair
        mark
idle:   pull                    ; a frame?
        jne  getn
        ldsr FLAG               ; time fill
        ldrc 7
fbit:   waitd LAG               ; DL: the last falling edge
        sho  DATA               ; SRO[0], least significant first
        waitd HALF-LAG
        set  CLK, 1
        waitd HALF
        set  CLK, 0
        loop fbit
        jmp  idle
getn:   pull hi                 ; n in SRO[15:8]
        jne  gotn
nw:     pull hi                 ; late n: CLK waits low (a longer low is allowed)
        je   nw
        mark                    ; then the schedule restarts from now
gotn:   cmp  0, hi, o
        jc   last
        cmp  8, hi, o
        jc   n8
        cmp  7, hi, o
        jc   n7
        cmp  6, hi, o
        jc   n6
        cmp  5, hi, o
        jc   n5
        cmp  4, hi, o
        jc   n4
        cmp  3, hi, o
        jc   n3
        cmp  2, hi, o
        jc   n2
        ldrc 0
        jmp  dbit
n2:     ldrc 1
        jmp  dbit
n3:     ldrc 2
        jmp  dbit
n4:     ldrc 3
        jmp  dbit
n5:     ldrc 4
        jmp  dbit
n6:     ldrc 5
        jmp  dbit
n7:     ldrc 6
        jmp  dbit
n8:     ldrc 7
dbit:   waitd LAG
        sho  DATA
        waitd HALF-LAG
        set  CLK, 1
        waitd HALF
        set  CLK, 0
        loop dbit
        jnz  fend               ; that was the last pair
        pull                    ; the next pair of this frame
        jne  getn
        ldsr 1                  ; underrun: OUT 1, abort with eight ones
        push o
        ldsr 0xFF
        ldrc 7
        jmp  fbit
last:   bsc  off, ones          ; the next pair is the last (L != 0)
        pull
        jne  getn
lw:     pull                    ; late: wait for it (CLK held low)
        je   lw
        mark                    ; then the schedule restarts from now
        jmp  getn
fend:   bsc  off, zeros
        ldsr 0
        push o
        jmp  idle
