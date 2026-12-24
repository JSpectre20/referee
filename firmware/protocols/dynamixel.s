; DYNAMIXEL Protocol 2.0 controller, 57,600 bit/s 8N1, half duplex through a
; direction buffer (ROBOTIS e-Manual: Protocol 2.0; XL430-W250 control table).
; uio0 TX and uio1 DIR, push-pull: DIR 1 lets the buffer drive the bus with
; TX, DIR 0 releases it. uio4 is an input: RX, the bus itself.
;
; Host: the instruction packet as (flag, byte) pairs, flag 0 "more", 1 "the
; last byte", built on the host: header FF FF FD 00, ID, length, instruction,
; parameters, byte stuffing and CRC-16. The Player drives the bus, sends the
; bytes, finishes the last stop bit, releases the bus and listens. Every
; byte it receives gives OUT 0 and the byte. No start bit for 1.5 ms (the
; protocol's byte-to-byte limit) gives OUT 1: the reply is over. A stop bit
; read low gives OUT 2 and ends the exchange. A host byte missing when it is
; due inside a packet gives OUT 3: the stop bit is finished, the bus released, and the cut
; packet is the servo's to discard (flush IN before the next one).
; Feed one byte per 20 us; read OUT at least once per 80 us while listening.
; Set the servo's Return Delay Time to 10 us or more (register 9 >= 5): a
; servo 3 % fast ends the packet up to 5 us early and could answer before
; the bus is released.
; Start the Player first.
.clock_hz 60e6
.equ TX 0
.equ DIR 1
.equ RX 4
.equ BIT 1042                   ; 60 MHz / 57,600 = 1041.7 (+0.03 %)
.equ QUIET 938                  ; x16 cycles: 6 x 15,008 = 1.5 ms

        set  TX, 1
        set  DIR, 0
idle:   pull hi                 ; the flag
        je   idle
first:  pull                    ; the byte (no bus timing yet: wait for it)
        je   first
        mark
        set  DIR, 1             ; drive the bus: one idle bit first
byte:   waitd BIT               ; (the stop bit of the byte before)
        set  TX, 0              ; start bit
        ldrc 7
dbit:   waitd BIT
        sho  TX                 ; least significant first
        loop dbit
        waitd BIT
        set  TX, 1              ; stop bit
        cmp  0, o               ; eight shifts left the flag in SRO's low byte
        jnc  last
        pull hi
        je   late
        pull
        je   late
        jmp  byte
last:   waitd BIT               ; the whole stop bit, then release
        set  DIR, 0
listen: ldrc 5
quiet:  tmon QUIET, x16
        waitp RX, 0             ; a start bit?
        jnt  start
        loop quiet
        ldsr 1                  ; 1.5 ms of idle: the reply is over
        push o
        jmp  idle
start:  mark                    ; DL a few cycles after the falling edge
        ldrc 7
        waitd BIT/2+BIT         ; the middle of data bit 0
rbit:   shi  RX                 ; least significant first, into SRI's high byte
        waitd BIT
        loop rbit
        tstp RX                 ; the middle of the stop bit
        jnc  ferr
        ldsr 0
        push o
        push hi
        jmp  listen
ferr:   ldsr 2
        push o
        jmp  idle
late:   waitd BIT               ; finish the stop bit (or the idle bit)
        set  DIR, 0
        ldsr 3
        push o
        jmp  idle
