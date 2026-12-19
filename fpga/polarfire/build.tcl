# SPDX-License-Identifier: Apache-2.0
#
# Libero SoC batch build of the Referee chip on the PolarFire SoC Discovery Kit
# (MPFS095T-1FCSG325E): project, the two Microchip cores (PLL, init monitor),
# the chip's sources (src/, unchanged, from info.yaml), the capture core and the
# board top, constraints, synthesis (Synplify Pro), place and route, timing,
# programming data and a FlashPro Express job. fpga/polarfire/README.md says how
# to run it, step by step. Not yet run (README, "What is not verified").
#
# From a Windows command prompt in the repository root (Libero's bin folder on PATH):
#   libero SCRIPT:fpga/polarfire/build.tcl                       everything (about 15-30 min)
#   libero SCRIPT:fpga/polarfire/build.tcl "SCRIPT_ARGS:SYNTH"   stop after synthesis
#   libero SCRIPT:fpga/polarfire/build.tcl "SCRIPT_ARGS:PROGRAM" everything, then program the
#                                                                 board over its USB (FlashPro5)
# Output: fpga/polarfire/build/ (the Libero project referee_pf/, the job file, reports,
# ila_info.txt). Delete that folder to start clean; the script refuses to overwrite it.

set stop_after ""
set program 0
foreach a $::argv {
    switch -- [string toupper $a] {
        SYNTH   { set stop_after SYNTH }
        PNR     { set stop_after PNR }
        PROGRAM { set program 1 }
        default { error "unknown argument '$a' (SYNTH, PNR or PROGRAM)" }
    }
}

set here [file normalize [file dirname [info script]]]
set root [file normalize [file join $here .. ..]]
set out  [file join $here build]
set proj referee_pf
set pdir [file join $out $proj]
if {[file exists $pdir]} {
    error "$pdir exists: delete fpga/polarfire/build (or move it) and run again"
}
file mkdir $out
puts "Referee PolarFire build: repository $root"

# ---------------------------------------------------------------- the project
# Device settings as Microchip's Discovery Kit reference design (MPFS_DISCOVERY_KIT_REFERENCE_DESIGN.tcl).
new_project \
    -location $pdir -name $proj -project_description {Referee chip on the PolarFire SoC Discovery Kit} \
    -block_mode 0 -standalone_peripheral_initialization 0 -instantiate_in_smartdesign 0 \
    -ondemand_build_dh 1 -use_relative_path 0 -linked_files_root_dir_env {} -hdl {VERILOG} \
    -family {PolarFireSoC} -die {MPFS095T} -package {FCSG325} -speed {-1} -die_voltage {1.0} \
    -part_range {EXT} \
    -adv_options {IO_DEFT_STD:LVCMOS 1.8V} -adv_options {RESTRICTPROBEPINS:1} \
    -adv_options {RESTRICTSPIPINS:0} -adv_options {SYSTEM_CONTROLLER_SUSPEND_MODE:0} \
    -adv_options {TEMPR:EXT} -adv_options {VCCI_1.2_VOLTR:EXT} -adv_options {VCCI_1.5_VOLTR:EXT} \
    -adv_options {VCCI_1.8_VOLTR:EXT} -adv_options {VCCI_2.5_VOLTR:EXT} \
    -adv_options {VCCI_3.3_VOLTR:EXT} -adv_options {VOLTR:EXT}

# ---------------------------------------------------------------- the two Microchip cores
# Download them into the vault if this Libero install does not have them yet (needs the internet
# once; a failure here is harmless when the cores are already in the vault).
foreach vlnv {{Actel:SgCore:PF_CCC:*} {Microsemi:SgCore:PFSOC_INIT_MONITOR:*}} {
    if {[catch {download_core -vlnv $vlnv -location {www.microchip-ip.com/repositories/SgCore}} msg]} {
        puts "note: download_core $vlnv: $msg"
    }
}
source [file join $here components PF_CCC_C0.tcl]
source [file join $here components PF_INIT_MONITOR_C0.tcl]

