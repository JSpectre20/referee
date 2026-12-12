# SPDX-License-Identifier: Apache-2.0
"""Post-tag diff 4 (SRAM step 2, owner's design B with fixes, D-032): 512-word programs.

JMP / LOOP take a 9-bit absolute address; BR reaches only its own 128-word page
({pc[8:7] of the BR, pa}). The assembler turns a BR to another page into
`br !c, skip; jmp target; skip:` (a taken branch then costs 2 cycles, not 1), pads with
NOPs when that pair would straddle a page edge, repeats the layout until nothing moves
(a fixpoint), reports every inserted word with its address and cycle cost, and refuses
to insert anything inside `.exact` ... `.endexact`. These tests check the assembler
(tools/refasm.py and the spike's copy, spike/asm_v1.py) and run the results on the model
(tools/refmodel.py: spike/model_v1.py with the post-tag diffs).

    cd test && pytest tools/test_pages.py -v
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "spike"))
import refasm  # noqa: E402
import refmodel  # noqa: E402
import asm_v1  # noqa: E402

NOP = refasm.encode_word("nop", {})
HALT = refasm.encode_word("halt", {})


@pytest.fixture(autouse=True)
def engines_512(monkeypatch):
    """These tests are about 512-word engines, whatever variant the suite runs at."""
    monkeypatch.setenv("REFEREE_WORDS", "512")
    monkeypatch.setenv("PLAYER_WORDS", "512")


def nops(n):
    return "nop\n" * n


def asm(src):
    a = refasm.Assembler(60e6, refasm.REFEREE)
    return a, a.assemble(src)


def run(words, cycles, words_max=512, pc=0):
    """Run `words` on a model engine from `pc` (T = C = 0 at the start) -> the pc before every cycle."""
    en = refmodel.V1Engine(0, words_max, True, refmodel.switches())
    en.img[:len(words)] = words
    en.img[len(words):words_max] = [HALT] * (words_max - len(words))
    en.state, en.pc = "running", pc
    pcs = []
    for _ in range(cycles):
        if en.state != "running":
            break
        pcs.append(en.pc)
        en.step(0, 0)
    return pcs, en


def jumps(a):
    return [x for x in a.inserted if x["kind"] == "jump"]


def pads(a):
    return [x for x in a.inserted if x["kind"] == "pad"]


def test_br_in_page_0_to_page_2_is_expanded_and_costs_one_more_cycle_taken():
    src = "jnt far\njt far\n" + nops(298) + "far: halt\n"  # T = 0: jnt is taken, jt is not
    a, w = asm(src)
    assert a.names["far"] == 302 and len(w) == 303
    assert refasm.decode_word(w[0]) == ("br", {"c": refasm.T.ENUMS["c"]["T"], "pa": 2})  # br !nT, skip (word 2)
    assert refasm.decode_word(w[1]) == ("jmp", {"a": 302})
    assert refasm.decode_word(w[2]) == ("br", {"c": refasm.T.ENUMS["c"]["nT"], "pa": 4})  # br !T, skip (word 4)
    assert refasm.decode_word(w[3]) == ("jmp", {"a": 302})
    assert [(x["br"], x["addr"], x["target"]) for x in jumps(a)] == [(0, 1, 302), (2, 3, 302)]
    assert all("taken: 2 cycles" in x["cycles"] for x in jumps(a)) and not pads(a)
    assert sum("inserted jump at 0x001" in n and "taken: 2 cycles" in n for n in a.notes) == 1
    pcs, _ = run(w, 5)
    assert pcs[:3] == [0, 1, 302], "taken: the BR falls through to the inserted jump: 2 cycles"
    pcs, _ = run(w, 5, pc=2)  # the jt pair: not taken
    assert pcs[:2] == [2, 4], "not taken: the inverted BR skips the jump: 1 cycle"


def test_in_page_br_is_unchanged_and_crosses_no_page():
    a, w = asm(nops(130) + "x: nop\njnt x\n")  # page 1 to page 1: one word, the page's own offset
    assert refasm.decode_word(w[131]) == ("br", {"c": refasm.T.ENUMS["c"]["nT"], "pa": 130 - 128})
    assert not a.inserted and len(w) == 132
    pcs, _ = run(w, 140)
    assert pcs[130:134] == [130, 131, 130, 131], "BR goes to {pc[8:7], pa}: page 1, not page 0"


def test_one_insertion_pushes_another_br_across_a_page_edge_fixpoint():
    """A (word 120) targets page 1: it grows by a word, which pushes B from word 127 (page 0,
    target 0: in its page) to word 128 (page 1): B needs its own jump on the next pass."""
    src = "start: nop\n" + nops(119) + "jnt far\n" + nops(6) + "back: jnt start\n" + nops(40) + "far: jnt back\n"
    a0 = refasm.Assembler(60e6, refasm.REFEREE)
    first, _ = a0.place(a0.read(src), set())
    assert a0.names["back"] == 127 and a0.names["far"] == 168, "pass 1: B at 127, in page 0 with its target"
    a, w = asm(src)
    assert a.names["back"] == 128 and a.names["far"] == 170, "A's jump moved B to 128, B's jump moved far again"
    assert [(x["br"], x["target"]) for x in jumps(a)] == [(120, 170), (128, 0)]
    assert refasm.decode_word(w[128]) == ("br", {"c": refasm.T.ENUMS["c"]["T"], "pa": 130 - 128})
    assert refasm.decode_word(w[129]) == ("jmp", {"a": 0})
    # far (page 1) branches back to `back` (page 1): in its page, one word
    assert refasm.decode_word(w[170]) == ("br", {"c": refasm.T.ENUMS["c"]["nT"], "pa": 0})
    pcs, _ = run(w, 200)
    i = pcs.index(120)
    assert pcs[i:i + 6] == [120, 121, 170, 128, 129, 0], "A taken, far -> back, B taken to start"
    # a pass limit is an error, not a wrong program
    lim = refasm.MAX_PASSES
    try:
        refasm.MAX_PASSES = 1
        with pytest.raises(refasm.AsmError, match="did not settle"):
            asm(src)
    finally:
        refasm.MAX_PASSES = lim


@pytest.mark.parametrize("at, pad", [(127, 1), (126, 2), (125, 0)])
def test_br_in_a_pages_last_words_is_padded_into_the_next_page(at, pad):
    src = nops(at) + "b: jnt far\n" + nops(200) + "far: halt\n"
    a, w = asm(src)
    br = at + pad
    assert a.names["b"] == br, "the label names the BR, after the padding"
    assert w[at:br] == [NOP] * pad and refasm.decode_word(w[br])[0] == "br"
    assert (br + 2) // 128 == br // 128, "br !c, skip; jmp; skip: in one page"
    assert [(x["addr"], x["words"]) for x in pads(a)] == ([(at, pad)] if pad else [])
    if pad:
        assert f"{pad} cycle(s) if execution falls through" in pads(a)[0]["cycles"]
        assert any(f"{pad} padding NOP(s) at {at:#05x}" in n for n in a.notes)
    pcs, _ = run(w, 600)
    assert pcs[at:at + pad + 3] == list(range(at, br + 2)) + [a.names["far"]], "pad NOPs, br, jmp, far"


@pytest.mark.parametrize("at", [126, 127])
def test_br_whose_padding_reaches_its_targets_page_is_only_padded(at):
    """Review F1: a BR in a page's last 2 words whose target is early in the next page needs
    an expansion where it is, but after the padding it sits in its target's page. The exact
    fixpoint oscillates there; the result must be padding only (no inserted jump, taken = 1
    cycle), not an expanded BR in its own page reported as "another page"."""
    src = nops(at) + "b: jnt far\n" + nops(10) + "far: halt\n"
    a, w = asm(src)
    assert a.names["b"] == 128 and a.names["far"] == 139
    assert not [x for x in a.inserted if x["kind"] == "jump"], a.inserted
    assert [(x["addr"], x["words"]) for x in pads(a)] == [(at, 128 - at)]
    assert refasm.decode_word(w[128])[0] == "br" and len(w) == 140
    assert not any("another page" in n or "kept expanded" in n for n in a.notes), a.notes
    pcs, _ = run(w, 600)
    assert pcs[128:130] == [128, 139], "taken in 1 cycle, straight to far"
    v = asm_v1.Assembler(60e6, 512)
    assert v.assemble(src) == w and [x["addr"] for x in v.inserted] == [x["addr"] for x in a.inserted]


def test_exact_refuses_an_inserted_jump_or_padding_inside():
    ok = ".exact\nloop1: nop\njnt loop1\n.endexact\n" + nops(300) + "halt\n"
    asm(ok)  # in-page BR inside .exact: fine
    with pytest.raises(refasm.AsmError, match="inside .exact"):
        asm(".exact\njnt far\n.endexact\n" + nops(300) + "far: halt\n")
    with pytest.raises(refasm.AsmError, match="inside .exact"):  # the fixpoint's second BR is inside
        asm("start: nop\n" + nops(119) + "jnt far\n" + nops(6) + ".exact\nback: jnt start\n.endexact\n"
            + nops(40) + "far: jnt back\n")
    with pytest.raises(refasm.AsmError, match="padding NOP"):
        asm(nops(127) + ".exact\njnt far\n.endexact\n" + nops(200) + "far: halt\n")
    a, _ = asm(nops(127) + "jnt far\n.exact\nnop\n.endexact\n" + nops(200) + "far: halt\n")  # outside: fine
    assert pads(a)
    for bad, msg in ((".exact\n.exact\nnop\n.endexact\n.endexact\n", "inside the .exact"),
                     (".endexact\n", "without .exact"), (".exact\nnop\n", "without .endexact")):
        with pytest.raises(refasm.AsmError, match=msg):
            asm(bad)


def test_512_word_program_jmp_and_loop_across_pages():
    """JMP and LOOP take 9-bit absolute targets in any page; a program of exactly 512 words fits,
    one word more (also one inserted by the layout) is refused."""
    src = "ldrc 2\njmp top\n" + nops(140) + "body: nop\n" + nops(250) + "top: loop body\nhalt\n" + nops(512 - 395)
    a, w = asm(src)
    assert len(w) == 512 and a.names["top"] == 393 and a.names["body"] == 142
    assert refasm.decode_word(w[1]) == ("jmp", {"a": 393}) and refasm.decode_word(w[393]) == ("loop", {"a": 142})
    pcs, en = run(w, 2000)
    assert pcs[:3] == [0, 1, 393] and pcs.count(142) == 2 and en.state == "halted" and en.pc == 394
    assert pcs[pcs.index(393) + 1] == 142, "LOOP from page 3 to page 1"
    with pytest.raises(refasm.AsmError, match="holds 512"):
        asm(src + "nop\n")
    with pytest.raises(refasm.AsmError, match="holds 512"):  # 511 words + an inserted jump
        asm("jnt far\n" + nops(510) + "far: halt\n")
    with pytest.raises(refasm.AsmError, match="out of range"):
        asm("jmp 512")
    # the last word wraps to 0
    pcs, _ = run([refasm.encode_word("jmp", {"a": 511})] + [NOP] * 511, 4)
    assert pcs == [0, 511, 0, 511]


def test_listing_shows_every_inserted_word_with_address_and_cost(tmp_path):
    src = nops(127) + "jnt far\n" + nops(200) + "far: halt\n"
    a, w = asm(src)
    lst = a.listing_text()
    assert "07f  0000    128  nop  ; inserted: padding" in lst
    assert "081  " in lst and "jmp 0x14a  ; inserted: taken path 2 cycles" in lst
    assert "1 inserted jump(s), 1 padding word(s)" in lst
    rows = [ln for ln in lst.splitlines() if not ln.startswith(";")]
    assert len(rows) == len(w) and [int(r[:3], 16) for r in rows] == list(range(len(w)))
    s = tmp_path / "p.s"
    s.write_text(src)
    refasm.main([str(s), "--listing", str(tmp_path / "p.lst")])
    assert (tmp_path / "p.lst").read_text() == lst


def test_spike_assembler_lays_out_the_same_words():
    for src in ("jnt far\njt far\n" + nops(298) + "far: halt\n",
                "start: nop\n" + nops(119) + "jnt far\n" + nops(6) + "back: jnt start\n" + nops(40) + "far: jnt back\n",
                nops(126) + "b: jnt far\n" + nops(200) + "far: halt\n"):
        _, w = asm(src)
        v = asm_v1.Assembler(60e6, 512)
        assert v.assemble(src) == w
        assert [x["addr"] for x in v.inserted] == [x["addr"] for x in asm(src)[0].inserted]


def test_small_engines_never_expand():
    """In a 112-word engine everything is page 0: no BR is ever expanded (old programs keep
    their exact words and timing)."""
    for f in (ROOT / "firmware" / "engine").glob("*.s"):
        a = refasm.Assembler(60e6, refasm.REFEREE)
        a.words_max = 112
        a.assemble(f.read_text())
        assert not a.inserted, f.name


def test_equ_refuses_a_name_that_is_already_a_label():
    """Review F3: labels get their addresses only in the layout, so `.equ x` after `x:` would
    be ignored silently; it is an error (the other order already was)."""
    for A in (lambda: refasm.Assembler(60e6, refasm.REFEREE), lambda: asm_v1.Assembler(60e6, 512)):
        with pytest.raises(Exception, match="already a label"):
            A().assemble("x: nop\n.equ x 5\njmp x\n")
