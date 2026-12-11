# IHP SRAM macro views (vendored)

`RM_IHPSG13_1P_512x16_c2_bm_bist`: single port, 512 words x 16 bits, the IHP SG13 SRAM used for
each engine's program memory. GDS, LEF, CDL and the three corner libraries, from the IHP Open PDK
(Apache-2.0, `ihp-sg13g2/libs.ref/sg13g2_sram/`; the CMOS5L PDK links its SRAM folder there).

This set is taken as one consistent set from MarcosAsh/protocol-emulator (Apache-2.0, commit
`b024ff622f473f6cac3730ae798057028114d64a`, `macro/`), an 8x4 SG13CMOS5L Tiny Tapeout design that hardens and passes the precheck
with it: the CDL and libraries are byte-identical to the PDK's (commit
`e10b639b2e88e2d497309ec041a1eefc41b30d06`); the GDS is the PDK's from an earlier revision; the
LEF's Metal4 obstruction is cut where the supply columns cross the band between the periphery and
the array, so that full-height power stripes can be drawn over the macro (the approach of Ken
Pettit's ihp-um-janestreet-prism, `trim_sram_lef.py`, Apache-2.0).

Used by `src/config.json` (MACROS) and `odb_sram_stripes.py`; the simulation model is in
`test/models/`.