# ---------------------------------------------------------------- the HDL
# The chip's sources exactly as Tiny Tapeout hardens them: info.yaml's source_files.
set fh [open [file join $root info.yaml] r]
set yaml [read $fh]
close $fh
set srcs {}
set in_list 0
foreach line [split $yaml "\n"] {
    if {[regexp {^\s*source_files:} $line]} { set in_list 1; continue }
    if {$in_list} {
        if {[regexp {^\s*-\s*"?([^"\s]+\.v)"?} $line -> f]} {
            lappend srcs [file join $root src $f]
        } elseif {[string trim $line] ne ""} {
            break
        }
    }
}
if {[llength $srcs] < 5} { error "could not read source_files from info.yaml (found: $srcs)" }
# The SRAM macro is IHP silicon (src/sram_512x16_bb.v is only its black box): on the FPGA it is
# fpga/rtl/sram_512x16_fpga.v, block RAM that behaves as IHP's model (the same swap as fpga/build.tcl).
set bb [lsearch -exact $srcs [file join $root src sram_512x16_bb.v]]
if {$bb < 0} { error "src/sram_512x16_bb.v is not in info.yaml: update the swap below" }
set srcs [lreplace $srcs $bb $bb [file join $root fpga rtl sram_512x16_fpga.v]]
lappend srcs [file join $root fpga rtl cap_core.v] [file join $root fpga polarfire rtl pf_top.v]
foreach f $srcs {
    if {![file exists $f]} { error "missing source $f" }
    create_links -convert_EDN_to_HDL 0 -hdl_source $f
}
puts "HDL: [llength $srcs] files"
build_design_hierarchy
set_root -module {pf_top::work}

# ---------------------------------------------------------------- constraints
set pdc [file join $here pins.pdc]
set sdc [file join $here timing.sdc]
create_links -convert_EDN_to_HDL 0 -io_pdc $pdc -sdc $sdc
# the clocks of PF_CCC_C0 (REF_CLK 50 MHz -> OUT0, OUT1), as Libero derives them
derive_constraints_sdc
set derived [glob -nocomplain -directory [file join $pdir constraint] *derived_constraints.sdc]
if {[llength $derived] != 1} { error "derive_constraints_sdc wrote no derived SDC (found: $derived)" }
set derived [lindex $derived 0]
set fh [open $derived r]
set dtext [read $fh]
close $fh
puts "---- derived clocks ($derived):"
foreach line [split $dtext "\n"] {
    if {[regexp {create_(generated_)?clock} $line]} { puts "  $line" }
}
puts "---- check: REF_CLK period 20 ns; OUT0 = 60 MHz (x6/5 of 50 MHz), OUT1 = 240 MHz (x24/5)"
organize_tool_files -tool {SYNTHESIZE} -file $derived -file $sdc -module {pf_top::work} -input_type {constraint}
organize_tool_files -tool {PLACEROUTE} -file $pdc -file $derived -file $sdc -module {pf_top::work} -input_type {constraint}
organize_tool_files -tool {VERIFYTIMING} -file $derived -file $sdc -module {pf_top::work} -input_type {constraint}
save_project

# ---------------------------------------------------------------- build
proc step {name} {
    puts "==== $name"
    if {[catch {run_tool -name $name} msg]} {
        save_project
        error "$name failed: $msg (the log is in the Libero project, fpga/polarfire/build/referee_pf)"
    }
}
step SYNTHESIZE
if {$stop_after eq "SYNTH"} { save_project; puts "stopped after synthesis"; return }
configure_tool -name {PLACEROUTE} -params {EFFORT_LEVEL:true} -params {REPAIR_MIN_DELAY:true} \
    -params {TDPR:true} -params {MULTI_PASS_LAYOUT:false}
step PLACEROUTE
step VERIFYTIMING
if {$stop_after eq "PNR"} { save_project; puts "stopped after place and route"; return }
step GENERATEPROGRAMMINGDATA

# The FlashPro Express job (program the board from FlashPro Express without the project)
if {[catch {export_prog_job -job_file_name $proj -export_dir $out -bitstream_file_type {TRUSTED_FACILITY} \
            -bitstream_file_components {FABRIC}} msg]} {
    puts "note: export_prog_job: $msg (program from Libero instead: SCRIPT_ARGS:PROGRAM)"
}

# What tools/ila_check.py cross-checks a board run against (fpga/polarfire/README.md, step 6).
# skew_ns is the bound timing.sdc puts on each judged pad's path to the capture (3 ns each);
# replace it with the real difference from the timing report if you read it there.
set fh [open [file join $out ila_info.txt] w]
puts $fh "ila_clock_hz 240000000"
puts $fh "chip_clock_hz 60000000"
puts $fh "skew_ns 3.0"
puts $fh "build_args polarfire-discovery"
close $fh

save_project
puts "==== reports: $pdir/designer/pf_top/ (pf_top_timing_violations*.xml / *.rpt, resource usage)"
if {$program} {
    step PROGRAMDEVICE
    puts "==== programmed"
}
puts "DONE: fpga/polarfire/build ($proj.job, ila_info.txt)"
