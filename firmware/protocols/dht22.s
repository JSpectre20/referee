; AM2302 (DHT22), uio0 open drain with pull-up, 60 MHz. Two roles.
; Sensor: queue humidity and signed-magnitude temperature in tenths, high
; byte first, then the low byte of their sum. At 20 us per byte the last
; four fit in IN during the external 1 ms start. Arm before the start.
; Reader: IN FF (outside the humidity high-byte range) requests a reading.
; Drain OUT promptly: the reader returns five raw bytes. In either role
; expect a final 0 for success. A missing sensor payload byte or a reader
; timeout gives a final 1 and HALT. Check byte count and HALT, discard late
; input before restarting. Idle polls can set IN_UNDERRUN. The controller
; supplies or checks the checksum and observes power-up and polling delays.
.clock_hz 60e6
.equ DQ 0
.equ SAMPLE 45us
.equ RESPONSE 80us
.equ LOW 50us
.equ ZERO 26us
.equ ONE 70us
.equ END_LOW 50us

        set  DQ, 1
        crcp 0x80, hi          ; one-bit polynomial, Z tests the last bit
load:   pull hi
        je   load
        cmp  0xff, hi, o
        jc   read
armed:  tstp DQ
        jc   armed
        ldrc 3                 ; reject short lows, allowing for polling
qualify: tmon 199us
        waitp DQ, 1
        jnt  armed
        loop qualify
release: tstp DQ
        jnc  release
        mark
        ldrc 4
        waitd 30us
        set  DQ, 0
        waitd RESPONSE
        set  DQ, 1
        waitd RESPONSE
        set  DQ, 0
        jmp  byte

.exact
next:   pull hi
        je   short
byte:   ldsr 0                 ; low byte fills with ones after eight shifts
bit:    bsc  sho, zeros
        waitd LOW
        set  DQ, 1
        waitd ZERO
        sho  DQ, msb           ; 0 starts the next low, 1 leaves DQ released
        jz   sent
        waitd ONE-ZERO
        set  DQ, 0
sent:   cmp  0xff, o
        jnc  bit
        loop next
        waitd END_LOW
        set  DQ, 1
.endexact
done:   ldsr 0
        push o
        jmp  load
more:   loop sample
short:  set  DQ, 1
fault:  ldsr 1
        push o
        halt

read:   tstp DQ
        jnc  fault
        ldrc 29
        mark
        waitd 2
        set  DQ, 0
start:  waitd 2000              ; 30 deadlines = 1 ms
        loop start
        set  DQ, 1
        tmon 8us
        waitp DQ, 1             ; see our own release before response low
        jt   fault
        tmon 210us
        waitp DQ, 0
        jt   fault
        tmon 180us             ; combined 75..85 us low and high
        waitp DQ, 1
        jt   fault
        waitp DQ, 0
        jt   fault

        ldrc 39
reload: ldsr 0xff               ; shift out eight releases, never drive
        ldsr 0, hi              ; SRO high fills with ones on the eighth
sample: tmon 140us             ; low and high together
        waitp DQ, 1
        jt   fault
        mark
        waitd SAMPLE
        shi  DQ, msb            ; short high has ended, long high has not
        waitp DQ, 0
        jt   fault
        sho  DQ
        cmp  0xff, hi, o
        jnc  more
        push
        loop reload
        tmon 70us
        waitp DQ, 1             ; end of the trailing low
        jt   fault
        jmp  done
