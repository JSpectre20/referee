// SPDX-License-Identifier: Apache-2.0
// The chip in the browser: src/*.v (unchanged, through Verilator) with what a demo board would give it: a clock,
// a host on the serial port, wires, and devices on the wires. No verdict is computed here: every one is read
// from the chip's own counters. demo/build.py compiles this file to WebAssembly for the page and to a shared
// library for the tests that compare it with Icarus Verilog.
//
// One tick() is one clock cycle: the wires settle from the chip's outputs, the outside drivers and the pulls;
// the chip samples them on the rising edge; then the trace is taken.
#include "Vchip.h"
#include "Vchip___024root.h"
#include <cstdint>
#include <cstring>
#include <new>

#define API extern "C" __attribute__((used, visibility("default")))
#define R(x) root->tt_um_shreyansh_referee__DOT__##x
#define E0(x) R(u_sys__DOT__u_eng0__DOT__##x)

#ifdef __EMSCRIPTEN__  // Verilator's thread helpers ask for these; the page's chip has one thread
#include <pthread.h>
#include <sched.h>
extern "C" int pthread_getaffinity_np(pthread_t, size_t, cpu_set_t*) { return -1; }
extern "C" int pthread_setaffinity_np(pthread_t, size_t, const cpu_set_t*) { return -1; }
extern "C" int sched_getcpu(void) { return 0; }
#endif

static VerilatedContext* ctx;
static Vchip* top;
static Vchip___024root* root;

struct Ext { uint32_t cycle; uint8_t bit, drive, value, pad; };       // an outside driver changes
struct Patch { uint32_t from, to; uint8_t bit, value, on, pad; };    // a wire is forced (the visitor pulled an edge)
struct Judged { int32_t cycle, slot, verdict, m, x_age, y_age, flags, limit; };

// Everything outside the chip, in one block so that save() and load() can copy it.
struct World {
  uint32_t cycle, div;
  uint8_t tx_line; uint32_t tx_timer; int32_t tx_bit; uint8_t tx_byte;
  uint8_t txq[64]; uint32_t tx_r, tx_w;
  int32_t rx_bit; uint32_t rx_timer; uint8_t rx_shift, rx_prev;
  uint8_t rxq[256]; uint32_t rx_r, rx_w;
  uint8_t ui, pull, ext_drive, ext_value, wires;
  uint32_t ext_i;
  // an I2C target with 256 bytes behind it (24C02 style), on two uio pads
  uint8_t t_on, t_sda, t_scl, t_addr, t_low, p_sda, p_scl, t_state, t_shift, t_bits, t_ptr, t_first, t_rw, t_acked;
  uint32_t t_hold; uint8_t t_next;
  uint8_t t_mem[256];
} W;

static const uint32_t MAXC = 1u << 19, MAXJ = 1u << 15, MAXT = 6u << 20, MAXE = 1u << 14;
static uint32_t t_pins[MAXC], t_pcs[MAXC], t_off[MAXC + 1];
static uint16_t t_tog[MAXT];
static Judged t_judged[MAXJ];
static Ext ext[MAXE];
static Patch patch[64];
static uint8_t playbuf[1 << 20];
static uint32_t n_trace, n_judged, n_tog, n_ext, n_patch, trace_on, trace_full;

#include "flops.inc"  // generated: static inline void flops(uint32_t*) packs every placed flip-flop, FLOP_WORDS words

static uint32_t f_now[FLOP_WORDS], f_old[FLOP_WORDS];

