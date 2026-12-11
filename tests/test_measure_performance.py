"""Tests for measure_performance.py on small made-up sessions. Run:  python -m unittest discover tests"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import measure_performance as mp  # noqa: E402
from joints import JOINT_NAMES  # noqa: E402

T0 = 1_000_000_000_000          # session start on the tablet clock, ns
FPS = 10
NAN = float("nan")


def kf(i, target, tol=10.0, hold_s=0.6):
    return {"id": f"K{i}", "movement_name": f"Move {i}", "sub_name": "", "hold_s": hold_s,
            "target": np.array(target, float), "tol": np.full(8, tol), "weight": np.array([1, 1, 1, 1, .5, .5, .5, .5], float)}


A = [150, 150, 60, 60, 170, 170, 165, 165]
B = [100, 100, 90, 90, 170, 170, 165, 165]
KFS = [kf(0, A), kf(1, B)]


def ns(sec):
    return T0 + int(round(sec * 1e9))


class Recording:
    """Writes a session folder like the app does (only the columns the script reads)."""

    def __init__(self, root, name, test, **meta):
        self.dir = os.path.join(root, name)
        os.makedirs(self.dir)
        self.meta = {"session_id": name, "started_ns": T0, "test": test, "tol_scale": 1.3,
                     "camera_time_source": "camera", "status": "complete", "video": False, **meta}
        self.frames, self.events, self.motion, self.battery = [], [], [], []

    def frame(self, t, pose, angles, passed=False, delay_ms=(5, 40, 3)):
        wait, detect, show = delay_ms
        rec = ns(t) + wait * 1_000_000
        done = rec + detect * 1_000_000
        self.frames.append([ns(t), rec, done, done + show * 1_000_000, pose, 1, "ADJUST", "", int(passed)]
                           + ["" if np.isnan(a) else a for a in angles])

    def event(self, t, name, pose=-1, detail=""):
        self.events.append([ns(t), name, pose, detail])

    def save(self):
        with open(os.path.join(self.dir, "session.json"), "w") as f:
            json.dump(self.meta, f)
        cols = ["time_ns", "received_ns", "analysed_ns", "shown_ns", "pose_index", "person_detected",
                "coach_status", "score", "pose_passed"] + [f"{j}_deg" for j in JOINT_NAMES]
        write(os.path.join(self.dir, "camera.csv"), cols, self.frames)
        write(os.path.join(self.dir, "events.csv"), ["time_ns", "event", "pose_index", "detail"], self.events)
        write(os.path.join(self.dir, "motion.csv"), ["time_ns", "side", "label", "confidence"], self.motion)
        write(os.path.join(self.dir, "battery.csv"),
              ["time_ns", "tablet_pct", "tablet_temp_c", "plugged", "band_l_mv", "band_r_mv"], self.battery)
        return mp.Session(self.dir)


def write(path, header, rows):
    import csv
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def correct_run(root, name, angles_for, pass_after=None):
    """Pose 0 then pose 1, the performer showing angles_for(pose). The app passes pose k pass_after[k] s after
    reaching it (None = auto-skipped at 5 s). Pose 1 can pass 2.1 s in at the earliest (1.5 s wait + 0.6 s hold)."""
    r = Recording(root, name, "correct_form")
    r.event(0.0, "test_start", 0)
    t, pose = 0.0, 0
    pass_after = pass_after or [1.0, 2.5]
    seg_start = 0.0
    while pose < 2:
        limit = pass_after[pose]
        passed = limit is not None and t - seg_start >= limit - 1e-9
        r.frame(t, pose, angles_for(pose), passed=passed)
        t = round(t + 1 / FPS, 6)
        if passed or (limit is None and t - seg_start >= 5):
            if not passed:
                r.event(t, "auto_skip", pose)
            pose += 1
            seg_start = t
    r.event(t, "test_complete", 2)
    return r.save()


class Replay(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_exact_pose_passes_at_every_tolerance_and_agrees_with_the_app(self):
        s = correct_run(self.root, "s1", lambda p: KFS[p]["target"])
        r = mp.PoseRun(s, KFS, [1.0, 1.3])
        self.assertEqual(r.attempted, [0, 1])
        for tol in (1.0, 1.3):
            self.assertTrue(all(r.result[tol][k] is not None for k in (0, 1)))
        self.assertEqual(r.agree, 2)
        # Pose 1 cannot start its hold until 1.5 s after pose 0 was passed; the hold itself is 0.6 s.
        self.assertAlmostEqual(r.result[1.3][1], 0.6, delta=0.11)

    def test_a_pose_12_degrees_off_passes_at_1_3_but_not_at_1_0(self):
        off = lambda p: KFS[p]["target"] + np.array([12, 0, 0, 0, 0, 0, 0, 0])  # tolerance 10: z = 1.2
        s = correct_run(self.root, "s2", off, pass_after=[1.0, 2.5])
        r = mp.PoseRun(s, KFS, [1.0, 1.3])
        self.assertIsNone(r.result[1.0][0])
        self.assertIsNotNone(r.result[1.3][0])
        self.assertEqual(r.agree, 2)

    def test_disagreement_with_the_app_is_reported(self):
        # The app says it was skipped, but the angles are a perfect match: the replay cannot agree.
        s = correct_run(self.root, "s3", lambda p: KFS[p]["target"], pass_after=[None, 1.0])
        r = mp.PoseRun(s, KFS, [1.3])
        self.assertEqual(r.agree, 1)

    def test_tracker_ignores_a_one_frame_spike(self):
        t = np.arange(10) / FPS
        raw = np.tile(np.array(A, float), (10, 1))
        raw[5, 0] = 20                       # 130 degrees off for a single frame
        out, _, present = mp.track(t, raw)
        self.assertEqual(out[5, 0], 150)
        self.assertTrue(present.all())

    def test_tracker_bridges_a_short_dropout_then_loses_the_joint(self):
        t = np.arange(20) / FPS
        raw = np.tile(np.array(A, float), (20, 1))
        raw[3:, 0] = NAN
        out, lost_for, _ = mp.track(t, raw)
        self.assertEqual(out[9, 0], 150)     # 0.7 s after the last sample: still held
        self.assertTrue(np.isnan(out[11, 0]))
        self.assertGreater(lost_for[19, 0], mp.LOST_GRACE_S)


class WrongPoses(unittest.TestCase):
    def test_mistake_counts_as_shown_only_if_the_joint_was_really_off(self):
        root = tempfile.mkdtemp()
        try:
            r = Recording(root, "w1", "wrong_poses")
            r.event(0.0, "test_start", 0)
            r.event(0.0, "mistake", 0, "L_shoulder: Raise your left arm straight up above your head")
            r.event(3.0, "mistake", 1, "R_elbow: Lock your right arm completely straight")
            for i in range(30):          # pose 0: left arm up at 170 (target 60): clearly wrong
                r.frame(i / FPS, 0, np.array(A, float) + np.array([0, 0, 110, 0, 0, 0, 0, 0]))
            r.event(3.0, "auto_skip", 0)
            for i in range(30):          # pose 1: the performer did not really change the elbow
                r.frame(3 + i / FPS, 1, np.array(B, float) + np.array([0, 5, 0, 0, 0, 0, 0, 0]))
            r.event(6.0, "test_complete", 2)
            run = mp.PoseRun(r.save(), KFS, [1.3])
            self.assertEqual(run.mistake_shown(KFS), {0: True, 1: False})
            self.assertIsNone(run.result[1.3][0])           # wrong pose rejected
            self.assertIsNotNone(run.result[1.3][1])        # "mistake" too small: accepted
        finally:
            shutil.rmtree(root)


class Smoothness(unittest.TestCase):
    def test_confusion_matrix_skips_the_start_of_each_phase(self):
        root = tempfile.mkdtemp()
        try:
            r = Recording(root, "m1", "smoothness")
            r.event(0, "phase", -1, "smooth")
            r.event(10, "phase", -1, "jerky")
            r.event(20, "test_complete")
            for i in range(20):              # one decision every 0.5 s, left band
                t = i * 0.5
                r.motion.append([ns(t), "L", 2, 90])                 # smooth phase: always says jerky
            for i in range(20):
                t = 10 + i * 0.5
                r.motion.append([ns(t), "L", 2 if i % 2 else 1, 90])  # jerky phase: right half the time
            s = r.save()
            conf, per_side, shown = mp.smoothness([s])
            settle = int(mp.PHASE_SETTLE_S / 0.5)
            self.assertEqual(conf[1, 2], 20 - settle)                  # smooth called jerky
            self.assertEqual(conf[2].sum(), 20 - settle)
            self.assertEqual(per_side["L"].sum(), conf.sum())
            self.assertEqual(shown["smooth"][0], shown["smooth"][1])   # message on the whole time
        finally:
            shutil.rmtree(root)


class EndToEnd(unittest.TestCase):
    def test_writes_all_three_tables(self):
        root = tempfile.mkdtemp()
        try:
            rec = os.path.join(root, "recordings")
            os.makedirs(rec)
            ref = {"joint_names": JOINT_NAMES, "keyframes": [
                {**k, "target": list(k["target"]), "tol": list(k["tol"]), "weight": list(k["weight"])} for k in KFS]}
            ref_path = os.path.join(root, "reference.json")
            with open(ref_path, "w") as f:
                json.dump(ref, f)
            correct_run(rec, "a_correct", lambda p: KFS[p]["target"])
            e = Recording(rec, "b_endurance", "endurance", duration_s=600)
            for i in range(100):
                e.frame(i / FPS, 0, A)
            e.battery += [[ns(0), 90, 30.0, 0, 4100, 4050], [ns(600), 85, 34.5, 0, 4000, 3950]]
            e.event(600, "test_complete")
            e.save()
            out = os.path.join(root, "results.md")
            argv = sys.argv
            sys.argv = ["measure_performance.py", rec, "--reference", ref_path, "--out", out, "--tols", "1.0", "1.3"]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    mp.main()
            finally:
                sys.argv = argv
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("| 1.3 (the app's setting) | 2/2 (100%) | no data |", text)
            self.assertIn("median 48 ms", text)            # 5 + 40 + 3 ms per frame
            self.assertIn("90% → 85% (5.0% per 10 min)", text)
            self.assertIn("agrees with what the app did on 2 of 2 poses", text)
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
