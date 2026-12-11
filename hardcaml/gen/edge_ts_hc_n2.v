module edge_ts_hc_n2 (
    clear,
    now,
    clk,
    pins,
    rst_n,
    level,
    level3,
    rise,
    fall,
    rise_ts,
    fall_ts,
    toggled,
    rise_stale,
    fall_stale,
    missed,
    last_fall,
    rise_seen,
    fall_seen
);

    input [1:0] clear;
    input [5:0] now;
    input clk;
    input [1:0] pins;
    input rst_n;
    output [1:0] level;
    output [1:0] level3;
    output [1:0] rise;
    output [1:0] fall;
    output [11:0] rise_ts;
    output [11:0] fall_ts;
    output [1:0] toggled;
    output [1:0] rise_stale;
    output [1:0] fall_stale;
    output [1:0] missed;
    output [1:0] last_fall;
    output [1:0] rise_seen;
    output [1:0] fall_seen;

    /* signal declarations */
    wire [1:0] _61 = 2'b00;
    wire [1:0] _60 = 2'b00;
    wire [1:0] _63;
    wire [1:0] _64;
    wire [1:0] _58;
    wire [1:0] _65;
    wire [1:0] _66;
    wire [1:0] _1;
    reg [1:0] fall_seen_0;
    wire [1:0] _72 = 2'b00;
    wire [1:0] _71 = 2'b00;
    wire [1:0] _74;
    wire [1:0] _75;
    wire [1:0] _70;
    wire [1:0] _76;
    wire [1:0] _77;
    wire [1:0] _3;
    reg [1:0] rise_seen_0;
    wire [1:0] _79 = 2'b00;
    wire [1:0] _78 = 2'b00;
    wire [1:0] _81;
    wire [1:0] _82;
    wire [1:0] _83;
    wire [1:0] _84;
    wire [1:0] _5;
    reg [1:0] last_fall_0;
    wire [1:0] _86 = 2'b00;
    wire [1:0] _85 = 2'b00;
    wire [1:0] _94;
    wire [1:0] _92;
    wire [1:0] _93;
    wire [1:0] _95;
    wire [1:0] _88;
    wire [1:0] _96;
    wire [1:0] _97;
    wire [1:0] _7;
    reg [1:0] missed_0;
    wire _106 = 1'b0;
    wire _105 = 1'b0;
    wire [5:0] _102;
    wire _104;
    wire _108;
    wire _110;
    wire _111;
    wire _9;
    reg fall_stale_0;
    wire _119 = 1'b0;
    wire _118 = 1'b0;
    wire [5:0] _116;
    wire _117;
    wire _121;
    wire _122;
    wire _123;
    wire _10;
    reg fall_stale_1;
    wire [1:0] _124;
    wire _132 = 1'b0;
    wire _131 = 1'b0;
    wire [5:0] _129;
    wire _130;
    wire _134;
    wire _135;
    wire _136;
    wire _12;
    reg rise_stale_0;
    wire _144 = 1'b0;
    wire _143 = 1'b0;
    wire gnd = 1'b0;
    wire [5:0] _103 = 6'b010000;
    wire [5:0] _141;
    wire _142;
    wire _146;
    wire _147;
    wire _148;
    wire _13;
    reg rise_stale_1;
    wire [1:0] _149;
    wire [1:0] _151 = 2'b00;
    wire [1:0] _150 = 2'b00;
    wire [1:0] _16;
    wire [1:0] _59;
    wire [1:0] _153;
    wire [1:0] _154;
    wire [1:0] _155;
    wire [1:0] _156;
    wire [1:0] _17;
    reg [1:0] toggled_0;
    wire [5:0] _100 = 6'b000000;
    wire [5:0] _99 = 6'b000000;
    wire _98;
    wire [5:0] _158;
    wire [5:0] _157 = 6'b000000;
    wire [5:0] _159;
    wire [5:0] _19;
    reg [5:0] fall_ts_0;
    wire [5:0] _114 = 6'b000000;
    wire [5:0] _113 = 6'b000000;
    wire _112;
    wire [5:0] _161;
    wire [5:0] _160 = 6'b000000;
    wire [5:0] _162;
    wire [5:0] _20;
    reg [5:0] fall_ts_1;
    wire [11:0] _163;
    wire [5:0] _127 = 6'b000000;
    wire [5:0] _126 = 6'b000000;
    wire _125;
    wire [5:0] _165;
    wire [5:0] _164 = 6'b000000;
    wire [5:0] _166;
    wire [5:0] _22;
    reg [5:0] rise_ts_0;
    wire [5:0] _139 = 6'b000000;
    wire [5:0] _138 = 6'b000000;
    wire [5:0] _24;
    wire _137;
    wire [5:0] _168;
    wire [5:0] _167 = 6'b000000;
    wire [5:0] _169;
    wire [5:0] _25;
    reg [5:0] rise_ts_1;
    wire [11:0] _170;
    wire [1:0] _52;
    wire [1:0] _53;
    wire [1:0] _57;
    wire [1:0] _68;
    wire [1:0] _46 = 2'b11;
    wire [1:0] _43 = 2'b00;
    wire [1:0] _42 = 2'b00;
    wire [1:0] _174 = 2'b01;
    wire [1:0] _175;
    wire [1:0] _172 = 2'b11;
    wire _173;
    wire [1:0] _176;
    wire [1:0] _171 = 2'b00;
    wire [1:0] _177;
    wire [1:0] _28;
    reg [1:0] warm;
    wire _47;
    wire [1:0] _48;
    wire [1:0] _67;
    wire [1:0] _69;
    wire [1:0] _55 = 2'b00;
    wire [1:0] _54 = 2'b00;
    wire [1:0] _178;
    wire [1:0] _30;
    reg [1:0] s3;
    wire [1:0] _50 = 2'b00;
    wire [1:0] _49 = 2'b00;
    wire vdd = 1'b1;
    wire [1:0] _90 = 2'b00;
    wire [1:0] _89 = 2'b00;
    wire _33;
    wire [1:0] _35;
    wire [1:0] _179;
    wire [1:0] _36;
    reg [1:0] s1;
    wire [1:0] _41 = 2'b00;
    wire _38;
    wire [1:0] _180;
    wire [1:0] _39;
    reg [1:0] s2;

    /* logic */
    assign _63 = fall_seen_0 | _57;
    assign _64 = _59 & _63;
    assign _58 = _16 & _57;
    assign _65 = _58 | _64;
    assign _66 = _38 ? _65 : _41;
    assign _1 = _66;
    always @(posedge _33) begin
        fall_seen_0 <= _1;
    end
    assign _74 = rise_seen_0 | _69;
    assign _75 = _59 & _74;
    assign _70 = _16 & _69;
    assign _76 = _70 | _75;
    assign _77 = _38 ? _76 : _41;
    assign _3 = _77;
    always @(posedge _33) begin
        rise_seen_0 <= _3;
    end
    assign _81 = ~ _69;
    assign _82 = last_fall_0 & _81;
    assign _83 = _57 | _82;
    assign _84 = _38 ? _83 : _41;
    assign _5 = _84;
    always @(posedge _33) begin
        last_fall_0 <= _5;
    end
    assign _94 = s2 ^ s3;
    assign _92 = s1 ^ s2;
    assign _93 = _48 & _92;
    assign _95 = _93 & _94;
    assign _88 = missed_0 & _59;
    assign _96 = _88 | _95;
    assign _97 = _38 ? _96 : _41;
    assign _7 = _97;
    always @(posedge _33) begin
        missed_0 <= _7;
    end
    assign _102 = _24 - fall_ts_0;
    assign _104 = _102 == _103;
    assign _108 = _104 ? vdd : fall_stale_0;
    assign _110 = _98 ? gnd : _108;
    assign _111 = _38 ? _110 : vdd;
    assign _9 = _111;
    always @(posedge _33) begin
        fall_stale_0 <= _9;
    end
    assign _116 = _24 - fall_ts_1;
    assign _117 = _116 == _103;
    assign _121 = _117 ? vdd : fall_stale_1;
    assign _122 = _112 ? gnd : _121;
    assign _123 = _38 ? _122 : vdd;
    assign _10 = _123;
    always @(posedge _33) begin
        fall_stale_1 <= _10;
    end
    assign _124 = { fall_stale_1, fall_stale_0 };
    assign _129 = _24 - rise_ts_0;
    assign _130 = _129 == _103;
    assign _134 = _130 ? vdd : rise_stale_0;
    assign _135 = _125 ? gnd : _134;
    assign _136 = _38 ? _135 : vdd;
    assign _12 = _136;
    always @(posedge _33) begin
        rise_stale_0 <= _12;
    end
    assign _141 = _24 - rise_ts_1;
    assign _142 = _141 == _103;
    assign _146 = _142 ? vdd : rise_stale_1;
    assign _147 = _137 ? gnd : _146;
    assign _148 = _38 ? _147 : vdd;
    assign _13 = _148;
    always @(posedge _33) begin
        rise_stale_1 <= _13;
    end
    assign _149 = { rise_stale_1, rise_stale_0 };
    assign _16 = clear;
    assign _59 = ~ _16;
    assign _153 = toggled_0 & _59;
    assign _154 = _153 | _69;
    assign _155 = _154 | _57;
    assign _156 = _38 ? _155 : _41;
    assign _17 = _156;
    always @(posedge _33) begin
        toggled_0 <= _17;
    end
    assign _98 = _57[0:0];
    assign _158 = _98 ? _24 : fall_ts_0;
    assign _159 = _38 ? _158 : _157;
    assign _19 = _159;
    always @(posedge _33) begin
        fall_ts_0 <= _19;
    end
    assign _112 = _57[1:1];
    assign _161 = _112 ? _24 : fall_ts_1;
    assign _162 = _38 ? _161 : _160;
    assign _20 = _162;
    always @(posedge _33) begin
        fall_ts_1 <= _20;
    end
    assign _163 = { fall_ts_1, fall_ts_0 };
    assign _125 = _69[0:0];
    assign _165 = _125 ? _24 : rise_ts_0;
    assign _166 = _38 ? _165 : _164;
    assign _22 = _166;
    always @(posedge _33) begin
        rise_ts_0 <= _22;
    end
    assign _24 = now;
    assign _137 = _69[1:1];
    assign _168 = _137 ? _24 : rise_ts_1;
    assign _169 = _38 ? _168 : _167;
    assign _25 = _169;
    always @(posedge _33) begin
        rise_ts_1 <= _25;
    end
    assign _170 = { rise_ts_1, rise_ts_0 };
    assign _52 = ~ s2;
    assign _53 = _48 & _52;
    assign _57 = _53 & s3;
    assign _68 = ~ s3;
    assign _175 = warm + _174;
    assign _173 = warm == _172;
    assign _176 = _173 ? warm : _175;
    assign _177 = _38 ? _176 : _171;
    assign _28 = _177;
    always @(posedge _33) begin
        warm <= _28;
    end
    assign _47 = warm == _46;
    assign _48 = { _47, _47 };
    assign _67 = _48 & s2;
    assign _69 = _67 & _68;
    assign _178 = _38 ? s2 : _41;
    assign _30 = _178;
    always @(posedge _33) begin
        s3 <= _30;
    end
    assign _33 = clk;
    assign _35 = pins;
    assign _179 = _38 ? _35 : _41;
    assign _36 = _179;
    always @(posedge _33) begin
        s1 <= _36;
    end
    assign _38 = rst_n;
    assign _180 = _38 ? s1 : _41;
    assign _39 = _180;
    always @(posedge _33) begin
        s2 <= _39;
    end

    /* aliases */

    /* output assignments */
    assign level = s2;
    assign level3 = s3;
    assign rise = _69;
    assign fall = _57;
    assign rise_ts = _170;
    assign fall_ts = _163;
    assign toggled = toggled_0;
    assign rise_stale = _149;
    assign fall_stale = _124;
    assign missed = missed_0;
    assign last_fall = last_fall_0;
    assign rise_seen = rise_seen_0;
    assign fall_seen = fall_seen_0;

endmodule
