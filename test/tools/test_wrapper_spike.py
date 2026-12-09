# SPDX-License-Identifier: Apache-2.0
"""The spike's regressions for the ISA v1 items built so far, run THROUGH the lockstep wrapper
(docs/rtl-v1-plan.md, "Lockstep model"): spike/model_v1.Model is replaced by the wrapper's engine
(tools/refmodel.V1Engine, a Referee with the switches of the slices built), then the spike tests
run unchanged. Each slice adds the tests its switches make meaningful; a test that also needs a
later item (TSTS, the flag JUDGE, M, the stats counters, tnow) waits for that slice.

Slice 3 (Q, P, review 9 F2 / F6 / F7): the queue keeps the event depth 1 loses and the gap poisons,
REL clears RESYNC's read mark, the released head stays readable, an epoch reuse invalidates a tag
(exact case; the M case is the same path).

Slices 4-5 (D, J, E2, K): the flag JUDGE (C and A two instructions later, no push, no stats), TSTS's
ambiguity (A), TRIGQ's level qualification, an edge one cycle after the trigger is in the snapshot
(flagged through TSTS), RESYNC / DESYNC without a snapshot.

Slice 6 (M, review 7 F2, review 9 F2): an old edge SEEN since RUN gives the one-sided answer (and is a
blank with M off), a pre-RUN edge orders but gives no interval, YOUNG needs the Q / 2 margin (negative
control), a judge-channel mux change between RUNs never yields an answer about the other source (a
reported JUDGE: flagged; an order test: only "at least 64 cycles"), the pre-RUN order test still answers
small bounds, registers never loaded since RUN are flagged, and the mux-change order-test fuzz.

Slice 7 (F, review 7 S2, review 9 F3 / T4): SHORT is image configuration, in force for an edge latched
during the RUN check (t5) and for a runt right after the start at six placements (t6), with the negative
control (a fixed SHORT of 5 gives the wrong VIOLATION); the hardware form (AGE, short bits, OPEN) equals
the level definition (fuzz) and the 16-edge history it replaced.

Slice 8 (W, review 9 F5, the fifth review's finding 1): flag W's after side (any edge of another
channel), before side (with the trigger's own window), never the trigger's own channel, every open
snapshot marked (not only the newest), TWIN in force from the first cycle (four placements) with its
negative control, the two one-cycle relations (they hold, and shifting either breaks the I2C referee),
and the I2C referee testing W only after every window has closed.

Slice 9 (T, `tnow`; review 9 F1, review 10 N1): the NOW path judges the long side only while the level
lasts (and without the liveness check both answers go wrong), long waits up to 63,750 cycles never answer
the short side (the live stale bit), a NOW kept across an epoch reuse is refused (with its positive and
negative controls), and the UART and SPI referees report a stuck line without waiting for its end edge
(with their negative controls).

Slice 10 (stats, G): every bound counts (PASS, VIOLATION, CAN'T TELL, poisoned) and min / max are kept for
bounds 0-3 only; the non-PASS pulse on the chosen pin for every non-PASS verdict; the pulse pin must be
configured for it (owner 3, push-pull) or the RUN check refuses."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SLICE3 = [
    "test_v1_core.py::test_queue_depth_2_keeps_the_event_that_depth_1_loses_and_a_gap_poisons",
    "test_v1_core.py::test_rel_clears_the_read_mark_so_resync_cannot_vouch_for_an_unread_snapshot",
    "test_review9.py::test_f6_tsget_after_rel_reads_the_released_head",
    "test_review9.py::test_f7_a_tag_whose_epoch_is_reused_is_invalid",
]
SLICE5 = [
    "test_v1_core.py::test_judge_flag_sets_c_and_a_two_instructions_later_with_no_push_and_no_stats",
    "test_v1_core.py::test_tsts_reports_ambiguity_when_edges_are_too_close_to_order",
    "test_v1_core.py::test_trigq_triggers_only_while_the_qualifying_channel_is_at_its_level",
    "test_v1_core.py::test_an_edge_one_cycle_after_the_trigger_is_in_the_snapshot_not_lost",
    "test_v1_core.py::test_resync_without_a_snapshot_and_desync",
]
SLICE6 = [
    "test_v1_core.py::test_m_an_old_edge_seen_since_run_gives_the_one_sided_answer",
    "test_v1_core.py::test_m_an_edge_not_seen_since_run_orders_but_gives_no_interval",
    "test_v1_core.py::test_m_negative_control_young_needs_the_margin",
    "test_v1_core.py::test_f2_mux_change_between_runs_gives_no_violation_on_legal_traffic",
    "test_v1_core.py::test_f2_order_test_after_a_mux_change_never_answers_from_another_source",
    "test_v1_core.py::test_f2_pre_run_order_test_still_answers_small_bounds",
    "test_review9.py::test_f2_a_register_never_loaded_since_run_is_flagged",
    "test_review9.py::test_f2_negative_control_usable_reset_tags_give_verdicts",
    "test_review9.py::test_t9_order_tests_across_mux_changes_fuzz",
]
SLICE7 = [
    "test_review9.py::test_f3_an_edge_latched_during_the_run_check_uses_the_images_short",
    "test_review9.py::test_f3_runt_right_after_the_start_is_tainted_with_the_images_short",  # (6 placements)
    "test_review9.py::test_f3_negative_control_short_5_gives_the_wrong_violation",
    "test_review9.py::test_t4_taint_hardware_form_equals_the_level_definition_fuzz",
    "test_v1_core.py::test_taint_hardware_form_equals_the_edge_history_it_replaced",
]
SLICE8 = [
    "test_v1_core.py::test_flag_w_after_side_any_edge_of_another_channel",
    "test_v1_core.py::test_flag_w_before_side_with_the_triggers_own_window",
    "test_v1_core.py::test_flag_w_own_channel_never_counts",
    "test_v1_core.py::test_flag_w_marks_every_open_snapshot_not_only_the_newest",
    "test_review9.py::test_f5_twin_is_in_force_from_the_first_cycle",  # (4 placements)
    "test_review9.py::test_f5_negative_control_no_windows_no_w",
    "test_ref_i2c_analog.py::test_review5_wtiming_the_two_one_cycle_relations_hold_and_are_needed",
    "test_ref_i2c.py::test_sda_event_tests_w_only_after_every_window_has_closed",
]
SLICE9 = [
    "test_v1_core.py::test_tnow_judges_the_long_side_only_while_the_level_lasts",
    "test_v1_core.py::test_tnow_negative_control_without_the_liveness_check",
    "test_review9.py::test_f1_tnow_long_wait_never_answers_the_short_side",  # (5 waits)
    "test_review10.py::test_n1_tnow_kept_across_an_epoch_reuse_is_refused",  # (12)
    "test_review10.py::test_n1_positive_control_fresh_tnow_still_answers",  # (3)
    "test_review10.py::test_n1_negative_control_ignoring_the_now_tag_gives_wrong_verdicts",
    "test_ref_uart.py::test_tnow_stuck_low_is_reported_without_waiting_for_the_end_edge",  # (3)
    "test_ref_uart.py::test_tnow_negative_control_without_the_level_test_and_the_liveness_check",
    "test_ref_spi.py::test_tnow_cs_held_low_too_long_is_reported_without_waiting_for_the_cs_rise",  # (6)
    "test_ref_spi.py::test_tnow_spi_negative_control_without_the_level_test_and_the_liveness_check",
]
SLICE10 = [
    "test_v1_core.py::test_stats_count_every_bound_and_keep_min_max_for_bounds_0_to_3",
    "test_v1_core.py::test_g_pulses_the_chosen_pin_for_every_non_pass_verdict",
    "test_v1_core.py::test_g_pin_must_be_configured_for_it",
]

RUNNER = """
import sys
sys.path[:0] = [{tools!r}, {spike!r}, {tests!r}]
import refmodel, model_v1


class Built(refmodel.V1Engine):
    def __init__(self, words=64, depth=2, bitstream=True):
        super().__init__(0, words, True, refmodel.switches())
        self.depth = depth  # (the spike's tests also run depths 1 and 4)


model_v1.Model = Built  # before the tests import it
import pytest
sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", "--rootdir", {tests!r}] + sys.argv[1:]))
"""


def test_spike_regressions_of_the_built_slices_pass_through_the_wrapper():
    tests = ROOT / "spike" / "tests"
    code = RUNNER.format(tools=str(ROOT / "tools"), spike=str(ROOT / "spike"), tests=str(tests))
    r = subprocess.run([sys.executable, "-c", code, *SLICE3, *SLICE5, *SLICE6, *SLICE7, *SLICE8, *SLICE9, *SLICE10], cwd=tests, capture_output=True, text=True,
                       timeout=1200)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert f"{6 + len(SLICE5) + len(SLICE6) + len(SLICE7) + 5 + len(SLICE8) + 3 + 34 + len(SLICE10)} passed" in r.stdout, r.stdout[-500:]  # (f7: 3 depths; t6: 6; f5: 4; slice 9: 34)
