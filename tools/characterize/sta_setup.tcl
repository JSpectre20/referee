# The timing setup of one corner, as LibreLane 3.1.0's signoff STA (OpenROAD.STAPostPNR:
# scripts/openroad/sta/corner.tcl with common/io.tcl) builds it, shared by sta.tcl and
# power.tcl. Environment: CHAR_ENV (sta_env.py's file for the corner), CHAR_SDC,
# CHAR_NETLIST, CHAR_SPEF, CHAR_OUT (see sta.tcl).

proc out {name} { return [file join $::env(CHAR_OUT) $name] }

# run a report command with its printed output going to a file
proc to_file {name body} {
    sta::redirect_file_begin [out $name]
    set rc [catch {uplevel 1 $body} err]
    sta::redirect_file_end
    if {$rc} {
        set f [open [out $name] a]
        puts $f "ERROR: $err"
        close $f
        puts "ERROR in $name: $err"
    }
}

source $::env(CHAR_ENV)
set corner $::char_corner
file mkdir $::env(CHAR_OUT)

# --- the flow's setup: corner.tcl / io.tcl, in the same order ------------------------------
set_cmd_units -time ns -capacitance pF -current mA -voltage V -resistance kOhm -distance um
set sta_report_default_digits 6
define_corners $corner
foreach lib $::char_libs {
    read_liberty -corner $corner $lib
}
read_verilog $::env(CHAR_NETLIST)
link_design $::env(DESIGN_NAME)
# read_current_sdc: the deprecated names it provides to user SDC files, then the SDC
set ::env(IO_PCT) [expr $::env(IO_DELAY_CONSTRAINT) / 100.0]
set ::env(SYNTH_TIMING_DERATE) [expr $::env(TIME_DERATING_CONSTRAINT) / 100.0]
set ::env(SYNTH_MAX_FANOUT) $::env(MAX_FANOUT_CONSTRAINT)
set ::env(SYNTH_CLOCK_UNCERTAINTY) $::env(CLOCK_UNCERTAINTY_CONSTRAINT)
set ::env(SYNTH_CLOCK_TRANSITION) $::env(CLOCK_TRANSITION_CONSTRAINT)
set ::env(SYNTH_CAP_LOAD) $::env(OUTPUT_CAP_LOAD)
if { [info exists ::env(MAX_TRANSITION_CONSTRAINT)] } {
    set ::env(SYNTH_MAX_TRAN) $::env(MAX_TRANSITION_CONSTRAINT)
}
read_sdc $::env(CHAR_SDC)
# base.sdc sets propagated clocks itself; io.tcl would add set_propagated_clock only if it did not
write_sdc [out resolved.sdc]
read_spef $::env(CHAR_SPEF)

