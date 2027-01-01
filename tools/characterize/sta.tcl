# Signoff STA of one corner of a hardening run, set up as LibreLane 3.1.0's
# OpenROAD.STAPostPNR step sets it up (scripts/openroad/sta/corner.tcl with
# common/io.tcl: read_timing_info, read_current_netlist, read_current_sdc,
# read_spefs), then the reports this characterization adds. Run with the OpenSTA
# of the pinned LibreLane container:
#
#   sta -no_splash -exit tools/characterize/sta.tcl
#
# Environment:
#   CHAR_ENV      the Tcl file sta_env.py wrote for this corner (the corner's liberty
#                 files in the flow's order, and every variable the flow's SDC reads)
#   CHAR_SDC      the SDC the flow used (LibreLane's scripts/base.sdc, same version)
#   CHAR_NETLIST  the artifact's gate-level netlist
#   CHAR_SPEF     the artifact's nominal SPEF
#   CHAR_PADS     a Tcl file from `sta_env.py pads`: `set ::char_pads {{pad instance} ...}`
#   CHAR_OUT      the output directory
#
# Writes in CHAR_OUT:
#   metrics.txt         the flow's timing metrics recomputed with the flow's own
#                       commands, "name value" per line
#   resolved.sdc        the constraints as OpenSTA holds them after the SDC
#   annotation.rpt      parasitic annotation, with every unannotated net
#   setup.rpt hold.rpt  the 20 worst setup / hold endpoints, every pin expanded
#   hold_under_0p3.rpt  every endpoint with hold slack under 0.3 ns (one line each)
#   io.rpt              the worst paths from the input pads and to the output pads
#   reset.rpt           rst_n to the reset synchronizer, the synchronized reset's
#                       worst paths, and recovery / removal checks (none expected:
#                       every asynchronous reset pin is tied off)
#   checks.rpt          check_setup (unconstrained endpoints, loops, generated clocks)
#   power.rpt           report_power with no activity file (the flow's premise)
#   sram.rpt, sram_paths.rpt  per engine: worst setup / hold into the macro (address,
#                       write data, write enable) and from its read data; the worst
#                       address and read-data paths in full
#   first_stage_setup.rpt  each first-stage flip-flop to its readers, setup slack
#   pads_flow/<pad>__<inst>__{max,min}.rpt     each input pad to each first-stage
#   pads_nominal/<pad>__<inst>__{max,min}.rpt  flip-flop it reaches: with the flow's
#                       5% derate, and with the derate removed
# This file reproduces settings; it does not decide anything. sta_report.py reads
# these files, compares them with the flow's metrics and writes the summary.

source [file join [file dirname [info script]] sta_setup.tcl]
file mkdir [out pads_flow]
file mkdir [out pads_nominal]

# --- the flow's metrics, with the flow's commands ------------------------------------------
set m [open [out metrics.txt] w]
puts $m "corner $corner"
# each metric on its own: an error is written as the value, and the rest still runs
proc metric {m name body} {
    if { [catch {uplevel 1 $body} v] } { set v "ERROR {$v}" }
    puts $m "$name $v"
}
metric $m timing__setup__ws { worst_slack -max }
metric $m timing__hold__ws { worst_slack -min }
metric $m timing__setup__tns { total_negative_slack -max }
metric $m timing__hold__tns { total_negative_slack -min }
metric $m clock__skew__worst_setup { worst_clock_skew -setup }
metric $m clock__skew__worst_hold { worst_clock_skew -hold }
metric $m timing__clock__fmax {
    set p [sta::find_clk_min_period [lindex [all_clocks] 0] 0]
    expr { $p == 0.0 ? "inf" : 1.0e-6 / $p }
}
# reg-to-reg worst slacks as corner.tcl computes them: a start or end pin with no
# net (a port) makes the path an I/O path
proc io_or_reg {pin} {
    if { "[get_nets -of_object $pin]" == "NULL" } { return io }
    return reg
}
proc r2r {delay} {
    set worst 1e30
    foreach path [find_timing_paths -unique_paths_to_endpoint -path_delay $delay -sort_by_slack \
                      -group_path_count 999999999 -slack_max 1e30] {
        if { [io_or_reg [get_property $path startpoint]] == "reg"
             && [io_or_reg [get_property $path endpoint]] == "reg" } {
            set s [get_property $path slack]
            if { $s < $worst } { set worst $s }
        }
    }
    return $worst
}
metric $m timing__hold_r2r__ws { r2r min }
metric $m timing__setup_r2r__ws { r2r max }
metric $m design__max_slew_violation__count { sta::max_slew_violation_count }
metric $m design__max_fanout_violation__count { sta::max_fanout_violation_count }
metric $m design__max_cap_violation__count { sta::max_capacitance_violation_count }
# vectorless power (corner.tcl: sta::design_power of the corner's scene)
if { [catch {
    if { [llength [info commands sta::scenes]] } {
        set scene [lindex [sta::scenes] 0]
    } else {
        set scene [sta::cmd_corner]
    }
    lassign [lrange [sta::design_power $scene] 0 3] pi ps pl pt
    puts $m "power__internal__total $pi"
    puts $m "power__switching__total $ps"
    puts $m "power__leakage__total $pl"
    puts $m "power__total $pt"
} err] } {
    puts $m "power__error {$err}"
}
close $m

