; CAN 2.0A receiver (data frames, RTR = 0), Player engine. Input 1 = the CAN bus (uio1); pin 1 =
; the same bus (open drain), driven dominant in the ACK slot when the CRC is right.
;
; Host protocol (OUT FIFO), per frame: every byte received is sent as 0x01 and the byte; the frame
; ends with one status byte, which is never 0x01: 0x00 = good (acknowledged), 0x02 = stuff error,
; 0x03 = CRC error (not acknowledged). (An error can come in the middle of a frame, so the bytes
; need a tag.) The bytes: R0 = ID[10:3]; R1 = {ID[2:0], RTR, IDE, r0, DLC[3:2]}; R2 = {ID[0], RTR,
; IDE, r0, DLC[3:0]} (bits 11-18 after SOF); the data bytes. After an error the receiver waits for
; 11 recessive bits, then for the next SOF (it sends no error frames).
;
; v1 candidates used: C2 (CRC-15 on the bits `shi` samples; flag Z: the CRC field checked out),
; C3 (flag U: the next bit is a stuff bit; `shi 1, stuff` samples it and sets C on a stuff error),
; A (+ fix: `push o` of a status constant, `cmp .., o` on SRO), C1 (branch on U and Z).
; One loop counter (B, the second one, was dropped on 18 Nov: this program was its only user). No
; ALU: the data byte count is built in RC0 from the DLC bits as they arrive (start at 7 = 4 + 2 + 1,
; take 4, 2, 1 away for each DLC bit that is 0; 8 if DLC3 is 1, remembered in SRO's high byte). The
; 8 bits of a data byte are counted by SRO instead: it is loaded with 0xFF00 and `sho 1, msb`
; shifts it once per bit (the pin gets SRO's top bit, a 1: open drain released, so the bus does not
; see it; the refill is 1), so its low byte reads 0xFF exactly after the eighth bit (`cmp 0xFF, o`).
; NOT A v1 PROGRAM: 125 words, more than the 96-word Player of v1 (owner, 18 Nov), and the Referee
; engine (128 words) has no CRC unit. Kept, with its test, as the second user of C3 in the model.
.equ BIT 120
.equ HALF 60

        crcp 0x32            ; POLY = CRC-15 0x4599, left-aligned
        crcp 0x8B, hi
idle:   tmon 1023, x16
        waitp 1, 0           ; SOF: the bus goes dominant (after EOF / intermission it is recessive)
        jt   idle
.exact                           ; cycle-counted (the frame: one sample per BIT): the assembler refuses an inserted jump or padding here (post-tag diff 4)
        mark
        waitd HALF           ; middle of SOF
        tstp 1
        jc   idle            ; a glitch
        bsc  shi, zeros, can ; L <- 0, run counter cleared, CAN destuffing on the bits shi samples
        shi  1, stuff        ; SOF into the run counter (as the first bit of a run); not into L or SRI
        ldsr 0x01            ; SRO = the tag pushed in front of every byte (`push o`)
        ldsr 0x00, hi        ; SRO's high byte: the DLC3 flag (0x08 when DLC >= 8)
        ldrc 7               ; R0: ID[10:3]
r0:     waitd BIT
        jnu  s0
        shi  1, stuff        ; a stuff bit: C = 1 if it equals the bit before (six equal bits)
        jc   serr
        waitd BIT
s0:     shi  1, msb
        loop r0
        push o
        push
        ldrc 5               ; bits 9-14: ID[2:0], RTR, IDE, r0
r1:     waitd BIT
        jnu  s1
        shi  1, stuff
        jc   serr
        waitd BIT
s1:     shi  1, msb
        loop r1
        ldrc 7               ; RC0 <- 7: the data byte count, corrected by the DLC bits below
        waitd BIT            ; DLC3
        jnu  s2
        shi  1, stuff
        jc   serr
        waitd BIT
s2:     shi  1, msb
        jnc  d3
        ldsr 0x08, hi        ; DLC >= 8: eight data bytes (decided after DLC0)
d3:     waitd BIT            ; DLC2
        jnu  s3
        shi  1, stuff
        jc   serr
        waitd BIT
s3:     shi  1, msb
        push o
        push                 ; R1 = bits 9-16
        jc   k2
        loop m1              ; DLC2 = 0: four bytes fewer
m1:     loop m2
m2:     loop m3
m3:     loop k2
k2:     waitd BIT            ; DLC1
        jnu  s4
        shi  1, stuff
        jc   serr
        waitd BIT
s4:     shi  1, msb
        jc   k1
        loop m4              ; DLC1 = 0: two fewer
m4:     loop k1
k1:     waitd BIT            ; DLC0
        jnu  s5
        shi  1, stuff
        jc   serr
        waitd BIT
s5:     shi  1, msb
        push o
        push                 ; R2 = bits 11-18
        jc   k0
        loop k0              ; DLC0 = 0: one fewer
k0:     cmp  0x08, hi, o     ; DLC3 was 1?
        jnc  top
        ldrc 8
top:    loop body            ; RC0 data bytes
        jmp  crc
body:   ldsr 0xFF, hi        ; SRO = 0xFF00: the bit counter (see the top)
        ldsr 0x00
rb:     waitd BIT
        jnu  sb
        shi  1, stuff
        jc   serr
        waitd BIT
sb:     shi  1, msb
        sho  1, msb          ; count the bit: the pin gets a 1 (released), SRO's low byte fills with 1s
        cmp  0xFF, o
        jnc  rb
        ldsr 0x01
        push o
        push                 ; a data byte
        jmp  top
crc:    ldrc 14              ; CRC-15 into L: L == 0 afterwards if it checks out
rc:     waitd BIT
        jnu  sc
        shi  1, stuff
        jc   serr
        waitd BIT
sc:     shi  1, msb
        loop rc
.endexact
        jnu  cd              ; a stuff bit may follow the CRC's last bit
        waitd BIT
        shi  1, stuff
        jc   serr
cd:     jnz  cerr            ; L != 0: CRC error
        bsc  off
        waitd BIT            ; middle of the CRC delimiter
        waitd HALF           ; the ACK slot starts
        set  1, 0            ; ACK: dominant for one bit
        waitd BIT
        set  1, 1
        ldsr 0x00
        push o               ; good
        jmp  idle
serr:   ldsr 0x02            ; stuff error
        jmp  err
cerr:   ldsr 0x03            ; CRC error: no ACK
err:    push o
        bsc  off
quiet:  tmon BIT*11          ; wait for 11 recessive bits before looking for SOF again
        waitp 1, 0
        jt   idle
        tmon 1023, x16
        waitp 1, 1
        jmp  quiet
