"""Tests for refdata.py (workbook parsing and the multi-video merge). Run:  python -m unittest discover tests"""
import datetime
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import refdata  # noqa: E402
from joints import JOINT_NAMES  # noqa: E402

CFG = refdata.MergeConfig()
NAN = np.nan


def sample(video, angles, quality="good"):
    return {"video": video, "angles": np.array(angles, float), "quality": quality}


def row(**kw):
    return {"keyframe_id": "K1", **kw}


class ParseTime(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(refdata.parse_time(83.5), 83.5)
        self.assertEqual(refdata.parse_time("1:23.5"), 83.5)
        self.assertEqual(refdata.parse_time("1:01:00"), 3660)
        self.assertEqual(refdata.parse_time(" 12 "), 12)

    def test_excel_clock_time_rejected(self):
        with self.assertRaises(ValueError):
            refdata.parse_time(datetime.time(0, 1, 23))


class Merge(unittest.TestCase):
    def test_median_target_and_tolerance_floor(self):
        s = [sample(v, [100 + d] * 8) for v, d in (("A", 0), ("B", 2), ("C", 4))]
        tgt, tol, w, n, conf = refdata.merge_keyframe(row(), s, [], CFG)
        np.testing.assert_allclose(tgt, 102)
        np.testing.assert_allclose(tol, CFG.base_tol)      # spread is tiny -> the floor applies
        np.testing.assert_array_equal(n, 3)
        self.assertEqual(conf, [])

    def test_tolerance_grows_with_spread_and_is_capped(self):
        s = [sample(v, [x] * 8) for v, x in (("A", 100), ("B", 110), ("C", 120))]
        _, tol, *_ = refdata.merge_keyframe(row(), s, [], CFG)
        np.testing.assert_allclose(tol, 2 * 10)            # MAD = 10, spread_mult 2
        s = [sample(v, [x] * 8) for v, x in (("A", 40), ("B", 100), ("C", 160))]
        _, tol, *_ = refdata.merge_keyframe(row(), s, [], CFG)
        np.testing.assert_allclose(tol, CFG.max_tol)

    def test_single_video_gets_wide_tolerance(self):
        _, tol, *_ = refdata.merge_keyframe(row(), [sample("A", [100] * 8)], [], CFG)
        np.testing.assert_allclose(tol, CFG.small_n_tol)

    def test_outlier_is_reported_as_conflict(self):
        s = [sample(v, [x] * 8) for v, x in (("A", 100), ("B", 102), ("C", 160))]
        tgt, _, _, _, conf = refdata.merge_keyframe(row(), s, [], CFG)
        np.testing.assert_allclose(tgt, 102)              # median shrugs off the outlier
        self.assertEqual(len(conf), 8)
        self.assertEqual(conf[0]["flagged_videos"], ["C"])

    def test_poor_quality_and_ignore_video_are_excluded(self):
        s = [sample("A", [100] * 8), sample("B", [100] * 8), sample("C", [160] * 8, quality="poor")]
        tgt, *_ = refdata.merge_keyframe(row(), s, [], CFG)
        np.testing.assert_allclose(tgt, 100)
        s[2]["quality"] = "good"
        ov = [{"action": "ignore_video", "video_id": "C", "joint": "L_knee"}]
        tgt, _, _, n, _ = refdata.merge_keyframe(row(), s, ov, CFG)
        j = JOINT_NAMES.index("L_knee")
        self.assertEqual(tgt[j], 100)
        self.assertEqual(n[j], 2)
        self.assertEqual(tgt[0], 100)                      # median of 100,100,160; other joints still use C
        self.assertEqual(n[0], 3)

    def test_overrides_win_and_unmeasured_target_gets_a_tolerance(self):
        s = [sample("A", [100] * 7 + [NAN])]
        ov = [{"action": "set_target", "joint": "R_knee", "value": 170},
              {"action": "set_tolerance", "joint": "L_elbow", "value": 9}]
        tgt, tol, *_ = refdata.merge_keyframe(row(), s, ov, CFG)
        self.assertEqual(tgt[7], 170)
        self.assertEqual(tol[7], CFG.small_n_tol)
        self.assertEqual(tol[0], 9)

    def test_weights_from_critical_and_ignore_columns(self):
        r = row(critical_joints="L_elbow, R_elbow", ignore_joints="L_knee")
        _, _, w, _, _ = refdata.merge_keyframe(r, [sample("A", [100] * 8)], [], CFG)
        self.assertEqual(list(w), [1, 1, .5, .5, .5, .5, 0, .5])


class Similar(unittest.TestCase):
    def test_flags_consecutive_lookalikes(self):
        a = {"id": "A", "target": np.full(8, 100.0), "tol": np.full(8, 15.0), "weight": np.ones(8)}
        b = {**a, "id": "B", "target": np.full(8, 105.0)}
        c = {**a, "id": "C", "target": np.full(8, 160.0)}
        out = refdata.similar_neighbours([a, b, c])
        self.assertEqual([(x, y) for x, y, _ in out], [("A", "B")])


class Validate(unittest.TestCase):
    def test_rows_for_a_removed_keyframe_are_a_warning_not_an_error(self):
        data = {
            "videos": [{"video_id": "V1", "file": "v1.mp4", "_row": 2}],
            "keyframes": [{"keyframe_id": "K1", "_row": 2}],
            "annotations": [
                {"video_id": "V1", "type": "keyframe", "keyframe_id": "K1", "time": 1, "quality": "good", "_row": 2},
                {"video_id": "V1", "type": "keyframe", "keyframe_id": "K2", "time": 2, "quality": "good", "_row": 3},
            ],
            "cues": [],
            "overrides": [{"keyframe_id": "K2", "action": "set_target", "joint": JOINT_NAMES[0], "value": 90,
                           "_row": 2}],
        }
        errs, warns = refdata.validate(data)
        self.assertEqual(errs, [])
        k2 = [w for w in warns if w.startswith("K2 ")]
        self.assertEqual(len(k2), 1)
        self.assertIn("1 annotations, 1 overrides", k2[0])


if __name__ == "__main__":
    unittest.main()
