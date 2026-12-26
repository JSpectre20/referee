/*
 * Copyright (c) 2026 Shreyansh
 * SPDX-License-Identifier: Apache-2.0
 *
 * host_port (v2): binary command port over the UART for engine_sys
 * (docs/isa-timing.md section 7).
 *
 * Every command is a 4-byte packet  CMD A B C  and gets a reply that starts
 * STATUS DATA, where STATUS is ACK (0x06) or NAK (0x15). Only the drain
 * reply is longer. `e` is the engine number: 0 = the Referee, 1 = the Player
 * (docs/isa-timing.md 0b, diff 19). Any other e is NAK'd, and so is e = 1 for
 * the Referee-only commands D, S, s, Z, L (the Player has no verdicts, stats
 * or LOST). "Halted" for the global config means BOTH engines halted.
 *
 *   CMD        A        B        C       action                                 DATA
 *   'I' 0x49   -        -        -       identify                               0x52 ('R')
 *   'G' 0x47   addr     hi       lo      global config word addr <= {hi,lo}     addr
 *                                        (addr 0..7; NAK unless both halted)
 *   'W' 0x57   addr     hi       lo      Referee (engine 0) image word           A
 *                                        {bank0, addr} <= {hi,lo}: image
 *                                        address 0..P0+38 (format 6: 10 bits,
 *                                        the bank is the top 2); NAK unless the
 *                                        Referee is halted
 *   'w' 0x77   addr     hi       lo      the same for the Player (engine 1),     A
 *                                        {bank1, addr}, 0..P1+38
 *   'r' 0x72   sel      addr     part    read a word: sel 0 global (both halted), byte
 *                                        sel 1 + e engine e (e halted, also in
 *                                        the previous cycle) at image address
 *                                        {bank e, addr}. Engine image address
 *                                        1023 (bank 3, addr 0xFF) = the CRC the
 *                                        engine's last RUN check computed (global:
 *                                        addr 0x80 + e = the global CRC engine e's
 *                                        last check computed; no bank); part 0
 *                                        low byte, 1 high byte
 *   'H' 0x48   e        op       bank    SRAM step 2 (post-tag diff 4): engine   bank
 *                                        e's bank, the top 2 bits of its 10-bit
 *                                        image address for the following 'W' /
 *                                        'w' / 'r' of that engine. op 0: read it;
 *                                        op 1: set it to `bank` (0..3; NAK above
 *                                        3, or op > 1). Reset sets both banks to
 *                                        0; RUN, HALT and PC_FAULT leave them
 *                                        alone (host addressing state, not engine
 *                                        state), and 'H' is accepted while the
 *                                        engine runs (it changes nothing there)
 *   'C' 0x43   sel      hi       lo      expected CRC: sel 0 global (both       sel
 *                                        halted), 1 + e engine e (e halted)
 *   'R' 0x52   e        op       -       op 1: RUN. The reply waits for the      op
 *                                        8 + P + 39-cycle image check (559 at
 *                                        P = 512): ACK only if both
 *                                        CRCs and the pin claims passed (NAK and
 *                                        CRC_FAIL otherwise). op 0: halt.
 *   'P' 0x50   e        byte     -       push byte into IN (NAK if full)        byte
 *   'p' 0x70   e        -        -       pop OUT (NAK if empty)                 the byte
 *   'D' 0x44   0        max      -       VERDICT drain: reply ACK, n, then      n
 *                                        n x {hi, lo} slots, n = min(max, level)
 *   'S' 0x53   0        slot     -       latch stats slot 0..15 (atomic)        slot
 *   's' 0x73   0        idx      part    read latched stats word idx 0..5        byte
 *                                        (pass, viol, indet, min, max, poisoned;
 *                                        min / max 0 for slots 4..15); part as 'r'
 *   'Z' 0x5A   0        slot     -       clear stats slot 0..15                 slot
 *   'L' 0x4C   0        op       -       LOST; op 1 also clears it              LOST
 *   'B' 0x42   div_hi   div_lo   -       UART bit period in cycles (>= 6),       div_lo
 *                                        applied after this reply has been sent
 *   'Q' 0x51   e        sel      -       sel 0: engine e's status, read-and-clear of its sticky bits:
 *                                          {running, S, CRC_FAIL, PIN_FAULT,
 *                                           IN_UNDERRUN, VERDICT_OVF, OUT_OVF, NI}
 *                                          (Player: S and VERDICT_OVF are always 0)
 *                                        sel 1: port status {overrun, 0000000},
 *                                          read-and-clear
 *                                        sel 2: engine e's fault status
 *                                          {PC_FAULT, 0000000}, read-and-clear
 *                                          (a RUN clears it too; sel 0 does not)
 *                                        sel 3 (e = 0 only): {0000, missed[3:0]}, edge_ts's
 *                                          sticky `missed` flags, bit i = judge channel i: while
 *                                          it is set the Referee trusts nothing on that channel.
 *                                          A pure read: it clears nothing, here or anywhere (only
 *                                          the Referee's RUN clears the flags)
 *   other                                NAK                                    CMD
 *
 * The DATA column is the data byte of an ACK. A NAK's data byte is ALWAYS the
 * command byte CMD, for every command (docs/isa-timing.md 0b, diff 23): never
 * a word from an image, a FIFO, the stats or anything else the host was just
 * refused. (Before 18 Nov a NAK'd 'r' still returned the addressed word: for
 * an unwritten image word that is stale flip-flop contents in silicon and X in
 * simulation; found by the first two-engine gate-level run.)
 *
 * Rules
 *   - Wait for the whole reply before sending the next packet. A packet that
 *     completes while a reply is still going out is dropped and sets
 *     `overrun` ('Q' e 1 reads and clears it).
 *   - Resync: a packet that is not complete within TIMEOUT cycles of its
 *     previous byte is thrown away (a host that lost count pauses ~2.2 ms at
 *     60 MHz). A UART framing error also throws the partial packet away.
 *   - Image and config writes are also refused inside engine_sys / engine
 *     unless halted (hardware write gates); the NAK here just tells the host.
 *   - The packet is decoded, checked and answered in the cycle its 4th byte
 *     arrives; its actions (writes, CRC writes, RUN / halt, IN push, OUT pop,
 *     stats latch / clear) reach engine_sys ONE CYCLE LATER, as one-cycle
 *     pulses from a pipeline register with their address / data / engine
 *     (docs/isa-timing.md 0b, diff 21). Why: the decode that decides ACK /
 *     NAK (which engine, is it halted, is its FIFO full) and the fan-out of
 *     the strobes to ~500 flip-flops did not fit in one 16.7 ns cycle at the
 *     slow corner once there were two engines (run 44150852691: -1.77 ns).
 *     Packets are at least 40 cycles apart, so the host cannot tell.
 *   - Reads and their clears ('Q' status, 'L' LOST) stay in the packet cycle:
 *     a read and its clear happen together, so nothing is lost between them;
 *     a hardware set in that very cycle loses to the clear (0b, diff 6).
 */

