; Referee: UART bit timing (8N1 or any frame format) on a line the chip is not part of.
; Channel 0 = RX (ui_in[4]); input-only, so non-intrusive.
;
; Every interval judged is a RUN: the time between two consecutive edges of the line (the snapshot
; holds the line's last rise and last fall, so at an edge the other timestamp is the edge just
; before it). That pair is defined by the waveform alone, whatever the frame, the data or the
; program's history, so the program keeps no state: a lost event cannot make a later verdict
; about the wrong pair, and `resync` is said at every event.
; Rules, with the baud rate BIT and its declared tolerance TOL (percent):
;   0  run >= (1 - TOL) x BIT       every run is at least one bit long. This is the start-bit
;                                   width (the start bit is the low run after the idle line, alone
;                                   when data bit 0 is 1), and it catches a fast transmitter and
;                                   short pulses.
;   1  low run <= (1 + TOL) x BIT,  for a LOW run that is certainly at most 1.5 bits (J against
;                                   bound 2): it can only be one bit (the start bit when data bit 0
;                                   is 1, or a lone 0). This catches a slow transmitter. High runs
;                                   are not judged against a maximum: a stop bit followed by idle
;                                   time may last any time of one bit or more (found by the test:
;                                   the first version judged them and called legal idle gaps of
;                                   1.3 bits a violation). Low runs of two bits or more are not
;                                   judged against a maximum either (the bit count is not known
;                                   without decoding the frame).
;   3  low run <= BREAK_MAX       v1 (T, Part B): a line held low longer than the longest low run the
;                                 protocol allows (here 20 bits: a break of up to two frames) is stuck.
;                                 Judged at a TIMEOUT while the line is still low, from its fall to NOW
;                                 (`tnow`): one-sided (VIOLATION or CAN'T TELL, never PASS), reported
;                                 about BREAK_MAX after the fall without waiting for the rise, once per
;                                 low run. The hardware answers only while the fall is still RX's
;                                 latest edge (ISA-V1-DIFF 2.T). BREAK_MAX must stay below about 270 us
;                                 (the fresh timestamp range): 20 bits at 115200 = 174 us.
; Not judged: the frame format (start / stop levels: a receiver's job, not timing).
;
; v1 candidates used: E1 (trig on both edges), E2 (tsts: which edge; flag A), J (`judge 2, flag`),
; P (resync: RUN starts poisoned), D (.bus: the guard of each bound is derived from the declared
; line, skew, pad threshold range and clock tolerance), T (`tnow`, rule 3).
.equ BIT 1s/115200
.equ TOL 2
.equ BREAK_MAX BIT*20        ; v1 (T): the longest legal low run (cycles)
.equ LOW_TMO BREAK_MAX + 16  ; the timeout from the fall's handling (DL): past BREAK_MAX + its guard
; Pads that switch anywhere between JEDEC LVCMOS33's VIL 0.8 V and VIH 2.0 V on a 3.3 V line.
.bus  ppm 100, skew 5ns, vil 0.242, vih 0.606
.line RX, 0, rise scope 20ns, fall scope 20ns

.bound 0, min, BIT*(100-TOL)/100, RX any any, RX any any   ; one bit at least
.bound 1, max, BIT*(100+TOL)/100, RX any any, RX any any   ; a one-bit run: one bit at most
.bound 2, max, BIT*3/2, RX any any, RX any any             ; not a rule: J's "at most 1.5 bits"
.bound 3, max, BREAK_MAX, RX fall any, NOW                  ; v1 (T): a low run at most BREAK_MAX (stuck line)

.tshort 0, RX_SHORT          ; F: the short-level taint threshold from the .line (6 cycles here; image
                             ; configuration, in force before the RUN check: review 9)
        trig CH0, any        ; every edge of RX
        mark                 ; T: DL is the base of the low-run timeout (re-armed while RX is high)
next:   rel
wait:   tmo  LOW_TMO         ; T: no edge for LOW_TMO after the last fall's handling: check for a stuck line
        waits
        jt   tmo_
disp:   tsts 0, trise        ; C: RX rose; A: another edge too close to order (a glitch)
        ja   next            ; no pair to judge (the timestamps would be flagged anyway)
        jc   rise
        mark                 ; T: RX fell: the low run's timeout counts from here
        tsget X, 0, rise     ; RX fell: the run that ended was high (bits, or a stop bit and idle)
        tsget Y, 0, fall
        resync               ; this verdict depends on this snapshot alone
        rel
        judge 0              ; at least one bit
        jmp  wait
rise:   tsget X, 0, fall     ; RX rose: the run that ended was low (start bit and zeros)
        tsget Y, 0, rise
        resync
        judge 2, flag        ; J: is the run certainly at most 1.5 bits?
        rel                  ; (C and A are written at the end of this cycle)
        judge 0              ; at least one bit
        jnc  wait
        judge 1              ; a one-bit low run: at most one bit
        jmp  wait
; v1 (T): no edge for LOW_TMO. RX still low (as edge_ts sees it): the low run is longer than BREAK_MAX.
tmo_:   tstp 12              ; C <- RX (judge channel 0, the same synchronized signal edge_ts sees)
        jc   hold            ; high: no low run is open: wait without the timer (the next fall re-arms it;
                             ; a timer firing while RX is high could delay a start bit's fall event)
        tnow Y               ; Y <- NOW
        tsget X, 0, fall     ; the low run's fall (the last snapshot's; the hardware checks it is still
        judge 3              ; RX's latest edge): rule 3, one-sided VIOLATION
hold:   tmon 1023, x16       ; (reported once, or no low run open) wait for the next edge without the timer
        waits                ; (its own loop: a timeout here must not re-enter the stuck-line check; UART
        jt   hold            ; events are hundreds of cycles apart, so the extra `jmp` costs nothing)
        jmp  disp