static void i2c_target() {
  if (!W.t_on) return;
  uint8_t sda = W.wires >> W.t_sda & 1, scl = W.wires >> W.t_scl & 1;
  if (W.t_hold && --W.t_hold == 0) W.t_low = W.t_next;                 // SDA changes 500 ns after SCL fell
  if (scl && W.p_scl && sda != W.p_sda) {                              // START / STOP
    W.t_state = sda ? 0 : 1; W.t_bits = 0; W.t_shift = 0; W.t_low = 0; W.t_hold = 0; W.t_acked = 0;
  } else if (scl && !W.p_scl && W.t_state) {                           // SCL rise: sample
    if (W.t_bits < 8 && !(W.t_state == 3)) W.t_shift = W.t_shift << 1 | sda;
    if (W.t_bits == 8 && W.t_state == 3 && sda) W.t_state = 0;         // the controller refused more
    W.t_bits++;
  } else if (!scl && W.p_scl && W.t_state) {                           // SCL fall: drive
    uint8_t low = 0;
    if (W.t_bits == 8 && W.t_state != 3) {                             // our acknowledge
      W.t_acked = W.t_state == 2 || (W.t_shift >> 1) == W.t_addr;
      low = W.t_acked;
      if (W.t_acked && W.t_state == 2) { if (W.t_first) { W.t_ptr = W.t_shift; W.t_first = 0; } else W.t_mem[W.t_ptr++] = W.t_shift; }
      if (W.t_state == 1) W.t_rw = W.t_shift & 1;
    } else if (W.t_bits == 9) {
      W.t_bits = 0;
      if (!W.t_acked) W.t_state = 0;
      else if (W.t_state == 1) { W.t_state = W.t_rw ? 3 : 2; W.t_first = 1; }
      if (W.t_state == 3) W.t_shift = W.t_mem[W.t_ptr++];
      W.t_acked = W.t_state == 3;
    }
    if (W.t_state == 3 && W.t_bits < 8) low = !(W.t_shift >> (7 - W.t_bits) & 1);
    W.t_next = low; W.t_hold = 30;
  }
  W.p_sda = sda; W.p_scl = scl;
}

static inline void uart_out() {  // the host's transmitter
  if (W.tx_timer) { W.tx_timer--; return; }
  if (W.tx_bit < 0) {
    if (W.tx_r == W.tx_w) return;
    W.tx_byte = W.txq[W.tx_r++ & 63]; W.tx_bit = 0; W.tx_line = 0;
  } else if (++W.tx_bit <= 8) W.tx_line = W.tx_byte >> (W.tx_bit - 1) & 1;
  else if (W.tx_bit == 9) W.tx_line = 1;
  else { W.tx_bit = -1; return uart_out(); }
  W.tx_timer = W.div - 1;
}
static inline void uart_in(uint8_t line) {  // the host's receiver
  if (W.rx_bit < 0) { if (W.rx_prev && !line) { W.rx_bit = 0; W.rx_timer = W.div + W.div / 2 - 1; } }
  else if (W.rx_timer) W.rx_timer--;
  else if (W.rx_bit < 8) { W.rx_shift = W.rx_shift >> 1 | line << 7; W.rx_bit++; W.rx_timer = W.div - 1; }
  else { W.rxq[W.rx_w++ & 255] = W.rx_shift; W.rx_bit = -1; }
  W.rx_prev = line;
}

#ifndef __EMSCRIPTEN__
// (tests only) device models written in Python: called after each cycle with the wires, they answer what they drive in
// the next one: drive | value << 8
typedef uint32_t (*Hook)(uint32_t cycle, uint32_t wires);
static Hook hook;
API void set_hook(Hook h) { hook = h; }
API void ext_now(uint32_t drive, uint32_t value) { W.ext_drive = drive; W.ext_value = value; }
#endif

