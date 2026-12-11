module verdict_hc (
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
    wire [20:0] _53;
    wire _51;
    wire _52;
    wire [21:0] _54;
    wire [20:0] _46;
    wire _44;
    wire _45;
    wire [21:0] _47;
    wire _55;
    wire _56;
    wire _57;
    wire [20:0] _35;
    wire _33;
    wire _34;
    wire [21:0] _36;
    wire [20:0] _24;
    wire _22;
    wire _23;
    wire [21:0] _25;
    wire _37;
    wire _38;
    wire _39;
    wire _58;
    wire _59;
    wire [20:0] _77;
    wire [21:0] _32;
    wire _75;
    wire _76;
    wire [21:0] _78;
    wire [20:0] _73;
    wire _71;
    wire _72;
    wire [21:0] _74;
    wire _79;
    wire _80;
    wire _16;
    wire _18;
    wire _81;
    wire [20:0] _66;
    wire [9:0] _3;
    wire [11:0] _48 = 12'b000000000000;
    wire [21:0] _49;
    wire [19:0] _5;
    wire _19;
    wire [1:0] _20;
    wire [21:0] _21;
    wire [21:0] _50;
    wire _64;
    wire _65;
    wire [21:0] _67;
    wire [20:0] _62;
    wire [21:0] _31 = 22'b0000000000000000100000;
    wire [3:0] _26 = 4'b0000;
    wire [19:0] _27;
    wire _28;
    wire [1:0] _29;
    wire [21:0] _30;
    wire [21:0] _43;
    wire _60;
    wire _61;
    wire [21:0] _63;
    wire _68;
    wire _69;
    wire [15:0] _7;
    wire _17;
    wire _41;
    wire _9;
    wire _40;
    wire _42;
    wire _70;
    wire _11;
    wire _82;
    wire _13;
    wire _15;
    wire _83;

    /* logic */
    assign _53 = _50[20:0];
    assign _51 = _50[21:21];
    assign _52 = ~ _51;
    assign _54 = { _52, _53 };
    assign _46 = _43[20:0];
    assign _44 = _43[21:21];
    assign _45 = ~ _44;
    assign _47 = { _45, _46 };
    assign _55 = _47 < _54;
    assign _56 = ~ _55;
    assign _57 = _42 & _56;
    assign _35 = _32[20:0];
    assign _33 = _32[21:21];
    assign _34 = ~ _33;
    assign _36 = { _34, _35 };
    assign _24 = _21[20:0];
    assign _22 = _21[21:21];
    assign _23 = ~ _22;
    assign _25 = { _23, _24 };
    assign _37 = _25 < _36;
    assign _38 = ~ _37;
    assign _39 = _18 & _38;
    assign _58 = _11 ? _57 : _39;
    assign _59 = _15 & _58;
    assign _77 = _32[20:0];
    assign _32 = _30 + _31;
    assign _75 = _32[21:21];
    assign _76 = ~ _75;
    assign _78 = { _76, _77 };
    assign _73 = _21[20:0];
    assign _71 = _21[21:21];
    assign _72 = ~ _71;
    assign _74 = { _72, _73 };
    assign _79 = _74 < _78;
    assign _80 = ~ _79;
    assign _16 = ~ _9;
    assign _18 = _16 | _17;
    assign _81 = _18 & _80;
    assign _66 = _50[20:0];
    assign _3 = width;
    assign _49 = { _48, _3 };
    assign _5 = n_lo;
    assign _19 = _5[19:19];
    assign _20 = { _19, _19 };
    assign _21 = { _20, _5 };
    assign _50 = _21 + _49;
    assign _64 = _50[21:21];
    assign _65 = ~ _64;
    assign _67 = { _65, _66 };
    assign _62 = _43[20:0];
    assign _27 = { _7, _26 };
    assign _28 = _27[19:19];
    assign _29 = { _28, _28 };
    assign _30 = { _29, _27 };
    assign _43 = _30 - _31;
    assign _60 = _43[21:21];
    assign _61 = ~ _60;
    assign _63 = { _61, _62 };
    assign _68 = _63 < _67;
    assign _69 = ~ _68;
    assign _7 = m;
    assign _17 = _7[15:15];
    assign _41 = ~ _17;
    assign _9 = onesided;
    assign _40 = ~ _9;
    assign _42 = _40 | _41;
    assign _70 = _42 & _69;
    assign _11 = is_max;
    assign _82 = _11 ? _81 : _70;
    assign _13 = invalid;
    assign _15 = ~ _13;
    assign _83 = _15 & _82;

    /* aliases */

    /* output assignments */
    assign pass = _83;
    assign violation = _59;

endmodule
