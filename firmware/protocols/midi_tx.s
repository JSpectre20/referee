; MIDI 1.0 DIN, logic side. uio0 push-pull high at rest (current off).
; The host supplies the MIDI byte stream including running status and
; interleaved Real-Time bytes. OUT is unused. On empty IN, poll with TX
; high. Neither a late host nor a Real-Time message truncates a character.
; At 20 us per input byte the host has 16 service slots per character.
.clock_hz 60e6
.equ TX 0
.equ BIT 32us
.equ START BIT
.equ DATA BIT
.equ STOP BIT
        set TX, 1
idle:   pull
        je idle
        mark
        waitd 2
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
        waitd STOP
        jmp idle
