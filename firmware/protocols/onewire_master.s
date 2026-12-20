; Standard-speed 1-Wire master, 60 MHz. uio0 open drain, external pull-up.
; 'S' resets, returning 1 for presence, 0 for absence, 2 if still low after
; recovery. 'X' d exchanges one byte LSB first; send FF to read. Drain OUT
; once per command. Missing input leaves DQ released between bytes. Unknown
; commands are ignored. No strong pull-up for parasite-powered conversions.
.clock_hz 60e6
.equ DQ 0
.equ SHORT 6us
.equ SAMPLE 15us
.equ ZERO 65us
.equ SLOT 70us

        set  DQ, 1
cmd:    pull
        je   idle
        cmp  0x53, o
        jc   reset
        cmp  0x58, o
        jc   xfer
idle:   mark
        waitd 2us
        jmp  cmd

reset:  mark
        waitd 2
        set  DQ, 0
        waitd 500us
        set  DQ, 1
        waitd 70us             ; latest presence starts at 60 us, earliest ends at 75
        tstp DQ
        jc   absent
        ldsr 1
        jmp  recover
absent: ldsr 0
recover: waitd 430us
        tstp DQ
        jc   done
        ldsr 2
done:   push o
        jmp  cmd

xfer:   pull
        je   xfer
        ldrc 7
        mark
.exact
bit:    waitd SLOT-ZERO
        set  DQ, 0
        waitd SHORT
        sho  DQ                ; release only for a one (including read slots)
        waitd SAMPLE-SHORT
        shi  DQ                ; synchronized input, just before 15 us on the wire
        waitd ZERO-SAMPLE
        set  DQ, 1
        loop bit
        waitd SLOT-ZERO
.endexact
        push hi
        jmp  cmd
