; Modbus RTU at 19200, 8E1. Logic UART TX uio0 and driver enable uio1.
; Use a transceiver with a separate enable. This sender assumes the
; host has scheduled exclusive bus ownership. No arbitration or receive.
; IN for each address/function/data byte is flag (0 continue or 1 last),
; then byte. Do not include CRC. OUT 0 after stop, 1 on late/invalid input
; (flush, restart). Feed one byte per 20 us. Host enforces ADU length.
.clock_hz 60e6
.equ BIT 3125
.equ DATA BIT
.equ PARITY BIT
.equ STOP BIT
.equ TX 0
.equ EN 1
.equ GAP 39
        set EN, 0
        set TX, 1
        crcp 0x05            ; reflected 0xa001, MSB-first representation 0x8005
        crcp 0x80, hi
idle:   pull hi
        je idle
        bsc sho, ones
        mark
        ldrc GAP-1
space:  waitd BIT
        loop space
        set EN, 1
        jmp byte
fetch:  pull hi
        je fail
byte:   cmp 0, hi, o
        jc payload
        cmp 1, hi, o
        jnc fail
payload:
        pull
        je fail
        ldrc 7
        waitd STOP
        set TX, 0
; The two paths remember even/odd parity. Allow two clocks for output
; feedback and read each transmitted bit well before the next deadline.
; Eight data shifts leave the host flag in the low byte of SRO.
d0:     waitd DATA
        sho TX
        nop
        nop
        tstp TX
        jc dflip0
deven:  loop d0
        jmp par0
d1:     waitd DATA
        sho TX
        nop
        nop
        tstp TX
        jc deven
dflip0: loop d1
        jmp par1
crc1:   ldsr 2
        jmp checksum
crc2:   ldsr 3
checksum:
        ldrc 7
        waitd STOP
        set TX, 0
; Sending L from the top emits the reflected CRC low byte first.
c0:     waitd DATA
        sho TX, crc
        nop
        nop
        tstp TX
        jc cflip0
ceven:  loop c0
        jmp par0
c1:     waitd DATA
        sho TX, crc
        nop
        nop
        tstp TX
        jc ceven
cflip0: loop c1
par1:   waitd PARITY
        set TX, 1
        jmp stopbit
par0:   waitd PARITY
        set TX, 0
stopbit:
        waitd BIT
        set TX, 1
        cmp 0, o
        jc fetch
        cmp 1, o
        jc crc1
        cmp 2, o
        jc crc2
        waitd STOP
        set EN, 0
        ldsr 0
        push o
        jmp idle
fail:   waitd STOP
        set EN, 0
        ldsr 1
        push o
        halt
