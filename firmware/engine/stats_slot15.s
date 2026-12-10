; Referee, used by the chip-level stats test (test/test.py, stats_slot15_through_the_host):
; on every rising edge of channel 1 (ui_in[5]) judge the time from channel 0's (ui_in[4])
; latest edge to it against a maximum bound kept in bound slot 15, and stream the verdict.
; Slot 15 has count-only stats (slice 10), so the test reads them through the host port.
; The first JUDGE after RUN is poisoned (ISA v1 P: RUN starts poisoned), so it answers
; INDETERMINATE with header bit 10 and counts in the poisoned counter; `resync` after it
; clears the poison for every later event (no trigger is lost at the test's pace).
.bound 15, max, 700ns

        trig CH1, rise
loop:   tmon 1023, x16
        waits
        jt   loop                ; no clock edge for 273 us: wait again
        tsget X, 0, last         ; data's latest edge before this clock rise
        tsget Y, 1, rise         ; this clock rise
        judge 15, raw
        resync                   ; this snapshot was read: clear the poison
        rel
        jmp  loop
