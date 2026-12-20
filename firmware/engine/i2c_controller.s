; I2C controller (Fast-mode, 400 kHz), driven by the host through the IN FIFO.
; SCL = output pin 2 (uio[2]), SDA = output pin 3 (uio[3]), both open-drain (global
; config mode 2); they read back as inputs 2 and 3, so clock stretching and the
; target's ACK / data are seen on the bus itself.
;
; Commands (one IN byte each; results go to OUT):
;   'S'           START (also a repeated START)
;   'P'           STOP; one OUT byte, 0x00, once it is done (so a host sees that it was)
;   'X' d         clock the 8 bits of the byte d, MSB first; the 8 SDA samples come
;                 back as one OUT byte. To read a byte from the target, send 0xFF:
;                 SDA stays released for all 8 bits.
;   'A'           one clock with SDA released, sampling it: the target's ACK after a
;                 write, or the controller's NACK after a read. One OUT byte; the
;                 sample is its bit 0 (0 = ACK), the other bits are older samples.
;   'K'           one clock with SDA low: the controller's ACK after a read. One OUT
;                 byte, ignored.
; ISA v1 A (RTL v1 slice 11): the byte to send is in SRO and the samples collect in SRI, so
; each is one plain byte (with one shared shift register the host had to spread a byte over
; two). A command is a host byte, in SRO, so the dispatch compares with `cmp .., o`.
;
; Timing (Fast-mode: fSCL <= 400 kHz, so a clock period of at least 2.5 us; tLOW >= 1.3 us,
; tHIGH >= 0.6 us, tSU;STA, tHD;STA, tSU;STO >= 0.6 us, tBUF >= 1.3 us, tSU;DAT >= 100 ns):
; every high phase is timed from the moment SCL is SEEN high (waitp), so a stretching target or
; a slow rise only makes it longer. A bit takes TLOW + THIGH + 9 cycles: 153 cycles, 2.55 us at
; 60 MHz (392 kHz); 105 cycles, 2.63 us at 40 MHz (measured: test/tools/test_i2c_controller.py). The minimum low and high times alone would give 1.9 us: too fast. (Until
; 19 December THIGH was 700 ns and a bit took 2.13 us, 469 kHz; an outside review found it.)
;
; A target may hold SCL low (clock stretching) for up to 273 us at each clock. Longer, and the
; bus is taken as stuck: the controller releases both lines and HALTS, so the host gets no
; more bytes and reads the engine as halted. The budget starts at each clock, not at the
; command: a host that is slow to send a byte cannot use it up.
; Time literals are converted at the chip's clock (info.yaml). The 9 cycles are not: above 90 MHz a bit
; would take less than 2.5 us (fine from 25 to 60 MHz, the clocks this chip is built for). The 273 us
; budget is 1023 x 16 cycles: 273 us at 60 MHz, 409 us at 40 MHz.
.equ TLOW 1300ns
.equ THIGH 1100ns
.equ TSU 700ns

        set  2, 1                ; bus idle: SCL and SDA released
        set  3, 1
cmd:    pull                     ; next command
        je   idle
        cmp  0x53, o             ; 'S'
        jc   start
        cmp  0x50, o             ; 'P'
        jc   stop
        cmp  0x58, o             ; 'X'
        jc   xfer
        cmp  0x4B, o             ; 'K'
        jc   ack
        cmp  0x41, o             ; 'A'
        jc   nack
idle:   mark                     ; nothing to do (or an unknown command): look again
        waitd 2us
        jmp  cmd

start:  set  3, 1                ; SDA up first (repeated START: SCL is low here)
        mark
        waitd TLOW
        set  2, 1
        tmon 1023, x16           ; 273 us for a stretching target
        waitp 2, 1               ; SCL really high (a target may stretch)
        jt   stuck
        mark
        waitd TSU                ; tSU;STA
        set  3, 0                ; START: SDA falls while SCL is high
        waitd TSU                ; tHD;STA
        set  2, 0
        jmp  cmd

stop:   set  3, 0                ; SDA low while SCL is low
        mark
        waitd TLOW
        set  2, 1
        tmon 1023, x16
        waitp 2, 1
        jt   stuck
        mark
        waitd TSU                ; tSU;STO
        set  3, 1                ; STOP: SDA rises while SCL is high
        ldsr 0x00                ; done
        push o
        waitd TLOW               ; tBUF before the next START
        jmp  cmd

xfer:   pull hi                  ; the data byte, MSB in SRO[15]
        je   xfer                ; (the host sends it right after 'X')
        ldrc 7                   ; 8 bits
        jmp  bits
ack:    ldsr 0x00, hi            ; SRO[15] = 0: SDA driven low for one clock
        ldrc 0
        jmp  bits
nack:   ldsr 0xFF, hi            ; SRO[15] = 1: SDA released for one clock
        ldrc 0
.exact                           ; cycle-counted (one clock per bit: tLOW / tHIGH from the marks): the assembler refuses an inserted jump or padding here (post-tag diff 4)
bits:   sho  3, msb              ; SDA <- bit (SCL is low): tHD;DAT = a few cycles
        mark
        waitd TLOW               ; ... then tLOW of setup before SCL rises
        set  2, 1
        tmon 1023, x16           ; 273 us for a stretching target, from this clock
        waitp 2, 1               ; SCL seen high (stretching)
        jt   stuck
        mark
        waitd THIGH
        shi  3, msb              ; sample SDA near the end of the high phase
        set  2, 0
        loop bits
.endexact
        push                     ; the samples: SRI[7:0]
        jmp  cmd
stuck:  set  2, 1                ; SCL held low too long: let go of the bus and stop
        set  3, 1
        halt
