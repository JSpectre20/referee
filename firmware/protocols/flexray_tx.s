; FlexRay static frame transmitter, channel A, 2.5 Mbit/s (FlexRay Protocol
; Specification 2.1 Rev. A, chapter 3: TSS, FSS, BSS, FES coding; chapter 4:
; frame format). uio0 TxD and uio1 TxEN (active low), push-pull, idle high.
; No clock synchronization, schedule, bus guardian or dynamic segment.
;
; An empty static frame (payload length 0: 5 header bytes and the 24-bit frame
; CRC, 8 bytes, 88 bits on the wire) built into the program as fixed vectors:
; F0..F7 are its bytes, computed offline and set when assembling (the
; specification has the host configure the header CRC offline; here the frame
; CRC is offline too, so the content is fixed per program). The host link
; cannot feed a byte every 4 us, so the frame does not stream from IN.
; Host: any byte sends one frame: TxEN falls, TSS bits low, FSS, each byte as
; BSS (high, low) and eight bits most significant first, FES; TxEN rises at
; the end of the FES; 11 idle bits later (cChannelIdleDelimiter, so queued host
; bytes still leave the channel idle between frames) OUT 0. Start the Player first.
.clock_hz 60e6
.equ TXD 0
.equ TXEN 1
.equ BIT 24                     ; 0.4 us
.equ TSS 5                      ; gdTSSTransmitter, 3..15 bits
.equ F0 0x20                 ; frame ID 3, payload length 0, cycle 7
.equ F1 0x03
.equ F2 0x01
.equ F3 0x5D
.equ F4 0x47
.equ F5 0x7C
.equ F6 0xB2
.equ F7 0xCE

        set  TXD, 1
        set  TXEN, 1
idle:   pull                    ; any byte: one frame
        je   idle
        set  TXEN, 0
        set  TXD, 0             ; TSS
        mark                    ; DL one cycle after the TSS began
        waitd BIT*TSS-1
        set  TXD, 1             ; FSS
        waitd BIT*2             ; FSS and the first BSS's high bit
        set  TXD, 0             ; BSS low
        ldsr F0, hi
        ldrc 7
b0:     waitd BIT
        sho  TXD, msb
        loop b0
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F1, hi
        ldrc 7
b1:     waitd BIT
        sho  TXD, msb
        loop b1
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F2, hi
        ldrc 7
b2:     waitd BIT
        sho  TXD, msb
        loop b2
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F3, hi
        ldrc 7
b3:     waitd BIT
        sho  TXD, msb
        loop b3
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F4, hi
        ldrc 7
b4:     waitd BIT
        sho  TXD, msb
        loop b4
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F5, hi
        ldrc 7
b5:     waitd BIT
        sho  TXD, msb
        loop b5
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F6, hi
        ldrc 7
b6:     waitd BIT
        sho  TXD, msb
        loop b6
        waitd BIT
        set  TXD, 1             ; BSS
        waitd BIT
        set  TXD, 0
        ldsr F7, hi
        ldrc 7
b7:     waitd BIT
        sho  TXD, msb
        loop b7
        waitd BIT
        set  TXD, 0             ; FES low
        waitd BIT
        set  TXD, 1             ; FES high
        waitd BIT
        set  TXEN, 1            ; at the end of the FES
        waitd BIT*11            ; cChannelIdleDelimiter: 11 idle bits before the next frame
        ldsr 0
        push o
        jmp  idle
