"""The vectorised scorer in eval_pose.py must agree with matching.score_pose exactly."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from eval_pose import score_frames, smooth_angles  # noqa: E402
from matching import score_pose  # noqa: E402


class ScoreFrames(unittest.TestCase):
    def test_matches_score_pose(self):
        rng = np.random.default_rng(1)
        for trial in range(30):
            kf = {"target": rng.uniform(40, 180, 8), "tol": rng.uniform(10, 30, 8),
                  "weight": rng.choice([0, .5, 1], 8)}
            kf["target"][rng.random(8) < .1] = np.nan
            A = kf["target"] + rng.normal(0, 20, (200, 8))
            A[rng.random(A.shape) < .15] = np.nan
            for ts in (1.0, 1.3):
                s, m = score_frames(A, kf, tol_scale=ts)
                for f in range(len(A)):
                    r = score_pose(A[f], kf, tol_scale=ts)
                    self.assertEqual(m[f], r["matched"])
                    self.assertAlmostEqual(s[f], r["score"])


class Smooth(unittest.TestCase):
    def test_off_is_identity_and_nan_does_not_reset(self):
        A = np.array([[0.0], [10.0], [np.nan], [10.0]])
        np.testing.assert_array_equal(smooth_angles(A, 0), A)
        out = smooth_angles(A, 0.5)
        np.testing.assert_allclose(out[:, 0], [0, 5, np.nan, 7.5])


if __name__ == "__main__":
    unittest.main()
