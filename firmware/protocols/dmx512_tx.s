; ANSI E1.11-2024 transmitter at the UART output. uio0 data, uio1 tag
; high across the BREAK exit and MAB exit. Do not connect the tag to DMX.
; IN: 0 for 24 channel values or 1 for 512, followed by the values.
; OUT: 0 complete, 1 late host (discard this packet). The null start code
; is automatic. Keep feeding at 20 us/byte or faster. An external RS-485
; driver is needed. The host schedules refresh and waits for completion.
.clock_hz 60e6
.equ TX 0
.equ TAG 1
.equ BIT 4us
.equ BREAK 176us
.equ MAB 16us
.equ START BIT
.equ DATA BIT
.equ STOP BIT*2+1us          ; 2 stops plus a 1 us mark between slots
        set TX, 1
        set TAG, 0
idle:   pull
        je idle
        cmp 0, o
        jc short
        ldsr 1, hi
        ldrc 255
        jmp begin
short:  ldsr 0, hi
        ldrc 23
begin:  mark
        waitd 2
        set TX, 0
        waitd 60
        set TAG, 1
        waitd BREAK-60
        set TX, 1
        waitd MAB
        set TX, 0
        waitd 60
        set TAG, 0
        waitd BIT*9-60
        set TX, 1
slot:   pull
        je late
        waitd STOP
        set TX, 0
        waitd START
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
        cmp 1, o             ; eight SHOs moved the batch flag from high to low
        jc first
        ldsr 0, hi
        loop slot
        jmp done
first:  ldsr 1, hi
        loop slot
        ldsr 0, hi
        ldrc 255
        jmp slot
done:   waitd STOP
        ldsr 0
        jmp reply
late:   waitd STOP
        ldsr 1
        push o
        halt                 ; flush the partial input before restarting
reply:  push o
        jmp idle
