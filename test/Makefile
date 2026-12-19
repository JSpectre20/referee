# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = project.v uart_tx.v uart_rx.v host_port.v engine_sys.v engine.v pmem.v snapshot.v edge_ts.v verdict.v
# IHP's behavioural model of the program memories' SRAM macro (vendored from the IHP Open PDK,
# Apache-2.0; functional mode), for RTL and gate-level runs: the netlist keeps the macro as a cell
SRAM_MODELS = $(PWD)/models/RM_IHPSG13_1P_512x16_c2_bm_bist.v $(PWD)/models/RM_IHPSG13_1P_core_behavioral_bm_bist.v
VERILOG_SOURCES += $(SRAM_MODELS)
COMPILE_ARGS    += -DFUNCTIONAL

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
# A hardening variant (docs/fallback.md): REFEREE_WORDS / PLAYER_WORDS / STATS_MINMAX from
# the environment become the chip's parameters (tb.v passes them on); the host tools read
# the same variables, and test.py checks the two agree. One build directory per variant.
VARIANT_PARAMS = $(foreach p,REFEREE_WORDS PLAYER_WORDS STATS_MINMAX,$(if $($(p)),$(p)))
ifneq ($(VARIANT_PARAMS),)
COMPILE_ARGS    += $(foreach p,$(VARIANT_PARAMS),-Ptb.$(p)=$($(p)))
empty :=
space := $(empty) $(empty)
# (foreach joins with spaces: drop them, or the build directory is three words)
SIM_BUILD				= sim_build/rtl$(subst $(space),,$(foreach p,$(VARIANT_PARAMS),_$($(p))))
endif

else

# Gate level simulation:
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
PDK_STDCELL = $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)

# Flip-flop power-up value (test/README.md, "Gate-level runs"):
#   GL_POWERUP=x     (default) the PDK's own models: every flop starts at X. Required:
#                    gl_test_parts runs every test this way (parts a-f), and the Tiny
#                    Tapeout gl_test action runs the short tests this way.
#   GL_POWERUP=0 / 1 every flop powers up at 0 / 1
#   GL_POWERUP=rand  every flop powers up at its own random bit; GL_SEED=<n>
#                    (default 1) seeds it and is printed in the log
# For 0 / 1 / rand the flip-flop cells the netlist uses, sg13cmos5l_dfrbpq_1 and
# sg13cmos5l_dfrbpq_2 (the same flop with a stronger output; the timing repair uses it
# since the SRAM program memory), are replaced by the behavioural model in
# gl_powerup_dfrbpq.v: they are removed from a copy of the PDK's cell file (every
# other cell stays the PDK's).
GL_POWERUP ?= x
ifeq ($(GL_POWERUP),x)
SIM_BUILD				= sim_build/gl
VERILOG_SOURCES += $(PDK_STDCELL)
else
ifeq ($(filter $(GL_POWERUP),0 1 rand),)
$(error GL_POWERUP must be x, 0, 1 or rand, not '$(GL_POWERUP)')
endif
# The override replaces only sg13cmos5l_dfrbpq_1 / _2; a netlist with any other flip-flop or latch
# cell would leave those at X and the run would not be what it claims: refuse it.
GL_FLOP_CELLS := $(shell grep -ohE 'sg13cmos5l_(df|dl|sdf)[a-z0-9_]*' $(PWD)/gate_level_netlist.v 2>/dev/null | sort -u)
GL_OTHER_FLOPS := $(filter-out sg13cmos5l_dfrbpq_1 sg13cmos5l_dfrbpq_2 sg13cmos5l_dlygate%,$(GL_FLOP_CELLS))
ifneq ($(GL_OTHER_FLOPS),)
$(error GL_POWERUP=$(GL_POWERUP): the netlist uses flip-flop / latch cells the override does not model: $(GL_OTHER_FLOPS))
endif
# one build directory per power-up mode (the defines are compiled in)
SIM_BUILD				= sim_build/gl_pu$(GL_POWERUP)
GL_STDCELL_NO_DFF = $(SIM_BUILD)/stdcell_without_dfrbpq.v
VERILOG_SOURCES += $(GL_STDCELL_NO_DFF) $(PWD)/gl_powerup_dfrbpq.v
ifeq ($(GL_POWERUP),rand)
COMPILE_ARGS    += -DGL_POWERUP_RAND -s gl_powerup_seed
GL_SEED ?= 1
PLUSARGS        += +GL_SEED=$(GL_SEED)
else
COMPILE_ARGS    += -DGL_POWERUP_$(GL_POWERUP)
endif
endif

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

# lets test.py skip tests that only check timing (same logic as RTL, much slower here)
export REFEREE_GL = 1

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim

ifdef GL_STDCELL_NO_DFF
# The PDK's cell models without sg13cmos5l_dfrbpq_1 and _2 (gl_powerup_dfrbpq.v
# replaces them). Fails unless exactly one definition of each was removed, so a
# renamed or missing cell can't leave a PDK model in place silently. (After the include: the first rule
# in this file would otherwise become the default goal.)
$(GL_STDCELL_NO_DFF): $(PDK_STDCELL)
	@mkdir -p $(@D)
	awk 'BEGIN { n1 = 0; n2 = 0; skip = 0 } \
	     /^[ \t]*module[ \t]+sg13cmos5l_dfrbpq_1[ \t(]/ { skip = 1; n1++ } \
	     /^[ \t]*module[ \t]+sg13cmos5l_dfrbpq_2[ \t(]/ { skip = 1; n2++ } \
	     !skip { print } \
	     skip && /^[ \t]*endmodule/ { skip = 0 } \
	     END { if (n1 != 1 || n2 != 1) { print "sg13cmos5l_dfrbpq_1 / _2: " n1 " / " n2 " definitions found, expected 1 / 1" > "/dev/stderr"; exit 1 } }' \
	    $< > $@.tmp
	mv $@.tmp $@
endif
