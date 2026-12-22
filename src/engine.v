/*
 * Copyright (c) 2026 Shreyansh
 * SPDX-License-Identifier: Apache-2.0
 *
 * engine: one engine of ISA v1.0 (isa.yaml; contract in docs/isa-timing.md),
 * with image format 6 (spike/ISA-V1-DIFF.md section 5 and 7; docs/isa-timing.md
 * 0b, diffs 24 and 34), in one of two configurations chosen by parameters
 * (docs/isa-timing.md 0b, diffs 17-20):
 *
 *   REFEREE = 1, PROG_WORDS = 512 (or 112, 128)  engine 0, the "Referee": program,
 *       16-entry bounds table, claimed-pin mask, the 6 image configuration
 *       words (TWIN / SHORT, ISA v1 2.W / 2.F: the close-edge windows and the
 *       short-level limits), registers and flags, the snapshot of edge_ts with its trigger,
 *       JUDGE with the proved verdict rule and the stats, the IN / OUT /
 *       VERDICT FIFOs, LOST, and the RUN check.
 *   REFEREE = 0, PROG_WORDS = 512 (or 96, 80)  engine 1, the "Player": it only emulates.
 *       No referee hardware at all: no snapshot or trigger, no verdict block,
 *       no bounds table, no stats, no VERDICT FIFO, no LOST. It still sees the
 *       four judge channels as inputs 12..15 (their synchronized levels, which
 *       edge_ts produces for everyone), nothing else of edge_ts. The referee
 *       instructions behave as on a Referee whose trigger never fires and whose
 *       verdicts go nowhere: TRIG, REL and JUDGE do nothing; TSGET writes 0;
 *       WAITS can only end by its timeout (T <- 1); S is always 0.
 *
 * Why one module with parameters, not two modules: the two engines must run
 * the same ISA cycle for cycle, and every fix to fetch, decode or the RUN check
 * (e.g. the fetch-path fix of 13 Nov) then applies to both. The Referee-only
 * logic is cut out in two ways: the snapshot and verdict submodules are not
 * instantiated (generate), and every other Referee-only effect is gated by the
 * constant REFEREE, so in the Player the flip-flops behind it (stats, verdict
 * FIFO, JUDGE pipeline, bounds, LOST, trigger, timestamp tags, X and Y) have
 * no fanout and synthesis removes them. Checked in the synthesized netlist.
 *
 * Program size and addresses (post-tag diff 4, SRAM step 2: ISA-V1-DIFF 7,
 * docs/isa-timing.md 0b diff 34). The pc counts 0..PROG_WORDS-1 (9 bits for
 * 512 words; a smaller engine keeps a narrower pc) and wraps to 0 after the
 * last word; pc + 1 runs straight across the 128-word pages. JMP and LOOP
 * name an absolute 9-bit address (bits 8:0; bits 8:7 were 0 in every older
 * program, so old encodings keep their meaning). BR has only bits 6:0 (its
 * condition is in 10:7): its target is {pc[8:7], pa}, a word of the BR's own
 * page; the assembler turns a BR to another page into `br !c, skip; jmp t`.
 * A taken jump to a word at or above PROG_WORDS halts with PC_FAULT (post-tag
 * diff 3): impossible in a 512-word engine, where synthesis removes it.
 *
 * Image format 6 (both engines, P = PROG_WORDS): words 0..P-1 program,
 * P..P+31 bounds (2 words each), P+32 the claimed-pin mask, P+33..P+36 TWIN
 * of channels 0..3, P+37..P+38 SHORT: P + 39 words (551 at 512), so the image
 * address is 10 bits (the host port's 8-bit packet address plus the engine's
 * bank, src/host_port.v 'H'; format 5 was the same with 8 bits). The Player stores only its program
 * and the mask: its bound and configuration words read as 0, so its image
 * passes the RUN check only with 0 there (the assembler writes 0). The
 * configuration words keep 12 bits ({fall[11:6], rise[5:0]} /
 * {SHORT[2k+1][11:6], SHORT[2k][5:0]}); bits 15:12 read as 0.
 *
 * Cycle semantics (identical to tools/refmodel.py, which the lockstep tests use):
 *   - An instruction issues when running, unless a WAITD is still holding the
 *     schedule: issue = running && !(wd_stall && NOW - DL < 0).
 *   - Every instruction takes 1 cycle; WAITP / WAITS stay at their pc until
 *     their event (T <- 0) or their timeout (T <- 1); the event wins a tie.
 *   - SET / SHO change out_val at the end of the cycle (pad at t+1).
 *   - Snapshot (Referee; src/snapshot.v): a trigger reported in cycle r (while
 *     no snapshot is pending) is captured in cycle r+2 from the edge_ts
 *     registers, which then hold the state latched at the end of r+1. ORD
 *     marks edges latched in r-1..r+1, except the trigger edge itself.
 *   - RUN: the check reads 8 global + P + 39 engine words (8 + P + 39 cycles:
 *     559 for a 512-word engine, 159 for 112, 143 for 96); on success the
 *     first instruction issues 8 + P + 40 cycles after the RUN strobe. The
 *     pass / fail decision is made one cycle ahead and registered (start_r), so
 *     the RUN start that clears ~700 registers comes from a flip-flop.
 *   - SHO / PULL / LDSR use the output shift register SRO, SHI the input one SRI;
 *     CMP / PUSH read SRI, or SRO with `o` (ISA v1 A, both engines). The CRC /
 *     parity unit (ISA v1 C2: CRCP, BSC, `sho p, crc`, flag Z) is the Player's
 *     only; on the Referee CRCP and BSC do nothing, `sho p, crc` sends plain
 *     data and Z reads 0.
 *   - JUDGE (Referee) takes two pipeline cycles but issues in one, back to
 *     back: cycle 1 (the issue cycle) latches m = Y - X, the tags and both
 *     bound words; cycle 2 computes the verdict and does the push,
 *     VERDICT_OVF, the stats update and the L-bit clear together. Firmware
 *     can't see the difference (JUDGE writes no register or flag the program
 *     reads); the host sees the verdict one cycle later (0b, diff 13).
 */

`default_nettype none

module engine #(
    // 1: engine 0, the Referee (all referee hardware); 0: engine 1, the Player
    parameter integer REFEREE = 1,
    // program words: a multiple of 16, 64..512 (the chip: 512 / 512 since SRAM
    // step 2; test and fallback variants 112, 128, 96, 80). The image is
    // PROG_WORDS + 39 words (format 6, 10-bit address)
    parameter integer PROG_WORDS = 512,
    // 1: stats keep min / max of m (bounds 0..3); 0: counts only (min / max
    // read 0). Referee only (the Player has no stats)
    parameter integer STATS_MINMAX = 1
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] now,

    input  wire [15:0] in_sync,  // engine inputs 0..15, already synchronized

    // edge_ts, 4 channels (registered state + this cycle's report pulses)
    input  wire [ 3:0] et_rise,
    input  wire [ 3:0] et_fall,
    input  wire [63:0] et_rise_ts,
    input  wire [63:0] et_fall_ts,
    input  wire [ 3:0] et_rise_stale,
    input  wire [ 3:0] et_fall_stale,
    input  wire [ 3:0] et_missed,
    input  wire [ 3:0] et_last_fall,
    input  wire [ 3:0] et_level3,     // the judge channels' levels as latched (edge_ts s3: TSTS level)
    input  wire [ 3:0] et_rise_seen,  // ISA v1 M: SEEN since the Referee's RUN check passed
    input  wire [ 3:0] et_fall_seen,
    output wire        et_clear_missed,  // pulse when a RUN starts (Referee only; 0 in the Player)
    output wire        run_start,        // pulse when a RUN starts (either engine)

    // global config (decoded by engine_sys)
    input  wire [14:0] owned,     // output pins this engine may drive
    input  wire [ 7:0] od_mode,   // uio pins in open-drain mode
    input  wire        ni,        // all judge channels on ui_in
    output wire [ 2:0] gw_addr,   // global image word read during the RUN check
    input  wire        g_cfg_ok,  // ISA v1 G (slice 10): the pulse pin, if enabled, is configured for it
    output wire        g_np,      // ISA v1 G: a reporting JUDGE's cycle 2 with a non-PASS verdict ...
    output wire        g_viol,    // ... with a VIOLATION (Referee only; 0 in the Player)
    input  wire [15:0] gw_data,
    input  wire [15:0] g_crc_exp,

    output reg  [14:0] out_val,   // output pin values (pad = registered)

    // host side
    input  wire        h_we,
    input  wire [ 9:0] h_addr,   // image address (format 6: 10 bits)
    input  wire [15:0] h_wdata,
    input  wire [ 9:0] h_raddr,
    output wire [15:0] h_rdata,
    input  wire        h_crc_we,
    input  wire [15:0] h_crc,
    input  wire        h_run,
    input  wire        h_halt,
    input  wire        h_in_push,
    input  wire [ 7:0] h_in_data,
    output wire        in_full,
    input  wire        h_out_pop,
    output wire [ 7:0] out_data,
    output wire        out_empty,
    input  wire        h_vf_pop,
    output wire [15:0] vf_data,
    output wire [ 3:0] vf_count,
    input  wire        h_stats_latch,
    input  wire [ 3:0] h_stats_slot,  // ISA v1 stats (slice 10): any of the 16 bounds
    input  wire [ 2:0] h_stats_idx,
    output wire [15:0] stats_rdata,
    input  wire        h_stats_clear,
    input  wire        h_lost_clear,
    output wire [ 7:0] lost,
    input  wire        h_status_clear,
    input  wire        h_fault_clear,    // host 'Q' e 2: read-and-clear of PC_FAULT
    output wire        halted,
    output wire        running,
    output wire        checking,
    output reg  [15:0] crc_got_g,
    output reg  [15:0] crc_got_e,
    output wire [ 8:0] status
`ifdef FORMAL
    // for the pad properties in engine_sys.v (formal/engine.sby)
    ,
    output wire [14:0] f_drive,    // pins an issued SET/SHO writes this cycle (owned only)
    output wire        f_halting   // HALT issued or host halt while running, this cycle