static inline void tick() {
  uart_out();
  while (W.ext_i < n_ext && ext[W.ext_i].cycle <= W.cycle) {
    const Ext& e = ext[W.ext_i++];
    W.ext_drive = (W.ext_drive & ~(1 << e.bit)) | e.drive << e.bit;
    W.ext_value = (W.ext_value & ~(1 << e.bit)) | e.value << e.bit;
  }
  uint8_t out = root->uio_out, oe = root->uio_oe, w = W.pull;
  w = (w & ~W.ext_drive) | (W.ext_value & W.ext_drive);
  if (W.t_low) w &= ~(1 << W.t_sda);
  w = (w & ~oe) | (out & oe & (W.ext_drive ? (uint8_t)~(W.ext_drive & ~W.ext_value) : 0xff));
  if (W.t_low) w &= ~(1 << W.t_sda);
  for (uint32_t i = 0; i < n_patch; i++)
    if (patch[i].on && W.cycle >= patch[i].from && W.cycle < patch[i].to)
      w = (w & ~(1 << patch[i].bit)) | patch[i].value << patch[i].bit;
  W.wires = w;
  i2c_target();
  root->uio_in = w;
  root->ui_in = (W.ui & 0xf7) | W.tx_line << 3;
  root->clk = 0; top->eval();
  bool j = E0(j_v) && E0(j_push) != 3;  // a reporting JUDGE is in its second cycle: the chip counts it on this edge
  uint32_t b = E0(j_b); uint16_t p0 = 0, v0 = 0; Judged J;
  if (j) {
    p0 = E0(st_pass)[b]; v0 = E0(st_viol)[b];
    uint16_t now = R(u_sys__DOT__now);
    J = {(int32_t)W.cycle, (int32_t)b, 0, (int16_t)E0(j_m), (uint16_t)(now - E0(X)), (uint16_t)(now - E0(Y)),
         E0(j_fx) | E0(j_fy) << 1 | E0(j_tagbad) << 2 | E0(j_ord) << 3 | E0(j_poison) << 4 | E0(j_one) << 5, 0};
  }
  if (trace_on && n_trace < MAXC) {
    t_pins[n_trace] = root->ui_in | w << 8 | root->uo_out << 16 | (uint32_t)oe << 24;
    t_pcs[n_trace] = E0(pc) | (R(u_sys__DOT__running) & 1) << 15 | R(u_sys__DOT__u_eng1__DOT__pc) << 16 |
                     (uint32_t)(R(u_sys__DOT__running) >> 1 & 1) << 31;
  }
  root->clk = 1; top->eval();
  if (j) {
    J.verdict = E0(st_pass)[b] != p0 ? 1 : E0(st_viol)[b] != v0 ? 2 : 0;  // the counter that moved is the verdict
    if (trace_on && n_judged < MAXJ) t_judged[n_judged++] = J;
  }
  uart_in(root->uo_out >> 4 & 1);
  if (trace_on) {
    if (n_trace < MAXC) {
      t_off[n_trace] = n_tog;
      if (trace_on & 2) {
        flops(f_now);
        for (int k = 0; k < FLOP_WORDS; k++)
          for (uint32_t d = f_now[k] ^ f_old[k]; d; d &= d - 1)
            if (n_tog < MAXT) t_tog[n_tog++] = k * 32 + __builtin_ctz(d);
        memcpy(f_old, f_now, sizeof f_now);
      }
      t_off[++n_trace] = n_tog;
    } else trace_full = 1;
  }
  W.cycle++;
#ifndef __EMSCRIPTEN__
  if (hook) { uint32_t r = hook(W.cycle, w); W.ext_drive = r; W.ext_value = r >> 8; }
#endif
}

API void chip_init() {
  if (!ctx) { ctx = new VerilatedContext; top = new Vchip{ctx, ""}; root = top->rootp; }
  memset(&W, 0, sizeof W);
  W.div = 521; W.tx_line = 1; W.rx_prev = 1; W.tx_bit = W.rx_bit = -1; W.ui = 0xf0; W.pull = 0xff; W.wires = 0xff;
  W.p_sda = W.p_scl = 1;
  memset(W.t_mem, 0xff, sizeof W.t_mem);
  root->ena = 1; root->rst_n = 0;
  for (int i = 0; i < 20; i++) tick();
  root->rst_n = 1;
  for (int i = 0; i < 20; i++) tick();
}
API void run(uint32_t n) { while (n--) tick(); }
API uint32_t cycles() { return W.cycle; }
API void set_cycle(uint32_t c) { W.cycle = c; }
API void set_ui(uint32_t v) { W.ui = v; }
API void set_pull(uint32_t v) { W.pull = v; }
API uint32_t wires() { return W.wires; }

