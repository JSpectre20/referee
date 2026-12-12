module verdict_hc_mut (
    width,
    n_lo,
    m,
    onesided,
    is_max,
    invalid,
    pass,
    violation
);

    input [9:0] width;
    input [19:0] n_lo;
    input [15:0] m;
    input onesided;
    input is_max;
    input invalid;
    output pass;
    output violation;

    /* signal declarations */
    wire [20:0] _52;
    wire _50;
    wire _51;
    wire [21:0] _53;
    wire [20:0] _45;
    wire _43;
    wire _44;
    wire [21:0] _46;
    wire _54;
    wire _55;
    wire _56;
    wire [20:0] _35;
    wire _33;
    wire _34;
    wire [21:0] _36;
    wire [20:0] _28;
    wire _26;
    wire _27;
    wire [21:0] _29;
    wire _37;
    wire _38;
    wire _57;
    wire _58;
    wire [20:0] _76;
    wire [21:0] _25;
    wire _74;
    wire _75;
    wire [21:0] _77;
    wire [20:0] _72;
    wire _70;
    wire _71;
    wire [21:0] _73;
    wire _78;
    wire _79;
    wire _16;
    wire _18;
    wire _80;
    wire [20:0] _65;
    wire [9:0] _3;
    wire [11:0] _47 = 12'b000000000000;
    wire [21:0] _48;
    wire [19:0] _5;
    wire _30;
    wire [1:0] _31;
    wire [21:0] _32;
    wire [21:0] _49;
    wire _63;
    wire _64;
    wire [21:0] _66;
    wire [20:0] _61;
    wire [21:0] _24 = 22'b0000000000000000100000;
    wire [3:0] _19 = 4'b0000;
    wire [19:0] _20;
    wire _21;
    wire [1:0] _22;
    wire [21:0] _23;
    wire [21:0] _42;
    wire _59;
    wire _60;
    wire [21:0] _62;
    wire _67;
    wire _68;
    wire [15:0] _7;
    wire _17;
    wire _40;
    wire _9;
    wire _39;
    wire _41;
    wire _69;
    wire _11;
    wire _81;
    wire _13;
    wire _15;
    wire _82;

    /* logic */
    assign _52 = _49[20:0];
    assign _50 = _49[21:21];
    assign _51 = ~ _50;
    assign _53 = { _51, _52 };
    assign _45 = _42[20:0];
    assign _43 = _42[21:21];
    assign _44 = ~ _43;
    assign _46 = { _44, _45 };
    assign _54 = _46 < _53;
    assign _55 = ~ _54;
    assign _56 = _41 & _55;
    assign _35 = _32[20:0];
    assign _33 = _32[21:21];
    assign _34 = ~ _33;
    assign _36 = { _34, _35 };
    assign _28 = _25[20:0];
    assign _26 = _25[21:21];
    assign _27 = ~ _26;
    assign _29 = { _27, _28 };
    assign _37 = _29 < _36;
    assign _38 = _18 & _37;
    assign _57 = _11 ? _56 : _38;
    assign _58 = _15 & _57;
    assign _76 = _25[20:0];
    assign _25 = _23 + _24;
    assign _74 = _25[21:21];
    assign _75 = ~ _74;
    assign _77 = { _75, _76 };
    assign _72 = _32[20:0];
    assign _70 = _32[21:21];
    assign _71 = ~ _70;
    assign _73 = { _71, _72 };
    assign _78 = _73 < _77;
    assign _79 = ~ _78;
    assign _16 = ~ _9;
    assign _18 = _16 | _17;
    assign _80 = _18 & _79;
    assign _65 = _49[20:0];
    assign _3 = width;
    assign _48 = { _47, _3 };
    assign _5 = n_lo;
    assign _30 = _5[19:19];
    assign _31 = { _30, _30 };
    assign _32 = { _31, _5 };
    assign _49 = _32 + _48;
    assign _63 = _49[21:21];
    assign _64 = ~ _63;
    assign _66 = { _64, _65 };
    assign _61 = _42[20:0];
    assign _20 = { _7, _19 };
    assign _21 = _20[19:19];
    assign _22 = { _21, _21 };
    assign _23 = { _22, _20 };
    assign _42 = _23 - _24;
    assign _59 = _42[21:21];
    assign _60 = ~ _59;
    assign _62 = { _60, _61 };
    assign _67 = _62 < _66;
    assign _68 = ~ _67;
    assign _7 = m;
    assign _17 = _7[15:15];
    assign _40 = ~ _17;
    assign _9 = onesided;
    assign _39 = ~ _9;
    assign _41 = _39 | _40;
    assign _69 = _41 & _68;
    assign _11 = is_max;
    assign _81 = _11 ? _80 : _69;
    assign _13 = invalid;
    assign _15 = ~ _13;
    assign _82 = _15 & _81;

    /* aliases */

    /* output assignments */
    assign pass = _82;
    assign violation = _58;

endmodule
