; SPI controller, modes 0 and 2 (CPHA = 0; CPOL = 0 for mode 0, 1 for mode 2), MSB first,
; full duplex, SCK 1 MHz. Driven by the host through the IN FIFO.
; SCK = output pin 4 (uio[4]), MOSI = pin 5 (uio[5]), CS = pin 6 (uio[6]), all push-pull;
; MISO = input 7 (uio_in[7]).
;
; Host protocol: each byte to send is two IN bytes, a marker (0x00: data follows; any value
; but 0xFF) and the byte itself; the byte received comes back as one OUT byte. CS goes low
; with the first byte and stays low until the host sends the end-of-frame marker 0xFF alone.
; (ISA v1 A, RTL v1 slice 11: the byte sent is in SRO and the one received collects in SRI,
; so both are plain bytes; the marker is a host byte, in SRO, read with `cmp .., o`.
; spike/firmware/spi_controller.s needs no marker: its frames end by a pause instead,
; which a host on a slow command UART cannot always avoid in mid-frame.)
;
; CPHA = 0: MOSI is set half a period before each leading edge; both ends sample on the
; leading edge and shift on the trailing edge. The target puts its first bit on MISO
; when CS falls.
; SCK timing, in engine cycles, H = HALF (>= 4 cycles): each `set 4` issues right after a
; `waitd`, so within a byte every SCK high and low time is exactly H (the `loop` and `sho`
; after the trailing edge fit inside the next `waitd`). CS falls 2H + 1 before the first
; leading edge. Between bytes SCK rests at CPOL for 2H + 11 from the last trailing edge to the
; next leading edge (the program fetches the next byte and re-marks; longer if the host is late).
; Clock-independent: time literals are converted at the chip's clock (info.yaml).
.equ CPOL 0                      ; idle SCK level (referee_host.py --equ CPOL=1: mode 2)
.equ HALF 500ns                  ; half an SCK period

        set  6, 1                ; CS high (inactive)
        set  4, CPOL             ; SCK idle
frame:  pull                     ; the next marker: data, or end of frame
        je   wait
        cmp  0xFF, o
        jc   endf
data:   pull hi                  ; the byte, MSB in SRO[15] (the host sends it right after)
        je   data
        set  6, 0                ; CS low (already low after the first byte)
.exact                           ; cycle-counted (one byte: every SCK half period is exactly HALF): the assembler refuses an inserted jump or padding here (post-tag diff 4)
        mark
        waitd HALF               ; CS setup (and a gap between bytes)
        ldrc 7
bit:    sho  5, msb              ; MOSI <- next bit
        waitd HALF               ; MOSI setup
        set  4, 1-CPOL           ; leading edge: both ends sample
        shi  7, msb              ; MISO (synchronized: its value just before the edge)
        waitd HALF
        set  4, CPOL             ; trailing edge: both ends shift
        loop bit
.endexact
        push                     ; the byte received: SRI[7:0]
        jmp  frame
endf:   mark
        waitd HALF               ; CS hold after the last edge
        set  6, 1
        jmp  frame
wait:   mark                     ; nothing to send: look again
        waitd 2us
        jmp  frame
