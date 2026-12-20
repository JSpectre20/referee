; PS/2 device link, uio0 Clock and uio1 Data both open drain with pull-ups.
; IN: one raw byte per frame. The PS/2 host can request a transfer even
; with bytes queued. OUT: 0 sent, 1 followed by received byte, 2 parity
; error, 3 missing stop, 4 TX interrupted, 5 RX interrupted. Drain OUT.
; For a multi-byte code, submit one byte at a time and replay the whole
; code on 4. The controller handles scan sets and command responses.
; Sampled inhibit detection cannot resolve a race within a few clocks
; of the device's own falling edge. Invalid parity or stop gets no ACK.
; Empty idle polls can set IN_UNDERRUN.
.clock_hz 60e6
.equ CLK 0
.equ DATA 1
.equ LOW 33us
.equ HOLD 20us
.equ SETUP 20us

        set  CLK, 1
        set  DATA, 1
        crcp 0x80, hi          ; L[15] = 1 XOR all eight bits (odd parity)
idle:   tmon 60us
        waitp CLK, 0           ; continuous idle high before a new start
        jnt  idle
        tstp DATA
        jnc  receive           ; host holds Data low after releasing Clock
        pull
        je   idle
        bsc  sho, ones
        ldsr 0, hi             ; SRO[15:8] fills with ones after eight SHO
        mark
        waitd 2
        set  DATA, 0           ; start

.exact
clock:  waitd SETUP-4
        tstp CLK              ; detect host inhibit during setup too
        jnc  interrupted
        waitd 4
        set  CLK, 0
        waitd LOW
        set  CLK, 1
        waitd HOLD-12
        cmp  2, hi, o
        jc   sent              ; last falling edge already sampled stop
        tstp CLK
        jnc  interrupted
        cmp  0xff, hi, o
        jc   parity
        cmp  1, hi, o
        jc   stop
        waitd 12
        sho  DATA
        jmp  clock
parity: waitd 12
        sho  DATA, crc
        ldsr 1, hi
        jmp  clock
stop:   waitd 12
        set  DATA, 1
        ldsr 2, hi
        jmp  clock
.endexact
sent:   ldsr 0
reply:  push o
        jmp  idle
interrupted:
        set  DATA, 1
        ldsr 4
        jmp  reply

; The start is the request itself. The host changes Data during Clock
; low. Sample in the following high phase. Save parity status in SRO
; while the received byte stays intact in SRI[15:8].
receive:
        bsc  shi, ones
        ldrc 7
        ldsr 0                 ; 0 data, FF parity, 1 good parity, 2 bad parity
        mark
rx:     waitd SETUP
        set  CLK, 0
        waitd LOW
        set  CLK, 1
        waitd HOLD
        tstp CLK
        jnc  abort
        cmp  0, o
        jnc  tail
        shi  DATA
        loop rx
        ldsr 0xff
        jmp  rx
tail:   cmp  0xff, o
        jnc  rx_stop
        ldsr 1
        tstp DATA
        jz   odd
        jc   rx
        jmp  bad
odd:    jnc  rx
bad:    ldsr 2
        jmp  rx
rx_stop: tstp DATA
        jnc  missing
        cmp  2, o
        jc   reply
        set  DATA, 0           ; ACK starts while Clock is high
        waitd SETUP
        set  CLK, 0
        waitd LOW
        set  CLK, 1
        set  DATA, 1
        push o
        push hi
        jmp  idle
abort:  ldsr 5
        jmp  reply
missing: ldsr 3
        push o
missing_wait:
        tmon 250us
        waitp DATA, 1
        jt   missing_wait
        jmp  idle
