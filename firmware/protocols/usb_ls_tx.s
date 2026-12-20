; USB low-speed digital packet source. Player at 60 MHz. uio0 D+ and
; uio1 D- push-pull, read back locally. Feed a logic analyzer or PHY,
; never drive a shared USB cable directly. Idle J is held between packets.
;
; IN: length 1..4 followed by that many bytes, PID first, including any
; CRC (host supplied). Send a burst with at most 20 us between bytes and
; wait for OUT before starting another. After taking the length we allow
; 90 us for all four FIFO positions to fill. No mid-packet host service
; required. OUT: 0 sent, 1 short input (truncated packet, HALT; discard
; late input and restart), 2 invalid length (only the length consumed).
; Polling an empty FIFO while idle can set IN_UNDERRUN.
;
; NRZI with two consecutive outputs. POLY = 0x8000 and INIT_ONES give
; L = 0x8000. Shift bit b to the currently high pin. The feedback bit
; 1 XOR b becomes L[15], so SHO CRC writes the complement to the other
; pin one cycle later without consuming another bit. A zero changes J/K
; through one clock of SE0. A one changes neither pin. No third pin.
.clock_hz 60e6
.equ DP 0
.equ DM 1
.equ BIT 40
.equ MID 16
.equ EOP 80
.equ LEAD 90us

        set  DP, 0
        set  DM, 1
        crcp 0
        crcp 0x80, hi
idle:   pull
        je   idle
        cmp  1, o
        jc   one
        cmp  2, o
        jc   two
        cmp  3, o
        jc   three
        cmp  4, o
        jc   four
        ldsr 2
        push o
        jmp  idle
one:    ldrc 1
        jmp  sync
two:    ldrc 2
        jmp  sync
three:  ldrc 3
        jmp  sync
four:   ldrc 4
sync:   ldsr 0x80              ; 00000001 on the wire, LSB first
        mark
        waitd LEAD
        shi  DP, msb           ; idle J precedes K, bounding prior history
        jmp  byte

.exact
next:   pull
        je   short
byte:   ldsr 0, hi             ; filled with ones after exactly eight shifts
bit:    bsc  sho, ones
        tstp DP
        jc   from_k
        waitd BIT-MID
        sho  DM
        sho  DP, crc
        jmp  sample
from_k: waitd BIT-MID
        sho  DP
        sho  DM, crc
sample: waitd MID
        shi  DP, msb           ; seven identical symbols = six consecutive ones
        cmp  0
        jc   stuff_k
        cmp  0x80
        jc   stuff_k
        cmp  0x7f
        jc   stuff_j
        cmp  0xff
        jc   stuff_j
check:  cmp  0xff, hi, o
        jnc  bit
        loop next
        ldsr 0
        jmp  end
stuff_k: waitd BIT-MID
        set  DM, 0
        set  DP, 1
        jmp  sample
stuff_j: waitd BIT-MID
        set  DP, 0
        set  DM, 1
        jmp  sample
short:  ldsr 1
end:    tstp DP
        jc   end_k
        waitd BIT-MID
        set  DM, 0
        jmp  se0
end_k:  waitd BIT-MID
        set  DP, 0
se0:    waitd EOP
        set  DM, 1
        waitd BIT
.endexact
        push o
        cmp  0, o
        jc   idle
        halt
