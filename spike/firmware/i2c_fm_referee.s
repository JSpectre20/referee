; Referee: I2C Fast-mode timing, eight of the nine rules, on a bus the chip is not part of.
; Channels: 0 = SDA (ui_in[4]), 1 = SCL (ui_in[5]); input-only pins, so non-intrusive.
;
; STATELESS (owner, 18 Nov): every verdict is decided from the snapshot of the event being handled
; (its timestamps, levels and trigger edges, J's order tests, flag A, flag W) and from nothing the
; program remembers. So a lost event, or an event the program cannot classify, costs only its own
; verdicts: the program skips them and handles the next event as usual. It says `resync` after
; reading each event (its statement that what follows depends only on that snapshot); RUN still
; starts poisoned, and nothing is ever poisoned after the first event.
;
; v1 candidates used:
;   K   trigq                  the events are I2C's own: every SCL edge, and SDA edges only while
;                              SCL is high (START and STOP). A data edge is never an event, so it
;                              can never crowd out the SCL rise that ends tSU;DAT.
;   E2  tsts                   which edge this event is; SDA's level (the direction of its last edge)
;   J   judge b, flag          a verdict as a branch condition: "did this edge certainly come after
;                              that one" (bounds 9, 13, 14) and "certainly less / more than 300 ns
;                              apart" (bound 12). C and A are valid two instructions after the JUDGE.
;   P   resync                 at every event (see above)
;   M   old timestamps         a stale edge is certainly before a young one (J), and a reported
;                              interval from a stale edge seen since RUN is at least 8,192 cycles
;   D   guard band             per bound, derived from the .bus declaration below
;   F   .tshort                the short-level taint threshold per channel, from the .line (2.F;
;                              image configuration since review 9)
;   W   .twin + flag W         slow edges: when an SDA edge and an SCL edge reach the pads close
;                              together (the later one within its own window, from the .line
;                              declarations), their true order at the levels I2C counts may be the
;                              other way round, so a data change may look like START / STOP or the
;                              reverse. A handler that classifies by that order waits until the
;                              windows have closed and skips what W makes unsafe (owner, 17 Nov:
;                              never a misread)
;   300 ns window (option A)   OUR DEFINITION (owner, 18 Nov; revised the same evening), motivated by
;                              UM10204 Rev. 6 (4 April 2014), p. 48, Table 10, note [3]: "A device must
;                              internally provide a hold time of at least 300 ns for the SDA signal
;                              (with respect to the VIH(min) of the SCL signal) to bridge the undefined
;                              region of the falling edge of SCL." (Rev. 7.0 (1 October 2021) replaced
;                              that note in the Standard / Fast / Fm+ table with Table 11 note [2], the
;                              transmitter-side form: "Ensure SCL drops below 0.3VDD on falling edge
;                              before SDA crosses into the indeterminate range of 0.3 VDD to 0.7 VDD.";
;                              Hs-mode keeps a receiver-side note without a number, Table 13 note
;                              [3].) It is not UM10204's own
;                              rule: by UM10204's wording an SDA change while SCL is HIGH is a START or
;                              a STOP. Our definition: an SDA change while SCL is high that SCL's fall
;                              follows within 300 ns (the window) is
;                              - an SDA FALL: a START by the wording, a data change by the note; BOTH
;                                readings are broken (tHD;STA < 300 ns < 600 ns, and a negative
;                                tHD;DAT) once the fall certainly came before SCL's fall started (its
;                                70% crossing: then SCL was high at the spec levels): one VIOLATION,
;                                reported on bound 10, whose name is "tHD;STA|tHD;DAT" (it names both);
;                              - an SDA RISE: a STOP by the wording (legal: UM10204 sets no minimum from
;                                a STOP to the next SCL fall), a data change with a negative hold by the
;                                note: CAN'T TELL, so no verdict is given on it.
;                              Every other rule reads the window edge as a data change (the note's
;                              receiver), as before. The assembler refuses a bus on which the referee
;                              could misread the window (.rx).

