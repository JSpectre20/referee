; CAN 2.0A transmitter (data frames), Player engine. Pin 0 = the CAN bus (uio0, open drain: a 0
; drives dominant, a 1 releases to recessive); input 0 reads the bus back (for the ACK slot).
;
; Host protocol (IN FIFO), per frame:
;   H0 = ID[10:3]; H1 = {ID[2:0], RTR = 0, IDE = 0, r0 = 0, DLC[3:2]}; H2 = {DLC[1:0], 6 x 0};
;   then, for every data byte, 0x01 and the byte; then 0x00.
; (No ALU: the program cannot count DLC bytes, so the host marks each one; `cmp .., o` reads the
; marker. The host keeps the IN FIFO fed: a frame cannot pause.)
; OUT, per frame: 0x00 = acknowledged, 0x01 = no ACK.
;
; v1 candidates used: A (+ fix: `cmp 0, o` on a host byte, `push o` of a constant), C2 (CRC-15 on
; the bits `sho` sends; `sho 0, crc` sends it), C3 (stuffing: flag U before every bit of SOF..CRC,
; `sho 0, stuff`), C1 (branch on U).
; Bit timing: BIT cycles per bit (500 kbit/s at 60 MHz). Each bit leaves 1 or 2 cycles after its
; slot starts (the `jnu` in front of it) and a byte boundary adds the `pull`: a few cycles of a
; 120-cycle bit, inside CAN's phase tolerance (the test checks every edge against the bit grid).
.equ BIT 120
.equ HALF 60

        crcp 0x32            ; POLY = CRC-15 0x4599, left-aligned: 0x8B32
        crcp 0x8B, hi
idle:   pull hi              ; H0: a frame to send?
        je   idle
        bsc  sho, zeros, can ; L <- 0, run counter cleared, CAN stuffing on the bits sho sends
.exact                           ; cycle-counted (the frame up to the CRC: one BIT per bit, stuff bits included): the assembler refuses an inserted jump or padding here (post-tag diff 4)
        mark
        sho  0, stuff        ; SOF: the complement of the (recessive) idle bus = dominant. It counts
        waitd BIT            ; in the run like any bit; a 0 into a zeroed CRC leaves it 0
        ldrc 7               ; ID[10:3]
b0:     jnu  n0
        sho  0, stuff
        waitd BIT
n0:     sho  0, msb
        waitd BIT
        loop b0
        pull hi              ; H1: ID[2:0], RTR, IDE, r0, DLC[3:2]
        ldrc 7
b1:     jnu  n1
        sho  0, stuff
        waitd BIT
n1:     sho  0, msb
        waitd BIT
        loop b1
        pull hi              ; H2: DLC[1:0]
        ldrc 1
b2:     jnu  n2
        sho  0, stuff
        waitd BIT
n2:     sho  0, msb
        waitd BIT
        loop b2
data:   pull                 ; marker
        cmp  0, o            ; 0x00: no more data
        jc   crc
        pull hi              ; the data byte
        ldrc 7
b3:     jnu  n3
        sho  0, stuff
        waitd BIT
n3:     sho  0, msb
        waitd BIT
        loop b3
        jmp  data
crc:    ldrc 14              ; CRC-15, MSB first (stuffed like the rest)
b4:     jnu  n4
        sho  0, stuff
        waitd BIT
n4:     sho  0, crc
        waitd BIT
        loop b4
.endexact
        jnu  delim           ; a stuff bit may follow the CRC's last bit
        sho  0, stuff
        waitd BIT
delim:  bsc  off             ; no stuffing after the CRC
        set  0, 1            ; CRC delimiter, then the ACK slot: recessive from us
        waitd BIT
        waitd HALF           ; middle of the ACK slot
        tstp 0               ; C = 0: someone acknowledged
        jc   noack
        ldsr 0x00
        jmp  report
noack:  ldsr 0x01
report: push o
        waitd BIT*11+HALF    ; the rest of the ACK slot, ACK delimiter, EOF (7), intermission (3)
        jmp  idle
