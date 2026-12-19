; CAN 2.0A / 2.0B transmitter (data and remote frames), Player engine. The chip has no bit-stuffing
; hardware: this program stuffs, and it gives way when it loses arbitration.
;
; Pins: TX drives the bus (open drain on a shared wire, or push-pull to a transceiver's TXD); RX reads
; it back (the same pin, or the transceiver's RXD). S is a spare push-pull uio pin: each bit goes there
; first and is read back, because that is how this instruction set learns the value of a bit it is about
; to send. S also shows the frame without its stuff bits.
;
; Host protocol (IN FIFO), per frame. The frame's bits from SOF (a 0) to the last data bit are sent
; MSB first. Their number is not a multiple of 8, so the first byte holds the odd ones, left-aligned:
;   N      how many whole bytes follow the first one (2..12)
;   pad    0x1F: 3 bits in the first byte (2.0A: SOF, ID10, ID9); 0x01: 7 bits (2.0B: SOF, ID28..ID23)
;   first, then the N bytes
; The host keeps the FIFO fed: a frame cannot pause. Over the serial port at 3 Mbaud one byte takes about
; 20 us (a command and its reply) and CAN at 500 kbit/s takes one every 16 us, so the frame starts only
; LEAD after its first byte: the FIFO is full by then, and what is missing arrives in time.
; OUT, one byte per frame: 0x00 acknowledged; 0x01 nobody acknowledged; 0x02 the bus did not follow this
; transmitter: lost arbitration or a bit error, it let go at once; 0x03 the host was late, frame cut off.
; The host decides about sending again. Not done: error flags, error counters, and resynchronization after
; the start bit. An N outside 2..12 is not checked.
;
; Timing: every edge leaves one cycle after its bit slot starts, always, so the bit grid has no jitter.
; All work is done between a bit's sample point (SP) and the next slot: at most 16 cycles.
.clock_hz 60e6
.equ BIT  120                ; cycles per bit: 500 kbit/s at 60 MHz (down to 60: 1 Mbit/s)
.equ SP   BIT*7/10           ; sample point
.equ REST BIT-SP
.equ TX 0
.equ RX 0
.equ S  1
.equ LEAD 80us

; Layout: a BR reaches only its own 128-word page, and inside the timed parts an inserted jump is not
; allowed. So the data phase comes first (page 0) and the CRC phase starts page 1.
        jmp  init

.exact                       ; cycle-counted: the assembler refuses an inserted jump or padding in here
begin:  mark                 ; the start bit, at once: it is always a 0
        waitd 2
        set  TX, 0
        shi  S, msb
        waitd SP
        tstp RX
        jc   outrun
        jmp  next
send:   sho  S, msb          ; the next bit, to S
        nop
        nop
        tstp S               ; its value
        jc   one
        waitd REST
        set  TX, 0           ; the bit slot starts
        shi  S, msb          ; four copies: SRI's low byte is now this bit x 4 and the four before it
        shi  S, msb
        shi  S, msb
        shi  S, msb
        cmp  0x00            ; all 0: five equal bits on the bus
        jc   stuff1
        shi  S               ; take three copies back (shift right)
        shi  S
        shi  S
        waitd SP
        tstp RX              ; does the bus follow?
        jc   outrun
        jmp  next
one:    waitd REST
        set  TX, 1
        shi  S, msb
        shi  S, msb
        shi  S, msb
        shi  S, msb
        cmp  0xFF
        jc   stuff0
        shi  S
        shi  S
        shi  S
        waitd SP
        tstp RX
        jnc  outrun            ; somebody else sends a 0: their frame has priority
next:   cmp  0xFF, o         ; SRO refills with 1s: its low byte is 0xFF when this byte is through
        jnc  send
        loop fetch
        jmp  crc
fetch:  pull hi
        je   toolat
        ldsr 0x00
        jmp  send
stuff1: waitd SP             ; (the bit before the stuff bit is still on the bus)
        tstp RX
        jc   outrun
        set  S, 1
        waitd REST
        set  TX, 1           ; the stuff bit. No check here: a run of one can't need another
        shi  S, msb
        waitd SP
        tstp RX
        jnc  outrun
        jmp  next
stuff0: waitd SP
        tstp RX
        jnc  outrun
        set  S, 0
        waitd REST
        set  TX, 0
        shi  S, msb
        waitd SP
        tstp RX
        jc   outrun
        jmp  next
.endexact
outrun: jmp  lost            ; (in this page, for the branches above)
toolat: jmp  late

init:   set  TX, 1
        set  S, 1
        crcp 0x32            ; POLY = CRC-15 0x4599, left-aligned: 0x8B32
        crcp 0x8B, hi
idle:   pull                 ; N
        je   idle
        ldrc 12              ; RC <- N (there is no way to load RC from a register)
        cmp  12, o
        jc   pad
        loop n11
n11:    cmp  11, o
        jc   pad
        loop n10
n10:    cmp  10, o
        jc   pad
        loop n9
n9:     cmp  9, o
        jc   pad
        loop n8
n8:     cmp  8, o
        jc   pad
        loop n7
n7:     cmp  7, o
        jc   pad
        loop n6
n6:     cmp  6, o
        jc   pad
        loop n5
n5:     cmp  5, o
        jc   pad
        loop n4
n4:     cmp  4, o
        jc   pad
        loop n3
n3:     cmp  3, o
        jc   pad
        loop pad             ; 2
pad:    pull
        je   pad
first:  pull hi
        je   first
        mark
        waitd LEAD
        shi  S, msb          ; SRI holds the bits last sent, stuff bits included: start with four 1s
        shi  S, msb
        shi  S, msb
        shi  S, msb
        bsc  sho, zeros      ; the CRC follows the bits `sho` sends; stuff bits leave with `set`
        sho  S, msb          ; the start bit, into the CRC. Nothing is left to do between a free bus and SOF
quiet:  tmon BIT*10          ; ten recessive bits: ACK delimiter, EOF, two of intermission
        waitp RX, 0
        jt   last
        tmon 1023, x16
        waitp RX, 1
        jmp  quiet
last:   tmon BIT             ; the third bit of intermission. A start bit in it is another node's: join it
        waitp RX, 0          ; there and then, so both send on one bit grid and arbitration can work
        jmp  begin

late:   set  TX, 1
        ldsr 0x03
        push o
        jmp  drain           ; the byte that was missing is still to come
lost:   set  TX, 1
        ldsr 0x02
        push o
        loop drain           ; RC more bytes of this frame: throw them away
        jmp  done
drain:  pull
        je   drain
        loop drain
done:   set  S, 1
        jmp  idle

.exact
crc:    ldrc 14              ; the same once more for the 15 CRC bits: `sho S, crc`, and RC counts them
csend:  sho  S, crc
        nop
        nop
        tstp S
        jc   cone
        waitd REST
        set  TX, 0
        shi  S, msb
        shi  S, msb
        shi  S, msb
        shi  S, msb
        cmp  0x00
        jc   cstuf1
        shi  S
        shi  S
        shi  S
        waitd SP
        tstp RX
        jc   clost
        jmp  cnext
cone:   waitd REST
        set  TX, 1
        shi  S, msb
        shi  S, msb
        shi  S, msb
        shi  S, msb
        cmp  0xFF
        jc   cstuf0
        shi  S
        shi  S
        shi  S
        waitd SP
        tstp RX
        jnc  clost
cnext:  loop csend
        jmp  delim
cstuf1: waitd SP
        tstp RX
        jc   clost
        set  S, 1
        waitd REST
        set  TX, 1
        shi  S, msb
        waitd SP
        tstp RX
        jnc  clost
        jmp  cnext
cstuf0: waitd SP
        tstp RX
        jnc  clost
        set  S, 0
        waitd REST
        set  TX, 0
        shi  S, msb
        waitd SP
        tstp RX
        jc   clost
        jmp  cnext
delim:  waitd REST
        set  TX, 1           ; CRC delimiter; the ACK slot is recessive from here too
        waitd SP
        tstp RX
        jnc  clost
        waitd BIT            ; the ACK slot's sample point
        tstp RX
.endexact
        jc   noack
        ldsr 0x00
        jmp  report
noack:  ldsr 0x01
        jmp  report
clost:  set  TX, 1           ; (nothing of this frame is left in the FIFO)
        ldsr 0x02
report: push o
        set  S, 1
        jmp  idle            ; `quiet` waits out the rest of the frame before the next one