; Every interval is "X = earlier edge, Y = the later edge"; JUDGE computes Y - X.
;   SCL rise:    tHD;DAT (1) = SCL fall -> SDA's last edge, only if J says SDA's last edge did not
;                certainly come BEFORE this low period's SCL fall (then SDA did not change in this
;                low period: there is no tHD;DAT); tLOW (3) = SCL fall -> SCL rise;
;                tSU;DAT (0) = SDA's last edge -> SCL rise. An SDA edge close to the rise (W): tLOW
;                only.
;   SCL fall:    START since SCL's last rise: tHD;STA (5) = that START -> this fall; otherwise tHIGH
;                (4). Read from the snapshot (`fall:` below), plus, for an SDA FALL that this fall
;                follows within 300 ns (the window), "tHD;STA|tHD;DAT" (10) = this fall -> that SDA
;                fall (negative: VIOLATION once certain). An SDA RISE in the window: no verdict.
;   START:       a STOP since SCL's last rise (the bus was free): tBUF (8) = STOP -> START;
;                else tSU;STA (6) = SCL rise -> START
;   STOP:        tSU;STO (7) = SCL rise -> STOP
; Not judged by this version (eight of nine rules are):
;   tVD;DAT (2): applies to data and ACK bits only; needs to know that no STOP or repeated START
;                follows (see spike/README.md).
; Coverage limits (stated costs, never a misread): an event that finds the snapshot queue full is
; lost (no verdict of its own); a classification J cannot make (two edges within the guard band of
; each other, the 300 ns band, a flagged or stale timestamp) skips the verdicts that depend on it.
; M (ISA-V1-DIFF 2.M) makes an old timestamp an answer: SCL's last rise not seen since RUN, or seen
; and older than 273 us, is certainly before the START (J14), so the first tHD;STA after RUN or after
; an idle bus IS judged; a long constant SDA (a read of 0x00 bytes) is certainly before SCL's rise
; (J9, J14: tHIGH and tSU;DAT judged); a stretched SCL low gives tLOW >= 136 us (PASS). Left: the tBUF
; of a START after more than 273 us of idle (SCL's and SDA's last rises both old: J13 cannot order
; them, so tBUF vs tSU;STA is not decided; both would PASS). On a bus declared
; with slow edges the windows also skip LEGAL traffic's SDA verdicts at an SCL rise with a data
; change close to it, which such a bus cannot tell apart from a START / STOP at the levels I2C counts.

; D: the bus, declared once; every bound's guard is derived from it and from the spec levels of the
; interval's two ends. Levels: UM10204 measures each interval between its "inner" crossings: an
; edge that starts an interval at the level it crosses LAST (fall 30%, rise 70%), an edge that ends
; it at the level it crosses FIRST (rise 30%, fall 70%), so the interval is the shortest reading
; (to confirm against UM10204 Fig. 38 for each rule). The values below are an example bus:
; 2.2 kohm pull-ups, 100 pF, falls measured at 20 ns, 5 ns skew between the two input paths, and
; pads that switch anywhere between JEDEC LVCMOS33's VIL 0.8 V and VIH 2.0 V on a 3.3 V bus.
.bus  ppm 100, skew 5ns, vil 0.242, vih 0.606, tsp 50ns   ; tsp: UM10204's spike width (2.F)
.line SDA, 0, rise rc 2200 100e-12, fall scope 20ns
.line SCL, 1, rise rc 2200 100e-12, fall scope 20ns
.rx   SDA, SCL, 300ns ; UM10204 receiver rule (definition, see above)

