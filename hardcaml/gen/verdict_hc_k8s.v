module verdict_hc_k8s (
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
    wire [10:0] _54;
    wire _52;
    wire _53;
    wire [11:0] _55;
    wire [10:0] _47;
    wire _45;
    wire _46;
    wire [11:0] _48;
    wire _56;
    wire _57;
    wire _58;
    wire [10:0] _36;
    wire _34;
    wire _35;
    wire [11:0] _37;
    wire [10:0] _24;
    wire _22;
    wire _23;
    wire [11:0] _25;
    wire _38;
    wire _39;
    wire _40;
    wire _59;
    wire _60;
    wire [10:0] _78;
    wire [11:0] _33;
    wire _76;
    wire _77;
    wire [11:0] _79;
    wire [10:0] _74;
    wire _72;
    wire _73;
    wire [11:0] _75;
    wire _80;
    wire _81;
    wire _16;
    wire _18;
    wire _82;
    wire [10:0] _67;
    wire _3;
    wire [10:0] _49 = 11'b00000000000;
    wire [11:0] _50;
    wire [9:0] _5;
    wire _19;
    wire [1:0] _20;
    wire [11:0] _21;
    wire [11:0] _51;
    wire _65;
    wire _66;
    wire [11:0] _68;
    wire [10:0] _63;
    wire [11:0] _32 = 12'b000000010000;
    wire [2:0] _26 = 3'b000;
    wire [8:0] _27;
    wire _28;
    wire [1:0] _29;
    wire [2:0] _30;
    wire [11:0] _31;
    wire [11:0] _44;
    wire _61;
    wire _62;
    wire [11:0] _64;
    wire _69;
    wire _70;
    wire [5:0] _7;
    wire _17;
    wire _42;
    wire _9;
    wire _41;
    wire _43;
    wire _71;
    wire _11;
    wire _83;
    wire _13;
    wire _15;
    wire _84;

    /* logic */
    assign _54 = _51[10:0];
    assign _52 = _51[11:11];
    assign _53 = ~ _52;
    assign _55 = { _53, _54 };
    assign _47 = _44[10:0];
    assign _45 = _44[11:11];
    assign _46 = ~ _45;
    assign _48 = { _46, _47 };
    assign _56 = _48 < _55;
    assign _57 = ~ _56;
    assign _58 = _43 & _57;
    assign _36 = _33[10:0];
    assign _34 = _33[11:11];
    assign _35 = ~ _34;
    assign _37 = { _35, _36 };
    assign _24 = _21[10:0];
    assign _22 = _21[11:11];
    assign _23 = ~ _22;
    assign _25 = { _23, _24 };
    assign _38 = _25 < _37;
    assign _39 = ~ _38;
    assign _40 = _18 & _39;
    assign _59 = _11 ? _58 : _40;
    assign _60 = _15 & _59;
    assign _78 = _33[10:0];
    assign _33 = _31 + _32;
    assign _76 = _33[11:11];
    assign _77 = ~ _76;
    assign _79 = { _77, _78 };
    assign _74 = _21[10:0];
    assign _72 = _21[11:11];
    assign _73 = ~ _72;
    assign _75 = { _73, _74 };
    assign _80 = _75 < _79;
    assign _81 = ~ _80;
    assign _16 = ~ _9;
    assign _18 = _16 | _17;
    assign _82 = _18 & _81;
    assign _67 = _51[10:0];
    assign _3 = width;
    assign _50 = { _49, _3 };
    assign _5 = n_lo;
    assign _19 = _5[9:9];
    assign _20 = { _19, _19 };
    assign _21 = { _20, _5 };
    assign _51 = _21 + _50;
    assign _65 = _51[11:11];
    assign _66 = ~ _65;
    assign _68 = { _66, _67 };
    assign _63 = _44[10:0];
    assign _27 = { _7, _26 };
    assign _28 = _27[8:8];
    assign _29 = { _28, _28 };
    assign _30 = { _29, _28 };
    assign _31 = { _30, _27 };
    assign _44 = _31 - _32;
    assign _61 = _44[11:11];
    assign _62 = ~ _61;
    assign _64 = { _62, _63 };
    assign _69 = _64 < _68;
    assign _70 = ~ _69;
    assign _7 = m;
    assign _17 = _7[5:5];
    assign _42 = ~ _17;
    assign _9 = onesided;
    assign _41 = ~ _9;
    assign _43 = _41 | _42;
    assign _71 = _43 & _70;
    assign _11 = is_max;
    assign _83 = _11 ? _82 : _71;
    assign _13 = invalid;
    assign _15 = ~ _13;
    assign _84 = _15 & _83;

    /* aliases */

    /* output assignments */
    assign pass = _84;
    assign violation = _60;

endmodule
