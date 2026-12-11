module verdict_hc_k8 (
    width,
    n_lo,
    m,
    onesided,
    is_max,
    invalid,
    pass,
    violation
);

    input width;
    input [9:0] n_lo;
    input [5:0] m;
    input onesided;
    input is_max;
    input invalid;
    output pass;
    output violation;

    /* signal declarations */
    wire [10:0] _53;
    wire _51;
    wire _52;
    wire [11:0] _54;
    wire [10:0] _48;
    wire _46;
    wire _47;
    wire [11:0] _49;
    wire _55;
    wire _56;
    wire [10:0] _36;
    wire _34;
    wire _35;
    wire [11:0] _37;
    wire [10:0] _29;
    wire _27;
    wire _28;
    wire [11:0] _30;
    wire _38;
    wire _39;
    wire _57;
    wire _58;
    wire [10:0] _76;
    wire [11:0] _26;
    wire _74;
    wire _75;
    wire [11:0] _77;
    wire [10:0] _72;
    wire _70;
    wire _71;
    wire [11:0] _73;
    wire _78;
    wire _79;
    wire _16;
    wire _18;
    wire _80;
    wire [10:0] _65;
    wire _3;
    wire [10:0] _43 = 11'b00000000000;
    wire [11:0] _44;
    wire [9:0] _5;
    wire _31;
    wire [1:0] _32;
    wire [11:0] _33;
    wire [11:0] _45;
    wire _63;
    wire _64;
    wire [11:0] _66;
    wire [10:0] _61;
    wire [11:0] _25 = 12'b000000010000;
    wire [2:0] _19 = 3'b000;
    wire [8:0] _20;
    wire _21;
    wire [1:0] _22;
    wire [2:0] _23;
    wire [11:0] _24;
    wire [11:0] _50;
    wire _59;
    wire _60;
    wire [11:0] _62;
    wire _67;
    wire _68;
    wire [5:0] _7;
    wire _17;
    wire _41;
    wire _9;
    wire _40;
    wire _42;
    wire _69;
    wire _11;
    wire _81;
    wire _13;
    wire _15;
    wire _82;

    /* logic */
    assign _53 = _50[10:0];
    assign _51 = _50[11:11];
    assign _52 = ~ _51;
    assign _54 = { _52, _53 };
    assign _48 = _45[10:0];
    assign _46 = _45[11:11];
    assign _47 = ~ _46;
    assign _49 = { _47, _48 };
    assign _55 = _49 < _54;
    assign _56 = _42 & _55;
    assign _36 = _33[10:0];
    assign _34 = _33[11:11];
    assign _35 = ~ _34;
    assign _37 = { _35, _36 };
    assign _29 = _26[10:0];
    assign _27 = _26[11:11];
    assign _28 = ~ _27;
    assign _30 = { _28, _29 };
    assign _38 = _30 < _37;
    assign _39 = _18 & _38;
    assign _57 = _11 ? _56 : _39;
    assign _58 = _15 & _57;
    assign _76 = _26[10:0];
    assign _26 = _24 + _25;
    assign _74 = _26[11:11];
    assign _75 = ~ _74;
    assign _77 = { _75, _76 };
    assign _72 = _33[10:0];
    assign _70 = _33[11:11];
    assign _71 = ~ _70;
    assign _73 = { _71, _72 };
    assign _78 = _73 < _77;
    assign _79 = ~ _78;
    assign _16 = ~ _9;
    assign _18 = _16 | _17;
    assign _80 = _18 & _79;
    assign _65 = _45[10:0];
    assign _3 = width;
    assign _44 = { _43, _3 };
    assign _5 = n_lo;
    assign _31 = _5[9:9];
    assign _32 = { _31, _31 };
    assign _33 = { _32, _5 };
    assign _45 = _33 + _44;
    assign _63 = _45[11:11];
    assign _64 = ~ _63;
    assign _66 = { _64, _65 };
    assign _61 = _50[10:0];
    assign _20 = { _7, _19 };
    assign _21 = _20[8:8];
    assign _22 = { _21, _21 };
    assign _23 = { _22, _21 };
    assign _24 = { _23, _20 };
    assign _50 = _24 - _25;
    assign _59 = _50[11:11];
    assign _60 = ~ _59;
    assign _62 = { _60, _61 };
    assign _67 = _62 < _66;
    assign _68 = ~ _67;
    assign _7 = m;
    assign _17 = _7[5:5];
    assign _41 = ~ _17;
    assign _9 = onesided;
    assign _40 = ~ _9;
    assign _42 = _40 | _41;
    assign _69 = _42 & _68;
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