`default_nettype none

module host_port #(
    parameter integer TIMEOUT_W = 17,   // resync after 2**17 cycles = 2.2 ms at 60 MHz
    parameter integer DIV_RESET = 521,  // power-up bit period: 115200 baud at 60 MHz (set by the top)
    parameter integer IMG_WORDS0 = 551, // engine image words (format 6: P + 39): the Referee
    parameter integer IMG_WORDS1 = 551  // ... and the Player (set by the top)
) (
    input  wire        clk,
    input  wire        rst_n,

    // UART
    input  wire [ 7:0] rx_data,
    input  wire        rx_valid,
    input  wire        rx_ferr,
    output reg  [ 7:0] tx_data,
    output wire        tx_start,
    input  wire        tx_busy,
    output reg  [15:0] div,        // UART bit period in cycles

    // engine_sys: global image
    output wire        h_gwe,
    output wire [ 2:0] h_gaddr,
    output wire [15:0] h_gwdata,
    input  wire [15:0] h_grdata,
    output wire        h_gcrc_we,
    output wire [15:0] h_gcrc,

    // engine_sys: the engine this command addresses, then its strobes and data
    output wire        h_e,
    output wire        h_we,
    output wire [ 9:0] h_addr,     // engine image address (format 6: {bank, packet address})
    output wire [15:0] h_wdata,
    output wire [ 9:0] h_raddr,
    input  wire [15:0] h_rdata,
    output wire        h_crc_we,
    output wire [15:0] h_crc,
    output wire        h_run,
    output wire        h_halt,
    output wire        h_in_push,
    output wire [ 7:0] h_in_data,
    input  wire        in_full,
    output wire        h_out_pop,
    input  wire [ 7:0] out_data,
    input  wire        out_empty,
    output wire        h_vf_pop,
    input  wire [15:0] vf_data,
    input  wire [ 3:0] vf_count,
    output wire        h_stats_latch,
    output wire [ 3:0] h_stats_slot,
    output wire [ 2:0] h_stats_idx,
    input  wire [15:0] stats_rdata,
    output wire        h_stats_clear,
    output wire        h_lost_clear,
    input  wire [ 7:0] lost,
    output wire        h_status_clear,
    output wire        h_fault_clear,
    input  wire [ 1:0] halted,     // per engine
    input  wire [ 1:0] running,
    input  wire [ 1:0] checking,
    input  wire [15:0] crc_got_g,  // of engine h_e (as is everything below except running / checking / halted)
    input  wire [15:0] crc_got_e,
    input  wire [ 3:0] missed,     // edge_ts's sticky `missed` flags, channel i = bit i ('Q' 0 3; read only)
    input  wire [ 8:0] status,     // {PC_FAULT, checking, running, S, CRC_FAIL, PIN_FAULT, IN_UNDERRUN, VERDICT_OVF, OUT_OVF}
    input  wire        ni
);

  localparam [7:0] ACK = 8'h06, NAK = 8'h15, ID = 8'h52;
  localparam [7:0] C_ID = 8'h49, C_G = 8'h47, C_W = 8'h57, C_W1 = 8'h77, C_RD = 8'h72, C_CRC = 8'h43, C_RUN = 8'h52;
  localparam [9:0] E_CRC = 10'h3FF;  // engine image address of the computed image CRC (bank 3, 'r' 0xFF)
  localparam [9:0] IMG_N0 = IMG_WORDS0[9:0], IMG_N1 = IMG_WORDS1[9:0];
  localparam [7:0] C_PUSH = 8'h50, C_POP = 8'h70, C_DRAIN = 8'h44, C_SLATCH = 8'h53, C_SREAD = 8'h73;
  localparam [7:0] C_SCLR = 8'h5A, C_LOST = 8'h4C, C_BAUD = 8'h42, C_Q = 8'h51;
  localparam [7:0] C_BANK = 8'h48;  // 'H' (post-tag diff 4; 'B' 0x42 is the baud rate)

  // ---------------------------------------------------------------------------
  // Packet assembly (as in v1)
  // ---------------------------------------------------------------------------
  reg [7:0] b0, b1, b2;  // first three bytes of the packet
  reg [1:0] nbytes;  // bytes received so far (0..3)
  reg [TIMEOUT_W-1:0] idle;  // cycles since the last byte of a partial packet
  wire timed_out = &idle;

  wire packet = rx_valid && (nbytes == 2'd3);  // 4th byte arrives this cycle

  // ---------------------------------------------------------------------------
  // Reply: STATUS, DATA, then (drain only) 2 bytes per verdict slot
  // ---------------------------------------------------------------------------
  localparam [1:0] R_IDLE = 2'd0, R_RUNWAIT = 2'd1, R_SEND = 2'd2;
  reg [1:0] rstate;
  reg [7:0] r_status, r_data;
  reg [4:0] ridx, rlen;  // byte being sent / reply length (2 .. 18)
  wire replying = (rstate != R_IDLE);
  reg overrun;
  reg baud_pend;  // a new bit period waits for the reply to finish
  reg [15:0] div_next;
  reg r_e;  // the engine a RUN reply waits for
  reg rw_skip;  // RUN reply: the cycle in which the strobe is still in the pipeline register

  // Start a byte whenever one is waiting and the transmitter is free. The
  // transmitter's busy rises the cycle after start, so the next byte simply
  // waits for busy to fall again.
  assign tx_start = (rstate == R_SEND) && !tx_busy;
  always @(*) begin
    case (ridx)
      5'd0: tx_data = r_status;
      5'd1: tx_data = r_data;
      default: tx_data = ridx[0] ? vf_data[7:0] : vf_data[15:8];  // drain slots, high byte first
    endcase
  end
  // A drained slot leaves the FIFO as its low byte starts (uart_tx samples
  // the byte in that same cycle).
  assign h_vf_pop = tx_start && (ridx >= 5'd2) && ridx[0];

  // ---------------------------------------------------------------------------
  // Command decode (combinational, used in the cycle the 4th byte arrives)
  // ---------------------------------------------------------------------------
  wire [7:0] cmd = b0, a = b1, bb = b2, c = rx_data;
  // The engine the packet names. 'W' / 'w' carry it in the command byte (0 /
  // 1); 'r' and 'C' in sel (sel 1 + e; for 'r' sel 0, the global CRC address
  // 0x80 + e); every other engine command in A. pe may be out of range: then
  // the command is NAK'd.
  reg [7:0] pe;
  always @(*) begin
    case (cmd)
      C_W: pe = 8'd0;
      C_W1: pe = 8'd1;
      C_RD: pe = (a == 8'd0) ? {7'd0, bb == 8'h81} : a - 8'd1;
      C_CRC: pe = (a == 8'd0) ? 8'd0 : a - 8'd1;
      default: pe = a;
    endcase
  end
  // (h_e, the engine select engine_sys sees, is assigned below with the pipeline register)
  wire e_ok = (pe <= 8'd1);  // engine 0 (Referee) or 1 (Player)
  wire ref_ok = (a == 8'd0);  // the Referee-only commands: engine 0
  wire e_halted = halted[pe[0]];
  // An engine's image is read only if it was halted in the previous cycle too:
  // its program memory (an SRAM, src/pmem.v) holds the word at the readback
  // address from the second halted cycle on (in the first it still holds the
  // last fetched word, or the RUN check's).
  reg [1:0] halted_q;
  always @(posedge clk) halted_q <= rst_n ? halted : 2'b00;
  wire rd_ok = e_halted && halted_q[pe[0]];
  wire [9:0] img_n = pe[0] ? IMG_N1 : IMG_N0;  // engine pe's image words
  // Post-tag diff 4 (SRAM step 2): each engine's bank, the top 2 bits of its
  // 10-bit image address ('H'). Host addressing state: reset sets 0, 'H' e 1 b
  // sets it (in the packet cycle; 2 flip-flops each, no fan-out problem), and
  // nothing else changes it (RUN, HALT, PC_FAULT do not).
  reg [1:0] bank0, bank1;
  wire [1:0] bank_e = pe[0] ? bank1 : bank0;  // the addressed engine's ('W' / 'w' / 'H')
  // An engine read's 10-bit address. 'r' names engine sel - 1 (sel 1 or 2: an
  // engine read; anything else is global or NAK'd), so sel's bit 1 picks the
  // bank directly, without pe's subtract: this address goes to both engines'
  // registered read address (ra) in every cycle, as the packet bytes did before.
  wire [9:0] raddr = {a[1] ? bank1 : bank0, bb};
  wire all_halted = &halted;
  wire [3:0] drain_n = (bb < {4'd0, vf_count}) ? bb[3:0] : vf_count;  // min(max, FIFO level <= 8)
  // (crc_got_g / crc_got_e / h_rdata come from engine h_e)
  wire [15:0] rd_word = (a == 8'd0) ? (bb[7] ? crc_got_g : h_grdata) : ((raddr == E_CRC) ? crc_got_e : h_rdata);
  wire [9:0] waddr = {bank_e, a};  // 'W' / 'w': the image address
  wire [15:0] new_div = {a, bb};

  reg [7:0] st, dt;  // reply for this packet
  always @(*) begin
    st = ACK;
    dt = 8'h00;
    case (cmd)
      C_ID: dt = ID;
      C_G: begin
        dt = a;
        if (!all_halted || a > 8'd7) st = NAK;
      end
      C_W, C_W1: begin
        dt = a;
        if (!e_halted || waddr >= img_n) st = NAK;
      end
      C_RD: begin
        dt = c[0] ? rd_word[15:8] : rd_word[7:0];
        if (a > 8'd2) st = NAK;
        else if (a == 8'd0) begin  // global: words 0..7, computed CRCs 0x80 / 0x81
          if (!all_halted || (bb > 8'd7 && bb != 8'h80 && bb != 8'h81)) st = NAK;
        end else if (!rd_ok || (raddr >= img_n && raddr != E_CRC)) st = NAK;
      end
      C_CRC: begin
        dt = a;
        if (a > 8'd2 || (a == 8'd0 ? !all_halted : !e_halted)) st = NAK;
      end
      C_RUN: begin
        dt = {7'd0, bb[0]};
        if (!e_ok || (bb[0] && !e_halted)) st = NAK;
      end
      C_PUSH: begin
        dt = bb;
        if (!e_ok || in_full) st = NAK;
      end
      C_POP: begin
        dt = out_data;  // (an empty FIFO is NAK'd: then dt = cmd below, never its stale storage)
        if (!e_ok || out_empty) st = NAK;
      end
      C_DRAIN: begin
        dt = {4'd0, drain_n};
        if (!ref_ok) st = NAK;
      end
      C_SLATCH, C_SCLR: begin
        dt = bb;
        // slot 0..15 (RTL v1 slice 10: every bound has counters; the slot is bb[3:0])
        if (!ref_ok || bb > 8'd15) st = NAK;
      end
      C_SREAD: begin
        dt = c[0] ? stats_rdata[15:8] : stats_rdata[7:0];
        // idx 0..5: pass, viol, indet, min, max, poisoned (slice 10 added word 5)
        if (!ref_ok || bb > 8'd5) st = NAK;
      end
      C_LOST: begin
        dt = lost;
        if (!ref_ok) st = NAK;
      end
      C_BAUD: begin
        dt = bb;
        if (new_div < 16'd6) st = NAK;
      end
      C_Q: begin
        case (bb[1:0])
          2'd0: dt = {status[6:0], ni};
          2'd1: dt = {overrun, 7'd0};
          2'd2: dt = {status[8], 7'd0};
          default: dt = {4'd0, missed};  // sel 3: a pure read, it clears nothing
        endcase
        if (!e_ok || bb > 8'd3 || (bb == 8'd3 && !ref_ok)) st = NAK;
      end
      C_BANK: begin  // 'H' e op bank: op 0 read, op 1 set (ACK data = the bank)
        dt = bb[0] ? c : {6'd0, bank_e};
        if (!e_ok || bb > 8'd1 || (bb[0] && c > 8'd3)) st = NAK;
      end
      default: st = NAK;
    endcase
    // Every NAK carries the command byte as its data (0b, diff 23), so a
    // refused command never returns what it was refused: e.g. a NAK'd 'r'
    // must not return the addressed word (an unwritten image word is stale
    // flip-flop contents), a NAK'd 'p' not the empty FIFO's storage.
    if (st == NAK) dt = cmd;
  end

  wire exec = packet && !replying;  // a packet we will act on
  wire go = exec && (st == ACK);  // ... and carry out

  // Actions, decoded in the packet cycle ...
  wire d_gwe = go && cmd == C_G;
  wire d_gcrc_we = go && cmd == C_CRC && a == 8'd0;  // (engine e: d_crc_we)
  wire d_we = go && (cmd == C_W || cmd == C_W1);
  wire d_crc_we = go && cmd == C_CRC && a != 8'd0;
  wire d_run = go && cmd == C_RUN && bb[0];
  wire d_halt = go && cmd == C_RUN && !bb[0];
  wire d_in_push = go && cmd == C_PUSH;
  wire d_out_pop = go && cmd == C_POP;
  wire d_slatch = go && cmd == C_SLATCH;
  wire d_sclr = go && cmd == C_SCLR;

  // ... and carried out one cycle later from this pipeline register (0b, diff
  // 21; see the Rules above). The strobes are registered every cycle, so each
  // is a one-cycle pulse; the operands are captured with the packet. All the
  // write data of every command is {B, C}, so one 16-bit register serves them.
  reg q_gwe, q_gcrc_we, q_we, q_crc_we, q_run, q_halt, q_in_push, q_out_pop, q_slatch, q_sclr;
  reg q_e;           // the engine the action is for
  reg [2:0] q_gwaddr;  // global word address ('G')
  reg [9:0] q_addr;    // engine image address ('W' / 'w': {bank, A})
  reg [15:0] q_wdata;  // {B, C}
  always @(posedge clk) begin
    if (!rst_n) begin
      {q_gwe, q_gcrc_we, q_we, q_crc_we, q_run, q_halt, q_in_push, q_out_pop, q_slatch, q_sclr} <= 10'd0;
      q_e <= 1'b0;
      q_gwaddr <= 3'd0;
      q_addr <= 10'd0;
      q_wdata <= 16'd0;
    end else begin
      {q_gwe, q_gcrc_we, q_we, q_crc_we, q_run, q_halt, q_in_push, q_out_pop, q_slatch, q_sclr} <=
          {d_gwe, d_gcrc_we, d_we, d_crc_we, d_run, d_halt, d_in_push, d_out_pop, d_slatch, d_sclr};
      if (exec) begin
        q_e <= pe[0];
        q_gwaddr <= a[2:0];
        q_addr <= waddr;
        q_wdata <= {bb, c};
      end
    end
  end
  // An action is going out this cycle. Then the engine select and the global
  // address shared with the read side carry the action's registered values;
  // in every other cycle (every packet cycle, where reads and their clears
  // happen: a packet is at least 40 cycles after the previous one) they carry
  // the packet's own fields, exactly as before.
  wire q_act = q_gwe | q_gcrc_we | q_we | q_crc_we | q_run | q_halt | q_in_push | q_out_pop | q_slatch | q_sclr;
  assign h_e = q_act ? q_e : pe[0];
  assign h_gaddr = q_gwe ? q_gwaddr : bb[2:0];  // write address, or the 'r' read address
  assign h_gwe = q_gwe;
  assign h_gwdata = q_wdata;
  assign h_gcrc_we = q_gcrc_we;
  assign h_gcrc = q_wdata;
  assign h_we = q_we;
  assign h_addr = q_addr;
  assign h_wdata = q_wdata;
  assign h_raddr = raddr;
  assign h_crc_we = q_crc_we;
  assign h_crc = q_wdata;
  assign h_run = q_run;
  assign h_halt = q_halt;
  assign h_in_push = q_in_push;
  assign h_in_data = q_wdata[15:8];
  assign h_out_pop = q_out_pop;
  assign h_stats_latch = q_slatch;
  assign h_stats_clear = q_sclr;
  assign h_stats_slot = q_wdata[11:8];  // (16 bounds since RTL v1 slice 10)
  assign h_stats_idx = bb[2:0];  // read side ('s'): packet cycle
  // read-and-clear: in the packet cycle, together with the read (0b, diff 6)
  assign h_lost_clear = go && cmd == C_LOST && bb[0];
  assign h_status_clear = go && cmd == C_Q && bb[1:0] == 2'd0;
  assign h_fault_clear = go && cmd == C_Q && bb[1:0] == 2'd2;

  always @(posedge clk) begin
    if (!rst_n) begin
      b0 <= 8'd0;
      b1 <= 8'd0;
      b2 <= 8'd0;
      nbytes <= 2'd0;
      idle <= {TIMEOUT_W{1'b0}};
      rstate <= R_IDLE;
      r_status <= 8'd0;
      r_data <= 8'd0;
      r_e <= 1'b0;
      rw_skip <= 1'b0;
      ridx <= 5'd0;
      rlen <= 5'd0;
      overrun <= 1'b0;
      baud_pend <= 1'b0;
      div_next <= DIV_RESET[15:0];
      div <= DIV_RESET[15:0];
      bank0 <= 2'd0;
      bank1 <= 2'd0;
    end else begin
      // Byte collection, timeout and framing-error resync.
      if (rx_ferr || (nbytes != 2'd0 && timed_out)) begin
        nbytes <= 2'd0;
        idle   <= {TIMEOUT_W{1'b0}};
      end else if (rx_valid) begin
        case (nbytes)
          2'd0: b0 <= rx_data;
          2'd1: b1 <= rx_data;
          2'd2: b2 <= rx_data;
          default: ;
        endcase
        nbytes <= nbytes + 2'd1;  // wraps to 0 after the 4th byte
        idle   <= {TIMEOUT_W{1'b0}};
      end else if (nbytes != 2'd0) begin
        idle <= idle + 1'b1;
      end

      // Execute a complete packet.
      if (packet && replying) overrun <= 1'b1;
      if (exec) begin
        r_status <= st;
        r_data   <= dt;
        ridx     <= 5'd0;
        rlen     <= (go && cmd == C_DRAIN) ? 5'd2 + {drain_n, 1'b0} : 5'd2;
        // RUN: hold the reply until the image check is over. The RUN strobe
        // reaches the engine next cycle (pipeline register), so `checking` is
        // high only from the cycle after that: skip one cycle before looking.
        rstate   <= d_run ? R_RUNWAIT : R_SEND;
        rw_skip  <= d_run;
        r_e      <= pe[0];
`ifdef HOST_PORT_MUTANT_Q3
        // Negative control for formal/host_port.sby: the test before sel 3 existed.
        if (go && cmd == C_Q && bb[0]) overrun <= 1'b0;
