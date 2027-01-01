; Commodore serial bus (the C64's "IEC" bus), the controller as talker:
; commands under ATN (LISTEN, SECOND, UNLISTEN ...) and data to a listener,
; with EOI on the last byte. Commodore 64 Programmer's Reference Guide,
; pages 363-366 and the "Serial bus timing" table.
; uio0 ATN, uio1 CLK, uio4 DATA, open drain with pull-ups; low = "true".
; A byte: the talker lets CLK rise (ready to send), every listener lets DATA
; rise when it is ready (no time limit), eight bits follow, least
; significant first, each valid while CLK is high, and the listener pulls
; DATA low to say it has them. A talker that stays silent for more than
; 200 us after "ready" says EOI: this is the last byte. The listener
; answers with a low pulse on DATA of at least 60 us.
;
; Host: (flag, byte) pairs. Flags: 0 data; 1 data, the last byte (EOI);
; 2 a command under ATN, another follows; 3 the last command, ATN is
; released and data may follow; 4 the last command, then the whole bus is
; released (after UNLISTEN). OUT 0 for each byte the listener accepted.
; OUT 1: no device answered ATN within 1 ms. OUT 2: no answer to a byte or
; to EOI within 1 ms. After 1 or 2 the bus is released: flush IN.
; The bytes have no deadline: the bus waits with CLK low.
; No TALK turnaround, no SRQ. Start the Player first or last: nothing moves
; before the host's first byte.
.clock_hz 60e6
.equ ATN 0
.equ CLK 1
.equ DATA 4
.equ TS 70us                    ; bit set-up: 20 us at least, 70 typical
.equ TV 60us                    ; data valid: 20 at least, 60 for a C64 listener (note 4)
.equ TH 5us                     ; DATA changes this long after CLK falls
.equ TNE 40us                   ; ready to the first clock, no EOI: 40 typical, 200 at most
.equ TRY 30us                   ; the same after an EOI: 30 typical, 60 at most
.equ TBB 100us                  ; between bytes: 100 at least
.equ TR 30us                    ; handshake to ATN release: 20 at least

free:   set  ATN, 1
        set  CLK, 1
        set  DATA, 1
idle:   pull hi                 ; the flag
        je   idle
byte:   pull
        je   byte
        cmp  0, hi, o
        jc   ready
        cmp  1, hi, o
        jc   ready
        tstp ATN                ; a command: ATN low, if it is not low already
        jnc  ready
        mark
        set  ATN, 0
        set  CLK, 0
        waitd TH
        ldrc 3                  ; every device answers with DATA low within 1 ms
atn:    tmon 250us
        waitp DATA, 0
        jnt  there
        loop atn
        ldsr 1, hi
        jmp  fail
there:  mark
        waitd TBB

ready:  set  CLK, 1             ; ready to send
hold:   tmon 250us
        waitp DATA, 1           ; ready for data: the listener takes its time
        jt   hold
        mark
        cmp  1, hi, o
        jnc  noeoi
        ldrc 3
eoi:    tmon 250us
        waitp DATA, 0           ; the listener has noticed the EOI ...
        jnt  seen
        loop eoi
        jmp  mute
seen:   ldrc 3
ack:    tmon 250us
        waitp DATA, 1           ; ... and lets go
        jnt  acked
        loop ack
        jmp  mute
acked:  mark
        waitd TRY
        jmp  first
noeoi:  waitd TNE
first:  set  CLK, 0
        ldrc 7
bit:    waitd TH
        sho  DATA
        waitd TS
        set  CLK, 1
        waitd TV
        set  CLK, 0
        loop bit
        waitd TH
        set  DATA, 1
        waitd 3us               ; the line needs time to rise before it is read
        ldrc 3
hand:   tmon 250us
        waitp DATA, 0           ; frame handshake within 1 ms
        jnt  done
        loop hand
mute:   ldsr 2, hi
fail:   push hi, o
        jmp  free
done:   mark                    ; eight shifts left the flag in the low byte
        cmp  3, o
        jc   last
        cmp  4, o
        jc   last
        waitd TBB               ; here, so a slow host adds nothing to it
report: ldsr 0
        push o
        jmp  idle
last:   waitd TR
        set  ATN, 1
        waitd TBB-TR
        cmp  4, o
        jnc  report
        ldsr 0
        push o
        jmp  free