.bound 0, min, 100ns,  SDA any last,  SCL rise first   ; tSU;DAT
.bound 1, min, 0ns,    SCL fall last, SDA any first    ; tHD;DAT
.bound 3, min, 1300ns, SCL fall last, SCL rise first   ; tLOW
.bound 4, min, 600ns,  SCL rise last, SCL fall first   ; tHIGH
.bound 5, min, 600ns,  SDA fall last, SCL fall first   ; tHD;STA
.bound 6, min, 600ns,  SCL rise last, SDA fall first   ; tSU;STA
.bound 7, min, 600ns,  SCL rise last, SDA rise first   ; tSU;STO
.bound 8, min, 1300ns, SDA rise last, SDA fall first   ; tBUF
.bound 10, min, 0ns,   SCL fall first, SDA fall first  ; "tHD;STA|tHD;DAT": an SDA fall in the 300 ns window (negative m;
                                                       ; measured from SCL's FIRST crossing: VIOLATION = SDA certainly
                                                       ; fell while SCL was high, so both readings are broken)
.bound 9, min, 0ns     ; not a rule: J's order test at the pads (did SDA's last edge come after SCL's fall)
.bound 12, max, 300ns, SDA any first, SCL fall first   ; not a rule: J, the receiver rule (certainly < 300 ns?)
.bound 13, min, 0ns, SCL rise first, SDA rise first    ; not a rule: J, "did SDA rise after SCL's last rise"
.bound 14, min, 0ns, SCL rise first, SDA any first     ; not a rule: J, "did this SDA edge come after SCL's last rise"

