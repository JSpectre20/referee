; The board's CAN'T TELL / VIOLATION demo (fpga/polarfire/README.md step 6): i2c_setup_referee_raw.s
; with only the tSU;DAT limit moved to 1320 ns. The bus's data setup is about 1.32 us (i2c_controller.s:
; the data bit is set just after SCL falls, SCL rises TLOW = 1300 ns later), so 1320 ns gives
; CAN'T TELL (within the chip's +-2u band) and 1320 ns is not a claim about any I2C device.
; Referee: I2C data setup time (tSU;DAT), as i2c_setup_referee.s but every non-PASS verdict
; carries its exact m (the `raw` slot): the evidence variant for ILA-checked board runs
; (fpga/README.md step 5, tools/ila_check.py). With header-only verdicts m saturates at 3
; cycles, so the checker can place a VIOLATION on the wrong rise; the exact m pins it down.
; Each non-PASS verdict takes 2 of the FIFO's 8 slots: drain after at most 4.
; Channels: 0 = SDA (ui_in[4]), 1 = SCL (ui_in[5]); non-intrusive.
.bound 0, min, 1320ns        ; moved for the demo (the Fast-mode limit is 100 ns)

        trig CH1, rise       ; snapshot on every SCL rise
loop:   tmon 1023, x16       ; 273 us without an SCL rise = bus idle
        waits
        jt   bus_idle
        tsget X, 0, last     ; SDA's latest edge before this SCL rise
        tsget Y, 1, rise     ; this SCL rise
        resync               ; ISA v1 P: this verdict depends on this snapshot alone
        judge 0, raw, nonpass ; only VIOLATION / INDETERMINATE, each with its exact m
        rel
        jmp  loop
bus_idle:
        jmp  loop
