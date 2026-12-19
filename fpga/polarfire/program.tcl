# SPDX-License-Identifier: Apache-2.0
#
# Programs the board from a project that is already built (no rebuild), over the board's
# USB (embedded FlashPro5). Run with fpga\polarfire\libero.bat:
#   fpga\polarfire\libero.bat fpga/polarfire/program.tcl                     the Referee chip (build.tcl)
#   fpga\polarfire\libero.bat fpga/polarfire/program.tcl SCRIPT_ARGS:BLINKY  the first test (blinky/)
# The design is stored in the FPGA's own flash: it stays after the board is unplugged.

set here [file normalize [file dirname [info script]]]
set which REFEREE
if {[llength $::argv]} { set which [string toupper [lindex $::argv 0]] }
switch -- $which {
    REFEREE { set prj [file join $here build referee_pf referee_pf.prjx] }
    BLINKY  { set prj [file join $here blinky build blinky blinky.prjx] }
    default { error "unknown argument '$which' (REFEREE or BLINKY)" }
}
if {![file exists $prj]} { error "$prj not found: build it first" }
open_project -file $prj
if {[catch {run_tool -name {PROGRAMDEVICE}} msg]} {
    close_project
    error "PROGRAMDEVICE failed: $msg (is the board plugged in, its FlashPro5 driver installed?)"
}
puts "==== programmed ($which)"
save_project
close_project
