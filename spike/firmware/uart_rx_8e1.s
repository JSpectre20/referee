; UART receiver, 8E1 (8 data bits LSB first, even parity, 1 stop bit), on engine input 1 (uio_in[1]).
;
; Host protocol (OUT FIFO), for every frame: the data byte D as received, then one status byte:
;   00 good, 01 parity error (the stop bit was good), 02 framing error (the stop bit was low,
;   whatever the parity). Two bytes per frame (OUT depth 4).
;
; v1 candidates used: A with its fix (`push o` sends a constant loaded into SRO with `ldsr`; the
; first version of this file, before the fix, spent 9 words building 00 / FF status bytes from line
; samples), C2 (parity): POLY = 0x8000 makes L a parity register; with the tap on the bits `shi`
; samples, after the 8 data bits L == 0 (flag Z) exactly when they have even parity. The parity bit
; itself is read with `tstp`, so the check is "parity bit == !Z".
;
; Timing: as uart_rx.s; the schedule starts where `waitp` sees the start bit, every bit is read
; at its middle (HALF + k * BIT). Frames back to back are tested at 70 cycles per bit (857 kbaud
; at 60 MHz). A frame with a framing error needs idle time after it: the receiver waits for the
; line to go high. Clock-independent: time literals and BIT are converted at the image's clock.
.equ BIT 1s/115200
.equ HALF 1s/115200/2

        crcp 0x80, hi            ; POLY = 0x8000: L[15] is the running parity of the tapped bits
idle:   tmon 1023, x16           ; 273 us without a start bit: just look again
        waitp 1, 0               ; start bit (line goes low)
        jt   idle
.exact                           ; cycle-counted (the sampling schedule): the assembler refuses an inserted jump or padding here (post-tag diff 4)
        mark                     ; the frame's schedule starts here
        waitd HALF               ; middle of the start bit
        tstp 1
        jc   idle                ; high again: a glitch, not a start bit
        bsc  shi, zeros          ; L <- 0; L follows the bits shi samples from now on
        ldrc 7                   ; 8 data bits
bit:    waitd BIT                ; middle of the next data bit
        shi  1                   ; SRI <- {in, SRI[15:1]}: after 8, D = SRI[15:8]
        loop bit
.endexact
        push hi                  ; D -> OUT
        ldsr 0x00                ; status so far: good
        waitd BIT                ; middle of the parity bit
        tstp 1                   ; C <- the parity bit; Z: the data bits have even parity
        jc   p1
        jz   stop                ; parity bit 0, data even: good
        jmp  perr
p1:     jnz  stop                ; parity bit 1, data odd: good
perr:   ldsr 0x01                ; parity error
stop:   waitd BIT                ; middle of the stop bit
        tstp 1
        jc   done
        ldsr 0x02                ; framing error (whatever the parity)
        push o
high:   tmon 1023, x16           ; wait for the line to go high again, so the low stop bit is
        waitp 1, 1               ; not taken for the next start bit
        jt   high
        jmp  idle
done:   push o                   ; the status byte
        jmp  idle
