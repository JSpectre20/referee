; FlexRay static frame transmitter, channel A, 2.5 Mbit/s (FlexRay Protocol
; Specification 2.1 Rev. A, chapter 3: TSS, FSS, BSS, FES coding; chapter 4:
; frame format). uio0 TxD and uio1 TxEN (active low), push-pull, idle high.
; No clock synchronization, no schedule, no bus guardian, no dynamic segment:
; the host decides when a frame goes out.
;
; Host: the frame's BYTES bytes, raw, in order: the 5-byte header with the
; host's header CRC (the spec has the host provide it), the payload, the
; 24-bit frame CRC. The first byte starts the frame: TxEN falls, TSS bits
; low, FSS, then each byte as BSS (high, low) and eight bits, most
; significant first, then FES (low, high); TxEN rises at the end of the FES
; and OUT 0. A byte not there when its BSS ends: TxD and TxEN high, OUT 1
; (the cut frame fails every receiver's checks; flush IN before the next).
; At 2.5 Mbit/s a byte takes 4 us: feed one per 3.3 us (3 Mbaud) or faster.
; Start the Player first.
.clock_hz 60e6
.equ TXD 0
.equ TXEN 1
.equ BIT 24                     ; 0.4 us
.equ TSS 5                      ; gdTSSTransmitter, 3..15 bits
.equ BYTES 16                   ; 5 header + 8 payload (4 words) + 3 trailer

        set  TXD, 1
        set  TXEN, 1
idle:   pull hi                 ; the first byte starts the frame
        je   idle
        set  TXEN, 0
        set  TXD, 0             ; TSS
        mark                    ; DL one cycle after the TSS began
        ldrc BYTES-1
        waitd BIT*TSS-1
        set  TXD, 1             ; FSS
        waitd BIT*2             ; FSS and the first BSS's high bit
        set  TXD, 0             ; BSS low
        jmp  data
byte:   waitd BIT
        set  TXD, 1             ; BSS high
        waitd BIT
        set  TXD, 0             ; BSS low
        pull hi
        je   under
data:   waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        waitd BIT
        sho  TXD, msb
        loop byte
        waitd BIT
        set  TXD, 0             ; FES low
        waitd BIT
        set  TXD, 1             ; FES high
        waitd BIT
        set  TXEN, 1            ; at the end of the FES
        ldsr 0
        push o
        jmp  idle
under:  set  TXD, 1
        set  TXEN, 1
        ldsr 1
        push o
        jmp  idle