; Image configuration (review 9: in force from the image write, before the RUN check, CRC-checked;
; no prologue ordering hazard):
.twin  1, RX_W, fall         ; flag W windows (assembler, from .line / .rx): SCL's fall within RX_W
.twin  1, SCL_RISE_W, rise   ; of an SDA event (receiver rule: then the SDA edge is data), SCL's
.twin  0, SDA_RISE_W, rise   ; rise within SCL_RISE_W of an SDA edge, an SDA rise / fall within
.twin  0, SDA_FALL_W, fall   ; SDA_RISE_W / SDA_FALL_W of an SCL edge: close
.tshort 0, SDA_SHORT         ; F: a level shorter than an interrupted declared edge can show is
.tshort 1, SCL_SHORT         ; tainted (runts, bounces, spikes the pads sample: CAN'T TELL)

        trig  CH1, any       ; every SCL edge
        trigq CH0, any, 1, 1 ; SDA edges while SCL is high: START and STOP
next:   rel
wait:   waits                ; returns on S (or on TO, with T = 1: then wait again)
        jt   wait
        tsts 1, tfall        ; SCL fell?
        resync               ; the snapshot is read: what follows depends on it alone
        jc   fall
        tsts 1, trise        ; SCL rose? (A: another armed edge within a cycle of this event)
        ja   next            ; an SCL rise or an SDA event with another edge next to it: their
                             ; order is not known: no verdict
        jc   scl_rise

; An SDA edge while SCL is high at the pads: a START or a STOP, unless an SCL edge is close to it
; (flag W): an SCL fall within RX_W (by the receiver rule a data change: the SCL fall's handler
; reports its negative hold), or an SCL rise close before it (it may truly have come before the
; rise: a data change). Hold the snapshot until every window has closed, or until SCL falls (the
; only later edge that can set W here; once it has come, W is final), then skip if W. Not waiting
; out the window after SCL's fall frees the queue slot for that fall's own snapshot.
; The windows are counted from the edge's REPORT cycle r; the earliest this `tmon` can run is r + 11
; (S is visible from r + 3, and `waits` .. `tmon` are 8 one-cycle instructions), so a timeout of
; RX_WAIT - 10 ends at r + RX_WAIT + 1 or later, and `jw` runs after every window has closed
; (SDA_TMO also covers BUS_SHORT, 2.F: a JUDGE then uses no edge young enough to be tainted)
; (checked on every SDA event of the test traffic: test_ref_i2c, the W timing test).
.equ SDA_EV_MIN 10           ; cycles from an SDA edge's report to the `tmon` below (11), less 1 of margin
.equ FALL_MIN 10             ; an SCL fall's report to its first JUDGE without a wait (8 + 5), less 3
.equ RISE_MIN 10             ; an SCL rise's report to its first JUDGE without a wait (10 + 3), less 3
.equ RISE_WAIT max(0, BUS_HOLD - RISE_MIN)    ; the holds (2.F, 2.W): 0 on a fast bus
.equ FALL_WAIT max(0, BUS_SHORT - FALL_MIN)
.equ SDA_TMO   max(RX_WAIT, BUS_SHORT) - SDA_EV_MIN   ; the SDA event's hold: W final, and (2.F) its
;                            edges older than BUS_SHORT unless SCL falls first (then W, or a taint: CAN'T TELL)
        tmon SDA_TMO
        waitp 13, 0          ; until SCL (judge channel 1 = input 13, as edge_ts sees it) is low
        jw   next            ; close to an SCL edge: not a certain START / STOP: no verdict
        tsget X, 1, rise     ; SCL's last rise (the start of tSU;STA and tSU;STO)
        tsts 0, trise        ; SDA rose: a STOP
        jc   stop
; START. A STOP since SCL's last rise (SDA's last rise after it) means the bus was free: tBUF;
; certainly before it: a repeated START, tSU;STA; too close to tell (or stale): no verdict.
        tsget Y, 0, rise     ; SDA's last rise
        judge 13, flag       ; J: SDA's last rise certainly after SCL's last rise?
        tsget Y, 0, fall     ; this START's SDA fall (C, A are valid from the next instruction)
        jc   t_buf
        ja   next
        judge 6              ; tSU;STA (a repeated START): SCL's last rise -> this START
        jmp  next
t_buf:  tsget X, 0, rise
        judge 8              ; tBUF: the STOP's SDA rise -> this START
        jmp  next
stop:   tsget Y, 0, rise
        judge 7              ; tSU;STO: SCL's last rise -> this STOP
        jmp  next

; SCL rose. SDA's last edge as the pads saw it is the end of tSU;DAT and of tHD;DAT, unless an SDA
; edge is close to this rise (flag W): one shortly before it may truly have come after the rise
; (a repeated START or a STOP read as data on a slow SCL rise), one shortly after it may truly have
; come before (a slow data change, negative setup). Then only tLOW (SCL's own edges) is judged.
; Held until W is final and no edge it uses can still be tainted by "the level so far" (2.F): the
; first JUDGE must issue more than BUS_HOLD = max(BUS_W, BUS_SHORT) cycles after the rise's report r.
; The earliest `mark` here is r + 10 (S visible at r + 3, then 7 one-cycle instructions), and the
; JUDGE is 3 instructions after the `waitd`.
scl_rise:
        mark
        waitd RISE_WAIT
        tsget X, 1, fall     ; this low period's SCL fall
        tsget Y, 0, last     ; SDA's last edge
        judge 9, flag        ; J: did SDA's last edge come after that fall? (C = certainly yes)
        jw   r_w             ; an SDA edge close to this rise: their order is not known (C, A not yet)
        jc   hd_dat          ; yes: SDA changed in this low period
        jna  rise2           ; certainly before it: no data change in this low period
hd_dat: judge 1              ; tHD;DAT (CAN'T TELL when the hold is 0-1 cycle, flagged)
rise2:  tsget Y, 1, rise
        judge 3              ; tLOW
        tsget X, 0, last
        judge 0              ; tSU;DAT
        jmp  next
r_w:    tsget Y, 1, rise
        judge 3              ; tLOW only
        jmp  next

; SCL fell. Which rule ends here is read from the snapshot. Let L be SDA's last edge and P the one
; before it (SDA's other timestamp: the edges of one line alternate). By the window definition (see the
; top) an SDA change that this fall follows within 300 ns is read as data for this rule; an SDA change
; while SCL is high and earlier than that is a START (fall) or a STOP (rise). So there was a START since
; SCL's last rise (tHD;STA) exactly when the last SDA edge since that rise that is 300 ns or more before
; this fall is a fall:
;   L certainly before SCL's last rise: no SDA edge since: tHIGH.
;   L certainly after it and certainly >= 300 ns before this fall: a START (tHD;STA) or a STOP
;     (tHIGH).
;   L certainly < 300 ns before this fall (the window): if L is a fall, "tHD;STA|tHD;DAT" (bound 10:
;     VIOLATION if L certainly came before this fall at the spec levels, else CAN'T TELL); if L is a
;     rise, no verdict on it (a legal STOP is possible). Then P decides: P a rise certainly >= 300 ns
;     before this fall (a STOP, or a data change before SCL rose): tHIGH; P a fall certainly >= 300 ns
;     before: as L above (tHD;STA or tHIGH).
;   Anything J cannot tell (two edges within the guard band, the 300 ns band, a flagged or stale
;     timestamp): no verdict.
; An SDA edge that the pads see after this fall is not in the snapshot; by the window definition (and
; the .rx refusal) it is data either way, judged at the next SCL rise. An SDA edge within a cycle of
; the fall (flag A of `tsts 0, level`) came at, just after, or a cycle before it: read as data (a 0 ns
; hold time is legal), so the fall is classified by P.
; Held until no edge it uses can still be tainted by "the level so far" (2.F): the first JUDGE must
; issue more than BUS_SHORT cycles after the fall's report r; the earliest `mark` here is r + 8, and
; the first JUDGE is 5 instructions after the `waitd`.
fall:   mark
        waitd FALL_WAIT
        tsts 0, level        ; A: an SDA edge next to this fall
        ja   l_p
        tsget X, 1, rise     ; SCL's last rise
        tsget Y, 0, last     ; L
        judge 14, flag       ; J: L certainly after SCL's last rise?
        tsget X, 0, last     ; (C, A valid from the next instruction) X = L
        tsget Y, 1, fall     ; Y = this fall
        jc   l_aft
        jna  f_high          ; certainly before: no SDA edge since SCL rose: tHIGH
        jmp  next            ; too close to tell: no verdict
l_aft:  judge 12, flag       ; J: L certainly less than 300 ns before this fall?
        tsget X, 1, fall     ; (X = this fall, for the negative hold)
        jc   l_win           ; yes: the 300 ns window
        ja   next            ; the 300 ns band: no verdict
        tsts 0, level        ; L certainly >= 300 ns before: a START (fall) or a STOP (rise)
        jc   f_high          ; a STOP: tHIGH
        tsget X, 0, fall     ; a START: X = its SDA fall
sta5:   judge 5              ; tHD;STA: the START's SDA fall -> this fall (Y)
        jmp  next
l_win:  tsts 0, level        ; L's direction
        jc   l_p             ; a rise: a STOP or data: CAN'T TELL, no verdict on it
        tsget Y, 0, fall     ; a fall: X = this fall, Y = L
        judge 10             ; "tHD;STA|tHD;DAT" (guarded; VIOLATION names both rules)
l_p:    tsts 0, level        ; L's direction: P is the other one
        jc   p_fall          ; L rose: P is SDA's fall
; P is SDA's rise: a STOP, or a data change before SCL rose: either way no START since SCL's last
; rise if P is certainly >= 300 ns before this fall: tHIGH.
        tsget X, 0, rise
        tsget Y, 1, fall
        judge 12, flag       ; J: P certainly less than 300 ns before this fall?
        nop                  ; (C, A valid from the next instruction)
        jc   next            ; yes: two data changes: no verdict
        ja   next
f_high: tsget X, 1, rise
        judge 4              ; tHIGH: SCL's last rise -> this fall (Y)
        jmp  next
; P is SDA's fall: as L above.
p_fall: tsget X, 1, rise
        tsget Y, 0, fall
        judge 14, flag       ; J: P certainly after SCL's last rise?
        tsget X, 0, fall     ; (X = P)
        tsget Y, 1, fall     ; (Y = this fall)
        jc   p_aft
        jna  f_high          ; certainly before: tHIGH
        jmp  next
p_aft:  judge 12, flag       ; J: P certainly less than 300 ns before this fall?
        nop
        jc   next            ; yes: two data changes: no verdict
        ja   next
        jmp  sta5            ; certainly >= 300 ns: a START: tHD;STA (X = P, Y = this fall)
