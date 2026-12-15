  // ---- covers (included by interval_formal.sv; task v_cover) ----------------------------------
`ifdef COVERS
  // for X kind ci, Y kind cj (0 rise, 1 fall, 2 last), the same pin or two pins (cs), and a rising
  // or a falling trigger edge (ct): each verdict and the band, exact, and a flagged CAN'T TELL
  genvar ci, cj, cs, ct;
  generate
    for (ci = 0; ci < 3; ci = ci + 1) begin : g_cx
      for (cj = 0; cj < 3; cj = cj + 1) begin : g_cy
        for (cs = 0; cs < 2; cs = cs + 1) begin : g_cs
          for (ct = 0; ct < 2; ct = ct + 1) begin : g_ct
            wire sel = judge && !flagj && kx == ci && ky == cj && (px == py) == (cs == 1) && tsel[0] == (ct == 1);
            always @($global_clock) begin
              cover (sel && pass);
              cover (sel && viol);
              cover (sel && !inv && !pass && !viol);  // inside the 2-cycle band
              cover (sel && inv);                     // flagged
            end
          end
        end
      end
    end
  endgenerate
`endif
