; Write-only quad SPI (a variant of SPI): the host side of Winbond W25Q80BV
; commands such as Write Enable (06h) and Quad Page Program (32h), mode 0 at
; 100 kHz, 60 MHz Player. Six push-pull outputs: uio0 /CS, uio1 CLK, uio2..5
; IO0..IO3. No reads and no turnaround (a pin's direction cannot change while
; a program runs), so status polling is the host's: wait at least tPP max
; (4 ms) after a program before the next command. The flash's QE bit must
; already be set; a real flash must not be wired for programming here.
;
; Host: (byte, flag) pairs. Flag 0 = single-lane byte (IO0, MSB first), 1 =
; the same and the last of the transaction, 2 = quad byte (IO3..IO0 carry bits
; 7..4, then 3..0), 3 = the same and the last. /CS falls before the first
; byte and rises after the last; then OUT 0. A late byte only pauses CLK low
; with /CS held (SPI allows clock rates down to D.C.).
;
; Mode 0: CLK idle low; data change at least LAG clocks after a falling edge
; (more after the bookkeeping between bytes: a longer low is allowed), the
; four lanes at least LANE-1 clocks apart, all at least 200 clocks before the next rise.
; Start the Player first.
.clock_hz 60e6
.equ CS 0
.equ CLK 1
.equ IO0 2
.equ IO1 3
.equ IO2 4
.equ IO3 5
.equ HALF 300                   ; 100 kHz
.equ LAG 20                     ; data change after a falling edge
.equ LANE 10                    ; between lanes
.equ CSS 30                     ; /CS fall to the first data change
.equ CSH 300                    ; the last CLK fall to /CS rise
.equ DESEL 600                  ; /CS high at least this long (tSHSL2 is 100 ns)

        set  CS, 1
        set  CLK, 0
        set  IO0, 0
        set  IO1, 0
        set  IO2, 0
        set  IO3, 0
idle:   pull hi                 ; the byte
        je   idle
fl:     pull                    ; its flag
        je   fl
        set  CS, 0
        mark
        waitd CSS
disp:   cmp  2, o
        jc   quad
        cmp  3, o
        jc   quad
        ldrc 7                  ; single lane, eight bits
sbit:   sho  IO0, msb
        waitd HALF-LAG
        set  CLK, 1
        waitd HALF
        set  CLK, 0
        waitd LAG
        loop sbit
        cmp  1, hi, o           ; after eight shifts the flag is in SRO[15:8]
        jc   endtx
        jmp  next
quad:   ldrc 1                  ; two nibbles
        mark                    ; lanes are spaced from here, not from a late DL
qnib:   sho  IO3, msb
        waitd LANE
        sho  IO2, msb
        waitd LANE
        sho  IO1, msb
        waitd LANE
        sho  IO0, msb
        waitd HALF-LAG-3*LANE
        set  CLK, 1
        waitd HALF
        set  CLK, 0
        waitd LAG
        loop qnib
        cmp  3, hi, o
        jc   endtx
next:   pull hi                 ; CLK stays low while the host is late
        je   next
nfl:    pull
        je   nfl
        mark
        jmp  disp
endtx:  waitd CSH-LAG
        set  CS, 1
        waitd DESEL
        ldsr 0
        push o
        jmp  idle
