; Same two bytes, three stop bits: the demonstration of tools/experiment_stop_bit.py.
; UART 115200 8N1 on uio[0], push-pull. The host sends three bytes: the variant (0, 1 or 2), then the
; two data bytes. The program takes BOTH data bytes before it sends anything, so the stop bit between
; them is made here, to the clock cycle, whatever the host's timing. Only that stop bit differs:
;   0  four fifths of a bit    1  98% of a bit, the contract's limit    2  a whole bit
; Answers 0 in OUT when both frames are out. A decoder samples a stop bit in its middle, so an
; ordinary UART receiver accepts all three.
.clock_hz 60e6
.equ TX 0
.equ BIT 521                   ; 1 s / 115200 = 520.8 cycles
.equ SHORT 417
.equ LIMIT 510
.equ LEAD 10
.equ TAIL 8                    ; the end of the stop bit, after the variants join again

        set  TX, 1
idle:   pull                   ; the variant
        je   idle
        cmp  0, o
        jc   v0
        cmp  1, o
        jc   v1

v2:     pull                   ; first byte, low half of SRO: sent first, LSB first
        je   v2
v2b:    pull hi                ; second byte: waits in the high half
        je   v2b
.exact
        mark
        waitd LEAD
        set  TX, 0
        ldrc 7
        waitd BIT
bit2:   sho  TX
        waitd BIT
        loop bit2
        set  TX, 1
        waitd BIT-TAIL
        jmp  second
.endexact

v1:     pull
        je   v1
v1b:    pull hi
        je   v1b
.exact
        mark
        waitd LEAD
        set  TX, 0
        ldrc 7
        waitd BIT
bit1:   sho  TX
        waitd BIT
        loop bit1
        set  TX, 1
        waitd LIMIT-TAIL
        jmp  second
.endexact

v0:     pull
        je   v0
v0b:    pull hi
        je   v0b
.exact
        mark
        waitd LEAD
        set  TX, 0
        ldrc 7
        waitd BIT
bit0:   sho  TX
        waitd BIT
        loop bit0
        set  TX, 1
        waitd SHORT-TAIL
        jmp  second

second: waitd TAIL+1           ; (+ 1: the rise came one cycle after its deadline, behind the LOOP)
        set  TX, 0
        ldrc 7
        waitd BIT
bit:    sho  TX
        waitd BIT
        loop bit
        set  TX, 1
        waitd BIT
.endexact
        ldsr 0
        push o
        jmp  idle
