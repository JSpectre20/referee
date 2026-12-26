; Classical CAN receiver, 500 kbit/s, Player, uio0 open drain (wired-AND logic bench).
; Bosch CAN Specification 2.0 (1991), Part B, Data Frame / Remote Frame diagrams,
; Message Coding, Error Detection and Bit Timing. Profile: dominant reserved bits,
; DLC 0..8, strict seven recessive EOF bits. Not an FD or fault-confining controller.
;
; OUT is provisional until 7E 00. Double 7E in the body. 7E followed by 01 stuff,
; 02 CRC, 03 form/profile or 04 ACK readback discards the whole provisional record.
; Body: ID[10:3], ID[2:0]/RTR/IDE=0/r0/DLC[3:2] OR ID[28:21], ID[20:18]/SRR/IDE=1/
; ID[17:15], ID[14:7], ID[6:0]/RTR. Next byte in both formats: low nibble DLC,
; then DLC data bytes unless RTR. Ignore overlapping high bits in partial bytes.
; Drain continuously. OUT_OVF invalidates the stream: discard and restart. At
; 20 us/byte there is no sustained full-load guarantee, especially with escaping.
;
; No active error flags, overload handling, retransmission or error counters.
; On error release the wire and look for idle again. Start before traffic.
.clock_hz 60e6
.equ RX 0
.equ BIT 120
.equ SP 90
.equ SJW 12
.equ SAMPLE SP-2
.equ TAIL BIT-SAMPLE
.equ ESC 0x7e

; DL at a bit boundary is two clocks after WAITP saw the synchronized edge.
; SHI/TSTP at DL+88 therefore observes the physical bit at +90 (75%).
; Only a sampled recessive bit can precede a resynchronizing edge. Open the
; WAITP window SJW early. A low already present then gets the maximum advance.
; If still high SJW late, keep the nominal grid (no fabricated edge).
.exact
        set  RX, 1
        crcp 0x32
        crcp 0x8b, hi       ; 0x4599 << 1
quiet:  tmon 1023, x16
        waitp RX, 1
        jt   quiet
        tmon BIT*10
        waitp RX, 0
        jnt  quiet
idle:   tmon 1023, x16
        waitp RX, 0
        jt   idle
        mark
        bsc  shi, zeros
        ldsr 0
        ldsr 0, hi
        ldrc 0

; SRO low = 1..5 consecutive dominant bits, 11..15 recessive, including
; inserted bits. Only real bits enter SRI and the CRC unit.
next:   cmp  5, o
        jc   skip
        cmp  15, o
        jc   skip
        waitd SAMPLE
        shi  RX, msb
        jc   high
        jmp  low
skip:   waitd SAMPLE
        tstp RX
        jnc  low
high:   tmo  TAIL+SJW-2
        waitd TAIL-SJW-2
        waitp RX, 0
        jt   steady
        mark
        jmp  ones
steady: waitd SJW+2
ones:   cmp  15, o
        jc   badrun
        cmp  5, o
        jc   stuffed1
        cmp  11, o
        jc   one2
        cmp  12, o
        jc   one3
        cmp  13, o
        jc   one4
        cmp  14, o
        jc   one5
        ldsr 11
        jmp  got1
one2:   ldsr 12
        jmp  got1
one3:   ldsr 13
        jmp  got1
one4:   ldsr 14
        jmp  got1
one5:   ldsr 15
        jmp  got1
stuffed1:
        ldsr 11
        jmp  next
low:    waitd TAIL
        cmp  5, o
        jc   badrun
        cmp  15, o
        jc   stuffed0
        cmp  1, o
        jc   zero2
        cmp  2, o
        jc   zero3
        cmp  3, o
        jc   zero4
        cmp  4, o
        jc   zero5
        ldsr 1
        jmp  got0
zero2:  ldsr 2
        jmp  got0
zero3:  ldsr 3
        jmp  got0
zero4:  ldsr 4
        jmp  got0
zero5:  ldsr 5
        jmp  got0
stuffed0:
        ldsr 1
        jmp  next
badrun: jmp  stufferr
.endexact

; RC counts bits left in the field, SRO high selects the field. Keep the
; bit in control flow until all transitions depending on its value are done.
got0:   loop next
        cmp  0, hi, o
        jc   sof
        cmp  2, hi, o
        jc   base_data
        cmp  3, hi, o
        jc   standard
        cmp  4, hi, o
        jc   std_remote
        jmp  field
got1:   loop next
        cmp  0, hi, o
        jc   formerr
        cmp  2, hi, o
        jc   base_rtr
        cmp  3, hi, o
        jc   formerr         ; IDE=1 needs SRR=1
        cmp  4, hi, o
        jc   extended
        cmp  7, hi, o
        jc   ext_remote
field:  cmp  9, hi, o
        jc   control
        cmp  8, hi, o
        jc   remote
        cmp  10, hi, o
        jc   checkcrc
        cmp  ESC
        jnc  emit
        push
emit:   push
        cmp  1, hi, o
        jc   base
        cmp  5, hi, o
        jc   ext_mid
        cmp  6, hi, o
        jc   ext_end
        cmp  7, hi, o
        jc   ext_ctrl
        cmp  11, hi, o
        jc   std_ctrl
        cmp  12, hi, o
        jc   std_req
        jmp  data_end

