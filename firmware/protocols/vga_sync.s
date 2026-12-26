; VGA sync generator, 800 x 600 at 60 Hz (VESA DMT 1.0 Rev. 13, DMT ID 09h, adopted
; as VESA #900602): sync timing only, no video. uio0 HSYNC and uio1 VSYNC,
; push-pull, positive polarity (high = sync). Pixel clock 40 MHz = 1.5 cycles
; at 60 MHz, so every count is whole: a line of 1056 pixels is 1584 cycles,
; HSYNC 128 pixels is 192; a frame is 628 lines, VSYNC 4 of them, starting
; at line 601. The tables give VSYNC in whole lines; this generator changes
; VSYNC with HSYNC's leading edge (one cycle later: one SET per cycle).
; Line counts come in blocks of at most 256 (one 8-bit loop counter).
; No host input; runs until halted. Start the Player first.
.clock_hz 60e6
.equ HS 0
.equ VS 1
.equ LINE 1584
.equ HSYNC 192
.equ A 254                      ; 255 + 255 + 91 = 601 lines before VSYNC
.equ B 254
.equ C 90
.equ VSL 3                      ; 4 lines of VSYNC
.equ BACK 22                    ; 23 lines after it

        set  HS, 0
        set  VS, 0
        mark
frame:  ldrc A
l1:     waitd LINE-HSYNC
        set  HS, 1
        waitd HSYNC
        set  HS, 0
        loop l1
        ldrc B
l2:     waitd LINE-HSYNC
        set  HS, 1
        waitd HSYNC
        set  HS, 0
        loop l2
        ldrc C
l3:     waitd LINE-HSYNC
        set  HS, 1
        waitd HSYNC
        set  HS, 0
        loop l3
        waitd LINE-HSYNC        ; VSYNC begins with this line's HSYNC
        set  HS, 1
        set  VS, 1
        ldrc VSL
        jmp  l4in
l4:     waitd LINE-HSYNC
        set  HS, 1
l4in:   waitd HSYNC
        set  HS, 0
        loop l4
        waitd LINE-HSYNC        ; VSYNC ends with this line's HSYNC
        set  HS, 1
        set  VS, 0
        ldrc BACK
        jmp  l5in
l5:     waitd LINE-HSYNC
        set  HS, 1
l5in:   waitd HSYNC
        set  HS, 0
        loop l5
        jmp  frame
