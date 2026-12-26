; LIN 2.2A, master with a locally published response at 19200 bit/s.
; Logic TX on uio0. uio1 high identifies the delimiter for the monitor.
; Host supplies N (1..8), protected ID, N payload bytes and checksum.
; A malformed length halts after the break without emitting the header.
; PID parity and checksum flavour depend on the schedule, prepared on
; the host. OUT 0 complete, 1 late or bad N (flush IN before restart).
; Service every 20 us comfortably beats one byte per 521 us.
.clock_hz 60e6
.equ TX 0
.equ TAG 1
.equ BIT 3125
.equ BREAK BIT*14
.equ DELIM BIT*2
.equ START BIT
.equ DATA BIT
        set TX, 1
        set TAG, 0
idle:   pull
        je idle
        mark
        waitd 2
        set TX, 0
        waitd 60
        set TAG, 1
        ldrc 23
        waitd BREAK/25-60
long:   waitd BREAK/25
        loop long
        set TX, 1
        ldrc 10
n8:     cmp 8, o
        jc begin
        loop n7
n7:     cmp 7, o
        jc begin
        loop n6
n6:     cmp 6, o
        jc begin
        loop n5
n5:     cmp 5, o
        jc begin
        loop n4
n4:     cmp 4, o
        jc begin
        loop n3
n3:     cmp 3, o
        jc begin
        loop n2
n2:     cmp 2, o
        jc begin
        loop n1
n1:     cmp 1, o
        jc begin
        set TAG, 0
        jmp fail
begin:  ldsr 0x55
        waitd DELIM-32
        jmp align
more:   pull
        je fail
        waitd BIT-32
align:  waitd 32
send:   set TX, 0
        waitd 60
        set TAG, 0
        waitd START-60
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        sho TX
        waitd DATA
        set TX, 1
        loop more
        waitd BIT
        ldsr 0
        push o
        jmp idle
fail:   ldsr 1
        push o
        halt