sof:    ldsr 1, hi
        ldrc 7
        jmp  next
base:   ldsr 2, hi
        ldrc 3              ; three more base ID bits and RTR/SRR
        jmp  next
base_data:
        ldsr 3, hi
        jmp  next
base_rtr:
        ldsr 4, hi
        jmp  next
std_remote:
        ldsr 12, hi
        ldrc 2
        jmp  next
standard:
        ldsr 11, hi
        ldrc 2              ; align IDE with the extended format in OUT
        jmp  next
std_ctrl:
        ldsr 9, hi
        ldrc 1
        jmp  next
std_req:
        ldsr 8, hi
        ldrc 1
        jmp  next
extended:
        ldsr 5, hi
        ldrc 2
        jmp  next
ext_mid:
        ldsr 6, hi
        ldrc 7
        jmp  next
ext_end:
        ldsr 7, hi
        ldrc 7
        jmp  next
ext_ctrl:
        ldsr 9, hi
        ldrc 5              ; r1, r0, DLC
        jmp  next

ext_remote:
        push                ; ends 1
        ldsr 8, hi
        ldrc 5
        jmp  next

; The low byte now ends in {ID0, RTR, IDE=0 or r1, r0, DLC}. Bit 7
; is ignored. The valid encodings cannot equal ESC.
control:
        cmp  ESC
        jc   formerr
        push
        ldrc 7
        cmp  0x00
        jc   crc
        cmp  0x80
        jc   crc
        cmp  0x01
        jc   data1
        cmp  0x81
        jc   data1
        cmp  0x02
        jc   data2
        cmp  0x82
        jc   data2
        cmp  0x03
        jc   data3
        cmp  0x83
        jc   data3
        cmp  0x04
        jc   data4
        cmp  0x84
        jc   data4
        cmp  0x05
        jc   data5
        cmp  0x85
        jc   data5
        cmp  0x06
        jc   data6
        cmp  0x86
        jc   data6
        cmp  0x07
        jc   data7
        cmp  0x87
        jc   data7
        cmp  0x08
        jc   data8
        cmp  0x88
        jc   data8
        jmp  formerr
data1:  ldsr 21, hi
        jmp  next
data2:  ldsr 22, hi
        jmp  next
data3:  ldsr 23, hi
        jmp  next
data4:  ldsr 24, hi
        jmp  next
data5:  ldsr 25, hi
        jmp  next
data6:  ldsr 26, hi
        jmp  next
data7:  ldsr 27, hi
        jmp  next
data8:  ldsr 28, hi
        jmp  next
data_end:
        ldrc 7
        cmp  28, hi, o
        jc   data7
        cmp  27, hi, o
        jc   data6
        cmp  26, hi, o
        jc   data5
        cmp  25, hi, o
        jc   data4
        cmp  24, hi, o
        jc   data3
        cmp  23, hi, o
        jc   data2
        cmp  22, hi, o
        jc   data1
crc:    ldrc 14
        ldsr 10, hi
        jmp  next
remote: cmp  ESC
        jc   formerr
        push
        cmp  0x40
        jc   rcrc
        cmp  0xc0
        jc   rcrc
        cmp  0x41
        jc   rcrc
        cmp  0xc1
        jc   rcrc
        cmp  0x42
        jc   rcrc
        cmp  0xc2
        jc   rcrc
        cmp  0x43
        jc   rcrc
        cmp  0xc3
        jc   rcrc
        cmp  0x44
        jc   rcrc
        cmp  0xc4
        jc   rcrc
        cmp  0x45
        jc   rcrc
        cmp  0xc5
        jc   rcrc
        cmp  0x46
        jc   rcrc
        cmp  0xc6
        jc   rcrc
        cmp  0x47
        jc   rcrc
        cmp  0xc7
        jc   rcrc
        cmp  0x48
        jc   rcrc
        cmp  0xc8
        jc   rcrc
        jmp  formerr

rcrc:   jmp  crc

; Stuffing includes a possible bit immediately after CRC[0].
checkcrc:
        jnz  crcerr
        cmp  5, o
        jc   final1
        cmp  15, o
        jc   final0
        jmp  delim
final1: waitd SAMPLE
        tstp RX
        jnc  stufferr
        waitd TAIL
        jmp  delim
final0: waitd SAMPLE
        tstp RX
        jc   stufferr
        waitd TAIL
delim:  waitd SAMPLE
        tstp RX
        jnc  formerr
        waitd TAIL-5        ; 2 synchronizer + 2 to MARK + 1 SET to bus
        set  RX, 0
        waitd SP+3
        tstp RX
        jc   ackerr
        waitd BIT-SP-3
        set  RX, 1
        ldrc 7
        waitd SP+3
eof:    tstp RX             ; ACK delimiter, then seven EOF bits
        jnc  formerr
        waitd BIT
        loop eof
        ldsr 0
        jmp  status
stufferr:
        ldsr 1
        jmp  status
crcerr: ldsr 2
        jmp  status
formerr:
        ldsr 3
        jmp  status
ackerr: set  RX, 1
        ldsr 4
status: ldsr ESC, hi
        push hi, o
        push o
        cmp  0, o
        jc   idle
        jmp  quiet