`else
        if (go && cmd == C_Q && bb[1:0] == 2'd1) overrun <= 1'b0;  // (sel 1 only: sel 3 clears nothing)
`endif
        if (go && cmd == C_BANK && bb[0] && !pe[0]) bank0 <= c[1:0];
        if (go && cmd == C_BANK && bb[0] && pe[0]) bank1 <= c[1:0];
        if (go && cmd == C_BAUD) begin
          baud_pend <= 1'b1;
          div_next  <= new_div;
        end
      end

      if (rstate == R_RUNWAIT && rw_skip) begin
        rw_skip <= 1'b0;
      end else if (rstate == R_RUNWAIT && !checking[r_e]) begin
        r_status <= running[r_e] ? ACK : NAK;
        if (!running[r_e]) r_data <= C_RUN;  // a refused RUN: NAK, 'R' (diff 23)
        rstate   <= R_SEND;
      end

      // Reply sequencing.
      if (tx_start) begin
        ridx <= ridx + 5'd1;
        if (ridx + 5'd1 == rlen) rstate <= R_IDLE;
      end

      // A new baud rate takes effect once the reply is completely sent.
      if (baud_pend && rstate == R_IDLE && !tx_busy) begin
        div <= div_next;
        baud_pend <= 1'b0;
      end
    end
  end

  wire _unused = &{1'b0, status[7], c[7:2], pe[7:1], bb[7:2]};

`ifdef FORMAL
  // ===========================================================================
  // 'Q' sel 3, the `missed` flags (post-tag diff 7), proved by formal/host_port.sby
  // with every input free: the reply is the four flags of the packet cycle, and
  // reading them has no other effect.
  // ===========================================================================
  reg f_init = 1'b1;
  always @(posedge clk) f_init <= 1'b0;
  always @(*) if (f_init) assume (!rst_n);

  wire f_q = exec && cmd == C_Q;
  wire f_q3 = f_q && bb == 8'd3;
  always @(*) begin
    if (rst_n && f_q3) begin
      // no action now (the read-and-clear strobes), none decoded for the next cycle
      assert (!h_status_clear && !h_fault_clear && !h_lost_clear && !h_vf_pop);
      assert (!d_gwe && !d_gcrc_we && !d_we && !d_crc_we && !d_run && !d_halt && !d_in_push && !d_out_pop && !d_slatch && !d_sclr);
      assert ((st == ACK) == (a == 8'd0));  // the Player has no judge channels
    end
    // the other selectors keep their one clear each
    if (rst_n && f_q && e_ok) begin
      assert (h_status_clear == (bb == 8'd0));
      assert (h_fault_clear == (bb == 8'd2));
    end
  end
  always @(posedge clk) begin
    if (!f_init && $past(rst_n) && rst_n) begin
      if ($past(f_q3)) begin
        assert (overrun == $past(overrun) && div_next == $past(div_next) && bank0 == $past(bank0) && bank1 == $past(bank1));
        assert (rstate == R_SEND && rlen == 5'd2 && ridx == 5'd0);
        if ($past(a) == 8'd0) assert (r_status == ACK && r_data == {4'd0, $past(missed)});
        else assert (r_status == NAK && r_data == C_Q);
      end
      if ($past(f_q && e_ok && bb == 8'd1)) assert (!overrun && r_data == {$past(overrun), 7'd0});
      // overrun falls only on an accepted sel 1
      if ($past(overrun) && !overrun) assert ($past(f_q && e_ok && bb == 8'd1));
      cover ($past(f_q3) && r_status == ACK && r_data == 8'h0A && overrun);
      cover ($past(f_q3) && r_status == NAK);
    end
  end
`endif

endmodule

`default_nettype wire