`endif
);

  // BEGIN GENERATED by tools/isagen.py from isa.yaml -- do not edit
  /* verilator lint_off UNUSEDPARAM */
  localparam [4:0] OP_NOP    = 5'h00;
  localparam [4:0] OP_HALT   = 5'h01;
  localparam [4:0] OP_SET    = 5'h02;
  localparam [4:0] OP_SHO    = 5'h03;
  localparam [4:0] OP_SHI    = 5'h04;
  localparam [4:0] OP_TSTP   = 5'h05;
  localparam [4:0] OP_MARK   = 5'h06;
  localparam [4:0] OP_TMO    = 5'h07;
  localparam [4:0] OP_WAITD  = 5'h08;
  localparam [4:0] OP_WAITP  = 5'h09;
  localparam [4:0] OP_WAITS  = 5'h0a;
  localparam [4:0] OP_JMP    = 5'h0b;
  localparam [4:0] OP_BR     = 5'h0c;
  localparam [4:0] OP_LOOP   = 5'h0d;
  localparam [4:0] OP_LDRC   = 5'h0e;
  localparam [4:0] OP_LDSR   = 5'h0f;
  localparam [4:0] OP_PULL   = 5'h10;
  localparam [4:0] OP_PUSH   = 5'h11;
  localparam [4:0] OP_TRIG   = 5'h12;
  localparam [4:0] OP_REL    = 5'h13;
  localparam [4:0] OP_TSGET  = 5'h14;
  localparam [4:0] OP_JUDGE  = 5'h15;
  localparam [4:0] OP_TMON   = 5'h16;
  localparam [4:0] OP_CMP    = 5'h17;
  localparam [4:0] OP_CRCP   = 5'h18;
  localparam [4:0] OP_BSC    = 5'h19;
  localparam [4:0] OP_TRIGQ  = 5'h1f;
  localparam [4:0] OP_RESYNC = 5'h1d;
  localparam [4:0] OP_DESYNC = 5'h1e;
  localparam [4:0] OP_TSTS   = 5'h1c;
  localparam integer F_P_HI = 3, F_P_LO = 0;
  localparam integer F_Q_HI = 3, F_Q_LO = 0;
  localparam integer F_V_HI = 4, F_V_LO = 4;
  localparam integer F_MSB_HI = 4, F_MSB_LO = 4;
  localparam integer F_RAW_HI = 4, F_RAW_LO = 4;
  localparam integer F_PUSH_HI = 6, F_PUSH_LO = 5;
  localparam integer F_HI_HI = 8, F_HI_LO = 8;
  localparam integer F_N_HI = 10, F_N_LO = 0;
  localparam integer F_T_HI = 9, F_T_LO = 0;
  localparam integer F_X16_HI = 10, F_X16_LO = 10;
  localparam integer F_A_HI = 8, F_A_LO = 0;
  localparam integer F_PA_HI = 6, F_PA_LO = 0;
  localparam integer F_C_HI = 10, F_C_LO = 7;
  localparam integer F_IMM_HI = 7, F_IMM_LO = 0;
  localparam integer F_R_HI = 5, F_R_LO = 5;
  localparam integer F_CH_HI = 1, F_CH_LO = 0;
  localparam integer F_E_HI = 3, F_E_LO = 2;
  localparam integer F_B_HI = 3, F_B_LO = 0;
  localparam integer F_SM_HI = 6, F_SM_LO = 5;
  localparam integer F_TAP_HI = 1, F_TAP_LO = 0;
  localparam integer F_INIT_HI = 3, F_INIT_LO = 2;
  localparam integer F_ST_HI = 5, F_ST_LO = 4;
  localparam integer F_INV_HI = 6, F_INV_LO = 6;
  localparam integer F_TM_HI = 7, F_TM_LO = 4;
  localparam integer F_LV_HI = 8, F_LV_LO = 8;
  localparam integer F_O_HI = 9, F_O_LO = 9;
  localparam integer F_WN_HI = 9, F_WN_LO = 4;
  localparam integer F_W_HI = 3, F_W_LO = 2;
  localparam [3:0] C_T = 4'd0;
  localparam [3:0] C_NT = 4'd1;
  localparam [3:0] C_C = 4'd2;
  localparam [3:0] C_NC = 4'd3;
  localparam [3:0] C_E = 4'd4;
  localparam [3:0] C_NE = 4'd5;
  localparam [3:0] C_S = 4'd6;
  localparam [3:0] C_NS = 4'd7;
  localparam [3:0] C_Z = 4'd8;
  localparam [3:0] C_NZ = 4'd9;
  localparam [3:0] C_U = 4'd10;
  localparam [3:0] C_NU = 4'd11;
  localparam [3:0] C_A = 4'd12;
  localparam [3:0] C_NA = 4'd13;
  localparam [3:0] C_W = 4'd14;
  localparam [3:0] C_NW = 4'd15;
  localparam [1:0] E_RISE = 2'd0;
  localparam [1:0] E_FALL = 2'd1;
  localparam [1:0] E_LAST = 2'd2;
  localparam [1:0] E_ANY = 2'd3;
  localparam [0:0] R_X = 1'd0;
  localparam [0:0] R_Y = 1'd1;
  localparam [1:0] PUSH_ALL = 2'd0;
  localparam [1:0] PUSH_NONPASS = 2'd1;
  localparam [1:0] PUSH_NONE = 2'd2;
  localparam [1:0] PUSH_FLAG = 2'd3;
  localparam [1:0] SM_CRC = 2'd1;
  localparam [1:0] SM_STUFF = 2'd2;
  localparam [1:0] TAP_OFF = 2'd0;
  localparam [1:0] TAP_SHO = 2'd1;
  localparam [1:0] TAP_SHI = 2'd2;
  localparam [1:0] INIT_KEEP = 2'd0;
  localparam [1:0] INIT_ZEROS = 2'd1;
  localparam [1:0] INIT_ONES = 2'd2;
  localparam [1:0] ST_NOSTUFF = 2'd0;
  localparam [1:0] ST_CAN = 2'd1;
  localparam [1:0] ST_USB = 2'd2;
  localparam [1:0] W_LEVEL = 2'd0;
  localparam [1:0] W_TRISE = 2'd1;
  localparam [1:0] W_TFALL = 2'd2;
  /* verilator lint_on UNUSEDPARAM */
  // END GENERATED

  localparam [1:0] ST_HALTED = 2'd0, ST_CHECK = 2'd1, ST_RUN = 2'd2;
  // pc width: 6 bits for 64 words, 7 for 80..128, 8 for 144..256, 9 for 272..512
  localparam integer PC_W = $clog2(PROG_WORDS);
  // Image format 6 (format 5, ISA v1 section 5 / docs/isa-timing.md 0b diff 24,
  // with P up to 512: post-tag diff 4, 0b diff 34): program, 16 bounds x 2
  // words, the claimed-pin mask, 6 configuration words, for BOTH engines (the
  // Player stores only the program and the mask). P + 39 words: up to 551, so
  // the image address is 10 bits (the host port adds the engine's bank to the
  // 8-bit address 'W' / 'w' / 'r' carry).
  localparam integer IMG_WORDS = PROG_WORDS + 39;
  // the layout as 10-bit constants for the address compares (all < 1024)
  localparam [9:0] PW = PROG_WORDS[9:0];  // first word after the program
  localparam [9:0] BND_END = PW + 10'd32;  // first word after the bounds
  localparam [9:0] CLAIMS_ADDR = PW + 10'd32;  // the claimed-pin mask
  localparam [9:0] CFG_ADDR = PW + 10'd33;  // TWIN 0..3, then SHORT 0..1
  localparam [9:0] IMG_END = IMG_WORDS[9:0];  // first word after the image (P + 39)
  localparam [9:0] CHECK_LAST = IMG_END + 10'd7;  // 8 global + P + 39 engine words (558 at 512)
  // pc + 1, wrapping to 0 after the last word. For 64 / 128 words that is the
  // plain increment; for 80, 96, 112 the wrap is a compare
  localparam integer POW2 = (PROG_WORDS == (1 << PC_W)) ? 1 : 0;

  // ---------------------------------------------------------------------------
  // Image. The program is in an SRAM macro (src/pmem.v, instantiated with the
  // next pc below: "Program memory"); the bounds, the claimed-pin mask and the
  // configuration words stay in flip-flops (hardware reads some of them in
  // every cycle). Contents are undefined until loaded: the CRC check guards RUN.
  // Bounds table: Referee only. In the Player it is never written (REFEREE gates
  // the write) and nothing reads it, so synthesis removes it.
  reg [15:0] bnd  [0:31];
  reg [15:0] claims;
  // The 6 configuration words (TWIN 0..3, SHORT 0..1; ISA v1 2.W / 2.F), 12
  // bits each: Referee only, as the bounds. The RUN check covers them; the
  // close-edge windows (TWIN) and the short-level taint (SHORT) read them in
  // every cycle.
  reg [11:0] cfg  [0:5];

  reg [ 1:0] st;
  reg [ 9:0] chk_idx;  // RUN check word 0..CHECK_LAST (10 bits since format 6)
  reg [15:0] crc_exp_e;

  assign halted   = (st == ST_HALTED);
  assign running  = (st == ST_RUN);
  assign checking = (st == ST_CHECK);

  // Image word for the RUN check and host readback (both only while not
  // running: the host port NAKs a readback unless the engine is halted, and
  // was halted in the previous cycle too). Program words come from the program
  // memory (src/pmem.v), which is given ra_d while the engine is halted or
  // checking, so its output is the word at ra; the other image words (bounds,
  // claims, configuration) are flip-flops picked by ra below.
  //
  // The address is REGISTERED (ra): in the first two-engine hardening run with
  // the host-port fix (44226517009, 18 Nov) the one path that missed 60 MHz
  // went from the host read address through ~4.5 ns of fan-out buffers into the
  // (then flip-flop) program mux. ra loads the address of the word to read in
  // the NEXT cycle, so nothing changes in the RUN check's schedule:
  //   - RUN accepted (the check starts next cycle with chk_idx 0): 0 - 8;
  //   - during the check: chk_idx + 1 - 8, the next check word;
  //   - otherwise: the host's read address. That is packet byte B, which arrived
  //     at least a UART byte time (>= 20 cycles) before the packet completes, so
  //     ra already holds it when the host port reads h_rdata: no reply change.
  // The first halted cycle after a run or a failed check is the exception: the
  // memory was last given pc_d (or the check's address), so the host port NAKs
  // an engine readback in that cycle (src/host_port.v, rd_ok). Formal (12b):
  // during the check ra is always chk_idx - 8, the word the check means to read,
  // and the memory holds the word at ra; while halted for two cycles (no write
  // in between), the memory holds the word at ra (docs/isa-timing.md 0b, diff 22).
  reg [9:0] ra;
  wire [9:0] ra_d = (h_run && halted) ? 10'd1016  // 0 - 8 (mod 1024)
                  : checking ? (chk_idx - 10'd7)  // (chk_idx + 1) - 8
                  : h_raddr;
  always @(posedge clk) ra <= !rst_n ? 10'd0 : ra_d;
  wire [9:0] img_addr = ra;
  // The program word at ra comes from the program memory: while halted or
  // checking, it is given ra_d (the next ra) as its address, so its output in
  // this cycle is the word at ra (see "Program memory" below).
  wire [15:0] pm_q;
  wire [15:0] rb_word = pm_q;  // readback / RUN-check port (valid for ra < PW)
  // offsets into the bounds and the configuration words (PW is a multiple of 16
  // but not always of 32, so the bound index needs the subtraction)
  wire [9:0] rb_boff = img_addr - PW;
  wire [9:0] rb_coff = img_addr - CFG_ADDR;
  reg  [15:0] img_word;
  always @(*) begin
    if (img_addr < PW) img_word = rb_word;
    else if (img_addr < BND_END) img_word = (REFEREE != 0) ? bnd[rb_boff[4:0]] : 16'd0;
    else if (img_addr == CLAIMS_ADDR) img_word = claims;
    else if (img_addr < IMG_END) img_word = (REFEREE != 0) ? {4'd0, cfg_word(rb_coff[2:0])} : 16'd0;
    else img_word = 16'd0;
  end
  assign h_rdata = img_word;
  assign gw_addr = chk_idx[2:0];

  // configuration word k (0..5; 6 and 7 do not exist and read 0)
  function [11:0] cfg_word(input [2:0] k);
    case (k)
      3'd0: cfg_word = cfg[0];
      3'd1: cfg_word = cfg[1];
      3'd2: cfg_word = cfg[2];
      3'd3: cfg_word = cfg[3];
      3'd4: cfg_word = cfg[4];
      3'd5: cfg_word = cfg[5];
      default: cfg_word = 12'd0;
    endcase
  endfunction

  wire [9:0] wr_boff = h_addr - PW;
  wire [9:0] wr_coff = h_addr - CFG_ADDR;
  always @(posedge clk) begin
    if (h_we && halted) begin
      // (program words, h_addr < PW, are written into the SRAM: pm_we below)
      if (REFEREE != 0 && h_addr >= PW && h_addr < BND_END) bnd[wr_boff[4:0]] <= h_wdata;
      else if (h_addr == CLAIMS_ADDR) claims <= h_wdata;
    end
  end
  // The configuration words (TWIN, SHORT; Referee only) reset to 0, as the
  // model's image does: since slices 7-8 the taint (AGE / short bits) and the
  // windows use them in EVERY cycle, also before the first image write (an
  // edge while the pins idle after reset), and an unwritten word would make
  // the short bits unknown in simulation (random on silicon, which the spec
  // tolerates: such an edge is never used for a reported answer). Written as
  // before (while halted, by the host); reset is the last step (rule R2).
  wire cfg_we = h_we && halted && (REFEREE != 0) && (h_addr >= BND_END) && (h_addr != CLAIMS_ADDR) && (h_addr < IMG_END);
  integer kc;
  always @(posedge clk)
    for (kc = 0; kc < 6; kc = kc + 1)
      cfg[kc] <= {12{rst_n}} & ((cfg_we && ({5'd0, wr_coff[2:0]} == kc[7:0] || (kc == 5 && wr_coff[2:0] > 3'd5))) ?
                                h_wdata[11:0] : cfg[kc]);

  // CRC-16/CCITT-FALSE, one 16-bit word per cycle (high byte first).
  function [15:0] crc16_word(input [15:0] crc_in, input [15:0] w);
    integer k;
    reg [15:0] c;
    begin
      c = crc_in;
      for (k = 15; k >= 0; k = k - 1) c = (c[15] ^ w[k]) ? ((c << 1) ^ 16'h1021) : (c << 1);
      crc16_word = c;
    end
  endfunction

  // ---------------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------------
  // The pc. (Until the SRAM program memory, the pc had kept copies, one per
  // 16-word bank of the flip-flop program, to split its fanout into the fetch
  // muxes; the SRAM takes the next pc on its address pins instead.)
  reg [PC_W-1:0] pc;
  reg [15:0] X, Y, DL, TO;
  // ISA v1 A (slice 11): two shift registers. SRO, the output one: SHO shifts it
  // out, PULL and LDSR load it. SRI, the input one: SHI shifts it in. CMP and
  // PUSH read SRI, or SRO with their `o` flag (a host byte, a constant).
  reg [15:0] SRO, SRI;
  // ISA v1 C2 (slice 11), the Player's CRC / parity unit (next state: "CRC /
  // parity unit" below): L the CRC register, POLY the polynomial without its top
  // term, left-aligned, bs_tap the stream L follows (0 off, 1 the bits SHO
  // sends, 2 the bits SHI samples), bs_inv, and flag Z = (L == 0), a flip-flop
  // of its own. All constant 0 in the Referee, which has no such unit.
  reg [15:0] L, POLY;
  reg [1:0] bs_tap;
  reg bs_inv, Z;
  reg [7:0] RC;
  reg T, C, E;
  reg A;  // ISA v1 flag A: the last flag JUDGE (J) or TSTS (E2) could not tell
  reg wd_stall;
  // the RUN start (the check's last cycle, the check passed: registered, see "RUN check
  // decision"), declared here because logic above its definition uses it
  reg start_r;
  wire start;
  reg FX, OX, FY, OY;
  reg [1:0] EX, EY;
  // ISA v1 M tags of X / Y, loaded by TSGET (own block below): KX OLD-OK (stale,
  // not missed, valid snapshot), GX YOUNG (F = 0 and younger than M_SPAN = Q / 2
  // at the capture), NX SEEN (copied from the snapshot), VX the tags came from a
  // valid snapshot (the model's "M tags present": reset, RUN and a TSGET with no
  // valid snapshot clear it; the SEEN rule applies only when both are set).
  reg KX, GX, NX, VX, KY, GY, NY, VY;
  // ISA v1 F (slice 7): the short-level taint of X / Y: the tag's channel, its
  // short bit (the snapshot's copy, closed since) and OPEN (the level after
  // the edge is still going on: it is still its channel's latest edge).
  // Tainted at JUDGE issue = TS or (TO and AGE[TC] <= SHORT[TC]).
  reg [1:0] TCX, TCY;
  reg TSX, TOX, TSY, TOY;
  // ISA v1 T (slice 9): the NOW tag (the register was written by `tnow`: TSGET
  // e = 3, r <- NOW) and the tag's edge kind (1: fall), so that a JUDGE with
  // Y = NOW can read the LIVE stale bit of X's register (review 9 F1).
  reg NWX, NWY, TKX, TKY;
  reg [3:0] trig_m;  // TRIG's channel mask (ISA v1 E1); 0 = no trigger
  reg [1:0] trig_k;  // TRIG's edge kind: 0 rise, 1 fall, 3 any (2 arms nothing)
  reg [7:0] lost_r;
  reg out_ovf, vf_ovf, in_underrun, pin_fault, crc_fail;
  reg pc_fault;  // a taken JMP / BR / LOOP named a word at or above P (post-tag diff 3)

  // snapshot (src/snapshot.v; instantiated below)
  wire S, valid, poison, inv_v;
  wire [1:0] epoch, inv_e;
  wire [63:0] sn_rts, sn_fts;
  wire [3:0] sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f;
  wire [3:0] sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f;  // ISA v1 E2 (TSTS)
  wire [3:0] sn_rseen, sn_fseen;  // ISA v1 M: SEEN, copied with the entry
  wire [15:0] sn_r;  // ISA v1 M: the head's trigger report cycle
  wire [3:0] sn_rshb, sn_fshb, sn_open;  // ISA v1 F: the head's short bits and OPEN mask
  wire       sn_w;  // ISA v1 W (slice 8): flag W of the head, a register in src/snapshot.v
  // TWIN[ch] (image words P + 33 .. P + 36, {fall[11:6], rise[5:0]}, stored since slice 1)
  wire [23:0] twin_r = {cfg[3][5:0], cfg[2][5:0], cfg[1][5:0], cfg[0][5:0]};
  wire [23:0] twin_f = {cfg[3][11:6], cfg[2][11:6], cfg[1][11:6], cfg[0][11:6]};

  // ISA v1 F (RTL v1 slice 7; ISA-V1-DIFF 2.F "Hardware"): the short-level
  // taint's per-channel state. SHORT[ch] is image configuration (P + 37 / 38,
  // stored since slice 1: {SHORT[2k+1], SHORT[2k]}, 6 bits each). AGE[ch]
  // counts the cycles since ch's last reported edge (0 at reset, 1 in the
  // cycle after a report, saturating at 63; SHORT <= 62, so a saturated AGE is
  // never short): in a report cycle it is the length of the level that edge
  // ends. ash[ch] = AGE[ch] <= SHORT[ch]. The short bit of register (ch, e):
  // set from ash when an edge of kind e is latched (the level before it), OR'ed
  // with ash when ch's next edge (the other kind) is latched (the level after
  // it). Referee only: in the Player everything here is 0 and is removed.
  // All of it starts from registers (AGE, the configuration words) and the
  // edge pulses: nothing depends on the instruction.
  wire [ 3:0] ev_ch = et_rise | et_fall;  // channels reporting an edge this cycle
  wire [23:0] short_cfg = {cfg[5], cfg[4]};  // SHORT[ch] = short_cfg[6*ch +: 6]
  reg  [23:0] AGE;
  reg  [ 3:0] SHBR, SHBF;  // the short bits of the rise / fall registers
  wire [23:0] age_d;
  wire [ 3:0] ash, shbr_d, shbf_d;
  genvar kt;
  generate
    for (kt = 0; kt < 4; kt = kt + 1) begin : g_age
      wire [5:0] a = AGE[6*kt+:6];
      assign ash[kt] = (REFEREE != 0) && (a <= short_cfg[6*kt+:6]);
      assign age_d[6*kt+:6] = ev_ch[kt] ? 6'd1 : (&a) ? a : a + 6'd1;
      assign shbr_d[kt] = et_rise[kt] ? ash[kt] : (SHBR[kt] | (et_fall[kt] & ash[kt]));
      assign shbf_d[kt] = et_fall[kt] ? ash[kt] : (SHBF[kt] | (et_rise[kt] & ash[kt]));
    end
  endgenerate
  always @(posedge clk) {AGE, SHBR, SHBF} <= {32{rst_n && (REFEREE != 0)}} & {age_d, shbr_d, shbf_d};

  // The Player has no VERDICT FIFO, so VERDICT_OVF reads 0 there (and S is 0).
  // Bit 8, PC_FAULT, reaches the host through 'Q' e 2 (the 'Q' e 0 byte is full).
  assign status = {pc_fault, checking, running, S, crc_fail, pin_fault, in_underrun, (REFEREE != 0) && vf_ovf, out_ovf};
  assign lost = (REFEREE != 0) ? lost_r : 8'd0;

  // ---------------------------------------------------------------------------
  // Program read port (fetch) and decode
  // ---------------------------------------------------------------------------
  // The fetched word is the program memory's output (pm_q, src/pmem.v): while
  // the engine runs, the memory was given pc_d (the next pc) on the previous
  // clock edge, so pm_q is the word at pc in every running cycle (formal 12).
  // While the engine is not running the fetched word is ignored (every use
  // below is gated by `issue`, which implies running).
  reg  [PC_W-1:0] pc_d;  // next pc (0 in reset), loaded by pc and given to the program memory (computed below)
  wire [15:0] instr = pm_q;
  // the next-pc logic's view of the same word (one net since the SRAM; it was
  // a separate copy of the flip-flop fetch mux before)
  wire [15:0] instr_n = pm_q;
  wire [ 4:0] op = instr[15:11];
  wire [ 3:0] f_p = instr[F_P_HI:F_P_LO];
  wire [ 3:0] f_q = instr[F_Q_HI:F_Q_LO];
  wire        f_v = instr[F_V_HI];
  wire        f_msb = instr[F_MSB_HI];
  wire        f_raw = instr[F_RAW_HI];
  wire [ 1:0] f_push = instr[F_PUSH_HI:F_PUSH_LO];
  wire        f_hi = instr[F_HI_HI];
  wire [10:0] f_n = instr[F_N_HI:F_N_LO];
  wire [ 9:0] f_t = instr[F_T_HI:F_T_LO];
  wire        f_x16 = instr[F_X16_HI];
  wire [ 3:0] f_c = instr_n[F_C_HI:F_C_LO];  // (BR only: next-pc logic)
  wire [ 3:0] f_tm = instr[F_TM_HI:F_TM_LO];
  wire [ 7:0] f_imm = instr[F_IMM_HI:F_IMM_LO];
  wire        f_r = instr[F_R_HI];
  wire [ 1:0] f_ch = instr[F_CH_HI:F_CH_LO];
  wire [ 1:0] f_e = instr[F_E_HI:F_E_LO];
  wire [ 3:0] f_b = instr[F_B_HI:F_B_LO];
  wire        f_lv = instr[F_LV_HI];
  wire [ 1:0] f_w = instr[F_W_HI:F_W_LO];
  wire        f_o = instr[F_O_HI];
  wire [ 1:0] f_sm = instr[F_SM_HI:F_SM_LO];
  wire [ 1:0] f_tap = instr[F_TAP_HI:F_TAP_LO];
  wire [ 1:0] f_init = instr[F_INIT_HI:F_INIT_LO];
  wire        f_inv = instr[F_INV_HI];

  wire        issue = running && !(wd_stall && $signed(now - DL) < 0);
  wire        in_bit = in_sync[f_q];
  wire        timed_out = $signed(now - TO) >= 0;
  wire [PC_W-1:0] pc_last = PW[PC_W-1:0] - 1'b1;  // (PW[5:0] - 1 = 63 for 64 words)
  wire [PC_W-1:0] pc_inc = (POW2 != 0 || pc != pc_last) ? pc + 1'b1 : {PC_W{1'b0}};
  // Jump targets (post-tag diff 4, SRAM step 2). JMP / LOOP: the 9-bit
  // absolute field `a` (bits 8:0). BR: {pc[8:7], pa}, the word `pa` (bits 6:0)
  // of the BR's own 128-word page (pc9: the pc zero-extended to 9 bits, so in
  // an engine of 128 words or fewer the page is always 0, as before). Two
  // separate targets, so neither needs a mux on the opcode: the next-pc case
  // below picks one. A TAKEN jump to a target at or above the engine's size
  // (80..496 words, or a 64-word test engine) halts the engine as HALT does,
  // with the pc on the jump, and sets the sticky PC_FAULT (ISA-V1-DIFF 7,
  // post-tag diff 3, owner 2 Dec: a bad image fails loudly; the assembler
  // refuses such a target). In a 512-word engine no 9-bit target is bad: both
  // compares are constant 0 and synthesis removes the fault logic. So
  // pc < PROG_WORDS always holds. (From instr_n: only the next pc and the
  // fault use the targets.)
  wire [15:0] pc16 = {{(16 - PC_W) {1'b0}}, pc};  // (zero-extended; PC_W <= 9)
  wire [8:0] tgt_j9 = instr_n[F_A_HI:F_A_LO];  // JMP, LOOP
  wire [8:0] tgt_b9 = {pc16[8:7], instr_n[F_PA_HI:F_PA_LO]};  // BR: inside its own page
  wire        tgt_j_bad = !({1'b0, tgt_j9} < PW);
  wire        tgt_b_bad = !({1'b0, tgt_b9} < PW);
  wire [PC_W-1:0] tgt_j = tgt_j_bad ? pc : tgt_j9[PC_W-1:0];
  wire [PC_W-1:0] tgt_b = tgt_b_bad ? pc : tgt_b9[PC_W-1:0];
  wire [15:0] tval = f_x16 ? {2'b00, f_t, 4'b0000} : {6'd0, f_t};
  wire        pin_ok = (f_p != 4'd15) && owned[f_p];
  // SHO: the data bit is SRO's end bit; `sho p, crc` (Player only) sends L's top
  // bit instead and leaves SRO alone. sm = 2 (the dropped bit stuffing, C3) and
  // 3 are reserved and act as data; so does sm = 1 on the Referee.
  wire        sro_bit = f_msb ? SRO[15] : SRO[0];
  wire        sho_crc = (REFEREE == 0) && (f_sm == SM_CRC);
  wire        sho_bit = sho_crc ? (L[15] ^ bs_inv) : sro_bit;
  // the byte CMP and PUSH read: SRI's, or SRO's with `o` (ISA v1 A)
  wire [15:0] sr_src = f_o ? SRO : SRI;
  wire [ 7:0] sr_byte = f_hi ? sr_src[15:8] : sr_src[7:0];
  // the 4-bit condition (ISA v1 C1): T, C, E, S, then Z, U, A, W. Z (slice 11) is
  // the Player's "the CRC register is 0" (0 in the Referee); U, the dropped bit
  // stuffing's flag, reads 0, so !U is always taken. W (slice 8) is the head
  // snapshot's flag W. Z and W are flip-flops, so the branch mux only gains
  // inputs from registers (the fetch -> branch -> next pc loop is the chip's
  // tightest path)
  wire        br_flag = (f_c[3:1] == 3'd0) ? T : (f_c[3:1] == 3'd1) ? C : (f_c[3:1] == 3'd2) ? E :
                        (f_c[3:1] == 3'd3) ? S : (f_c[3:1] == 3'd4) ? Z : (f_c[3:1] == 3'd6) ? A : (f_c[3:1] == 3'd7) ? sn_w : 1'b0;
  // a taken jump to a missing word: PC_FAULT (enters the run control like HALT)
  wire        jump_taken = (op == OP_JMP) || ((op == OP_BR) && (br_flag ^ f_c[0])) ||
                           ((op == OP_LOOP) && (RC != 8'd0));
  wire        pc_fault_now = issue && jump_taken && ((op == OP_BR) ? tgt_b_bad : tgt_j_bad);
  // the next-pc logic's own opcode and `waitp` / `waits` event (same values as
  // op and wait_event: instr_n == instr)
  wire [ 4:0] op_n = instr_n[15:11];
  wire        wait_event_n = (op_n == OP_WAITP) ? (in_sync[instr_n[F_Q_HI:F_Q_LO]] == instr_n[F_V_HI]) : S;

  // TSGET source
  wire        ts_edge = (f_e == E_LAST) ? sn_last[f_ch] : f_e[0];
  wire [15:0] ts_val = ts_edge ? sn_fts[f_ch*16+:16] : sn_rts[f_ch*16+:16];
  wire        ts_f = (ts_edge ? sn_fstale[f_ch] : sn_rstale[f_ch]) | sn_missed[f_ch] | ~valid;
  wire        ts_o = ts_edge ? sn_ord_f[f_ch] : sn_ord_r[f_ch];
  // ISA v1 M tags (2.M): OLD-OK = stale, not missed, valid snapshot; YOUNG =
  // fresh, F = 0 and (r + 1 - value) mod 2^16 < M_SPAN = 8,192 (r = the
  // snapshot's trigger report cycle); SEEN copied; VALID = a valid snapshot.
  wire        ts_stale = ts_edge ? sn_fstale[f_ch] : sn_rstale[f_ch];
  wire        ts_k = ts_stale && !sn_missed[f_ch] && valid;
  // YOUNG is computed for all 8 timestamps of the head (rise and fall of each
  // channel) in parallel, straight from the snapshot registers; the instruction
  // only selects one bit. Why: the 16-bit subtract used to sit after fetch +
  // decode + the timestamp mux and was the slowest path on the chip (pc ->
  // fetch -> decode -> subtract -> GX, run 47622201684, +1.59 ns). Same value:
  // yg_*[ch] is (r + 1 - ts) < M_SPAN for that timestamp.
  wire [15:0] sn_r1 = sn_r + 16'd1;
  wire [ 3:0] yg_r, yg_f;
  genvar ky;
  generate
    for (ky = 0; ky < 4; ky = ky + 1) begin : g_young
      wire [15:0] age_r = sn_r1 - sn_rts[ky*16+:16];
      wire [15:0] age_f = sn_r1 - sn_fts[ky*16+:16];
      assign yg_r[ky] = (age_r[15:13] == 3'd0);
      assign yg_f[ky] = (age_f[15:13] == 3'd0);
      wire _unused_age = &{1'b0, age_r[12:0], age_f[12:0]};
    end
  endgenerate
  wire        ts_g = !ts_f && (ts_edge ? yg_f[f_ch] : yg_r[f_ch]);
  wire        ts_n = ts_edge ? sn_fseen[f_ch] : sn_rseen[f_ch];
  // ISA v1 F: the taint bits TSGET loads, for all 8 registers in parallel (the
  // instruction only selects, as for YOUNG): the head's short bit and whether
  // the level after the edge is still open (OPEN[ch] and the edge is ch's
  // latest), both with this cycle's edges applied (an edge of ch now closes
  // it, as it closes the snapshot's own copy). No valid snapshot: 0 and 0
  // (the model's tag without an edge: never tainted; F is 1 anyway).
  wire [ 3:0] op_r = sn_open & ~sn_last, op_f = sn_open & sn_last;
  wire [ 3:0] tsb_r = sn_rshb | (op_r & ev_ch & ash), tsb_f = sn_fshb | (op_f & ev_ch & ash);
  wire [ 3:0] top_r = op_r & ~ev_ch, top_f = op_f & ~ev_ch;
  wire        ts_sb = valid && (ts_edge ? tsb_f[f_ch] : tsb_r[f_ch]);
  wire        ts_op = valid && (ts_edge ? top_f[f_ch] : top_r[f_ch]);

  // TSTS (ISA v1 E2): test the head snapshot (the released head after a REL
  // that emptied the queue). level: C <- ch's level after every edge it holds,
  // A <- an edge of ch is ORD, ch is missed, or ch is a trigger edge among
  // several; trise / tfall (w = 3 reads as tfall): C <- that edge of ch is a
  // trigger edge, A <- several trigger edges, or an armed edge is ORD. No valid
  // snapshot (always in the Player): C <- 0, A <- 1.
  wire [7:0] ts_tm = {sn_tm_r, sn_tm_f};
  wire       tsts_multi = (ts_tm & (ts_tm - 8'd1)) != 8'd0;  // more than one trigger edge
  wire       tsts_c = valid && ((f_w == W_LEVEL) ? sn_level[f_ch] : (f_w == W_TRISE) ? sn_tm_r[f_ch] : sn_tm_f[f_ch]);
  wire       tsts_a = !valid || ((f_w == W_LEVEL) ?
      (sn_ord_r[f_ch] || sn_ord_f[f_ch] || sn_missed[f_ch] || (tsts_multi && (sn_tm_r[f_ch] || sn_tm_f[f_ch]))) :
      (tsts_multi || ((sn_ord_r & sn_am_r) | (sn_ord_f & sn_am_f)) != 4'd0));
  wire       tsts_now = issue && (op == OP_TSTS);

  // the instruction a wait ends on (WAITP: the pin reached its level; WAITS: a snapshot)
  wire        wait_event = (op == OP_WAITP) ? (in_bit == f_v) : S;

  // JUDGE, cycle 1 (the issue cycle): latch m = Y - X, the tags and both
  // words of bound b. Cycle 2 (the next cycle, whatever issues in it) computes
  // the verdict from these registers and does every effect of the JUDGE at
  // once: the push and its FIFO-full check, VERDICT_OVF, the stats update and
  // nothing else (header bit 10 is the poison as of the issue cycle). A JUDGE
  // in every cycle works: cycle 2 of one overlaps cycle 1 of the next.
  // ISA v1 J, `judge b, flag` (push mode 3): no push, no stats; cycle 2
  // writes C <- PASS and A <- CAN'T TELL at its end (after the instruction
  // that issues in cycle 2: the JUDGE's write wins), and the poison is not
  // applied (an order test of two timestamps). ISA v1 D: bound word 2 is
  // {n_lo[3:0], 0, is_max, width[9:0]}, n_lo signed.
  // Why: the issue cycle already holds fetch + decode + the 16:1 bounds mux;
  // the verdict compare, FIFO write and stats increment after it made the
  // slowest path on the chip (fetch -> stats / FIFO, -6.8 ns at 60 MHz).
  wire [15:0] b_hi = bnd[{f_b, 1'b0}];
  wire [15:0] b_lo = bnd[{f_b, 1'b1}];
  reg         j_v;  // cycle 2 of a JUDGE is this cycle
  reg  [15:0] j_m, j_bhi;
  reg  [14:0] j_blo;  // {b_lo[15:12], b_lo[10:0]}: n_lo's 4 fraction bits, is_max, width
  reg  [ 3:0] j_b;
  reg  [ 1:0] j_push;
  reg         j_raw, j_fx, j_fy, j_tagbad, j_ord, j_inv_tags, j_ni, j_poison;
  reg         j_one;  // ISA v1 M: m is a one-sided bound (+-M_SPAN, +-PRE_SPAN): m_rule

  // ISA v1 M, at JUDGE issue (from the tags; `j_*` latch it). One end old, the
  // other young (model_v1._m_side): same capture, neither ORD, both tags from a
  // valid snapshot; old = OLD-OK and SEEN (m = +-M_SPAN = 8,192), or, for a
  // flag JUDGE only, OLD-OK and not SEEN (pre-RUN: +-PRE_SPAN = 64); young =
  // YOUNG and SEEN. FX / FY are 0 for such a verdict, which is one-sided.
  // Otherwise the SEEN rule (review 7 F2), when both tags came from a valid
  // snapshot: a reporting JUDGE flags every end not SEEN; a flag JUDGE with
  // exactly one end not SEEN, both fresh (F = 0), neither ORD and one capture
  // keeps m exact if |m| < 64 and else answers m_rule(+-64) (2.M (O2));
  // otherwise it flags the not-SEEN ends too.
  // ISA v1 F (slice 7): a tainted tag is flagged (FX / FY, CAN'T TELL), an old
  // end seen since RUN must be untainted (the pre-RUN order path does not use
  // the taint), and so must a young end (model_v1._judge / _m_side).
  wire        tnt_x = TSX || (TOX && ash[TCX]), tnt_y = TSY || (TOY && ash[TCY]);
  wire        FXt = FX || tnt_x, FYt = FY || tnt_y;
  wire        jm_flag = (f_push == PUSH_FLAG);
  wire        jm_pre = VX && VY && !OX && !OY && (EX == EY);
  wire        jm_old_x = KX && (NX ? !tnt_x : jm_flag), jm_old_y = KY && (NY ? !tnt_y : jm_flag);
  wire        jm_pos = jm_pre && jm_old_x && GY && NY && !tnt_y;  // X old, Y young: Y - X >= span
  wire        jm_neg = jm_pre && !jm_pos && jm_old_y && GX && NX && !tnt_x;  // the mirror
  wire        jm_side = jm_pos || jm_neg;
  wire [15:0] jm_d = Y - X;
  wire        jm_big = ($signed(jm_d) >= 16'sd64) || ($signed(jm_d) <= -16'sd64);  // |m| >= PRE_SPAN
  wire        jm_rule = !jm_side && VX && VY;  // the SEEN rule applies
  wire        jm_j1 = jm_flag && (NX ^ NY) && !FXt && !FYt && !OX && !OY && (EX == EY);  // J, one end pre-RUN
  wire        jm_pre64 = jm_rule && jm_j1 && jm_big;
  wire        jm_fx = !jm_side && (FXt || (jm_rule && !jm_j1 && !NX));
  wire        jm_fy = !jm_side && (FYt || (jm_rule && !jm_j1 && !NY));
  wire [15:0] jm_span_x = NX ? 16'd8192 : 16'd64, jm_span_y = NY ? 16'd8192 : 16'd64;
  wire [15:0] jm_m = jm_pos ? jm_span_x : jm_neg ? (16'd0 - jm_span_y) :
                     jm_pre64 ? (jm_d[15] ? 16'hFFC0 : 16'd64) : jm_d;
  // ISA v1 T (slice 9), at JUDGE issue: a tag that is NOW takes the NOW path
  // instead of M and the SEEN rule (model_v1._now_side). It answers only with
  // Y = NOW (X = NOW: flagged) and X an edge from a valid snapshot, not missed
  // (fresh, or OLD-OK), not ORD, of Y's epoch, SEEN, untainted, STILL its
  // channel's latest edge (TOX: no edge of TCX latched since it, up to the end
  // of the previous cycle) and Y's NOW tag valid (FY = 0: not invalidated by an
  // epoch reuse; review 10 N1). Then X's register still holds X, and its LIVE
  // stale bit decides: stale: m = +M_SPAN; fresh: m = Y - X, refused if <= 0.
  // The answer is one-sided (the long side only: the level is still going on).
  // Refused: FX = 1, FY = 0, m = Y - X. All of it from registers.
  wire        jn_any = NWX || NWY;
  wire        jn_lst = TKX ? et_fall_stale[TCX] : et_rise_stale[TCX];  // X's register's live stale bit
`ifdef INTERVAL_TNOW_MUTANT  // negative control (formal/interval.sby path_tnow): X's level may have ended
  wire        jn_base = !NWX && NWY && VX && (!FX || KX) && !OX && (EX == EY) && NX && !tnt_x && !FY;