// One host command: four bytes out, two back (+ `extra`). Returns status << 8 | data, or 0xffffffff if nothing came.
API uint32_t cmd(uint32_t b0, uint32_t b1, uint32_t b2, uint32_t b3) {
  W.rx_r = W.rx_w;
  uint8_t b[4] = {(uint8_t)b0, (uint8_t)b1, (uint8_t)b2, (uint8_t)b3};
  for (int i = 0; i < 4; i++) W.txq[W.tx_w++ & 63] = b[i];
  for (uint32_t t = 0; t < 120 * W.div + 4000 && W.rx_w - W.rx_r < 2; t++) tick();
  if (W.rx_w - W.rx_r < 2) return 0xffffffff;
  for (uint32_t t = 0; t < W.div; t++) tick();  // the stop bit
  uint32_t r = W.rxq[W.rx_r++ & 255] << 8; r |= W.rxq[W.rx_r++ & 255];
  return r;
}
API uint32_t rx_wait(uint32_t n) {  // more reply bytes (the verdict drain)
  for (uint32_t t = 0; t < 12 * W.div * (n + 1) && W.rx_w - W.rx_r < n; t++) tick();
  return W.rx_w - W.rx_r;
}
API uint32_t rx_byte() { return W.rx_r == W.rx_w ? 0xffffffff : W.rxq[W.rx_r++ & 255]; }
API void set_div(uint32_t d) { W.div = d; }

API void ext_clear() { n_ext = 0; W.ext_i = 0; W.ext_drive = W.ext_value = 0; }
API void ext_add(uint32_t cycle, uint32_t bit, uint32_t drive, uint32_t value) {
  if (n_ext < MAXE) ext[n_ext++] = {cycle, (uint8_t)bit, (uint8_t)drive, (uint8_t)value, 0};
}
API void patch_clear() { n_patch = 0; }
API void patch_add(uint32_t bit, uint32_t from, uint32_t to, uint32_t value) {
  if (n_patch < 64) patch[n_patch++] = {from, to, (uint8_t)bit, (uint8_t)value, 1, 0};
}
API void target(uint32_t on, uint32_t sda, uint32_t scl, uint32_t addr) { W.t_on = on; W.t_sda = sda; W.t_scl = scl; W.t_addr = addr; W.t_low = 0; W.t_state = 0; }
API uint32_t target_mem(uint32_t a) { return W.t_mem[a & 255]; }

API uint8_t* play_buffer() { return playbuf; }
API void play(uint32_t n) { for (uint32_t i = 0; i < n; i++) { W.ui = playbuf[i]; tick(); } }  // one ui_in byte per cycle

API void trace_start(uint32_t mode) {  // 1 pins, program counters, verdicts; 3 also every flip-flop that changes
  n_trace = n_judged = n_tog = trace_full = 0; t_off[0] = 0; trace_on = mode; flops(f_old);
}
API void trace_stop() { trace_on = 0; }
API uint32_t trace_len() { return n_trace; }
API uint32_t judged_len() { return n_judged; }
API uint32_t toggles_len() { return n_tog; }
API uint32_t trace_overflow() { return trace_full; }
API uint32_t* trace_pins() { return t_pins; }
API uint32_t* trace_pcs() { return t_pcs; }
API uint32_t* trace_offsets() { return t_off; }
API uint16_t* trace_toggles() { return t_tog; }
API Judged* trace_judged() { return t_judged; }

// Snapshots of the whole world. The chip's block holds two pointers of this instance: they are kept as they are.
static const int SLOTS = 6;
struct Saved { World w; alignas(64) uint8_t chip[sizeof(Vchip___024root)]; };
static Saved saved[SLOTS];
API void save(uint32_t s) { saved[s].w = W; memcpy(saved[s].chip, (void*)root, sizeof *root); }
API void load(uint32_t s) {
  auto syms = root->vlSymsp; auto name = root->vlNamep;
  W = saved[s].w; memcpy((void*)root, saved[s].chip, sizeof *root);
  *const_cast<Vchip__Syms**>(&root->vlSymsp) = syms; *const_cast<const char**>(&root->vlNamep) = name;
}
API uint8_t* saved_block(uint32_t s) { return (uint8_t*)&saved[s]; }
API uint32_t saved_size() { return sizeof(Saved); }
