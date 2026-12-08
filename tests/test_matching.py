"""Tests for matching.py and joints.py. Run from the repo root:  python -m unittest discover tests"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from joints import JOINT_NAMES, mirror_vector, problem_key  # noqa: E402
from matching import auto_cue, score_pose, select_cues  # noqa: E402

NAN = np.nan


def kf(target=(144, 132, 73, 65, 167, 164, 161, 162), tol=(18, 18, 12, 12, 16, 12, 12, 12),
       weight=(1, 1, 1, 1, .5, .5, .5, .5), cues=()):
    """Arms critical, legs secondary, like M02.1 (same fixture as CoachV2Test.kt)."""
    return {"target": np.array(target, float), "tol": np.array(tol, float), "weight": np.array(weight, float),
            "cue_map": dict(cues)}


class ScorePose(unittest.TestCase):
    def test_exact_pose_scores_100(self):
        k = kf()
        r = score_pose(k["target"].copy(), k)
        self.assertAlmostEqual(r["score"], 100.0)
        self.assertTrue(r["matched"])

    def test_edge_of_tolerance_is_70_and_matches(self):
        k = kf()
        live = k["target"].copy(); live[0] += 18
        r = score_pose(live, k)
        self.assertAlmostEqual(r["score"], 70.0)
        self.assertTrue(r["matched"])

    def test_just_outside_tolerance_fails(self):
        k = kf()
        live = k["target"].copy(); live[0] += 18.5
        r = score_pose(live, k)
        self.assertFalse(r["matched"])
        self.assertLess(r["score"], 70)
        self.assertEqual(list(r["bad"]), [0])

    def test_secondary_joint_gets_lenient_tolerance(self):
        k = kf()
        live = k["target"].copy(); live[6] += 12 * 1.4   # z = 1.4 on a weight-0.5 joint: allowed (limit 1.5)
        self.assertTrue(score_pose(live, k)["matched"])
        live[6] = k["target"][6] + 12 * 1.6
        self.assertFalse(score_pose(live, k)["matched"])

    def test_score_agrees_with_verdict(self):
        rng = np.random.default_rng(0)
        k = kf()
        for _ in range(500):
            live = k["target"] + rng.normal(0, 15, 8)
            r = score_pose(live, k)
            self.assertEqual(r["matched"], r["score"] >= 70 - 1e-9, (live, r))

    def test_unseen_critical_joint_blocks_match(self):
        k = kf()
        live = k["target"].copy(); live[0] = NAN
        r = score_pose(live, k)
        self.assertFalse(r["matched"])
        self.assertEqual(list(r["unseen"]), [0])

    def test_unseen_secondary_joint_is_tolerated(self):
        k = kf()
        live = k["target"].copy(); live[6] = live[7] = NAN
        self.assertTrue(score_pose(live, k)["matched"])

    def test_ignored_joint_never_counts(self):
        k = kf(weight=(1, 1, 1, 1, 0, 0, 0, 0))
        live = k["target"].copy(); live[4:] += 90
        self.assertTrue(score_pose(live, k)["matched"])

    def test_tol_scale_is_more_forgiving(self):
        k = kf()
        live = k["target"].copy(); live[0] += 22
        self.assertFalse(score_pose(live, k)["matched"])
        self.assertTrue(score_pose(live, k, tol_scale=1.3)["matched"])

    def test_keyframe_without_targets_can_never_match(self):
        # Documents current behaviour for keyframes no video measured (M04.0, M07.1, M09.1, M013.1): the coach
        # is stuck there until the student presses Skip.
        k = kf(target=[NAN] * 8)
        r = score_pose(np.full(8, 150.0), k)
        self.assertFalse(r["matched"])
        self.assertEqual(r["score"], 0.0)


class Cues(unittest.TestCase):
    def test_problem_keys(self):
        self.assertEqual(problem_key("L_knee", +10), "too_straight")
        self.assertEqual(problem_key("L_knee", -10), "too_bent")
        self.assertEqual(problem_key("R_shoulder", +10), "arm_too_high")
        self.assertEqual(problem_key("R_shoulder", -10), "arm_too_low")

    def test_auto_cue_wording(self):
        self.assertEqual(auto_cue("L_knee", 20), "Bend your left knee more (20 deg off)")
        self.assertEqual(auto_cue("R_elbow", -31), "Straighten your right elbow more (31 deg off)")
        self.assertEqual(auto_cue("L_shoulder", 25), "Lower your left arm (25 deg off)")
        self.assertEqual(auto_cue("R_shoulder", -25), "Raise your right arm (25 deg off)")

    def test_expert_cue_preferred_then_any_then_auto(self):
        k = kf(cues={("L_elbow", "too_straight"): "Soften the left elbow", ("R_elbow", "any"): "Check right arm"})
        live = k["target"].copy(); live[0] += 40; live[1] -= 30
        r = score_pose(live, k)
        cues = select_cues(k, live, r)
        self.assertEqual(cues, [("Soften the left elbow", True), ("Check right arm", True)])
        live[0] = k["target"][0] - 40   # now too bent: no specific cue for that -> auto
        cues = select_cues(k, live, score_pose(live, k))
        self.assertIn(("Straighten your left elbow more (40 deg off)", False), cues)

    def test_critical_joints_reported_before_secondary(self):
        k = kf()
        live = k["target"].copy(); live[6] += 60; live[2] += 13   # huge secondary miss, small critical miss
        cues = select_cues(k, live, score_pose(live, k), max_cues=1)
        self.assertIn("left arm", cues[0][0])


class Joints(unittest.TestCase):
    def test_mirror_swaps_left_and_right(self):
        v = np.arange(8.0)
        m = mirror_vector(v)
        for j, name in enumerate(JOINT_NAMES):
            other = name.replace("L_", "X_").replace("R_", "L_").replace("X_", "R_")
            self.assertEqual(m[j], v[JOINT_NAMES.index(other)])
        np.testing.assert_array_equal(mirror_vector(m), v)


if __name__ == "__main__":
    unittest.main()
