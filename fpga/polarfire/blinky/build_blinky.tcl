# SPDX-License-Identifier: Apache-2.0
#
# Libero SoC batch build of fpga/polarfire/blinky/blinky.v for the PolarFire SoC Discovery Kit
# (MPFS095T-1FCSG325E): the first test of the Libero install, the licence and the board
# (README.md next to this file). About 5 minutes.
#
# From a Windows command prompt in the repository root:
#   <libero.exe> SCRIPT:fpga/polarfire/blinky/build_blinky.tcl                       build
#   <libero.exe> SCRIPT:fpga/polarfire/blinky/build_blinky.tcl "SCRIPT_ARGS:PROGRAM" build, then program
# Output: fpga/polarfire/blinky/build/. Delete that folder to build again.

set program 0
foreach a $::argv {
    switch -- [string toupper $a] {
        PROGRAM { set program 1 }
        default { error "unknown argument '$a' (only PROGRAM)" }
    }
}

set here [file normalize [file dirname [info script]]]
set out  [file join $here build]
set proj blinky
set pdir [file join $out $proj]
if {[file exists $pdir]} {
    error "$pdir exists: delete fpga/polarfire/blinky/build and run again"
}
file mkdir $out
puts "blinky: $here"

# Device settings as ../build.tcl (Microchip's Discovery Kit reference design).
new_project \
    -location $pdir -name $proj -project_description {Discovery Kit first test} \
    -block_mode 0 -standalone_peripheral_initialization 0 -instantiate_in_smartdesign 0 \
    -ondemand_build_dh 1 -use_relative_path 0 -linked_files_root_dir_env {} -hdl {VERILOG} \
    -family {PolarFireSoC} -die {MPFS095T} -package {FCSG325} -speed {-1} -die_voltage {1.0} \
    -part_range {EXT} \
    -adv_options {IO_DEFT_STD:LVCMOS 1.8V} -adv_options {RESTRICTPROBEPINS:1} \
    -adv_options {RESTRICTSPIPINS:0} -adv_options {SYSTEM_CONTROLLER_SUSPEND_MODE:0} \
    -adv_options {TEMPR:EXT} -adv_options {VCCI_1.2_VOLTR:EXT} -adv_options {VCCI_1.5_VOLTR:EXT} \
    -adv_options {VCCI_1.8_VOLTR:EXT} -adv_options {VCCI_2.5_VOLTR:EXT} \
    -adv_options {VCCI_3.3_VOLTR:EXT} -adv_options {VOLTR:EXT}

create_links -convert_EDN_to_HDL 0 -hdl_source [file join $here blinky.v]
build_design_hierarchy
set_root -module {blinky::work}

set pdc [file join $here blinky.pdc]
set sdc [file join $here blinky.sdc]
create_links -convert_EDN_to_HDL 0 -io_pdc $pdc -sdc $sdc
organize_tool_files -tool {SYNTHESIZE} -file $sdc -module {blinky::work} -input_type {constraint}
organize_tool_files -tool {PLACEROUTE} -file $pdc -file $sdc -module {blinky::work} -input_type {constraint}
organize_tool_files -tool {VERIFYTIMING} -file $sdc -module {blinky::work} -input_type {constraint}
save_project

proc step {name} {
    puts "==== $name"
    if {[catch {run_tool -name $name} msg]} {
        save_project
        error "$name failed: $msg (the log is in the Libero project, fpga/polarfire/blinky/build/blinky)"
    }
}
step SYNTHESIZE
step PLACEROUTE
step VERIFYTIMING
step GENERATEPROGRAMMINGDATA
if {[catch {export_prog_job -job_file_name $proj -export_dir $out -bitstream_file_type {TRUSTED_FACILITY} \
            -bitstream_file_components {FABRIC}} msg]} {
    puts "note: export_prog_job: $msg (program from Libero instead: SCRIPT_ARGS:PROGRAM)"
}
save_project
if {$program} {
    step PROGRAMDEVICE
    puts "==== programmed"
}
puts "DONE: fpga/polarfire/blinky/build"
