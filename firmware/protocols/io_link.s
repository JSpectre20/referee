; IO-Link (SDCI) master port at COM3, 230.4 kbit/s, half duplex on C/Q.
; IO-Link Interface and System Specification 1.1.3: 5.3.3 (UART frame, wake-up),
; 7.3.2.2 (start-up), Annex A (M-sequences and their timing).
; uio0 TX and uio1 DIR, push-pull, to a master transceiver: DIR 1 drives
; C/Q with TX. uio4 is an input: RX, C/Q as the transceiver reads it. All
; three in UART logic: 1 is C/Q at 0 V, the idle level; 0 is 24 V.
; A frame: start bit, eight bits least significant first, even parity, one
; stop bit. 60 MHz / 230,400 is 260.42 clocks, so the bits alternate 260
; and 261 (11 bits = 2865, +0.015 %; the standard allows 0.1 %).
;
; Host: (flag, byte) pairs for a message: flag 0 "more", 1 "the last byte".
; The host builds the M-sequence (MC, CKT with its checksum, data). A lone
; 2 is a wake-up request: C/Q is driven to the level it does not have for
; 80 us; then TREN (500 us) and TDMT (32 bits) pass, OUT 5 follows, and a
; message that waits in IN begins at once. So queue 2 and a two-byte
; message together to keep TDMT's upper limit (37 bits).
; DIR falls at the end of the last stop bit: that edge is the zero of the
; device's response time tA. Every byte of the reply gives OUT 0 and the
; byte. No start bit for 12 bits (tA allows 10) ends it: OUT 1, at least 27
; bits (TDMT) after the last stop bit. OUT 2: wrong parity, of the byte just
; sent to the host. OUT 3: a stop bit read 0. OUT 4: a host byte came too
; late, the message was cut after a whole stop bit (flush IN).
; Feed one byte per 20 us; read OUT once per 20 us while listening.
; Start the Player first.
.clock_hz 60e6
.equ TX 0
.equ DIR 1
.equ RX 4
.equ WAKE 80us                  ; TWU, 75 to 85 us
.equ QUIET 196                  ; x16: 3136 clocks, 12 bits

        set  TX, 1
        set  DIR, 0
        crcp 0x80, hi           ; the CRC unit as a parity bit
idle:   pull hi                 ; the flag
        je   idle
        cmp  2, hi, o
        jc   wake
first:  pull                    ; the byte (no bus timing yet: wait for it)
        je   first
        mark
        set  DIR, 1             ; drive C/Q: one idle bit first
.exact
byte:   waitd 261               ; (the stop bit of the byte before)
        set  TX, 0              ; start bit
        bsc  sho, zeros
        waitd 260
        sho  TX
        waitd 261
        sho  TX
        waitd 260
        sho  TX
        waitd 261
        sho  TX
        waitd 260
        sho  TX
        waitd 261
        sho  TX
        waitd 260
        sho  TX
        waitd 260
        sho  TX
        waitd 261
        sho  TX, crc            ; even parity
        waitd 260
        set  TX, 1              ; stop bit
.endexact
        cmp  0, o               ; eight shifts left the flag in SRO's low byte
        jnc  last
        pull hi
        je   late
        pull
        je   late
        jmp  byte
last:   waitd 261               ; the whole stop bit, then release
        set  DIR, 0
listen: tmon QUIET, x16
        waitp RX, 0             ; a start bit?
        jt   quiet
        mark                    ; three clocks after the edge
        bsc  shi, zeros
        ldrc 7
        waitd 388               ; the middle of data bit 0
rbit:   shi  RX                 ; least significant first
        waitd 260
        loop rbit
        ldsr 0                  ; now the middle of the parity bit
        push o
        push hi
        shi  RX                 ; data and parity together: Z if even
        waitd 261
        jnz  perr
        tstp RX                 ; the middle of the stop bit
        jnc  ferr
        jmp  listen
quiet:  mark
        waitd 4094              ; 15.7 bits more: 27.7 since the last stop bit
        ldsr 1
        jmp  report
perr:   ldsr 2
        jmp  report
ferr:   ldsr 3
        jmp  report
late:   waitd 261               ; finish the stop bit
        set  DIR, 0
        ldsr 4
report: push o
        jmp  idle

wake:   mark
        tstp RX
        jnc  pulse              ; C/Q rests at 24 V: drive 0 V (TX is 1)
        set  TX, 0
pulse:  set  DIR, 1             ; (C keeps the level C/Q had)
        waitd WAKE
        set  TX, 1              ; driven back, so the pulse ends with an edge of
        jc   back               ; C/Q alone; released 2.5 bits later
        set  TX, 0
back:   waitd 650
        set  DIR, 0
        set  TX, 1
        ldrc 18                 ; TREN (30,000) and TDMT (32 bits, 8,333) from
tren:   waitd 1969              ; the pulse's end to the message's start bit,
        loop tren               ; if it waits in IN
        ldsr 5
        jmp  report