# --- reports -----------------------------------------------------------------------------------
to_file annotation.rpt { report_parasitic_annotation -report_unannotated }
to_file checks.rpt {
    check_setup -verbose -unconstrained_endpoints -multiple_clock -no_clock -no_input_delay -loops -generated_clocks
}
to_file setup.rpt {
    report_checks -path_delay max -sort_by_slack -group_path_count 20 -format full_clock_expanded \
        -fields {slew cap input net fanout} -digits 4
}
to_file hold.rpt {
    report_checks -path_delay min -sort_by_slack -group_path_count 20 -format full_clock_expanded \
        -fields {slew cap input net fanout} -digits 4
}
to_file hold_under_0p3.rpt {
    report_checks -path_delay min -sort_by_slack -slack_max 0.3 -group_path_count 100000 -format end -digits 4
}
to_file io.rpt {
    set inputs [get_ports {ui_in* uio_in* rst_n ena}]
    puts "### from the input pads, setup"
    report_checks -from $inputs -path_delay max -sort_by_slack -group_path_count 10 -format end -digits 4
    puts "### from the input pads, hold"
    report_checks -from $inputs -path_delay min -sort_by_slack -group_path_count 10 -format end -digits 4
    puts "### to the output pads, setup"
    report_checks -to [all_outputs] -path_delay max -sort_by_slack -group_path_count 10 -format end -digits 4
    puts "### to the output pads, hold"
    report_checks -to [all_outputs] -path_delay min -sort_by_slack -group_path_count 10 -format end -digits 4
}
to_file reset.rpt {
    set rst_s_q {}
    foreach pin [get_pins -of_objects [get_nets rst_s]] {
        if { [get_property $pin direction] == "output" } { lappend rst_s_q $pin }
    }
    puts "### rst_n to the first reset flip-flop"
    report_checks -from [get_ports rst_n] -path_delay min_max -format full_clock_expanded -digits 4
    puts "### the synchronized reset rst_s to its loads: worst setup and hold"
    report_checks -from $rst_s_q -path_delay max -sort_by_slack -group_path_count 5 -format end -digits 4
    report_checks -from $rst_s_q -path_delay min -sort_by_slack -group_path_count 5 -format end -digits 4
    puts "### recovery / removal checks (asynchronous resets)"
    report_check_types -recovery -removal -verbose
}
to_file power.rpt { report_power -digits 6 }

# --- the SRAM macros: address / data / control into each macro, and its read data out -----------
# "### <engine> <what> <setup|hold>" headers, then -format end lines (sta_report.py reads them)
to_file sram.rpt {
    foreach {eng inst} {engine0 u_sys.u_eng0.u_pmem.u_sram engine1 u_sys.u_eng1.u_pmem.u_sram} {
        foreach {what pins} {address A_ADDR* write_data A_DIN* write_enable A_WEN} {
            foreach {delay kind} {max setup min hold} {
                puts "### $eng to_$what $kind"
                report_checks -to [get_pins $inst/$pins] -path_delay $delay -sort_by_slack \
                    -group_path_count 20 -endpoint_path_count 1 -format end -digits 4
            }
        }
        foreach {delay kind} {max setup min hold} {
            puts "### $eng from_read_data $kind"
            report_checks -from [get_cells $inst] -path_delay $delay -sort_by_slack \
                -group_path_count 20 -endpoint_path_count 1 -format end -digits 4
        }
    }
}
to_file sram_paths.rpt {
    foreach inst {u_sys.u_eng0.u_pmem.u_sram u_sys.u_eng1.u_pmem.u_sram} {
        report_checks -to [get_pins $inst/A_ADDR*] -path_delay max -format full_clock_expanded \
            -fields {slew cap input net fanout} -digits 4
        report_checks -from [get_cells $inst] -path_delay max -format full_clock_expanded \
            -fields {slew cap input net fanout} -digits 4
    }
}

# --- each input pad to each first-stage flip-flop ----------------------------------------------
if { [catch { source $::env(CHAR_PADS) } err] } {
    puts "ERROR reading CHAR_PADS: $err"
    set ::char_pads {}
}
proc pad_reports {dir} {
    foreach pair $::char_pads {
        lassign $pair pad inst
        set tag [string map {[ _ ] {} / _} "${pad}__${inst}"]
        to_file [file join $dir ${tag}__max.rpt] {
            report_checks -from [get_ports $pad] -to [get_pins $inst/D] -path_delay max \
                -format full_clock_expanded -fields {slew cap input} -digits 6
        }
        to_file [file join $dir ${tag}__min.rpt] {
            report_checks -from [get_ports $pad] -to [get_pins $inst/D] -path_delay min \
                -format full_clock_expanded -fields {slew cap input} -digits 6
        }
    }
}
if { [catch { pad_reports pads_flow } err] } { puts "ERROR in pads_flow: $err" }
# from each first-stage flip-flop to its readers: the setup slack is the time a
# metastable first stage has to settle beyond the nominal clock-to-Q (no MTBF is
# derived from it: that needs the flop's characterized resolution constants)
set firsts {}
foreach pair $::char_pads {
    set inst [lindex $pair 1]
    if { [lsearch -exact $firsts $inst] < 0 } { lappend firsts $inst }
}
to_file first_stage_setup.rpt {
    foreach inst $firsts {
        puts "### from $inst"
        report_checks -from [get_cells $inst] -path_delay max -sort_by_slack -group_path_count 5 \
            -endpoint_path_count 1 -format end -digits 4
    }
}
if { [catch { unset_timing_derate; pad_reports pads_nominal } err] } { puts "ERROR in pads_nominal: $err" }
puts "sta.tcl: $corner done"