`else
  wire        jn_base = !NWX && NWY && VX && (!FX || KX) && !OX && (EX == EY) && NX && !tnt_x && !FY && TOX;
`endif
  wire        jn_ok = jn_base && (jn_lst || (!jm_d[15] && jm_d != 16'd0));
  wire [15:0] jn_m = (jn_ok && jn_lst) ? 16'd8192 : jm_d;
  // what JUDGE cycle 1 latches: the NOW path, or M / the SEEN rule
  wire [15:0] jx_m = jn_any ? jn_m : jm_m;
  wire        jx_fx = jn_any ? !jn_ok : jm_fx, jx_fy = jn_any ? 1'b0 : jm_fy;
  wire        jx_one = jn_any ? jn_ok : (jm_side || jm_pre64);

  // JUDGE, cycle 2
  wire [15:0] m = j_m;
  wire        j_flag = (j_push == PUSH_FLAG);
  // invalid: a flagged, order-ambiguous or mismatched tag, or (not for a flag
  // JUDGE) the poison
  wire        j_invalid = j_inv_tags || (j_poison && !j_flag);
  wire        v_pass, v_viol;
  generate
    if (REFEREE != 0) begin : g_verdict
      verdict #(
          .M_W(16), .FRAC_W(4), .N_W(20), .WD_W(10), .U_FX(2 << 4), .SHARP(1)
      ) u_verdict (
          .m(m), .n_lo({j_bhi, j_blo[14:11]}), .width(j_blo[9:0]), .is_max(j_blo[10]),
          .invalid(j_invalid), .onesided(j_one), .pass(v_pass), .violation(v_viol)
      );
    end else begin : g_no_verdict
      // Player: no verdict block. JUDGE never starts a cycle 2 here (is_judge
      // is 0), so nothing reads these.
      assign v_pass = 1'b0;
      assign v_viol = 1'b0;
      wire _unused_j = &{1'b0, j_bhi, j_blo, j_one};
    end
  endgenerate
  wire [ 1:0] vcode = v_pass ? 2'd1 : v_viol ? 2'd2 : 2'd0;
  wire [ 2:0] msat = ($signed(m) < -16'sd4) ? 3'b100 : ($signed(m) > 16'sd3) ? 3'b011 : m[2:0];
  wire        do_push = j_v && ((j_push == PUSH_ALL) || ((j_push == PUSH_NONPASS) && !v_pass));
  wire [15:0] vhdr = {vcode, j_fx, j_fy, j_tagbad, j_poison, j_ni, j_raw, j_b, j_ord, msat};

  // ---------------------------------------------------------------------------
  // FIFOs
  // ---------------------------------------------------------------------------
  reg [7:0] fin[0:3];
  reg [1:0] fin_rp, fin_wp;
  reg [2:0] fin_n;
  reg [7:0] fout[0:3];
  reg [1:0] fout_rp, fout_wp;
  reg [2:0] fout_n;
  reg [15:0] fv[0:7];
  reg [2:0] fv_rp, fv_wp;
  reg [3:0] fv_n;

  assign in_full = (fin_n == 3'd4);
  assign out_empty = (fout_n == 3'd0);
  assign out_data = fout[fout_rp];
  // Player: no VERDICT FIFO. The outputs are 0, so the FIFO's flip-flops have
  // no fanout and synthesis drops them (they could never fill anyway).
  assign vf_data = (REFEREE != 0) ? fv[fv_rp] : 16'd0;
  assign vf_count = (REFEREE != 0) ? fv_n : 4'd0;

  wire is_pull = issue && (op == OP_PULL);
  wire pull_ok = is_pull && (fin_n != 3'd0);
  wire host_in = h_in_push && !in_full;
  wire is_push = issue && (op == OP_PUSH);
  wire push_ok = is_push && (fout_n != 3'd4);
  wire host_out = h_out_pop && !out_empty;
  // JUDGE cycle 1. In the Player JUDGE does nothing at all: no cycle 2, no
  // push, no stats, no VERDICT_OVF (docs/isa-timing.md 0b, diff 17)
  wire is_judge = (REFEREE != 0) && issue && (op == OP_JUDGE);
  // JUDGE cycle 2: room is checked against the level at the start of the cycle
  // (a host pop in the same cycle frees its slot only from the next one)
  wire [3:0] vf_need = {3'd0, j_raw} + 4'd1;
  wire vf_room = (4'd8 - fv_n) >= vf_need;
  wire judge_push = do_push && vf_room;
  wire host_v = h_vf_pop && (fv_n != 4'd0);

  // ---------------------------------------------------------------------------
  // Stats (ISA v1 section 5, RTL v1 slice 10): count-only counters for all 16
  // bounds (PASS, VIOLATION, CAN'T TELL, poisoned; 16 bits, saturating; a
  // poisoned verdict counts as poisoned only, ISA v1 P), min / max of m for
  // bounds 0..3 only. Every reporting JUDGE counts (any push mode); a flag
  // JUDGE (J) does not. The host latches one bound into the 6-word shadow
  // (pass, viol, indet, min, max, poisoned; bounds 4..15 read min / max 0).
  // ---------------------------------------------------------------------------
  reg [15:0] st_pass[0:15], st_viol[0:15], st_indet[0:15], st_pois[0:15], st_min[0:3], st_max[0:3];
  reg [3:0] st_seen;
  reg [15:0] shadow[0:5];
  // Player: no stats (output 0; the counters then have no fanout and go away).
  // STATS_MINMAX = 0: min / max are never latched into the shadow (they read 0),
  // so st_min / st_max / st_seen have no fanout and go away too.
  assign stats_rdata = (REFEREE != 0 && h_stats_idx <= 3'd5) ? shadow[h_stats_idx] : 16'd0;
  wire stats_upd = j_v && !j_flag;  // JUDGE cycle 2 of a reporting JUDGE (J: not a flag JUDGE), any bound
  wire stats_mm = stats_upd && (j_b[3:2] == 2'b00);  // min / max: bounds 0..3
  // ISA v1 G: what the non-PASS pulse needs from cycle 2 (engine_sys has the pin)
  assign g_np = (REFEREE != 0) && stats_upd && !v_pass;
  assign g_viol = (REFEREE != 0) && stats_upd && v_viol;

  // ---------------------------------------------------------------------------
  // Snapshot trigger
  // ---------------------------------------------------------------------------
  wire lost_now;
  wire rel_now = issue && (op == OP_REL);
  wire tsget_now = issue && (op == OP_TSGET);
  wire tnow_now = tsget_now && (f_e == E_ANY);  // ISA v1 T: `tnow r` (r <- NOW; not a read of the snapshot)
  wire rd_now = (tsget_now && !tnow_now) || (issue && (op == OP_TSTS));  // a read of the head (RESYNC's read mark)
  wire resync_now = issue && (op == OP_RESYNC);
  wire desync_now = issue && (op == OP_DESYNC);
  // the armed edges: rise on the channels of trig_m if the kind is rise or any,
  // fall if fall or any (kind 2, `last`, arms nothing: the assembler refuses it)
  wire [3:0] trig_mr = trig_m & {4{trig_k == E_RISE || trig_k == E_ANY}};
  wire [3:0] trig_mf = trig_m & {4{trig_k == E_FALL || trig_k == E_ANY}};
  // ISA v1 K, the second term (TRIGQ): armed as TRIG's, but it triggers only
  // while channel tq_ch's synchronized level (edge_ts's s2, as WAITP sees it)
  // is tq_lv in the edge's report cycle. TRIG clears it (tq_m = 0: no term).
  reg  [3:0] tq_m;
  reg  [1:0] tq_k, tq_ch;
  reg        tq_lv;
  wire [3:0] tq_mr = tq_m & {4{tq_k == E_RISE || tq_k == E_ANY}};
  wire [3:0] tq_mf = tq_m & {4{tq_k == E_FALL || tq_k == E_ANY}};
  wire       tq_ok = (in_sync[{2'b11, tq_ch}] == tq_lv);
  wire [3:0] hit_mr = trig_mr | (tq_mr & {4{tq_ok}});  // edges that trigger now
  wire [3:0] hit_mf = trig_mf | (tq_mf & {4{tq_ok}});
  // next state, then reset and RUN as the last step (as the pc). The Player has
  // no trigger: TRIGQ does nothing there.
  wire       tq_set = (REFEREE != 0) && issue && (op == OP_TRIGQ);
  wire       tq_clr = issue && (op == OP_TRIG);
  wire [8:0] tq_d = tq_set ? {f_tm, f_e, f_ch, f_lv} : {tq_clr ? 4'd0 : tq_m, tq_k, tq_ch, tq_lv};
  always @(posedge clk) {tq_m, tq_k, tq_ch, tq_lv} <= {9{rst_n && !start}} & tq_d;

  // RUN check decision, made one cycle ahead and registered.
  // The check reads one word per cycle, chk_idx 0..CHECK_LAST (cycles
  // c+1..c+8+P+39 after the RUN strobe in c). The last word (chk_idx
  // CHECK_LAST) is the last configuration word (SHORT 1; 0 in the Player), a
  // plain register, and the image, the config and both expected CRCs are
  // constant during the check (property 6b). So in the cycle before the last
  // the final engine CRC is already known: crc_e_next followed by that word.
  // The verdict goes into start_r, and in the last cycle the RUN start (which
  // clears ~700 registers) comes straight from that flip-flop, instead of from
  // the read mux, a CRC update and a 16-bit compare. The first instruction
  // issues at c+8+P+40.
  wire [15:0] last_word = (REFEREE != 0) ? {4'd0, cfg[5]} : 16'd0;  // image word P+38
  wire [15:0] crc_e_next = crc16_word(crc_got_e, img_word);
  wire [15:0] crc_g_next = crc16_word(crc_got_g, gw_data);
  wire [15:0] crc_e_final = crc16_word(crc_e_next, last_word);  // valid at chk_idx CHECK_LAST - 1
  wire check_last = checking && (chk_idx == CHECK_LAST);
  wire claims_ok = ((claims[14:0] & ~owned) == 15'd0) && !claims[15] && g_cfg_ok;  // (ISA v1 G: and the pulse pin)
  // a host halt in the cycle before the last ends the check, so no start
  wire check_ok_ahead = checking && !h_halt && (chk_idx == CHECK_LAST - 10'd1) &&
      (crc_got_g == g_crc_exp) && (crc_e_final == crc_exp_e) && claims_ok;
  assign start = start_r;
  assign run_start = start;
  // Only the Referee's RUN clears edge_ts's `missed` (0b, diff 3). edge_ts is
  // shared: if the Player's RUN cleared it while the Referee runs, a `missed`
  // the Referee has not yet snapshotted would vanish, and a verdict built on
  // the bad timestamp could be a false PASS (0b, diff 20).
  assign et_clear_missed = (REFEREE != 0) && start;

  // The two computed CRCs, crc_got_g (global image) and crc_got_e (this
  // engine's image). They start from the CRC seed 0xFFFF at reset and when a
  // RUN is accepted, then take one word per check cycle (global words in
  // chk_idx 0..7, engine words in 8..CHECK_LAST), and otherwise hold (the host
  // reads them back at 'r' addr 0xFF; global: 0x80 + e).
  //
  // Written as ONE next-state expression per register: the update term
  // (crc_*_upd: the next CRC or the held value) is computed separately, and
  // reset and a RUN accepted force the seed through their own term, an OR of
  // crc_init into every bit (the seed is all ones). Why: in the first
  // two-engine gate-level run (hardening run 44309280727, 18 Nov 2026) the flop
  // u_sys.crc_got_e0[14] stayed X through reset. Synthesis had folded the
  // reset into the hold path as D = o21ai(q, n1, o21ai(n2, n3, q)); during
  // reset n1 = 0 and n2 = 1, so D = NOT(q AND NOT q): 1 in silicon, but X in an
  // X-propagating simulation that starts with q = X (gate-level X pessimism;
  // the chip would have worked). The written form keeps the reset term apart
  // from the term that reads the register, so the natural mapping is an OR /
  // NOR with crc_init as one input, which is 1 whatever q is. RTL cannot
  // dictate the gate structure, though: the hardening run's gate-level test
  // decides, and a flop that still stays X there gets an explicit, reviewed
  // waiver (test/README.md), never a relaxed test. The behaviour is cycle for
  // cycle the old one (formal property 14 proves it against shadow copies
  // written as the old code; the old `start` assignment of crc_e_next is
  // covered by crc_e_step, since start is the last check cycle: 7b).
  wire crc_init = !rst_n || (h_run && halted);  // reset, or a RUN accepted: seed
  wire crc_g_step = checking && (chk_idx < 10'd8);  // a global word this cycle
  wire crc_e_step = checking && (chk_idx >= 10'd8);  // an engine word this cycle
  // (* keep *): synthesis (abc) treats a kept net as a cut point, so each
  // flop's D is a function of crc_*_upd and crc_init only: upd appears once in
  // D's cone, and an X-propagating simulation then gives D = 1 during reset
  // even while upd is X (review 6, 18 Nov; about 32 nets of lost optimisation).
  (* keep *) wire [15:0] crc_g_upd = crc_g_step ? crc_g_next : crc_got_g;
  (* keep *) wire [15:0] crc_e_upd = crc_e_step ? crc_e_next : crc_got_e;
  always @(posedge clk) begin
    crc_got_g <= crc_g_upd | {16{crc_init}};
    crc_got_e <= crc_e_upd | {16{crc_init}};
  end

  // Next pc, loaded by pc and given to the program memory (pc_d is declared with the fetch port).
  // Two steps: pc_nxt, where the fetched instruction goes if it issues in this
  // cycle, then pc_d, which takes it, holds the pc, or forces 0 (reset, or the
  // start of a RUN). pc_nxt is a kept net, a cut point for synthesis (as
  // crc_*_upd above), for the same reason: in hardening run 47125009922 (3
  // December 2026) the Player's pc[6:5] and pc_sel[2:1] stayed X through reset
  // in the gate-level test, because reset was folded into next-pc logic that
  // reads the pc itself (0 in silicon after a few reset cycles, proved on the
  // netlist, but X in an X-propagating simulation). With the cut, a pc bit's D
  // is a function of four signals: its pc_nxt bit, its own value, issue and
  // pc_clr.
  reg [PC_W-1:0] pc_nxt_c;
  always @(*) begin
    pc_nxt_c = pc_inc;
    case (op_n)
      OP_HALT: pc_nxt_c = pc;
      OP_WAITP, OP_WAITS: if (!wait_event_n && !timed_out) pc_nxt_c = pc;  // keep waiting
      OP_JMP: pc_nxt_c = tgt_j;
      OP_BR: if (br_flag ^ f_c[0]) pc_nxt_c = tgt_b;
      OP_LOOP: if (RC != 8'd0) pc_nxt_c = tgt_j;
      default: ;
    endcase
  end
  (* keep *) wire [PC_W-1:0] pc_nxt = pc_nxt_c;
  (* keep *) wire pc_clr = !rst_n || start;
  always @(*) pc_d = pc_clr ? {PC_W{1'b0}} : issue ? pc_nxt : pc;

  // Flag A (ISA v1 J, E2): written by a flag JUDGE at the end of its cycle 2
  // (its write wins over a TSTS issued in that cycle) and by TSTS. One
  // next-state expression, then reset and RUN (as the pc).
  wire j_flag_wr = j_v && j_flag;  // a flag JUDGE's cycle 2: C and A are written
  wire A_d = j_flag_wr ? (!v_pass && !v_viol) : tsts_now ? tsts_a : A;
  always @(posedge clk) A <= rst_n && !start && A_d;

  // ---------------------------------------------------------------------------
  // CRC / parity unit (ISA v1 C2, slice 11; Player only)
  // ---------------------------------------------------------------------------
  // CRCP loads a byte of POLY. BSC sets the tap and inv, and can set L to zeros
  // or ones (ones: only the CRC's own bits, bit 15 down to POLY's lowest set
  // bit, so a CRC narrower than 16 bits starts right; POLY = 0, never loaded:
  // all 16, as the model). Each DATA bit b of the tapped stream (SHO data bits,
  // or SHI samples) does fb = L[15] ^ b ^ inv, L <- (L << 1) ^ (fb ? POLY : 0);
  // `sho p, crc` sends L[15] ^ inv and shifts L left (0 in), whatever the tap.
  // BSC's `st` (bit stuffing, C3: dropped) is ignored.
  // Timing: everything that can be worked out from registers is (L << 1, the
  // "ones" mask, and whether L << 1 is 0 or POLY, which is what decides the next
  // Z); the fetched instruction and the sampled pin only select. So Z needs no
  // 16-bit zero test after the fetch, and a BR reads it from a flip-flop.
  wire        is_sho = issue && (op == OP_SHO), is_shi = issue && (op == OP_SHI);
  wire        is_crcp = issue && (op == OP_CRCP), is_bsc = issue && (op == OP_BSC);
  wire        l_send = is_sho && sho_crc;
  wire        l_feed = (is_sho && !sho_crc && bs_tap == TAP_SHO) || (is_shi && bs_tap == TAP_SHI);
  wire        l_fb = L[15] ^ bs_inv ^ ((bs_tap == TAP_SHO) ? sro_bit : in_bit);
  wire [15:0] l_shl = {L[14:0], 1'b0};
  wire [15:0] l_ones = (POLY == 16'd0) ? 16'hFFFF : (POLY | (16'd0 - POLY));  // bit 15 .. POLY's lowest set bit
  wire        z_shl = (l_shl == 16'd0), z_fb = (l_shl == POLY);
  // (BSC: init 1 and the reserved 3 clear L, 2 = ones, never 0)
  wire [15:0] L_d = (l_feed || l_send) ? (l_shl ^ ((l_feed && l_fb) ? POLY : 16'd0)) :
                    (is_bsc && f_init != INIT_KEEP) ? ((f_init == INIT_ONES) ? l_ones : 16'd0) : L;
  wire        Z_d = (l_feed || l_send) ? ((l_feed && l_fb) ? z_fb : z_shl) :
                    (is_bsc && f_init != INIT_KEEP) ? (f_init != INIT_ONES) : Z;
  wire [15:0] POLY_d = !is_crcp ? POLY : f_hi ? {f_imm, POLY[7:0]} : {POLY[15:8], f_imm};
  wire [ 2:0] bs_d = is_bsc ? {f_tap, f_inv} : {bs_tap, bs_inv};
  // reset and RUN as the last step (as the pc): everything 0, so Z is 1
  always @(posedge clk) begin
    {L, POLY, bs_tap, bs_inv} <= {35{rst_n && !start && (REFEREE == 0)}} & {L_d, POLY_d, bs_d};
    Z <= (REFEREE == 0) && (Z_d || !rst_n || start);
  end

  // The M tags of X and Y (ISA v1 M): TSGET loads them; a capture that takes
  // the tag's epoch (review 9 F7) clears OLD-OK and YOUNG with F (a TSGET of
  // that register in the same cycle wins, as for F). One next-state
  // expression each, then reset and RUN as the last step (as the pc).
  wire       tg_x = tsget_now && !f_r, tg_y = tsget_now && f_r;
  wire       inv_x = inv_v && (EX == inv_e), inv_y = inv_v && (EY == inv_e);
  // (ISA v1 T: `tnow` loads OLD-OK 0, YOUNG 1, SEEN 1, VALID 1: the model's NOW tags)
  wire [3:0] ts_m = tnow_now ? 4'b0111 : {ts_k, ts_g, ts_n, valid};
  wire [3:0] mx_d = tg_x ? ts_m : {KX && !inv_x, GX && !inv_x, NX, VX};
  wire [3:0] my_d = tg_y ? ts_m : {KY && !inv_y, GY && !inv_y, NY, VY};
  // (The Player never has a valid snapshot: its M tags stay 0, so they are tied off.)
  always @(posedge clk) {KX, GX, NX, VX, KY, GY, NY, VY} <= {8{rst_n && !start && (REFEREE != 0)}} & {mx_d, my_d};
  // ISA v1 F: the taint tags. TSGET loads them; while OPEN, an edge of the tag's
  // channel closes the level (short bit |= ash; OPEN <- 0), in the load cycle too
  // (ts_sb / ts_op include it). Reset and RUN as the last step.
  wire [1:0] tcx_d = tg_x ? f_ch : TCX, tcy_d = tg_y ? f_ch : TCY;
  wire       tsx_d = tg_x ? (ts_sb && !tnow_now) : (TSX || (TOX && ev_ch[TCX] && ash[TCX]));
  wire       tox_d = tg_x ? (ts_op && !tnow_now) : (TOX && !ev_ch[TCX]);
  wire       tsy_d = tg_y ? (ts_sb && !tnow_now) : (TSY || (TOY && ev_ch[TCY] && ash[TCY]));
  wire       toy_d = tg_y ? (ts_op && !tnow_now) : (TOY && !ev_ch[TCY]);
  // ISA v1 T: the NOW tags and the tags' edge kinds (Referee only)
  wire       nwx_d = tg_x ? tnow_now : NWX, nwy_d = tg_y ? tnow_now : NWY;
  wire       tkx_d = tg_x ? ts_edge : TKX, tky_d = tg_y ? ts_edge : TKY;
  always @(posedge clk) {NWX, NWY, TKX, TKY} <= {4{rst_n && !start && (REFEREE != 0)}} & {nwx_d, nwy_d, tkx_d, tky_d};
  always @(posedge clk) {TCX, TSX, TOX, TCY, TSY, TOY} <= {8{rst_n && !start && (REFEREE != 0)}} &
                                                          {tcx_d, tsx_d, tox_d, tcy_d, tsy_d, toy_d};

  // the pc itself
  always @(posedge clk) pc <= pc_d;

  // ---------------------------------------------------------------------------
  // Program memory (src/pmem.v): one IHP SRAM macro, 512 x 16, one port with a
  // registered read. Its address is the word needed in the NEXT cycle:
  //   - a host write of a program word (halted only): that word (q is then the
  //     written word for a cycle; the host never reads in the cycle after a
  //     write, and the address is given again every halted cycle);
  //   - while running, in the last cycle of a passed RUN check (start) and in
  //     reset: pc_d, so q is the word at pc in every running cycle, from the
  //     first (pc_d is 0 while start is high and in reset);
  //   - otherwise (halted, checking): ra_d, so q is the word at ra, as the
  //     flip-flop readback port gave it (ra is still the registered address).
  // The selects are registers (running, start, and the host port's write
  // strobe); only pc_d is late, and it goes straight to the address pins.
  wire       pm_we = rst_n && h_we && halted && (h_addr < PW);
  wire       pm_fetch = running || start || !rst_n;  // (in reset: pc_d = 0)
  wire [15:0] pc_d16 = {{(16 - PC_W) {1'b0}}, pc_d};  // (zero-extended)
  // (h_addr / ra_d are 10 bits: a program word's address is < PW <= 512, so bit 9 is 0 for
  // every program word; for the other image words the memory's output is not used)
  wire [8:0] pm_addr = pm_we ? h_addr[8:0] : pm_fetch ? pc_d16[8:0] : ra_d[8:0];
`ifdef FORMAL
  wire [8:0] f_pm_raddr, f_pm_widx;
  wire [15:0] f_pm_word;
`endif
  pmem #(
      .WORDS(PROG_WORDS)
  ) u_pmem (
      .clk (clk),
      .we  (pm_we),
      .addr(pm_addr),
      .din (h_wdata),
      .q   (pm_q)
`ifdef FORMAL
      ,
      .f_raddr(f_pm_raddr),
      .f_widx (f_pm_widx),
      .f_word (f_pm_word)
`endif
  );

`ifdef FORMAL
  wire [1:0] f_snap_stage, f_snap_n;
  wire f_snap_to_q1;  // (formal/interval.sby `path`)
  wire [179:0] f_snap_q1;
  wire [3:0] f_snap_q1_open;
`endif
  generate
    if (REFEREE != 0) begin : g_snap
      snapshot #(
          .N(4), .TS_W(16)
      ) u_snap (
          .clk(clk), .rst_n(rst_n), .clear(start),
          .arm(running), .trig_mr(hit_mr), .trig_mf(hit_mf), .arm_mr(trig_mr | tq_mr), .arm_mf(trig_mf | tq_mf),
          .rel(rel_now),
          .rd(rd_now), .resync(resync_now), .desync(desync_now),
          .et_rise(et_rise), .et_fall(et_fall), .et_rise_ts(et_rise_ts), .et_fall_ts(et_fall_ts),
          .et_rise_stale(et_rise_stale), .et_fall_stale(et_fall_stale), .et_missed(et_missed),
          .et_last_fall(et_last_fall), .et_level3(et_level3), .et_rise_seen(et_rise_seen), .et_fall_seen(et_fall_seen),
          .et_rshb(SHBR), .et_fshb(SHBF), .ash(ash), .now(now), .twin_r(twin_r), .twin_f(twin_f),
          .S(S), .valid(valid), .epoch(epoch), .lost_now(lost_now), .poison(poison), .inv_v(inv_v), .inv_e(inv_e),
          .sn_rts(sn_rts), .sn_fts(sn_fts), .sn_rstale(sn_rstale), .sn_fstale(sn_fstale),
          .sn_missed(sn_missed), .sn_last(sn_last), .sn_ord_r(sn_ord_r), .sn_ord_f(sn_ord_f),
          .sn_level(sn_level), .sn_tm_r(sn_tm_r), .sn_tm_f(sn_tm_f), .sn_am_r(sn_am_r), .sn_am_f(sn_am_f),
          .sn_rseen(sn_rseen), .sn_fseen(sn_fseen), .sn_r(sn_r),
          .sn_rshb(sn_rshb), .sn_fshb(sn_fshb), .sn_open(sn_open), .sn_w(sn_w)
`ifdef FORMAL
          , .f_cap_stage(f_snap_stage), .f_tm_r(), .f_tm_f(), .f_n(f_snap_n), .f_cap_ok(), .f_to_q1(f_snap_to_q1), .f_q1(f_snap_q1), .f_hist(), .f_q1_open(f_snap_q1_open)
`endif
      );
    end else begin : g_no_snap
      // Player: no snapshot, no trigger. It behaves as a Referee whose trigger
      // never fires: S = 0 forever (WAITS can only time out, `js` is never
      // taken), and TSGET reads "no valid snapshot": value 0, F = 1, O = 0,
      // epoch 0 (docs/isa-timing.md 0b, diff 17). Always poisoned (RESYNC
      // needs S); nothing reads it, JUDGE does nothing here.
      assign S = 1'b0;
      assign valid = 1'b0;
      assign epoch = 2'd0;
      assign lost_now = 1'b0;
      assign poison = 1'b1;
      assign inv_v = 1'b0;
      assign inv_e = 2'd0;
      assign sn_rts = 64'd0;
      assign sn_fts = 64'd0;
      assign {sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f} = 24'd0;
      assign {sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f} = 20'd0;
      assign {sn_rseen, sn_fseen, sn_r} = 24'd0;
      assign {sn_rshb, sn_fshb, sn_open} = 12'd0;
      assign sn_w = 1'b0;
`ifdef FORMAL
      assign f_snap_stage = 2'd0;
      assign f_snap_n = 2'd0;
      assign f_snap_to_q1 = 1'b0;
      assign f_snap_q1 = 180'd0;
      assign f_snap_q1_open = 4'd0;
`endif
      // edge_ts's timestamps reach the Player's ports but go nowhere
      wire _unused_et = &{1'b0, twin_r, twin_f, et_rise, et_fall, et_rise_ts, et_fall_ts, et_rise_stale, et_fall_stale,
                          et_missed, et_last_fall, et_level3, et_rise_seen, et_fall_seen, trig_mr, trig_mf, hit_mr, hit_mf, tq_mr, tq_mf,
                          rel_now, rd_now, resync_now, desync_now};
    end
  endgenerate

  integer i;

  always @(posedge clk) begin
    if (!rst_n) begin
`ifdef ENGINE_FORMAL_START_RUNNING
      crc_exp_e <= 16'hFFFF;  // = crc_got_e: as after a passed check (formal only)
      // Formal reachability tasks only (formal/engine.sby `cover`, `tie_timeout`):
      // come out of reset in exactly the state a successful RUN leaves
      // (f_post_run below, which `prove` checks against the real RUN path),
      // instead of spending ~106 cycles in a RUN check with an arbitrary image.
      // The unbounded `prove` task does not use this.
      st <= ST_RUN;
`else
      st <= ST_HALTED;
`endif
      chk_idx <= 10'd0;
`ifndef ENGINE_FORMAL_START_RUNNING
      crc_exp_e <= 16'd0;
`endif
      // (crc_got_g / crc_got_e: their own block below)
      crc_fail <= 1'b0;
      start_r <= 1'b0;
      {X, Y, SRO, SRI, DL, TO} <= 96'd0;
      RC <= 8'd0;
      {T, C, E, wd_stall} <= 4'd0;
      {FX, OX, FY, OY} <= 4'b1010;  // review 9 F2: no timestamp loaded yet (F = 1)
      EX <= 2'd0;
      EY <= 2'd0;
      trig_m <= 4'd0;
      trig_k <= 2'd0;
      lost_r <= 8'd0;
      {out_ovf, vf_ovf, in_underrun, pin_fault, pc_fault} <= 5'd0;
      out_val <= {15{1'b1}};
      {fin_rp, fin_wp, fout_rp, fout_wp} <= 8'd0;
      fin_n <= 3'd0;
      fout_n <= 3'd0;
      fv_rp <= 3'd0;
      fv_wp <= 3'd0;
      fv_n <= 4'd0;
      j_v <= 1'b0;
      {j_m, j_bhi} <= 32'd0;
      j_blo <= 15'd0;
      j_b <= 4'd0;
      j_push <= 2'd0;
      {j_raw, j_fx, j_fy, j_tagbad, j_ord, j_inv_tags, j_ni, j_poison} <= 8'd0;
      j_one <= 1'b0;
      st_seen <= 4'd0;
      for (i = 0; i < 16; i = i + 1) begin
        st_pass[i] <= 16'd0;
        st_viol[i] <= 16'd0;
        st_indet[i] <= 16'd0;
        st_pois[i] <= 16'd0;
      end
      for (i = 0; i < 4; i = i + 1) begin
        st_min[i] <= 16'd0;
        st_max[i] <= 16'd0;
      end
      for (i = 0; i < 6; i = i + 1) shadow[i] <= 16'd0;
    end else begin
      // ---- host: expected CRC, run, halt ---------------------------------
      // the expected CRC is part of what the RUN check verifies: written only
      // while halted, so it can't change between RUN and the check's verdict
      if (h_crc_we && halted) crc_exp_e <= h_crc;
      if (h_run && halted) begin  // (the CRCs restart from 0xFFFF: crc_init below)
        st <= ST_CHECK;
        chk_idx <= 10'd0;
      end
      start_r <= check_ok_ahead;
      if (checking) begin  // (the CRC updates: crc_g_step / crc_e_step below)
        chk_idx <= chk_idx + 10'd1;
        if (check_last && !start_r) begin
          st <= ST_HALTED;
          crc_fail <= 1'b1;
        end
        if (h_halt) st <= ST_HALTED;
      end

      // ---- execute ---------------------------------------------------------
      // (the pc and its copies load pc_d, computed above)
      if (issue) begin
        wd_stall <= 1'b0;
        case (op)
          OP_HALT: begin
            st <= ST_HALTED;
            for (i = 0; i < 8; i = i + 1) if (od_mode[i]) out_val[i] <= 1'b1;
          end
          OP_SET: if (pin_ok) out_val[f_p] <= f_v; else pin_fault <= 1'b1;
          OP_SHO: begin
            if (!sho_crc) SRO <= f_msb ? {SRO[14:0], 1'b1} : {1'b1, SRO[15:1]};  // (refill with 1; crc: L shifts, above)
            if (pin_ok) out_val[f_p] <= sho_bit; else pin_fault <= 1'b1;
          end
          OP_SHI: begin
            C <= in_bit;
            SRI <= f_msb ? {SRI[14:0], in_bit} : {in_bit, SRI[15:1]};
          end
          OP_TSTP: C <= in_bit;
          OP_MARK: DL <= now;
          OP_TMO: TO <= DL + tval;
          OP_TMON: TO <= now + tval;
          OP_WAITD: begin
            DL <= DL + {5'd0, f_n};
            wd_stall <= 1'b1;
          end
          OP_WAITP, OP_WAITS: begin
`ifdef ENGINE_MUTANT_TIMEOUT_WINS
            // Negative control for formal/engine.sby: the timeout wins a tie.
            // The tie property must FAIL when this is defined.
            if (timed_out) T <= 1'b1;
            else if (wait_event) T <= 1'b0;
`else
            if (wait_event) T <= 1'b0;
            else if (timed_out) T <= 1'b1;
`endif
            // neither: keep waiting (pc_d holds the pc)
          end
          OP_LOOP: if (RC != 8'd0 && !tgt_j_bad) RC <= RC - 8'd1;  // (a bad target: PC_FAULT below)
          OP_LDRC: RC <= f_imm;
          OP_LDSR: if (f_hi) SRO[15:8] <= f_imm; else SRO[7:0] <= f_imm;
          OP_CMP: C <= (sr_byte == f_imm);  // (SRI, or SRO with `o`)
          OP_PULL:
          if (pull_ok) begin
            if (f_hi) SRO[15:8] <= fin[fin_rp]; else SRO[7:0] <= fin[fin_rp];
            E <= 1'b0;
          end else begin
            E <= 1'b1;
            in_underrun <= 1'b1;
          end
          OP_PUSH: if (!push_ok) out_ovf <= 1'b1;
          OP_TRIG:  // Player: no trigger, TRIG does nothing
          if (REFEREE != 0) begin
            trig_m <= f_tm;  // ISA v1 E1: a channel mask and rise / fall / any
            trig_k <= f_e;
          end
          OP_TSGET:  // (Player: ts_val = 0, ts_f = 1, ts_o = 0, epoch = 0; see g_no_snap)
          if (f_r) begin  // (ISA v1 T: `tnow` writes NOW: F = 0, O = 0, this epoch; both engines)
            Y <= tnow_now ? now : ts_val; FY <= !tnow_now && ts_f; OY <= !tnow_now && ts_o; EY <= epoch;
          end else begin
            X <= tnow_now ? now : ts_val; FX <= !tnow_now && ts_f; OX <= !tnow_now && ts_o; EX <= epoch;
          end
          OP_TSTS: C <= tsts_c;  // (A: A_d above)
          default: ;  // NOP, JMP, BR (pc_d), REL / RESYNC / DESYNC (u_snap), TRIGQ (tq_*), CRCP / BSC (the CRC unit), JUDGE (below), reserved opcodes
        endcase
      end
      // ---- PC_FAULT: a taken jump to a missing word halts as HALT does ---------
      if (pc_fault_now) begin
        st <= ST_HALTED;
        pc_fault <= 1'b1;
        for (i = 0; i < 8; i = i + 1) if (od_mode[i]) out_val[i] <= 1'b1;
      end
      // ---- epoch reuse (review 9 F7, P-E1): a capture that takes epoch e
      //      invalidates the X / Y tags of epoch e (a TSGET in the same cycle
      //      loads the head's epoch, which is never e: it wins)
      if (inv_v && EX == inv_e && !(tsget_now && !f_r)) FX <= 1'b1;
      if (inv_v && EY == inv_e && !(tsget_now && f_r)) FY <= 1'b1;

      // ---- JUDGE cycle 1: latch its inputs ---------------------------------------
      j_v <= is_judge;
      if (is_judge) begin
        j_m <= jx_m;  // Y - X, or a one-sided span (ISA v1 M), or the NOW path's m (T)
        j_bhi <= b_hi;
        j_blo <= {b_lo[15:12], b_lo[10:0]};
        j_b <= f_b;
        j_push <= f_push;
        j_raw <= f_raw;
        j_fx <= jx_fx;
        j_fy <= jx_fy;
        j_tagbad <= (EX != EY);
        j_ord <= OX | OY;
        j_inv_tags <= jx_fx | jx_fy | OX | OY | (EX != EY);  // (+ the poison, ISA v1 P, unless a flag JUDGE: j_invalid)
        j_one <= jx_one;
        j_ni <= ni;
        j_poison <= poison;
      end

      // ---- JUDGE cycle 2: push (below), VERDICT_OVF, stats; a flag JUDGE writes C
      //      (and A, above) after this cycle's instruction: its write wins
      if (j_flag_wr) C <= v_pass;
      if (do_push && !vf_room) vf_ovf <= 1'b1;
      if (stats_upd) begin
        if (j_poison) st_pois[j_b] <= (&st_pois[j_b]) ? st_pois[j_b] : st_pois[j_b] + 16'd1;
        else if (v_pass) st_pass[j_b] <= (&st_pass[j_b]) ? st_pass[j_b] : st_pass[j_b] + 16'd1;
        else if (v_viol) st_viol[j_b] <= (&st_viol[j_b]) ? st_viol[j_b] : st_viol[j_b] + 16'd1;
        else st_indet[j_b] <= (&st_indet[j_b]) ? st_indet[j_b] : st_indet[j_b] + 16'd1;
      end
      if (stats_mm && STATS_MINMAX != 0 && !j_invalid && !j_one) begin  // (ISA v1 M: a one-sided m is no measurement)
        if (!st_seen[j_b[1:0]] || $signed(m) < $signed(st_min[j_b[1:0]])) st_min[j_b[1:0]] <= m;
        if (!st_seen[j_b[1:0]] || $signed(m) > $signed(st_max[j_b[1:0]])) st_max[j_b[1:0]] <= m;
        st_seen[j_b[1:0]] <= 1'b1;
      end
      if (h_stats_latch) begin
        shadow[0] <= st_pass[h_stats_slot];
        shadow[1] <= st_viol[h_stats_slot];
        shadow[2] <= st_indet[h_stats_slot];
        shadow[5] <= st_pois[h_stats_slot];
        if (STATS_MINMAX != 0) begin  // (bounds 4..15: min / max read 0)
          shadow[3] <= (h_stats_slot[3:2] == 2'b00) ? st_min[h_stats_slot[1:0]] : 16'd0;
          shadow[4] <= (h_stats_slot[3:2] == 2'b00) ? st_max[h_stats_slot[1:0]] : 16'd0;
        end
      end
      if (h_stats_clear) begin
        st_pass[h_stats_slot] <= 16'd0;
        st_viol[h_stats_slot] <= 16'd0;
        st_indet[h_stats_slot] <= 16'd0;
        st_pois[h_stats_slot] <= 16'd0;
        if (h_stats_slot[3:2] == 2'b00) begin
          st_min[h_stats_slot[1:0]] <= 16'd0;
          st_max[h_stats_slot[1:0]] <= 16'd0;
          st_seen[h_stats_slot[1:0]] <= 1'b0;
        end
      end

      // ---- FIFOs ---------------------------------------------------------------
      if (host_in) begin
        fin[fin_wp] <= h_in_data;
        fin_wp <= fin_wp + 2'd1;
      end
      if (pull_ok) fin_rp <= fin_rp + 2'd1;
      fin_n <= fin_n + {2'd0, host_in} - {2'd0, pull_ok};

      if (push_ok) begin
        fout[fout_wp] <= sr_byte;
        fout_wp <= fout_wp + 2'd1;
      end
      if (host_out) fout_rp <= fout_rp + 2'd1;
      fout_n <= fout_n + {2'd0, push_ok} - {2'd0, host_out};

      if (judge_push) begin
        fv[fv_wp] <= vhdr;
        if (j_raw) fv[fv_wp+3'd1] <= m;
        fv_wp <= fv_wp + vf_need[2:0];
      end
      if (host_v) fv_rp <= fv_rp + 3'd1;
      fv_n <= fv_n + (judge_push ? vf_need : 4'd0) - {3'd0, host_v};

      // ---- lost triggers (the snapshot itself is in src/snapshot.v) ---------------
      if (lost_now) lost_r <= (&lost_r) ? lost_r : lost_r + 8'd1;

      // ---- host clears win over same-cycle sets ----------------------------------
      if (h_status_clear) {out_ovf, vf_ovf, in_underrun, pin_fault, crc_fail} <= 5'd0;
      if (h_lost_clear) lost_r <= 8'd0;
      if (h_fault_clear) pc_fault <= 1'b0;

      // ---- host halt ------------------------------------------------------------
      if (h_halt && running) begin
        st <= ST_HALTED;
        for (i = 0; i < 8; i = i + 1) if (od_mode[i]) out_val[i] <= 1'b1;
      end

      // ---- RUN starts (highest priority) ----------------------------------------
      if (start) begin
        st <= ST_RUN;
        // post-tag diff 6 (owner, 19 Dec): a passed RUN check releases every open-drain pin, as
        // HALT does. A level kept from before a config change (a push-pull pin left low, now
        // open-drain) must not hold a line low that the new program never touches. With the
        // config unchanged nothing changes: HALT already released them.
        for (i = 0; i < 8; i = i + 1) if (od_mode[i]) out_val[i] <= 1'b1;
        // (crc_got_e takes crc_e_next in this cycle too: start is the last check cycle)
        {X, Y, SRO, SRI} <= 64'd0;  // (pc: pc_d = 0; the CRC unit: its own block)
        RC <= 8'd0;
        DL <= now + 16'd1;
        TO <= now + 16'd1;
        {T, C, E, wd_stall} <= 4'd0;
        {FX, OX, FY, OY} <= 4'b1010;  // review 9 F2
        EX <= 2'd0;
        EY <= 2'd0;
        trig_m <= 4'd0;
        trig_k <= 2'd0;
        {out_ovf, vf_ovf, in_underrun, pin_fault, crc_fail, pc_fault} <= 6'd0;
        // the queue, epoch, valid, S and the poison are reset inside u_snap (clear = start)
      end
    end
  end

`ifdef FORMAL
  // ISA v1 T2 ghosts: an edge of the tag's channel was reported since the tag was loaded
  // (in the load cycle itself included: TSGET's OPEN already excludes it)
  reg f_xo, f_yo;
  always @(posedge clk) begin
    f_xo <= (!rst_n || start) || (tg_x ? ev_ch[f_ch] : (f_xo || ev_ch[TCX]));
    f_yo <= (!rst_n || start) || (tg_y ? ev_ch[f_ch] : (f_yo || ev_ch[TCY]));
  end
`endif
  wire _unused = &{1'b0, f_n[10:0], b_lo[11], h_addr[9], ra_d[9], pc16[15:9], pc16[6:0], pc_d16[15:9],
                   rb_boff[9:5], rb_coff[9:3], wr_boff[9:5], wr_coff[9:3]};

`ifdef FORMAL
  // ===========================================================================
  // Engine properties (docs/isa-timing.md section 9), proved by formal/engine.sby
  // with every input free and an arbitrary program, bounds and pin config.
  // They are written here, not in the harness, because they need the decode
  // and the registers. Nothing below is synthesized.
  // ===========================================================================
  reg [2:0] f_cyc;  // clock edges since reset ended (saturating): guards $past
  always @(posedge clk) f_cyc <= !rst_n ? 3'd0 : (&f_cyc ? f_cyc : f_cyc + 3'd1);
  wire f_ok = rst_n && f_cyc != 3'd0;  // this cycle and the last were out of reset

  // The state a successful RUN leaves, in the cycle of the first issue
  // (docs/isa-timing.md 0b, diff 2): running at pc 0; X, Y, SRO, SRI, RC, flags,
  // trigger, sticky bits 0; tags F = 1 (review 9 F2); DL = TO = NOW; no
  // snapshot, epoch 0, no capture pending, an empty queue, poisoned; both CRCs matched; every claimed pin owned in a driving
  // mode. (LOST, stats, FIFO contents and pin values are kept from before the
  // RUN, so their reset values are one valid case of "before".)
  wire f_post_run = running && pc == {PC_W{1'b0}} && f_pm_raddr == 9'd0 && X == 16'd0 && Y == 16'd0 && {SRO, SRI} == 32'd0 && RC == 8'd0 &&
      {L, POLY, bs_tap, bs_inv} == 35'd0 && Z == (REFEREE == 0) &&
      DL == now && TO == now && {T, C, E, A, wd_stall} == 5'd0 && {FX, OX, FY, OY} == 4'b1010 &&
      EX == 2'd0 && EY == 2'd0 && trig_m == 4'd0 && trig_k == 2'd0 && {tq_m, tq_k, tq_ch, tq_lv} == 9'd0 &&
      {out_ovf, vf_ovf, in_underrun, pin_fault, crc_fail, pc_fault} == 6'd0 &&
      !S && !valid && epoch == 2'd0 && f_snap_stage == 2'd0 && f_snap_n == 2'd0 && poison &&
      sn_rts == 64'd0 && sn_fts == 64'd0 &&
      {sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f} == 24'd0 &&
      crc_got_g == g_crc_exp && crc_got_e == crc_exp_e && claims_ok &&
      !j_v && !start_r;  // no JUDGE in flight, no second start

  wire f_wait = (op == OP_WAITD) || (op == OP_WAITP) || (op == OP_WAITS);
  wire f_halting_now = (issue && op == OP_HALT) || pc_fault_now || (h_halt && running);
  // the pc a non-waiting instruction hands over to, written from the spec
  // (post-tag diff 4), not from the target nets above: JMP / LOOP go to
  // instr[8:0], a BR to {pc[8:7], instr[6:0]} (its own page); straight-line
  // code goes to pc + 1, and from the last word to 0; a taken jump at or above
  // P faults (1b, below)
  wire [ 9:0] f_pc10 = pc;  // (zero-extended)
  wire [ 9:0] f_tgt = (op == OP_BR) ? {1'b0, f_pc10[8:7], instr[6:0]} : {1'b0, instr[8:0]};
  wire [ 9:0] f_seq10 = (pc == PROG_WORDS - 1) ? 10'd0 : f_pc10 + 10'd1;
  wire        f_jump = (op == OP_JMP) || (op == OP_BR && (br_flag ^ f_c[0])) || (op == OP_LOOP && RC != 8'd0);
  wire [ 9:0] f_next = f_jump ? f_tgt : f_seq10;
  wire f_set = issue && (op == OP_SET || op == OP_SHO);
  wire [ 7:0] f_src_byte = instr[9] ? (instr[8] ? SRO[15:8] : SRO[7:0]) : (instr[8] ? SRI[15:8] : SRI[7:0]);
  assign f_drive = (f_set && pin_ok) ? (15'd1 << f_p) : 15'd0;
  assign f_halting = f_halting_now;

  localparam integer F_CPIN = (REFEREE != 0) ? 0 : 4;  // a pin this engine owns in the fast start
  (* anyconst *) reg [9:0] f_widx;  // any image word
  assign f_pm_widx = f_widx[8:0];  // the program memory's view of it (f_widx < PROG_WORDS <= 512 when used)
  (* anyconst *) reg [2:0] f_cidx;  // any configuration word (0..5)
  wire [9:0] f_boff = f_widx - PW;  // its bound-table index, if it is a bound word
  (* anyconst *) reg [3:0] f_pin;  // any output pin
  integer f_i;
  (* anyconst *) reg [3:0] f_slot;  // any stats slot (16 since slice 10)

  // the push a JUDGE asked for, from its issue-cycle fields (2 cycles ago) and
  // its verdict (cycle 2, last cycle); used at the cycle after its cycle 2
  reg  [1:0] f_push_1, f_push_2;
  reg        f_raw_1, f_raw_2, f_pass_1;
  always @(posedge clk) begin
    {f_push_1, f_raw_1} <= {f_push, f_raw};
    {f_push_2, f_raw_2} <= {f_push_1, f_raw_1};
    f_pass_1 <= v_pass;
  end
  // property 14: the CRC registers in their form before 18 Nov (nested ifs in
  // the main register block: reset, RUN accepted, one word per check cycle,
  // and the RUN start's own update of crc_got_e)
  reg [15:0] f_crc_g, f_crc_e;
  always @(posedge clk) begin
    if (!rst_n) begin
      f_crc_g <= 16'hFFFF;
      f_crc_e <= 16'hFFFF;
    end else begin
      if (h_run && halted) begin
        f_crc_g <= 16'hFFFF;
        f_crc_e <= 16'hFFFF;
      end
      if (checking) begin
        if (chk_idx < 10'd8) f_crc_g <= crc16_word(f_crc_g, gw_data);
        else f_crc_e <= crc16_word(f_crc_e, img_word);
      end
      if (start) f_crc_e <= crc16_word(f_crc_e, img_word);
    end
  end

  // P-E1 (review 9 F7): ghost capture index since the RUN (8 bits), the head's,
  // and the index of the snapshot each tag was read from
  reg  [7:0] f_cnt, f_ix, f_iy;
  wire [7:0] f_hidx = f_cnt - {7'd0, f_snap_n == 2'd2};
  always @(posedge clk) begin
    if (!rst_n || start) f_cnt <= 8'd0;
    else if (inv_v) f_cnt <= f_cnt + 8'd1;
    if (tsget_now && !f_r) f_ix <= f_hidx;
    if (tsget_now && f_r) f_iy <= f_hidx;
  end

  wire       f_want = (f_push_2 == PUSH_ALL) || ((f_push_2 == PUSH_NONPASS) && !f_pass_1);
  wire [3:0] f_need = 4'd1 + {3'd0, f_raw_2};

  always @(posedge clk) begin
    if (f_ok) begin
      // -- 1. every non-waiting instruction issues in 1 cycle: the next one
      //       issues in the very next cycle, at the right pc
      if ($past(issue) && !$past(f_wait) && $past(op) != OP_HALT && !$past(h_halt) && !$past(pc_fault_now)) begin
        assert (issue);
        assert (f_pc10 == $past(f_next));
      end
      // the program only runs while running
      if (issue) assert (running);
      // -- 1b. post-tag diff 3: a taken JMP / BR / LOOP whose target is at or
      //        above P halts with the pc on the jump and sets PC_FAULT; nothing
      //        else sets it; the host's 'Q' e 2 or a RUN clears it
      if ($past(issue) && $past(f_jump) && $past(f_tgt) >= PW) begin
        assert (!running && pc == $past(pc) && RC == $past(RC));
        if (!$past(h_fault_clear)) assert (pc_fault);
      end
      if (pc_fault && !$past(pc_fault)) assert ($past(pc_fault_now));
      if (!pc_fault && $past(pc_fault)) assert ($past(h_fault_clear) || $past(start));

      // -- 2. WAITD issued at t: DL <- DL + n and the next instruction issues
      //       at max(t + 1, DL): at t + 1 if DL is already due, else exactly
      //       in the cycle where NOW == DL
      if ($past(issue) && $past(op) == OP_WAITD) begin
        assert (DL == $past(DL) + {5'd0, $past(f_n)});
        if (running) assert (issue == ($signed(now - DL) >= 0));
      end
      if ($past(running && wd_stall && !issue) && running) assert (issue == (now == DL));

      // -- 3. DL is written only by MARK / WAITD, TO only by TMO / TMON
      //       (and both by a RUN starting: DL = TO = NOW of the first issue)
      if (DL != $past(DL)) assert ($past(start) || ($past(issue) && ($past(op) == OP_MARK || $past(op) == OP_WAITD)));
      if (TO != $past(TO)) assert ($past(start) || ($past(issue) && ($past(op) == OP_TMO || $past(op) == OP_TMON)));
      if ($past(start)) assert (DL == now && TO == now);

      // -- 4. a wait's event wins a tie with its timeout (T <- 0, pc moves on);
      //       the timeout alone gives T <- 1
      if ($past(issue) && $past(op) == OP_WAITP && $past(in_bit) == $past(f_v)) assert (!T && pc == $past(pc_inc));
      if ($past(issue) && $past(op) == OP_WAITS && $past(S)) assert (!T && pc == $past(pc_inc));
      if ($past(issue) && $past(op) == OP_WAITP && $past(in_bit) != $past(f_v) && $past(timed_out)) assert (T);
      if ($past(issue) && $past(op) == OP_WAITS && !$past(S) && $past(timed_out)) assert (T);

      // -- A (slice 11). SRO changes only by a data SHO, PULL, LDSR, SRI only by
      //       SHI (or a RUN starting); CMP and PUSH take the byte of the register
      //       their `o` flag names (instr[9]: 0 SRI, 1 SRO; instr[8]: the high byte)
      if (SRO != $past(SRO))
        assert ($past(start) || ($past(issue) && ($past(op) == OP_SHO || $past(op) == OP_PULL || $past(op) == OP_LDSR)));
      if (SRI != $past(SRI)) assert ($past(start) || ($past(issue) && $past(op) == OP_SHI));
      if ($past(issue && op == OP_CMP && !start && !j_flag_wr)) assert (C == ($past(f_src_byte) == $past(instr[7:0])));
      if ($past(push_ok)) assert (fout[$past(fout_wp)] == $past(f_src_byte));
      // -- C2 (slice 11). Z is exactly "L == 0" (the flip-flop a BR reads), and L
      //       follows the spec's one-bit step; the Referee has no unit (all 0)
      if (REFEREE == 0) begin
        assert (Z == (L == 16'd0));
        if ($past(issue && op == OP_SHO && instr[6:5] != 2'd1 && bs_tap == 2'd1 && !start))
          assert (L == ($past({L[14:0], 1'b0}) ^ ($past(L[15] ^ bs_inv ^ (instr[4] ? SRO[15] : SRO[0])) ? $past(POLY) : 16'd0)));
        if ($past(issue && op == OP_SHI && bs_tap == 2'd2 && !start))
          assert (L == ($past({L[14:0], 1'b0}) ^ ($past(L[15] ^ bs_inv ^ in_bit) ? $past(POLY) : 16'd0)));
        if ($past(issue && op == OP_SHO && instr[6:5] == 2'd1 && !start)) assert (L == $past({L[14:0], 1'b0}) && SRO == $past(SRO));
        if (L != $past(L)) assert ($past(start) || ($past(issue) && ($past(op) == OP_SHO || $past(op) == OP_SHI || $past(op) == OP_BSC)));
        if (POLY != $past(POLY)) assert ($past(start) || ($past(issue) && $past(op) == OP_CRCP));
      end else assert ({L, POLY, bs_tap, bs_inv, Z} == 36'd0);
      //       The rest of A and C2, from the spec's text and the raw instruction bits:
      //       the next value of each register, the bit on the pin, what must stand
      //       still, and what a BR reads
      if ($past(issue && !start && !f_halting_now)) begin
        if ($past(op) == OP_BSC && REFEREE == 0) begin
          assert (bs_tap == $past(instr[1:0]) && bs_inv == $past(instr[6]) && POLY == $past(POLY));
          if ($past(instr[3:2]) == 2'd0) assert (L == $past(L));             // keep
          if ($past(instr[3:2]) == 2'd1) assert (L == 16'd0 && Z);           // zeros
          if ($past(instr[3:2]) == 2'd2 && $past(POLY) != 16'd0)             // ones: from POLY's lowest set bit up
            for (f_i = 0; f_i < 16; f_i = f_i + 1) assert (L[f_i] == |(($past(POLY) << (15 - f_i)) & 16'hFFFF));
        end
        if ($past(op) == OP_CRCP && REFEREE == 0)
          assert (L == $past(L) && POLY == ($past(instr[8]) ? {$past(instr[7:0]), $past(POLY[7:0])}
                                                             : {$past(POLY[15:8]), $past(instr[7:0])}));
        if ($past(op) == OP_SHO) begin
          assert (SRI == $past(SRI));
          if (REFEREE == 0 && $past(instr[6:5]) == 2'd1) begin               // sho p, crc
            if ($past(pin_ok)) assert (out_val[$past(instr[3:0])] == ($past(L[15]) ^ $past(bs_inv)));
          end else begin                                                     // a data bit, refilled with 1
            if ($past(pin_ok)) assert (out_val[$past(instr[3:0])] == ($past(instr[4]) ? $past(SRO[15]) : $past(SRO[0])));
            assert (SRO == ($past(instr[4]) ? {$past(SRO[14:0]), 1'b1} : {1'b1, $past(SRO[15:1])}));
            if ($past(bs_tap) != 2'd1) assert (L == $past(L));
          end
        end
        if ($past(op) == OP_SHI) begin
          assert (SRO == $past(SRO));
          assert (SRI == ($past(instr[4]) ? {$past(SRI[14:0]), $past(in_bit)} : {$past(in_bit), $past(SRI[15:1])}));
          if ($past(bs_tap) != 2'd2) assert (L == $past(L));
        end
        if ($past(op) == OP_LDSR)
          assert (SRO == ($past(instr[8]) ? {$past(instr[7:0]), $past(SRO[7:0])} : {$past(SRO[15:8]), $past(instr[7:0])}));
        if ($past(op) == OP_PULL && $past(fin_n) == 0) assert (SRO == $past(SRO) && E);
      end
      if (issue && op == OP_BR) begin                                        // codes 8, 9: Z, !Z; 10, 11: U, !U
        if (instr[10:8] == 3'd4) assert (br_flag == (REFEREE == 0 && L == 16'd0));
        if (instr[10:8] == 3'd5) assert (!br_flag);
      end

      // -- 5. an output value changes only one cycle after a SET / SHO to an
      //       owned pin, or when a halt or a RUN start releases an open-drain pin
      if (f_pin != 4'd15 && out_val[f_pin] != $past(out_val[f_pin]))
        assert ($past(f_drive[f_pin]) ||
                (($past(f_halting_now) || $past(start)) && f_pin < 4'd8 && $past(od_mode[f_pin[2:0]]) && out_val[f_pin]));
      // -- 10. HALT releases open-drain pins
      if ($past(f_halting_now) && f_pin < 4'd8 && $past(od_mode[f_pin[2:0]])) assert (out_val[f_pin]);
      // -- 10b. so does a RUN start (post-tag diff 6)
      if ($past(start) && f_pin < 4'd8 && $past(od_mode[f_pin[2:0]])) assert (out_val[f_pin]);

      // -- 6. image writes only while halted
      if (f_widx < PROG_WORDS && f_pm_word != $past(f_pm_word))
        assert ($past(h_we && halted && h_addr == f_widx));
      if (REFEREE != 0 && f_widx >= PW && f_widx < BND_END && bnd[f_boff[4:0]] != $past(bnd[f_boff[4:0]]))
        assert ($past(h_we && halted && h_addr == f_widx));
      if (claims != $past(claims)) assert ($past(h_we && halted && h_addr == CLAIMS_ADDR));
      if (REFEREE != 0 && f_cidx < 3'd6 && cfg[f_cidx] != $past(cfg[f_cidx]))
        assert ($past(h_we && halted && h_addr == CFG_ADDR + {5'd0, f_cidx}));
      if (crc_exp_e != $past(crc_exp_e)) assert ($past(h_crc_we && halted));
      // -- 6b. from RUN until the engine runs or the check fails (and while it
      //        runs), the image and the expected CRC are constant: the image
      //        that runs is exactly the image whose CRC the check verified
      if (!$past(halted)) begin
        if (f_widx < PROG_WORDS) assert (f_pm_word == $past(f_pm_word));
        if (REFEREE != 0) assert (bnd[f_widx[4:0]] == $past(bnd[f_widx[4:0]]));
        if (REFEREE != 0 && f_cidx < 3'd6) assert (cfg[f_cidx] == $past(cfg[f_cidx]));
        assert (claims == $past(claims));
        assert (crc_exp_e == $past(crc_exp_e));
      end

      // -- 7. no issue unless the RUN check passed: running is entered only
      //       from a check whose two CRCs and pin-claim check all passed
      if (running && !$past(running)) begin
        assert ($past(start));
        assert ($past(checking && chk_idx == CHECK_LAST));
        assert ($past(crc_got_g) == $past(g_crc_exp) && $past(crc_e_next) == $past(crc_exp_e) && $past(claims_ok));
      end

      // -- 7b. the registered RUN start says exactly what the check computes in
      //        its last cycle: start_r is 1 iff this is the last check cycle and
      //        both CRCs and the pin claims are good (decided a cycle ahead)
      assert (start_r == (check_last && crc_got_g == g_crc_exp && crc_e_next == crc_exp_e && claims_ok));

      // -- RUN start state: the cycle after a successful check is f_post_run
      if ($past(start)) assert (f_post_run);

      // -- 12. the fetched word is the word at pc: in every running cycle the
      //        program memory was last given the address pc (so instr = the
      //        word at pc), and the pc stays inside the program (a 7-bit pc of
      //        a 112- or 96-word engine never reaches the words that do not exist)
      if (running) assert (f_pm_raddr == pc16[8:0]);
      assert (pc < PROG_WORDS);
      // -- 12b. during the RUN check ra is exactly the word the check means to
      //         read, and (after its first cycle) the program memory holds the
      //         word at ra, as the flip-flop readback port did
      if (checking) assert (ra == chk_idx - 10'd8);
      if (checking && chk_idx != 10'd0) assert (f_pm_raddr == ra[8:0]);
      // -- 12c. readback: halted in this and the previous cycle, with no program
      //         write in the previous cycle (and out of reset), the memory holds the word at ra
      //         (the host port reads an engine's image only then: rd_ok)
      if (halted && $past(halted) && $past(rst_n) && !$past(pm_we)) assert (f_pm_raddr == ra[8:0]);
      // -- 14. the CRC registers, written since 18 Nov as one next-state
      //        expression each (the gate-level X-pessimism fix above), are cycle
      //        for cycle the registers as they were written before: f_crc_g /
      //        f_crc_e below are exactly the old code
      assert (crc_got_g == f_crc_g && crc_got_e == f_crc_e);

      // -- 8. JUDGE feeds the verdict block, in its cycle 2, exactly Y - X,
      //       invalid = FX | FY | OX | OY | (EX != EY) and bound b as of its
      //       issue cycle; nothing else starts a cycle 2
      assert (j_v == $past(is_judge));
      if ($past(is_judge)) begin
        // (ISA v1 M: unless the M rule makes m one-sided and sets FX / FY by
        // the SEEN rule; that rule needs both tags from a valid snapshot)
        if (!$past(jm_side || jm_pre64 || jn_any)) assert (j_m == $past(Y - X) && !j_one);
        // (ISA v1 F: FX / FY include the taint, FXt / FYt; checked above from the spec's form)
        if (!$past(VX && VY) && !$past(jn_any)) assert (j_fx == $past(FXt) && j_fy == $past(FYt));
        // (ISA v1 T: a NOW tag takes the NOW path instead: jx_* = jn_* or jm_*)
        assert (j_fx == $past(jx_fx) && j_fy == $past(jx_fy));
        assert (j_inv_tags == $past(jx_fx | jx_fy | OX | OY | (EX != EY)));
        assert (j_invalid == $past(jx_fx | jx_fy | OX | OY | (EX != EY) | (poison && f_push != PUSH_FLAG)));
        assert (j_poison == $past(poison) && vhdr[10] == j_poison);
        assert (j_b == $past(f_b) && j_raw == $past(f_raw) && j_push == $past(f_push));
        assert ({j_bhi, j_blo} == {$past(b_hi), $past(b_lo[15:12]), $past(b_lo[10:0])});
      end
      // -- J. a flag JUDGE (push mode 3) writes C <- PASS and A <- CAN'T TELL at
      //       the end of its cycle 2 (the cycle after issue), whatever issued in
      //       that cycle (its write wins), and pushes nothing and counts nothing;
      //       A changes only so (or by a RUN starting)
      if ($past(j_v && j_flag) && !$past(start)) assert (C == $past(v_pass) && A == $past(!v_pass && !v_viol));
      if (A != $past(A)) assert ($past(j_v && j_flag) || $past(tsts_now) || $past(start));
      // -- E2. TSTS writes C and A from the head (unless a flag JUDGE's cycle 2
      //        writes them in the same cycle: the JUDGE wins); it is a read of
      //        the head for RESYNC's mark
      if ($past(tsts_now) && !$past(j_v && j_flag) && !$past(start)) assert (C == $past(tsts_c) && A == $past(tsts_a));
      if (tsts_now && !valid) assert (!tsts_c && tsts_a);
      // -- K. TRIGQ arms its term, TRIG clears it, and it triggers only while
      //       the qualifying channel is at its level
      if ($past(tq_set) && !$past(start)) assert ({tq_m, tq_k, tq_ch, tq_lv} == $past({f_tm, f_e, f_ch, f_lv}));
      if ($past(tq_clr) && !$past(tq_set)) assert (tq_m == 4'd0);
      assert ((hit_mr & ~trig_mr) == (tq_ok ? (tq_mr & ~trig_mr) : 4'd0));
      if (j_v && j_flag) assert (!do_push && !stats_upd);

      // -- P-E1. a capture that takes epoch e invalidates the tags of epoch e,
      //       so a usable tag (F = 0) is from one of the last 4 captures and its
      //       epoch is that capture's: two usable tags with equal epochs were
      //       read from the SAME capture (what EX == EY is trusted for)
      if (REFEREE != 0) begin
        assert (epoch == f_hidx[1:0]);
        if (inv_v) assert (inv_e == f_cnt[1:0] + 2'd1);
        if (!FX) assert (EX == f_ix[1:0] && f_cnt - f_ix < 8'd4);
        if (!FY) assert (EY == f_iy[1:0] && f_cnt - f_iy < 8'd4);
        if (!FX && !FY && EX == EY) assert (f_ix == f_iy);
        // ISA v1 M: OLD-OK and YOUNG are invalidated with F, so an M tag also
        // names one capture (the M rule's "same snapshot", 2.M (O1))
        if (KX || GX) assert (EX == f_ix[1:0] && f_cnt - f_ix < 8'd4);
        if (KY || GY) assert (EY == f_iy[1:0] && f_cnt - f_iy < 8'd4);
        if ((!FX || KX) && (!FY || KY) && EX == EY) assert (f_ix == f_iy);
      end

      // -- ISA v1 M3: the M tags TSGET loads, written from the spec: OLD-OK =
      //    stale, not missed, a valid snapshot; YOUNG = F = 0 and
      //    (r + 1 - value) mod 2^16 < Q / 2 = 8,192, r = the snapshot's trigger
      //    report cycle; SEEN as the snapshot holds it; VALID = a valid snapshot.
      //    A capture of the tag's epoch clears OLD-OK and YOUNG (with F).
      if ($past(tg_x && !tnow_now) && !$past(start))  // (`tnow`: T1 below)
        assert (KX == $past(ts_stale && !sn_missed[f_ch] && valid) && NX == $past(ts_n) && VX == $past(valid) &&
                GX == $past(!ts_f && ((sn_r + 16'd1 - ts_val) < 16'd8192)));
      if ($past(tg_y && !tnow_now) && !$past(start))
        assert (KY == $past(ts_stale && !sn_missed[f_ch] && valid) && NY == $past(ts_n) && VY == $past(valid) &&
                GY == $past(!ts_f && ((sn_r + 16'd1 - ts_val) < 16'd8192)));
      if ($past(inv_x && !tg_x)) assert (FX && !KX && !GX);
      if ($past(inv_y && !tg_y)) assert (FY && !KY && !GY);
      if (!VX) assert (!KX && !GX && (FX || REFEREE == 0));  // (the Player: `tnow` writes F = 0, VALID is tied 0)
      if (!VY) assert (!KY && !GY && (FY || REFEREE == 0));
      if (GX) assert (!FX);
      if (GY) assert (!FY);
      if (KX) assert (FX && VX);  // (OLD-OK is stale: F = 1)
      if (KY) assert (FY && VY);
      if (REFEREE == 0) assert ({KX, GX, NX, VX, KY, GY, NY, VY} == 8'd0);

      // -- ISA v1 M5 (one cycle): a REPORTING JUDGE whose X or Y is not SEEN
      //    (both tags from a valid snapshot) is INDETERMINATE with FX / FY
      if ($past(is_judge && f_push != PUSH_FLAG && VX && VY && !NX && !NWX && !NWY)) assert (j_fx && j_invalid && !v_pass && !v_viol);
      if ($past(is_judge && f_push != PUSH_FLAG && VX && VY && !NY && !NWX && !NWY)) assert (j_fy && j_invalid && !v_pass && !v_viol);
      // -- ISA v1 M (O1 / I): one end old (OLD-OK, SEEN), the other young
      //    (YOUNG, SEEN), one capture, neither ORD, NEITHER TAINTED (F, slice
      //    7): m = +-8,192, one-sided, FX = FY = 0 (a reporting JUDGE and a
      //    flag JUDGE alike)
      if ($past(is_judge && VX && VY && !OX && !OY && EX == EY && KX && NX && GY && NY && !tnt_x && !tnt_y && !NWX && !NWY))
        assert (j_one && j_m == 16'd8192 && !j_fx && !j_fy && !j_inv_tags);
      if ($past(is_judge && VX && VY && !OX && !OY && EX == EY && KY && NY && GX && NX && !tnt_x && !tnt_y && !NWX && !NWY))
        assert (j_one && j_m == 16'hE000 && !j_fx && !j_fy && !j_inv_tags);
      //    ... and the converse (review 11, V1): a one-sided answer off the NOW path is
      //    only ever one of those (or, for a flag JUDGE, the pre-RUN +-64 of M6 below),
      //    stated from the tags, not from the jm_* wires: one capture, neither ORD,
      //    both VALID; X old (OLD-OK; SEEN and untainted, or a flag JUDGE's pre-RUN
      //    end) and Y young (YOUNG, SEEN, untainted), or the mirror; or a flag JUDGE
      //    with exactly one end not SEEN, both fresh and untainted, |Y - X| >= 64.
      if ($past(is_judge && !NWX && !NWY) && j_one) begin
        assert ($past(VX && VY && !OX && !OY && EX == EY));
        assert (($past(KX && (NX ? !tnt_x : f_push == PUSH_FLAG) && GY && NY && !tnt_y) &&
                 j_m == ($past(NX) ? 16'd8192 : 16'd64)) ||
                ($past(KY && (NY ? !tnt_y : f_push == PUSH_FLAG) && GX && NX && !tnt_x) &&
                 j_m == ($past(NY) ? 16'hE000 : 16'hFFC0)) ||
                ($past(f_push == PUSH_FLAG && (NX ^ NY) && !FX && !FY && !tnt_x && !tnt_y) &&
                 ($signed($past(Y - X)) >= 16'sd64 || $signed($past(Y - X)) <= -16'sd64) &&
                 j_m == (($signed($past(Y - X)) < 0) ? 16'hFFC0 : 16'd64)));
      end
      // -- ISA v1 F (slice 7, ISA-V1-DIFF 2.F): a tainted X or Y (its short bit,
      //    or its level still open and not longer than SHORT) is flagged and
      //    the JUDGE gives no PASS or VIOLATION: a reporting JUDGE always, a
      //    flag JUDGE when that end is SEEN (a pre-RUN end may still order
      //    as "at least 64 cycles": 2.M (O2) does not use the taint). The
      //    taint itself, from the spec's hardware form: TS, or TO and
      //    AGE[TC] <= SHORT[TC].
      assert (tnt_x == (TSX || (TOX && AGE[6*TCX+:6] <= short_cfg[6*TCX+:6] && REFEREE != 0)));
      assert (tnt_y == (TSY || (TOY && AGE[6*TCY+:6] <= short_cfg[6*TCY+:6] && REFEREE != 0)));
      if ($past(is_judge && tnt_x && (f_push != PUSH_FLAG || NX))) assert (j_fx && j_inv_tags && !v_pass && !v_viol);
      if ($past(is_judge && tnt_y && (f_push != PUSH_FLAG || NY) && !jn_any)) assert (j_fy && j_inv_tags && !v_pass && !v_viol);
      //    AGE: 1 after an edge of the channel, else one more, saturating at 63
      //    (0 only from reset); a short bit is set only by an edge of its
      //    channel (the level before, or the level after the other kind's)
      if ($past(rst_n) && rst_n && REFEREE != 0) begin
        assert (AGE[5:0] == ($past(ev_ch[0]) ? 6'd1 : (&$past(AGE[5:0]) ? 6'd63 : $past(AGE[5:0]) + 6'd1)));
        assert ((SHBR & ~$past(SHBR) & ~$past(ev_ch)) == 4'd0 && (SHBF & ~$past(SHBF) & ~$past(ev_ch)) == 4'd0);
      end
      if (REFEREE == 0) assert ({TSX, TOX, TSY, TOY, SHBR, SHBF} == 10'd0);
      // -- ISA v1 T (slice 9, ISA-V1-DIFF 2.T). T1: `tnow r` in cycle k writes r = NOW(k),
      //    F = 0, O = 0 (both engines), and in the Referee the tags: NOW, VALID, YOUNG, SEEN,
      //    not OLD-OK, no taint.
      if ($past(tnow_now && !start && !f_r)) begin
        assert (X == $past(now) && !FX && !OX);
        if (REFEREE != 0) assert (NWX && VX && GX && NX && !KX && !TSX && !TOX);
      end
      if ($past(tnow_now && !start && f_r)) begin
        assert (Y == $past(now) && !FY && !OY);
        if (REFEREE != 0) assert (NWY && VY && GY && NY && !KY && !TSY && !TOY);
      end
      //    The NOW path: an answer is one-sided with m > 0 (never m <= 0), FX = FY = 0;
      //    otherwise it is flagged; X = NOW, X's level ended (not OPEN), or Y's NOW tag
      //    invalid (N1) never answers; never a max PASS or a min VIOLATION.
      if ($past(is_judge && jn_any)) begin
        assert (j_fx ? (!j_one && !j_fy) : (j_one && !j_fy && !j_m[15] && j_m != 16'd0));
        assert (!(v_pass && j_blo[10]) && !(v_viol && !j_blo[10]));
      end
`ifndef INTERVAL_TNOW_MUTANT  // (so that path_tnow fails at the claim itself)
      if ($past(is_judge && (NWX || (NWY && (!TOX || FY))))) assert (j_fx && j_inv_tags && !v_pass && !v_viol);
      //    The converse, every condition of an answer (review 11, V2), from the tags:
      //    Y = NOW (valid: FY = 0) and X an edge from a valid snapshot, not missed
      //    (fresh, or OLD-OK), not ORD, of Y's epoch, SEEN, untainted, still OPEN.
      if ($past(is_judge && (NWX || NWY)) && !j_fx)
        assert ($past(!NWX && NWY && !FY && VX && (!FX || KX) && !OX && EX == EY && NX && !tnt_x && TOX));
`endif
      //    T2 (one direction, what soundness needs): OPEN of a tag implies no edge of its
      //    channel was reported since TSGET loaded it (f_xo / f_yo: ghosts)
      if (TOX) assert (!f_xo);
      if (TOY) assert (!f_yo);
      if (REFEREE == 0) assert ({NWX, NWY} == 2'd0);
      // -- ISA v1 G (slice 10): what the pulse needs comes only from a reporting JUDGE's cycle 2
      assert (g_np == ((REFEREE != 0) && j_v && !j_flag && !v_pass) && g_viol == ((REFEREE != 0) && j_v && !j_flag && v_viol));
      //    a tag not from a valid snapshot carries no taint (the model's tag without an edge)
      if (!VX) assert (!TSX && !TOX);
      if (!VY) assert (!TSY && !TOY);
      // -- ISA v1 M6 (O2): a flag JUDGE, both ends not SEEN: CAN'T TELL (A);
      //    one end not SEEN, both F = 0, neither ORD, one capture: exact if
      //    |m| < 64, else +-64 one-sided
      if ($past(is_judge && f_push == PUSH_FLAG && VX && VY && !NX && !NY)) assert (j_invalid && !v_pass && !v_viol);
      if ($past(is_judge && f_push == PUSH_FLAG && VX && VY && (NX ^ NY) && !FX && !FY && !tnt_x && !tnt_y && !OX && !OY && EX == EY && !NWX && !NWY)) begin
        assert (!j_inv_tags);
        if ($signed($past(Y - X)) > -16'sd64 && $signed($past(Y - X)) < 16'sd64) assert (!j_one && j_m == $past(Y - X));
        else assert (j_one && j_m == ($past(jm_d[15]) ? 16'hFFC0 : 16'd64));
      end

      // -- 11. JUDGE's cycle 2 does all of its effects together, consistently,
      //        also with a JUDGE in every cycle:
      //   Stated from the JUDGE's own fields in its issue cycle (2 cycles ago:
      //   raw, push mode) and the verdict of its cycle 2 (last cycle):
      //   the verdict FIFO level moves only by that push, checked for room
      //   against the level at the start of cycle 2, and by host pops; the
      //   pushed slots are the header and (with raw) exactly m
      assert (fv_n <= 4'd8);
      if ($past(j_v)) begin
        if (f_want && $past(fv_n) + f_need <= 4'd8) begin
          assert (fv_n == $past(fv_n) + f_need - {3'd0, $past(host_v)});
          assert (fv[$past(fv_wp)] == $past(vhdr));
          if (f_need == 4'd2) assert (fv[$past(fv_wp) + 3'd1] == $past(j_m));
        end else assert (fv_n == $past(fv_n) - {3'd0, $past(host_v)});
        //   VERDICT_OVF is set exactly when the push finds no room
        if (f_want && $past(fv_n) + f_need > 4'd8 && !$past(h_status_clear)) assert (vf_ovf);
      end else assert (fv_n == $past(fv_n) - {3'd0, $past(host_v)});
      if (vf_ovf && !$past(vf_ovf)) assert ($past(j_v) && f_want && $past(fv_n) + f_need > 4'd8);
      //   a stats slot's counts change only in a cycle 2 for that slot, by
      //   the verdict that cycle computes, or by a host clear of the slot
      //   (slice 10: any of the 16 bounds; a poisoned verdict counts as poisoned only)
      if (!$past(h_stats_clear && h_stats_slot == f_slot)) begin
        if (st_pass[f_slot] != $past(st_pass[f_slot])) assert ($past(stats_upd && j_b == f_slot && !j_poison && v_pass));
        if (st_viol[f_slot] != $past(st_viol[f_slot])) assert ($past(stats_upd && j_b == f_slot && !j_poison && v_viol));
        if (st_indet[f_slot] != $past(st_indet[f_slot]))
          assert ($past(stats_upd && j_b == f_slot && !j_poison && !v_pass && !v_viol));
        if (st_pois[f_slot] != $past(st_pois[f_slot])) assert ($past(stats_upd && j_b == f_slot && j_poison));
        //   and every reporting JUDGE of the slot counts once (unless saturated)
        if ($past(stats_upd && j_b == f_slot && j_poison && !(&st_pois[f_slot]))) assert (st_pois[f_slot] == $past(st_pois[f_slot]) + 16'd1);
        //   min / max (bounds 0..3 only) change only by a JUDGE of that same bound
        if (f_slot[3:2] == 2'b00 && (st_min[f_slot[1:0]] != $past(st_min[f_slot[1:0]]) || st_max[f_slot[1:0]] != $past(st_max[f_slot[1:0]])))
          assert ($past(stats_mm && j_b == f_slot));
      end

      // -- 9. LOST counts exactly the captures that find the queue full
      //       (src/snapshot.v), saturating; only the host clears it
      if ($past(h_lost_clear)) assert (lost_r == 8'd0);
      else if ($past(lost_now) && $past(lost_r) != 8'hff) assert (lost_r == $past(lost_r) + 8'd1);
      else assert (lost_r == $past(lost_r));

      // -- 13. the Player has no referee hardware, and its referee
      //        instructions do what docs/isa-timing.md 0b diff 17 says: S is
      //        always 0 (so WAITS ends only by its timeout, T <- 1), JUDGE never
      //        starts a cycle 2 (no push, stats, VERDICT_OVF), TSGET writes 0,
      //        and the host sees no verdicts, stats or LOST
      if (REFEREE == 0) begin
        assert (!S && !j_v && !vf_ovf && lost == 8'd0 && vf_count == 4'd0 && stats_rdata == 16'd0);
        assert (status[5] == 1'b0 && status[1] == 1'b0);
        if ($past(issue) && $past(op) == OP_WAITS && $past(timed_out)) assert (T && pc == $past(pc_inc));
        if ($past(issue) && $past(op) == OP_WAITS && !$past(timed_out)) assert (pc == $past(pc));
        if ($past(issue) && $past(op) == OP_TSGET && $past(f_e) != E_ANY && !$past(start)) assert ($past(f_r) ? Y == 16'd0 : X == 16'd0);  // (`tnow`: NOW, T1)
        if ($past(tsts_now) && !$past(start)) assert (!C && A);  // TSTS: no valid snapshot
        assert (tq_m == 4'd0);
        assert (!et_clear_missed);
      end
    end
    // -- 8b. the header carries the verdict of cycle 2
    if (rst_n && j_v) begin
      assert (vhdr[15:14] == (v_pass ? 2'd1 : v_viol ? 2'd2 : 2'd0));
      assert (!(v_pass && v_viol));
    end
  end

`ifdef INTERVAL_PATH
  // ===========================================================================
  // The way from a snapshot entry to the verdict block (formal/interval.sby, tasks `path`,
  // `path_cover`; the argument: docs/verdict.md, "Every interval kind"). Formal only.
  //   fi_ent = the entry that capture number fi_c (any one, counted from the RUN) wrote, read in
  //   the cycle after that capture: exactly the entry formal/interval_formal.sv judges.
  // Claim: if X was read from capture fi_c, a JUDGE (no `tnow` tag) whose verdict block is not
  // forced to CAN'T TELL by FX / FY / OX / OY / the epochs has Y from the SAME capture, and the
  // block gets exactly formal/judge_rule.sv's m and one-sided bit, the rule itself not refusing,
  // applied to the two edges of that entry which the two TSGETs named. fi_c is free: every capture.
  // ===========================================================================
  generate
    if (REFEREE != 0) begin : g_ipath
      (* anyconst *) reg [7:0] fi_c;
      reg fi_new, fi_q1, fi_have;
      reg [179:0] fi_reg;
      reg [1:0] fi_chx, fi_chy, fi_kx, fi_ky;  // what the TSGETs named: channel, kind (f_e)
      wire [179:0] fi_hd = {sn_rts, sn_fts, sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f,
                            sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f, sn_rseen, sn_fseen};
      wire fi_hit = fi_new && f_cnt == fi_c;  // the cycle after capture fi_c
      wire [179:0] fi_ent = fi_hit ? (fi_q1 ? f_snap_q1 : fi_hd) : fi_reg;
      wire fi_ok = fi_hit || fi_have;
      always @(posedge clk) begin
        fi_new <= rst_n && !start && inv_v;
        fi_q1 <= f_snap_to_q1;
        fi_have <= rst_n && !start && fi_ok;
        fi_reg <= fi_ent;
        if (tg_x) {fi_chx, fi_kx} <= {f_ch, f_e};
        if (tg_y) {fi_chy, fi_ky} <= {f_ch, f_e};
      end
      wire [63:0] fe_rts, fe_fts;
      wire [3:0] fe_rst, fe_fst, fe_mis, fe_last, fe_or, fe_of, fe_lev, fe_tr, fe_tf, fe_ar, fe_af, fe_rn, fe_fn;
      assign {fe_rts, fe_fts, fe_rst, fe_fst, fe_mis, fe_last, fe_or, fe_of, fe_lev, fe_tr, fe_tf, fe_ar, fe_af, fe_rn, fe_fn} = fi_ent;
      reg [15:0] fi_r;  // the entry's trigger report cycle
      integer fii;
      always @(*) begin
        fi_r = 16'd0;
        for (fii = 0; fii < 4; fii = fii + 1)
          fi_r = fi_r | (fe_rts[fii*16+:16] & {16{fe_tr[fii]}}) | (fe_fts[fii*16+:16] & {16{fe_tf[fii]}});
      end
`ifdef INTERVAL_PATH_MUTANT
      localparam FI_MUT = 1'b1;  // negative control (task path_last): `last` of the entry read as the other kind
`else
      localparam FI_MUT = 1'b0;
`endif
      wire fi_ex = (fi_kx == E_LAST) ? (fe_last[fi_chx] ^ FI_MUT) : fi_kx[0], fi_ey = (fi_ky == E_LAST) ? fe_last[fi_chy] : fi_ky[0];
      wire [15:0] fi_x = fi_ex ? fe_fts[fi_chx*16+:16] : fe_rts[fi_chx*16+:16];
      wire [15:0] fi_y = fi_ey ? fe_fts[fi_chy*16+:16] : fe_rts[fi_chy*16+:16];
      wire fi_xs = fi_ex ? fe_fst[fi_chx] : fe_rst[fi_chx], fi_ys = fi_ey ? fe_fst[fi_chy] : fe_rst[fi_chy];
      wire fi_xo = fi_ex ? fe_of[fi_chx] : fe_or[fi_chx], fi_yo = fi_ey ? fe_of[fi_chy] : fe_or[fi_chy];
      wire fi_xn = fi_ex ? fe_fn[fi_chx] : fe_rn[fi_chx], fi_yn = fi_ey ? fe_fn[fi_chy] : fe_rn[fi_chy];
      wire [15:0] fi_m;
      wire fi_one, fi_inv;
      judge_rule fi_rule (
          .flagj(jm_flag), .r(fi_r), .x(fi_x), .y(fi_y), .xs(fi_xs), .xm(fe_mis[fi_chx]), .xo(fi_xo), .xn(fi_xn),
          .ys(fi_ys), .ym(fe_mis[fi_chy]), .yo(fi_yo), .yn(fi_yn), .m(fi_m), .one(fi_one), .inv(fi_inv)
      );
      // the same for the JUDGE now in its cycle 2 (the verdict block's inputs are registers)
      reg fi_j;
      reg [15:0] fi_jm;
      reg fi_jone, fi_jinv, fi_jsame;
      always @(posedge clk) begin
        fi_j <= rst_n && is_judge && !NWX && !NWY && f_ix == fi_c;
        {fi_jm, fi_jone, fi_jinv, fi_jsame} <= {fi_m, fi_one, fi_inv, f_iy == fi_c && fi_ok};
      end
      wire fi_tx = !NWX && f_ix == fi_c && (!FX || KX), fi_ty = !NWY && f_iy == fi_c && (!FY || KY);  // usable tags
      // `tnow` (Y = NOW): an answer only while X is still its channel's latest reported edge. Claim: a
      // JUDGE with a NOW tag (X read from capture fi_c) that is not refused has m one-sided and positive, X = edge_ts's own
      // register in the issue cycle, of the kind latched last and SEEN, and either that register is
      // stale and m = 8,192, or it is fresh and 1 <= m = Y - X <= (issue cycle - 1) - X.
      // (formal/interval_formal.sv layer 8: then the level that X began lasts longer than m - 2 cycles.)
      wire [15:0] fn_ts = TKX ? et_fall_ts[TCX*16+:16] : et_rise_ts[TCX*16+:16];
      wire fn_st = TKX ? et_fall_stale[TCX] : et_rise_stale[TCX], fn_sn = TKX ? et_fall_seen[TCX] : et_rise_seen[TCX];
      reg fn_j, fn_live, fn_jst;
      reg [15:0] fn_jd, fn_jmax;
      always @(posedge clk) begin
        fn_j <= rst_n && is_judge && (NWX || NWY) && f_ix == fi_c;
        fn_live <= !NWX && NWY && X == fn_ts && et_last_fall[TCX] == TKX && fn_sn;
        fn_jst <= fn_st;
        fn_jd <= Y - X;
        fn_jmax <= now - 16'd1 - X;
      end
      // ages in cycles, saturating (a 16-bit difference alone could wrap): since each channel's last
      // reported edge, since capture fi_c, since Y's `tnow`
      reg [16:0] fn_xa[0:3], fn_ca, fn_ya;
      wire [16:0] fn_caw = fi_hit ? 17'd1 : fn_ca;
      genvar fng;
      for (fng = 0; fng < 4; fng = fng + 1) begin : g_xa
        wire fl = et_last_fall[fng];
        wire [15:0] fng_ts = fl ? et_fall_ts[fng*16+:16] : et_rise_ts[fng*16+:16];
        always @(posedge clk) begin
          fn_xa[fng] <= !rst_n ? 17'h1ffff : ev_ch[fng] ? 17'd1 : (&fn_xa[fng]) ? fn_xa[fng] : fn_xa[fng] + 17'd1;
          if (f_ok && !(fl ? et_fall_stale[fng] : et_rise_stale[fng])) assert (fn_xa[fng] == {1'b0, now - fng_ts} && fn_xa[fng] <= 17'd16384);
          if (f_ok && valid && f_hidx == fi_c && sn_open[fng]) assert (fn_xa[fng] >= fn_caw);
          if (f_ok && f_snap_n == 2'd2 && f_cnt == fi_c && f_snap_q1_open[fng]) assert (fn_xa[fng] >= fn_caw);
          if (f_ok && TOX && TCX == fng && !NWX && f_ix == fi_c && (!FX || KX)) assert (fn_xa[fng] >= fn_caw);
        end
      end
      always @(posedge clk) begin
        fn_ca <= (&fn_caw) ? fn_caw : fn_caw + 17'd1;
        fn_ya <= (tg_y && tnow_now) ? 17'd1 : (&fn_ya) ? fn_ya : fn_ya + 17'd1;
      end
      integer fnc;
      always @(posedge clk) if (f_ok) begin
        if (fn_j && !j_inv_tags) assert (j_one && fn_live && (fn_jst ? m == 16'd8192 : (m == fn_jd && !m[15] && m != 16'd0 && m <= fn_jmax)));
        // (strengthening) an entry whose level is still OPEN holds edge_ts's live registers
        for (fnc = 0; fnc < 4; fnc = fnc + 1) begin
          if (valid && sn_open[fnc]) assert (sn_rts[fnc*16+:16] == et_rise_ts[fnc*16+:16] && sn_fts[fnc*16+:16] == et_fall_ts[fnc*16+:16] &&
              sn_last[fnc] == et_last_fall[fnc] && !(sn_rseen[fnc] && !et_rise_seen[fnc]) && !(sn_fseen[fnc] && !et_fall_seen[fnc]));
          if (f_snap_n == 2'd2 && f_snap_q1_open[fnc]) assert (f_snap_q1[116+fnc*16+:16] == et_rise_ts[fnc*16+:16] &&
              f_snap_q1[52+fnc*16+:16] == et_fall_ts[fnc*16+:16] && f_snap_q1[36+fnc] == et_last_fall[fnc] &&
              !(f_snap_q1[4+fnc] && !et_rise_seen[fnc]) && !(f_snap_q1[fnc] && !et_fall_seen[fnc]));
        end
        if (TOX && VX && !NWX) assert (X == fn_ts && et_last_fall[TCX] == TKX && (!NX || fn_sn));
        if (NWY) assert (fn_ya != 17'd0 && ((&fn_ya) || {1'b0, now - Y} == fn_ya || fn_ya[16]));
        if (NWY && !FY && f_iy == fi_c) assert (fn_ya <= fn_caw);
      end
      always @(posedge clk) if (f_ok) begin
        cover (fn_j && !j_inv_tags && !fn_jst && v_viol);
        cover (fn_j && !j_inv_tags && !fn_jst && v_pass);
        cover (fn_j && !j_inv_tags && !fn_jst && !v_viol && !v_pass);
      end
      reg [9:0] fi_n;  // cycles since the last cycle this engine was not in a RUN check
      always @(posedge clk) begin
        fi_n <= (!rst_n || !checking) ? 10'd0 : fi_n + 10'd1;
        if (f_ok) begin
          // THE CLAIM, at the verdict block's own inputs
          if (fi_j && !j_inv_tags) assert (fi_jsame && !fi_jinv && m == fi_jm && j_one == fi_jone);
          assert (f_snap_n != 2'd3 && (valid || f_snap_n == 2'd0));  // (strengthening; as in src/snapshot.v)
          // (strengthening) the queue still holds that entry wherever its number is
          if (valid && f_hidx == fi_c) assert (fi_ok && fi_hd == fi_ent);
          if (f_snap_n == 2'd2 && f_cnt == fi_c) assert (fi_ok && f_snap_q1 == fi_ent);
`ifndef INTERVAL_PATH_MUTANT  // (so that path_last fails at the claim itself)
          // (strengthening) a usable tag is that entry's edge
          if (fi_tx) assert (VX && fi_ok && X == fi_x && FX == (fi_xs || fe_mis[fi_chx]) && OX == fi_xo && NX == fi_xn &&
                             KX == (fi_xs && !fe_mis[fi_chx]) && GX == (!FX && (fi_r + 16'd1 - fi_x) < 16'd8192));
          if (fi_ty) assert (VY && fi_ok && Y == fi_y && FY == (fi_ys || fe_mis[fi_chy]) && OY == fi_yo && NY == fi_yn &&
                             KY == (fi_ys && !fe_mis[fi_chy]) && GY == (!FY && (fi_r + 16'd1 - fi_y) < 16'd8192));
`endif
          // the RUN check: the start is its cycle CHECK_LAST + 1 = 8 + P + 39 (formal/interval_formal.sv, CHK)
          if (checking) assert (fi_n == chk_idx);
          if (start) assert (checking && fi_n == CHECK_LAST);
        end
      end
      always @(posedge clk) if (f_ok) begin
        cover (fi_j && !j_invalid && v_pass && !j_flag && !fi_jone);
        cover (fi_j && !j_invalid && v_viol && !j_flag && !fi_jone);
        cover (fi_j && !j_inv_tags && v_pass && j_flag);
        cover (fi_j && !j_invalid && !v_pass && !v_viol);
        cover (fi_j && j_inv_tags && !fi_jinv);  // CAN'T TELL although the entry could answer (an epoch reuse, the taint)
        // (an M answer, m = +-8,192, needs an edge 16,384 cycles old: too long for a cover from the start)
        cover (fi_j && fi_jone && !j_inv_tags && m == 16'hFFC0);  // a pre-RUN order answer
      end
    end
  endgenerate
`endif

`ifdef ENGINE_FORMAL_START_RUNNING
  // Fast start = exactly the post-RUN state: in the first cycle out of reset
  // the claimed-pin mask (no reset: arbitrary) is constrained to be valid, as
  // the RUN check would require, and the whole state must then be f_post_run,
  // the same predicate `prove` asserts after every real RUN.
  always @(posedge clk) begin
    if (rst_n && f_cyc == 3'd0) begin
      assume (claims_ok);
      assert (f_post_run);
    end
  end
`endif

  // non-vacuity: the interesting cases are reachable
  always @(posedge clk) begin
    if (f_ok) begin
      cover ($past(running && wd_stall && !issue) && issue);  // a WAITD that really waited
      cover ($past(issue) && $past(op) == OP_WAITP && $past(in_bit) == $past(f_v) && $past(timed_out));  // a tie
      if (REFEREE != 0) cover (lost == 8'd2);
      if (PROG_WORDS < 512) cover (pc_fault);  // a taken jump to a missing word (none in a 512-word engine)
      if (REFEREE != 0) cover (j_v && !j_invalid);  // a JUDGE neither poisoned nor flagged
      // (an M answer from an old SEEN end needs 16,384 quiet cycles: formal/m_formal.sv `m4c` and the
      // lockstep reach it, a 40-cycle cover cannot)
      if (REFEREE != 0) cover (j_v && j_one && j_flag && j_m == 16'd64);  // M6: a pre-RUN end, at least 64 before
      if (REFEREE != 0) cover ($past(j_v && j_flag && !v_pass && !v_viol) && A);  // flag JUDGE: CAN'T TELL
      if (REFEREE != 0) cover ($past(j_v && j_flag && v_pass && j_poison) && C);  // flag JUDGE: PASS while poisoned
      // both engines run past word 63 by falling through; the Player wraps after its
      // last word (the 112-word Referee's wrap needs about 50 steps, past the cover
      // depth of 40: the engine lockstep covers it)
      if (REFEREE == 0) cover ($past(issue && op == OP_BSC && instr[3:2] == 2'd2 && POLY == 16'h2800) && L == 16'hF800);  // the ones init of a narrow polynomial
      cover (issue && pc == 7'd64);
      // post-tag diff 4: a taken BR in page 1 or above goes to its own page; a JMP / LOOP across pages
      if (PROG_WORDS > 128) cover ($past(issue && op == OP_BR && (br_flag ^ f_c[0]) && pc >= 128) && pc >= 128);
      if (PROG_WORDS > 128) cover ($past(issue && op == OP_LOOP && RC != 8'd0 && pc < 128) && pc >= 128);
      if (REFEREE == 0) cover ($past(issue) && $past(pc) == PROG_WORDS - 1 && pc == 7'd0);
      if (REFEREE != 0) cover ($past(judge_push) && judge_push);  // JUDGEs back to back, both pushed
      if (REFEREE != 0) cover ($past(judge_push) && do_push && !vf_room);  // ... the second one finds the FIFO full
      // halt releases a held-low pin (the formal fast start gives the Referee
      // uio[0..3] and the Player uio[4..7], all open-drain: src/engine_sys.v)
      cover ($past(f_halting_now) && $past(od_mode[F_CPIN]) && !$past(out_val[F_CPIN]));
    end
  end
`endif

endmodule

`default_nettype wire
