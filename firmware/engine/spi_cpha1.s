; SPI controller, modes 1 and 3 (CPHA = 1; CPOL = 0 for mode 1, 1 for mode 3), MSB first,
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
; CPHA = 1: both ends shift on the leading edge (MOSI is set just after it) and sample
; on the trailing edge, half a period later.
; SCK timing, in engine cycles, H = HALF (>= 4 cycles): each `set 4` issues right after a
; `waitd`, so within a byte every SCK high and low time is exactly H. (Before 13 Nov the loop
; ended `waitd HALF; loop bit`: the `loop` cycle came after the wait, so the active half was
; H - 1 and the idle half H + 1.) CS falls H + 1 before the first leading edge. Between bytes
; SCK rests at CPOL for H + 12 from the last trailing edge to the next leading edge (the
; program fetches the next byte and re-marks; longer if the host is late).
; Clock-independent: time literals are converted at the chip's clock (info.yaml).
.equ CPOL 0                      ; idle SCK level (referee_host.py --equ CPOL=1: mode 3)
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
        ldrc 7
bit:    waitd HALF               ; idle half (first bit: CS setup, and the gap between bytes)
        set  4, 1-CPOL           ; leading edge: both ends shift
        sho  5, msb              ; MOSI <- next bit
        waitd HALF
        set  4, CPOL             ; trailing edge: both ends sample
        shi  7, msb              ; MISO (synchronized: its value just before the edge)
        loop bit                 ; before the waitd, so both SCK edges issue right after one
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
