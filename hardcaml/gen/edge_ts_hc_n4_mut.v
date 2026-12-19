module edge_ts_hc_n4_mut (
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

    input [3:0] clear;
    input [15:0] now;
    input clk;
    input [3:0] pins;
    input rst_n;
    output [3:0] level;
    output [3:0] level3;
    output [3:0] rise;
    output [3:0] fall;
    output [63:0] rise_ts;
    output [63:0] fall_ts;
    output [3:0] toggled;
    output [3:0] rise_stale;
    output [3:0] fall_stale;
    output [3:0] missed;
    output [3:0] last_fall;
    output [3:0] rise_seen;
    output [3:0] fall_seen;

    /* signal declarations */
    wire [3:0] _70 = 4'b0000;
    wire [3:0] _69 = 4'b0000;
    wire [3:0] _72;
    wire [3:0] _73;
    wire [3:0] _67;
    wire [3:0] _74;
    wire [3:0] _75;
    wire [3:0] _1;
    reg [3:0] fall_seen_0;
    wire [3:0] _81 = 4'b0000;
    wire [3:0] _80 = 4'b0000;
    wire [3:0] _83;
    wire [3:0] _84;
    wire [3:0] _79;
    wire [3:0] _85;
    wire [3:0] _86;
    wire [3:0] _3;
    reg [3:0] rise_seen_0;
    wire [3:0] _88 = 4'b0000;
    wire [3:0] _87 = 4'b0000;
    wire [3:0] _90;
    wire [3:0] _91;
    wire [3:0] _92;
    wire [3:0] _93;
    wire [3:0] _5;
    reg [3:0] last_fall_0;
    wire [3:0] _95 = 4'b0000;
    wire [3:0] _94 = 4'b0000;
    wire [3:0] _103;
    wire [3:0] _101;
    wire [3:0] _102;
    wire [3:0] _104;
    wire [3:0] _97;
    wire [3:0] _105;
    wire [3:0] _106;
    wire [3:0] _7;
    reg [3:0] missed_0;
    wire _115 = 1'b0;
    wire _114 = 1'b0;
    wire [15:0] _111;
    wire _113;
    wire _117;
    wire _119;
    wire _120;
    wire _9;
    reg fall_stale_0;
    wire _128 = 1'b0;
    wire _127 = 1'b0;
    wire [15:0] _125;
    wire _126;
    wire _130;
    wire _131;
    wire _132;
    wire _10;
    reg fall_stale_1;
    wire _140 = 1'b0;
    wire _139 = 1'b0;
    wire [15:0] _137;
    wire _138;
    wire _142;
    wire _143;
    wire _144;
    wire _11;
    reg fall_stale_2;
    wire _152 = 1'b0;
    wire _151 = 1'b0;
    wire [15:0] _149;
    wire _150;
    wire _154;
    wire _155;
    wire _156;
    wire _12;
    reg fall_stale_3;
    wire [3:0] _157;
    wire _165 = 1'b0;
    wire _164 = 1'b0;
    wire [15:0] _162;
    wire _163;
    wire _167;
    wire _168;
    wire _169;
    wire _14;
    reg rise_stale_0;
    wire _177 = 1'b0;
    wire _176 = 1'b0;
    wire [15:0] _174;
    wire _175;
    wire _179;
    wire _180;
    wire _181;
    wire _15;
    reg rise_stale_1;
    wire _189 = 1'b0;
    wire _188 = 1'b0;
    wire [15:0] _186;
    wire _187;
    wire _191;
    wire _192;
    wire _193;
    wire _16;
    reg rise_stale_2;
    wire _201 = 1'b0;
    wire _200 = 1'b0;
    wire gnd = 1'b0;
    wire [15:0] _112 = 16'b0100000000000000;
    wire [15:0] _198;
    wire _199;
    wire _203;
    wire _204;
    wire _205;
    wire _17;
    reg rise_stale_3;
    wire [3:0] _206;
    wire [3:0] _208 = 4'b0000;
    wire [3:0] _207 = 4'b0000;
    wire [3:0] _20;
    wire [3:0] _68;
    wire [3:0] _210;
    wire [3:0] _211;
    wire [3:0] _212;
    wire [3:0] _213;
    wire [3:0] _21;
    reg [3:0] toggled_0;
    wire [15:0] _109 = 16'b0000000000000000;
    wire [15:0] _108 = 16'b0000000000000000;
    wire _107;
    wire [15:0] _217;
    wire [15:0] _214 = 16'b0000000000000000;
    wire [15:0] _218;
    wire [15:0] _23;
    reg [15:0] fall_ts_0;
    wire [15:0] _123 = 16'b0000000000000000;
    wire [15:0] _122 = 16'b0000000000000000;
    wire _121;
    wire [15:0] _220;
    wire [15:0] _219 = 16'b0000000000000000;
    wire [15:0] _221;
    wire [15:0] _24;
    reg [15:0] fall_ts_1;
    wire [15:0] _135 = 16'b0000000000000000;
    wire [15:0] _134 = 16'b0000000000000000;
    wire _133;
    wire [15:0] _223;
    wire [15:0] _222 = 16'b0000000000000000;
    wire [15:0] _224;
    wire [15:0] _25;
    reg [15:0] fall_ts_2;
    wire [15:0] _147 = 16'b0000000000000000;
    wire [15:0] _146 = 16'b0000000000000000;
    wire [15:0] _215 = 16'b0000000000000001;
    wire [15:0] _216;
    wire _145;
    wire [15:0] _226;
    wire [15:0] _225 = 16'b0000000000000000;
    wire [15:0] _227;
    wire [15:0] _26;
    reg [15:0] fall_ts_3;
    wire [63:0] _228;
    wire [15:0] _160 = 16'b0000000000000000;
    wire [15:0] _159 = 16'b0000000000000000;
    wire _158;
    wire [15:0] _230;
    wire [15:0] _229 = 16'b0000000000000000;
    wire [15:0] _231;
    wire [15:0] _28;
    reg [15:0] rise_ts_0;
    wire [15:0] _172 = 16'b0000000000000000;
    wire [15:0] _171 = 16'b0000000000000000;
    wire _170;
    wire [15:0] _233;
    wire [15:0] _232 = 16'b0000000000000000;
    wire [15:0] _234;
    wire [15:0] _29;
    reg [15:0] rise_ts_1;
    wire [15:0] _184 = 16'b0000000000000000;
    wire [15:0] _183 = 16'b0000000000000000;
    wire _182;
    wire [15:0] _236;
    wire [15:0] _235 = 16'b0000000000000000;
    wire [15:0] _237;
    wire [15:0] _30;
    reg [15:0] rise_ts_2;
    wire [15:0] _196 = 16'b0000000000000000;
    wire [15:0] _195 = 16'b0000000000000000;
    wire [15:0] _32;
    wire _194;
    wire [15:0] _239;
    wire [15:0] _238 = 16'b0000000000000000;
    wire [15:0] _240;
    wire [15:0] _33;
    reg [15:0] rise_ts_3;
    wire [63:0] _241;
    wire [3:0] _61;
    wire [3:0] _62;
    wire [3:0] _66;
    wire [3:0] _77;
    wire [1:0] _54 = 2'b11;
    wire [1:0] _51 = 2'b00;
    wire [1:0] _50 = 2'b00;
    wire [1:0] _245 = 2'b01;
    wire [1:0] _246;
    wire [1:0] _243 = 2'b11;
    wire _244;
    wire [1:0] _247;
    wire [1:0] _242 = 2'b00;
    wire [1:0] _248;
    wire [1:0] _36;
    reg [1:0] warm;
    wire _55;
    wire [1:0] _56;
    wire [3:0] _57;
    wire [3:0] _76;
    wire [3:0] _78;
    wire [3:0] _64 = 4'b0000;
    wire [3:0] _63 = 4'b0000;
    wire [3:0] _249;
    wire [3:0] _38;
    reg [3:0] s3;
    wire [3:0] _59 = 4'b0000;
    wire [3:0] _58 = 4'b0000;
    wire vdd = 1'b1;
    wire [3:0] _99 = 4'b0000;
    wire [3:0] _98 = 4'b0000;
    wire _41;
    wire [3:0] _43;
    wire [3:0] _250;
    wire [3:0] _44;
    reg [3:0] s1;
    wire [3:0] _49 = 4'b0000;
    wire _46;
    wire [3:0] _251;
    wire [3:0] _47;
    reg [3:0] s2;

    /* logic */
    assign _72 = fall_seen_0 | _66;
    assign _73 = _68 & _72;
    assign _67 = _20 & _66;
    assign _74 = _67 | _73;
    assign _75 = _46 ? _74 : _49;
    assign _1 = _75;
    always @(posedge _41) begin
        fall_seen_0 <= _1;
    end
    assign _83 = rise_seen_0 | _78;
    assign _84 = _68 & _83;
    assign _79 = _20 & _78;
    assign _85 = _79 | _84;
    assign _86 = _46 ? _85 : _49;
    assign _3 = _86;
    always @(posedge _41) begin
        rise_seen_0 <= _3;
    end
    assign _90 = ~ _78;
    assign _91 = last_fall_0 & _90;
    assign _92 = _66 | _91;
    assign _93 = _46 ? _92 : _49;
    assign _5 = _93;
    always @(posedge _41) begin
        last_fall_0 <= _5;
    end
    assign _103 = s2 ^ s3;
    assign _101 = s1 ^ s2;
    assign _102 = _57 & _101;
    assign _104 = _102 & _103;
    assign _97 = missed_0 & _68;
    assign _105 = _97 | _104;
    assign _106 = _46 ? _105 : _49;
    assign _7 = _106;
    always @(posedge _41) begin
        missed_0 <= _7;
    end
    assign _111 = _32 - fall_ts_0;
    assign _113 = _111 == _112;
    assign _117 = _113 ? vdd : fall_stale_0;
    assign _119 = _107 ? gnd : _117;
    assign _120 = _46 ? _119 : vdd;
    assign _9 = _120;
    always @(posedge _41) begin
        fall_stale_0 <= _9;
    end
    assign _125 = _32 - fall_ts_1;
    assign _126 = _125 == _112;
    assign _130 = _126 ? vdd : fall_stale_1;
    assign _131 = _121 ? gnd : _130;
    assign _132 = _46 ? _131 : vdd;
    assign _10 = _132;
    always @(posedge _41) begin
        fall_stale_1 <= _10;
    end
    assign _137 = _32 - fall_ts_2;
    assign _138 = _137 == _112;
    assign _142 = _138 ? vdd : fall_stale_2;
    assign _143 = _133 ? gnd : _142;
    assign _144 = _46 ? _143 : vdd;
    assign _11 = _144;
    always @(posedge _41) begin
        fall_stale_2 <= _11;
    end
    assign _149 = _32 - fall_ts_3;
    assign _150 = _149 == _112;
    assign _154 = _150 ? vdd : fall_stale_3;
    assign _155 = _145 ? gnd : _154;
    assign _156 = _46 ? _155 : vdd;
    assign _12 = _156;
    always @(posedge _41) begin
        fall_stale_3 <= _12;
    end
    assign _157 = { fall_stale_3, fall_stale_2, fall_stale_1, fall_stale_0 };
    assign _162 = _32 - rise_ts_0;
    assign _163 = _162 == _112;
    assign _167 = _163 ? vdd : rise_stale_0;
    assign _168 = _158 ? gnd : _167;
    assign _169 = _46 ? _168 : vdd;
    assign _14 = _169;
    always @(posedge _41) begin
        rise_stale_0 <= _14;
    end
    assign _174 = _32 - rise_ts_1;
    assign _175 = _174 == _112;
    assign _179 = _175 ? vdd : rise_stale_1;
    assign _180 = _170 ? gnd : _179;
    assign _181 = _46 ? _180 : vdd;
    assign _15 = _181;
    always @(posedge _41) begin
        rise_stale_1 <= _15;
    end
    assign _186 = _32 - rise_ts_2;
    assign _187 = _186 == _112;
    assign _191 = _187 ? vdd : rise_stale_2;
    assign _192 = _182 ? gnd : _191;
    assign _193 = _46 ? _192 : vdd;
    assign _16 = _193;
    always @(posedge _41) begin
        rise_stale_2 <= _16;
    end
    assign _198 = _32 - rise_ts_3;
    assign _199 = _198 == _112;
    assign _203 = _199 ? vdd : rise_stale_3;
    assign _204 = _194 ? gnd : _203;
    assign _205 = _46 ? _204 : vdd;
    assign _17 = _205;
    always @(posedge _41) begin
        rise_stale_3 <= _17;
    end
    assign _206 = { rise_stale_3, rise_stale_2, rise_stale_1, rise_stale_0 };
    assign _20 = clear;
    assign _68 = ~ _20;
    assign _210 = toggled_0 & _68;
    assign _211 = _210 | _78;
    assign _212 = _211 | _66;
    assign _213 = _46 ? _212 : _49;
    assign _21 = _213;
    always @(posedge _41) begin
        toggled_0 <= _21;
    end
    assign _107 = _66[0:0];
    assign _217 = _107 ? _216 : fall_ts_0;
    assign _218 = _46 ? _217 : _214;
    assign _23 = _218;
    always @(posedge _41) begin
        fall_ts_0 <= _23;
    end
    assign _121 = _66[1:1];
    assign _220 = _121 ? _216 : fall_ts_1;
    assign _221 = _46 ? _220 : _219;
    assign _24 = _221;
    always @(posedge _41) begin
        fall_ts_1 <= _24;
    end
    assign _133 = _66[2:2];
    assign _223 = _133 ? _216 : fall_ts_2;
    assign _224 = _46 ? _223 : _222;
    assign _25 = _224;
    always @(posedge _41) begin
        fall_ts_2 <= _25;
    end
    assign _216 = _32 + _215;
    assign _145 = _66[3:3];
    assign _226 = _145 ? _216 : fall_ts_3;
    assign _227 = _46 ? _226 : _225;
    assign _26 = _227;
    always @(posedge _41) begin
        fall_ts_3 <= _26;
    end
    assign _228 = { fall_ts_3, fall_ts_2, fall_ts_1, fall_ts_0 };
    assign _158 = _78[0:0];
    assign _230 = _158 ? _32 : rise_ts_0;
    assign _231 = _46 ? _230 : _229;
    assign _28 = _231;
    always @(posedge _41) begin
        rise_ts_0 <= _28;
    end
    assign _170 = _78[1:1];
    assign _233 = _170 ? _32 : rise_ts_1;
    assign _234 = _46 ? _233 : _232;
    assign _29 = _234;
    always @(posedge _41) begin
        rise_ts_1 <= _29;
    end
    assign _182 = _78[2:2];
    assign _236 = _182 ? _32 : rise_ts_2;
    assign _237 = _46 ? _236 : _235;
    assign _30 = _237;
    always @(posedge _41) begin
        rise_ts_2 <= _30;
    end
    assign _32 = now;
    assign _194 = _78[3:3];
    assign _239 = _194 ? _32 : rise_ts_3;
    assign _240 = _46 ? _239 : _238;
    assign _33 = _240;
    always @(posedge _41) begin
        rise_ts_3 <= _33;
    end
    assign _241 = { rise_ts_3, rise_ts_2, rise_ts_1, rise_ts_0 };
    assign _61 = ~ s2;
    assign _62 = _57 & _61;
    assign _66 = _62 & s3;
    assign _77 = ~ s3;
    assign _246 = warm + _245;
    assign _244 = warm == _243;
    assign _247 = _244 ? warm : _246;
    assign _248 = _46 ? _247 : _242;
    assign _36 = _248;
    always @(posedge _41) begin
        warm <= _36;
    end
    assign _55 = warm == _54;
    assign _56 = { _55, _55 };
    assign _57 = { _56, _56 };
    assign _76 = _57 & s2;
    assign _78 = _76 & _77;
    assign _249 = _46 ? s2 : _49;
    assign _38 = _249;
    always @(posedge _41) begin
        s3 <= _38;
    end
    assign _41 = clk;
    assign _43 = pins;
    assign _250 = _46 ? _43 : _49;
    assign _44 = _250;
    always @(posedge _41) begin
        s1 <= _44;
    end
    assign _46 = rst_n;
    assign _251 = _46 ? s1 : _49;
    assign _47 = _251;
    always @(posedge _41) begin
        s2 <= _47;
    end

    /* aliases */

    /* output assignments */
    assign level = s2;
    assign level3 = s3;
    assign rise = _78;
    assign fall = _66;
    assign rise_ts = _241;
    assign fall_ts = _228;
    assign toggled = toggled_0;
    assign rise_stale = _206;
    assign fall_stale = _157;
    assign missed = missed_0;
    assign last_fall = last_fall_0;
    assign rise_seen = rise_seen_0;
    assign fall_seen = fall_seen_0;

endmodule
