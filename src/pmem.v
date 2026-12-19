/*
 * pmem: an engine's program memory, one IHP SRAM macro (RM_IHPSG13_1P_512x16).
 *
 * One port, registered read: the address (and a write) are taken on a rising
 * clock edge and q is the word at that address from then until the next edge
 * (a write passes through: q is the new word). The engine presents the address
 * of the word it needs in the NEXT cycle (the next pc while running, the next
 * readback / RUN-check address while halted or checking), so q is always the
 * word it uses in this cycle, with no extra cycle anywhere (see src/engine.v,
 * "Program memory").
 *
 * The macro is a black box for synthesis (src/sram_512x16_bb.v); simulation
 * uses IHP's behavioural model (test/models/, -DFUNCTIONAL). Formal uses the
 * model below instead: WORDS words with free initial contents (so the proofs
 * hold for every program), the same registered-read and write-through
 * behaviour, and the two observation ports the engine's properties read.
 */
`default_nettype none

module pmem #(
    parameter integer WORDS = 128  // formal model only: words that exist (the engine's size)
) (
    input  wire        clk,
    input  wire        we,    // write din at addr on this edge (q becomes din)
    input  wire [ 8:0] addr,  // the word q holds after this edge
    input  wire [15:0] din,
    output wire [15:0] q
`ifdef FORMAL
    ,
    output reg  [ 8:0] f_raddr,  // the address q was read from (the last edge's addr)
    input  wire [ 8:0] f_widx,   // any word, for the engine's image properties
    output wire [15:0] f_word    // its contents now
`endif
);

`ifdef FORMAL
  reg [15:0] mem[0:WORDS-1];
  always @(posedge clk) begin
    if (we && addr < WORDS) mem[addr] <= din;
    f_raddr <= addr;
  end
  // A read of a word that does not exist returns 0 (the engine never fetches
  // one: pc < PROG_WORDS is proved; readback past the program uses other ports)
  assign q = (f_raddr < WORDS) ? mem[f_raddr] : 16'd0;
  assign f_word = (f_widx < WORDS) ? mem[f_widx] : 16'd0;
`else
  RM_IHPSG13_1P_512x16_c2_bm_bist u_sram (
      .A_CLK(clk),
      .A_MEN(1'b1),
      .A_WEN(we),
      .A_REN(1'b1),        // with A_WEN: write-through
      .A_ADDR(addr),
      .A_DIN(din),
      .A_DLY(1'b1),        // timing trim: must be tied high (the libraries assume it)
      .A_DOUT(q),
      .A_BM(16'hffff),     // whole-word writes
      .A_BIST_CLK(1'b0),
      .A_BIST_EN(1'b0),
      .A_BIST_MEN(1'b0),
      .A_BIST_WEN(1'b0),
      .A_BIST_REN(1'b0),
      .A_BIST_ADDR(9'd0),
      .A_BIST_DIN(16'd0),
      .A_BIST_BM(16'd0)
  );
  wire _unused = &{1'b0, WORDS[0]};
`endif

endmodule

`default_nettype wire
