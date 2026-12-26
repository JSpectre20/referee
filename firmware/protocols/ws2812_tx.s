; WS2812B, 60 MHz Player, 46 words, one push-pull output. Start the Player
; first. Arm the Referee once DIN is idle low, before supplying data: the
; initial push-pull level at RUN can be high for one cycle before SET.
; Host sends a pixel count
; (1 or 2), then G, R, B for each pixel, most significant bit first on DIN.
; Wait for OUT before the next frame: 0 = sent and reset, 1 = late data,
; 2 = invalid count (no payload consumed). On a late byte the wire stays
; low, so a prefix may latch. Still supply the missing byte and the rest
; of the declared frame: they are discarded to regain byte alignment.
;
; One byte takes 10 us on the wire. At one host byte per 20 us, the first
; green byte in SRO plus 80 us of prefill puts bytes 2..5 in the IN FIFO.
; Byte 6 has a free slot by 10 us and is needed only at 50 us. Idle PULLs
; can set IN_UNDERRUN: the reply distinguishes an actual mid-frame miss.
.clock_hz 60e6
.equ DIN 0
.equ T0H 24
.equ T1H 48
.equ BIT 75
.equ LEAD 80us
.equ RESET 60us

        set  DIN, 0
idle:   pull
        je   idle
        ldrc 2                 ; bytes after the first green
        cmp  1, o
        jc   green
        ldrc 5
        cmp  2, o
        jc   green
        ldsr 2
        push o
        jmp  idle

green:  pull hi
        je   green
        ldsr 0
        mark
        waitd LEAD             ; also satisfies the initial reset low
        jmp  tail

.exact
fetch:  pull hi
        je   late
        ldsr 0
tail:   waitd BIT-T1H          ; fetch and loop fit in the last 27 cycles
bit:    set  DIN, 1            ; bit starts on the running deadline
        waitd T0H
        sho  DIN, msb          ; a zero falls here, a one stays high
        waitd T1H-T0H
        set  DIN, 0
        cmp  0xFF, o           ; SHO shifts ones into the cleared low byte
        jnc  tail              ; eight shifts fill it regardless of data
        loop fetch
        waitd BIT-T1H          ; complete the final bit before reset
.endexact
        waitd RESET
        ldsr 0
        push o
        jmp  idle

late:   waitd RESET
        ldsr 1
        push o
drain:  pull
        je   drain
        loop drain
        jmp  idle
