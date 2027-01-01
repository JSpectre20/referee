# Power of one corner from a switching-activity file (VCD of a gate-level simulation),
# with the same timing setup as sta.tcl (sta_setup.tcl). Run with the pinned
# LibreLane container's OpenSTA:
#
#   sta -no_splash -exit tools/characterize/power.tcl
#
# Environment: as sta_setup.tcl, plus
#   CHAR_VCD        the VCD file
#   CHAR_VCD_SCOPE  the hierarchy path of the chip's instance in the VCD (e.g. tb/user_project)
# Writes in CHAR_OUT: activity.rpt (how many pins the VCD annotated, and every one it
# did not), power.rpt (totals by group), power_instances.rpt (every instance),
# vectorless.rpt (the same design with no VCD: the flow's premise, for comparison).
# power_report.py turns these into the per-block split, the SRAM share and the
# annotation coverage.
source [file join [file dirname [info script]] sta_setup.tcl]
set f [open [out corner.txt] w]
puts $f $corner
close $f
to_file vectorless.rpt { report_power -digits 6 }
read_vcd -scope $::env(CHAR_VCD_SCOPE) $::env(CHAR_VCD)
to_file activity.rpt { report_activity_annotation -report_unannotated }
to_file power.rpt { report_power -digits 6 }
to_file power_instances.rpt { report_power -instances [get_cells *] -digits 8 }
puts "power.tcl: $corner done"
