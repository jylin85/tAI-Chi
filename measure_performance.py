"""
Turns the performance-test recordings (PERFORMANCE_TESTS.txt) into the numbers for the final report.

The tablet app records each test as a session folder (RECORDINGS.md). Copy them to the computer with
`tablet.cmd pull` (Windows) or `./tablet.sh pull` (Mac), from the tAI-Chi_app folder; they land in
recordings/. Then, from this folder:

    python measure_performance.py                    # every test session in recordings/
    python measure_performance.py --tols 1.0 1.3 1.6 # tolerances to compare (default)
    python measure_performance.py --out results.md   # where to write the tables (default performance_results.md)

It writes three tables plus a per-pose appendix:

  1. Pose detection, per tolerance. The app ran at one tolerance (1.3); the others are worked out by replaying
     the recorded joint angles through a copy of the app's coach (CoachV2.kt). Each pose is replayed over the
     time the performer actually spent on it, so the performer's behaviour is the same at every tolerance.
     The replay at the app's own tolerance is checked against what the app really did.
       hit rate      Test 1 (correct form): poses passed / poses attempted
       false matches Test 2 (wrong poses): poses passed although the performer made a deliberate mistake
  2. Smoothness: the wristbands' classifier, live (Test 3), next to its held-out accuracy from training.
  3. System: feedback latency and rate (Tests 1, 2 and 4), and battery/run time (Test 4).

Needs only numpy.
"""
import argparse
import csv
import json
import os
import re
import statistics
import sys

import numpy as np

from joints import JOINT_NAMES
from matching import load_reference, score_pose

HERE = os.path.dirname(os.path.abspath(__file__))
REFERENCE = os.path.join(HERE, "tAI-Chi_app", "pose-engine", "src", "main", "assets", "reference_v2", "reference.json")
MODEL_H = os.path.join(HERE, "XIAOinterfaceAppTablet", "smoothness_model.h")

# The app's coach settings (CoachV2.kt, TaiChiCoachV2 and JointTracker defaults). Keep in step with the app.
LENIENT = 1.5          # weight-0.5 joints get 1.5x the tolerance
HOLD_LOST_S = 0.7      # a joint that disappears keeps its last value this long
LOST_GRACE_S = 1.5     # a joint hidden longer than this stops blocking the match
DROPOUT_S = 0.25       # the hold timer forgives bad moments this short
NEXT_DELAY_S = 1.5     # after a pass, the next pose cannot start its hold for this long
MAX_JUMP, JUMP_FRAMES, MAX_RATE = 45.0, 4, 150.0   # spike rejection

# The bands decide on the last 2 s of movement, so their first decisions in a new phase still see the old one.
PHASE_SETTLE_S = 2.5
JERKY_MIN_CONFIDENCE, JERKY_SHOW_S = 60, 1.5       # the app's "Jerky" message (ImuClient.kt)
CLASSES = ["still", "smooth", "jerky"]
SETTLE_FPS_S = 5.0     # leave the first seconds out of the frame-rate figures (camera and model start-up)


# ------------------------------------------------------------------------------------------- loading
def read_csv(path, columns=None):
    """{column: list of strings}. Only [columns] if given (camera.csv has about 200). Missing file -> None."""
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        header = next(r, [])
        keep = [(c, header.index(c)) for c in (columns or header) if c in header]
        out = {c: [] for c, _ in keep}
        for row in r:
            if not row:
                continue
            for c, i in keep:
                out[c].append(row[i] if i < len(row) else "")
    return out


def num(values, dtype=float):
    """Strings -> numpy array; empty strings become NaN (or -1 for integers)."""
    if dtype is float:
        return np.array([float(v) if v not in ("", None) else np.nan for v in values], float)
    return np.array([int(float(v)) if v not in ("", None) else -1 for v in values], np.int64)


class Session:
    def __init__(self, folder):
        self.folder = folder
        self.name = os.path.basename(folder)
        with open(os.path.join(folder, "session.json"), encoding="utf-8") as f:
            self.meta = json.load(f)
        self.test = self.meta.get("test", "")
        self.t0 = self.meta["started_ns"]
        ev = read_csv(os.path.join(folder, "events.csv")) or {"time_ns": [], "event": [], "pose_index": [], "detail": []}
        self.events = [(int(t), e, int(i), d) for t, e, i, d in
                       zip(ev["time_ns"], ev["event"], ev["pose_index"], ev["detail"])]
        self._camera = None

    def sec(self, ns):
        return (np.asarray(ns, float) - self.t0) / 1e9

    def event_times(self, name):
        return [t for t, e, _, _ in self.events if e == name]

    @property
    def camera(self):
        if self._camera is None:
            cols = ["time_ns", "received_ns", "analysed_ns", "shown_ns", "pose_index", "person_detected",
                    "coach_status", "score", "pose_passed"] + [f"{j}_deg" for j in JOINT_NAMES]
            c = read_csv(os.path.join(self.folder, "camera.csv"), cols)
            if c is None or "shown_ns" not in c:
                raise SystemExit(f"{self.name}: camera.csv has no timing columns. Was it recorded with the "
                                 "app version that has the performance tests?")
            self._camera = {
                "t_ns": num(c["time_ns"], int), "received_ns": num(c["received_ns"], int),
                "analysed_ns": num(c["analysed_ns"], int), "shown_ns": num(c["shown_ns"], int),
                "pose": num(c["pose_index"], int), "passed": num(c["pose_passed"], int) == 1,
                "status": c["coach_status"],
                "angles": np.stack([num(c[f"{j}_deg"]) for j in JOINT_NAMES], axis=1) if c["time_ns"]
                else np.zeros((0, len(JOINT_NAMES))),
            }
            self._camera["t"] = self.sec(self._camera["t_ns"])
        return self._camera

    def window(self):
        """(start, end) in seconds of the test itself: test_start to test_complete (or the end of the recording)."""
        start = self.event_times("test_start")
        end = self.event_times("test_complete")
        t = self.camera["t"]
        return (self.sec(start[0]) if start else (t[0] if len(t) else 0.0),
                self.sec(end[0]) if end else (t[-1] if len(t) else 0.0))


def find_sessions(root):
    out = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        folder = os.path.join(root, name)
        if not os.path.exists(os.path.join(folder, "session.json")):
            continue
        s = Session(folder)
        if s.test:
            out.append(s)
    return out


# ------------------------------------------------------------------------------- the app's coach, replayed
def track(t, raw):
    """Port of JointTracker (CoachV2.kt) with smoothing off, as the app runs it. raw: (frames, 8) angles.
    Returns (angles with dropouts bridged and spikes removed, seconds each joint has been unseen, anyone seen?)."""
    n = raw.shape[1]
    est = np.full(n, np.nan)
    last_good = np.full(n, -np.inf)
    jumps = np.zeros(n, int)
    out = np.full(raw.shape, np.nan)
    lost_for = np.zeros(raw.shape)
    present = np.zeros(len(t), bool)
    for f in range(len(t)):
        for j in range(n):
            v = raw[f, j]
            age = t[f] - last_good[j]
            state = 2  # LOST
            if not np.isnan(v):
                if np.isnan(est[j]) or age > HOLD_LOST_S:
                    est[j], last_good[j], jumps[j], state = v, t[f], 0, 0
                elif abs(v - est[j]) > MAX_JUMP + MAX_RATE * age:
                    jumps[j] += 1
                    if jumps[j] >= JUMP_FRAMES:
                        est[j], last_good[j], jumps[j], state = v, t[f], 0, 0
                    else:
                        state = 1
                else:
                    est[j], last_good[j], jumps[j], state = v, t[f], 0, 0
            elif not np.isnan(est[j]) and age <= HOLD_LOST_S:
                state = 1
            if state < 2:
                out[f, j] = est[j]
                present[f] = True
        lost_for[f] = t[f] - last_good
    return out, lost_for, present


def segments(cam, start, end):
    """The stretches the app spent on each pose, within the test: list of dicts with the pose index, the first
    and last frame, whether the app passed it, and when its hold could start (NEXT_DELAY_S after a pass)."""
    t, pose, passed = cam["t"], cam["pose"], cam["passed"]
    idx = np.flatnonzero((t >= start) & (t <= end + 1e-9))
    segs = []
    for f in idx:
        if segs and segs[-1]["pose"] == pose[f] and segs[-1]["last"] == f - 1 and not segs[-1]["passed"]:
            segs[-1]["last"] = f
        else:
            ready = -np.inf
            if segs and segs[-1]["passed"] and segs[-1]["last"] == f - 1:
                ready = t[segs[-1]["last"]] + NEXT_DELAY_S
            segs.append({"pose": int(pose[f]), "first": f, "last": f, "passed": False, "ready": ready})
        if passed[f]:
            segs[-1]["passed"] = True
    return segs


def replay_segment(t, angles, lost_for, present, kf, seg, tol_scale):
    """Time the app's coach would pass this pose at [tol_scale] (same hold rules as TaiChiCoachV2.update),
    or None if it would not within the segment."""
    hold_start, last_match = None, -np.inf
    skip_all = lost_for > LOST_GRACE_S
    for f in range(seg["first"], seg["last"] + 1):
        if not present[f]:
            hold_start = None
            continue
        res = score_pose(angles[f], kf, lenient=LENIENT, tol_scale=tol_scale, skip=skip_all[f])
        if res["matched"] and t[f] >= seg["ready"]:
            last_match = t[f]
            if hold_start is None:
                hold_start = t[f]
        elif hold_start is not None and t[f] - last_match > DROPOUT_S:
            hold_start = None
        if hold_start is not None and res["matched"] and t[f] - hold_start >= kf["hold_s"] - 1e-9:
            return t[f]
    return None


class PoseRun:
    """One pose-test session (correct form or wrong poses), replayed at every tolerance."""

    def __init__(self, s, kfs, tols):
        self.s = s
        cam = s.camera
        start, end = s.window()
        self.segs = [g for g in segments(cam, start, end) if 0 <= g["pose"] < len(kfs)]
        t = cam["t"]
        angles, lost_for, present = track(t, cam["angles"])
        self.angles = angles
        self.live_tol = float(s.meta.get("tol_scale", 1.3))
        # result[tol][pose] = seconds from when the pose could first be held to its pass, or None
        self.result = {}
        for tol in sorted(set(tols) | {self.live_tol}):
            per_pose = {}
            for g in self.segs:
                k = g["pose"]
                if per_pose.get(k) is not None:
                    continue
                when = replay_segment(t, angles, lost_for, present, kfs[k], g, tol)
                from_t = max(t[g["first"]], g["ready"])
                per_pose[k] = None if when is None else max(0.0, when - from_t)
            self.result[tol] = per_pose
        # The replay at the app's tolerance should do what the app did.
        live = {}
        for g in self.segs:
            live[g["pose"]] = live.get(g["pose"], False) or g["passed"]
        self.live = live
        replay = self.result[self.live_tol]
        self.agree = sum((replay.get(k) is not None) == v for k, v in live.items())
        self.t = t

    @property
    def attempted(self):
        return sorted(self.live)

    def mistake_shown(self, kfs):
        """Wrong-poses test: for each pose, was the deliberate mistake visible to the camera? True if, over the
        second half of the pose's time, the named joint was mostly outside its range at the app's tolerance."""
        out = {}
        for _, e, i, detail in self.s.events:
            if e != "mistake" or i < 0 or i >= len(kfs):
                continue
            joint = detail.split(":")[0].strip()
            if joint not in JOINT_NAMES:
                continue
            j = JOINT_NAMES.index(joint)
            kf = kfs[i]
            g = next((g for g in self.segs if g["pose"] == i), None)
            if g is None or np.isnan(kf["target"][j]):
                continue
            frames = np.arange((g["first"] + g["last"]) // 2, g["last"] + 1)
            vals = self.angles[frames, j]
            seen = ~np.isnan(vals)
            if not seen.any():
                out[i] = None    # the joint was never seen
                continue
            off = np.abs(vals[seen] - kf["target"][j]) > kf["tol"][j] * self.live_tol
            out[i] = bool(off.mean() >= 0.5)
        return out


# --------------------------------------------------------------------------------------------- tables
def pct(a, b):
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "no data"


def fmt_s(v):
    return "–" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:.1f} s"


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def pose_table(correct, wrong, kfs, tols):
    lines = ["| Tolerance | Pose hit rate (Test 1) | False matches (Test 2) | Median time to match |",
             "|---|---|---|---|"]
    live_tols = {r.live_tol for r in correct + wrong}
    for tol in tols:
        hits = sum(sum(r.result[tol].get(k) is not None for k in r.attempted) for r in correct)
        tries = sum(len(r.attempted) for r in correct)
        fa = sum(sum(r.result[tol].get(k) is not None for k in r.attempted) for r in wrong)
        wtries = sum(len(r.attempted) for r in wrong)
        times = [r.result[tol].get(k) for r in correct for k in r.attempted]
        tag = " (the app's setting)" if tol in live_tols else ""
        lines.append(f"| {tol:.1f}{tag} | {pct(hits, tries)} | {pct(fa, wtries)} | {fmt_s(median(times))} |")
    notes = []
    agree = sum(r.agree for r in correct + wrong)
    total = sum(len(r.live) for r in correct + wrong)
    if total:
        notes.append(f"Replay check: at the app's own tolerance the replay agrees with what the app did on "
                     f"{agree} of {total} poses ({100 * agree / total:.0f}%).")
    shown = [v for r in wrong for v in r.mistake_shown(kfs).values()]
    if shown:
        notes.append(f"Deliberate mistakes clearly visible to the camera: {sum(bool(v) for v in shown)} of "
                     f"{len(shown)} poses (the others were too small or hidden, so they test less).")
    incomplete = [r.s.name for r in correct + wrong if len(r.attempted) < len(kfs)]
    if incomplete:
        notes.append(f"Stopped before the last pose (only the poses reached are counted): {', '.join(incomplete)}.")
    return lines, notes


def per_pose_table(correct, wrong, kfs, live_tol):
    lines = [f"| # | Pose | Passed (Test 1) | Median time to match | False matches (Test 2) | Mistake asked for |",
             "|---|---|---|---|---|---|"]
    mistakes = {}
    for r in wrong:
        for _, e, i, d in r.s.events:
            if e == "mistake":
                mistakes.setdefault(i, d.split(":", 1)[-1].strip())
    for k, kf in enumerate(kfs):
        c = [r.result[live_tol].get(k) for r in correct if k in r.live]
        w = [r.result[live_tol].get(k) for r in wrong if k in r.live]
        name = f"{kf['movement_name']} – {kf['sub_name']}".strip(" –")
        lines.append(f"| {k + 1} | {name} | {sum(x is not None for x in c)}/{len(c)} | {fmt_s(median(c))} | "
                     f"{sum(x is not None for x in w)}/{len(w)} | {mistakes.get(k, '')} |")
    return lines


def smoothness(sessions):
    """Confusion matrix of the bands' decisions against the phase the performer was asked for, and the share
    of each phase's time the app's 'Jerky' message was on."""
    conf = np.zeros((3, 3), int)
    per_side = {"L": np.zeros((3, 3), int), "R": np.zeros((3, 3), int)}
    shown = {c: [0, 0] for c in CLASSES}      # [steps with the Jerky message, steps]
    for s in sessions:
        phases = [(s.sec(t), d) for t, e, _, d in s.events if e == "phase"]
        end = s.sec(s.event_times("test_complete")[0]) if s.event_times("test_complete") else np.inf
        m = read_csv(os.path.join(s.folder, "motion.csv"))
        if not phases or m is None or not m["time_ns"]:
            continue
        mt, side = s.sec(num(m["time_ns"], int)), m["side"]
        label, confidence = num(m["label"], int), num(m["confidence"], int)
        bounds = [(p[0], phases[i + 1][0] if i + 1 < len(phases) else end, p[1]) for i, p in enumerate(phases)]
        for a, b, name in bounds:
            if name not in CLASSES:
                continue
            truth = CLASSES.index(name)
            sel = (mt >= a + PHASE_SETTLE_S) & (mt < b) & (label >= 0) & (label < 3)
            for i in np.flatnonzero(sel):
                conf[truth, label[i]] += 1
                if side[i] in per_side:
                    per_side[side[i]][truth, label[i]] += 1
            jerky_t = mt[(label == 2) & (confidence >= JERKY_MIN_CONFIDENCE)]
            for x in np.arange(a + PHASE_SETTLE_S, b, 0.1):
                on = bool(((jerky_t <= x) & (jerky_t > x - JERKY_SHOW_S)).any())
                shown[name][0] += on
                shown[name][1] += 1
    return conf, per_side, shown


def model_accuracy():
    if not os.path.exists(MODEL_H):
        return None
    with open(MODEL_H, encoding="utf-8") as f:
        m = re.search(r"Held-out test accuracy (\d+)% on (\d+) windows", f.read())
    return (int(m.group(1)), int(m.group(2))) if m else None


def smoothness_tables(sessions):
    conf, per_side, shown = smoothness(sessions)
    n = conf.sum()
    lines = ["| | Accuracy (3 classes) | Jerky movement caught | False 'jerky' while smooth | False 'jerky' while still |",
             "|---|---|---|---|---|"]
    acc = model_accuracy()
    if acc:
        lines.append(f"| Model, held-out test at training (train_smoothness.py) | {acc[0]}% of {acc[1]} windows | | | |")
    if n:
        lines.append(f"| Live, bands' decisions (Test 3) | {pct(int(np.trace(conf)), int(n))} | "
                     f"{pct(int(conf[2, 2]), int(conf[2].sum()))} | {pct(int(conf[1, 2]), int(conf[1].sum()))} | "
                     f"{pct(int(conf[0, 2]), int(conf[0].sum()))} |")
        sj, ss, st = shown["jerky"], shown["smooth"], shown["still"]
        lines.append(f"| Live, the app's 'Jerky' message (share of time) | | {pct(*sj)} | {pct(*ss)} | {pct(*st)} |")
    detail = []
    if n:
        detail = ["Bands' decisions in Test 3 (rows: what the performer was asked to do; columns: what the band said):",
                  "", "| | said still | said smooth | said jerky |", "|---|---|---|---|"]
        for i, c in enumerate(CLASSES):
            detail.append(f"| asked {c} | " + " | ".join(str(int(v)) for v in conf[i]) + " |")
        for sd, cm in per_side.items():
            if cm.sum():
                detail.append("")
                detail.append(f"{'Left' if sd == 'L' else 'Right'} band alone: accuracy {pct(int(np.trace(cm)), int(cm.sum()))}.")
    return lines, detail, n


def latency_and_rate(sessions):
    total, wait, detect, display, fps, warnings = [], [], [], [], [], []
    for s in sessions:
        cam = s.camera
        start, end = s.window()
        sel = (cam["t"] >= start) & (cam["t"] <= end) & (cam["shown_ns"] > 0)
        if s.meta.get("camera_time_source") == "camera":
            total.append((cam["shown_ns"][sel] - cam["t_ns"][sel]) / 1e6)
            wait.append((cam["received_ns"][sel] - cam["t_ns"][sel]) / 1e6)
        else:
            warnings.append(f"{s.name}: the camera's own frame times were not usable, so latency is measured from "
                            "when the frame reached the detector (a few ms short).")
            total.append((cam["shown_ns"][sel] - cam["received_ns"][sel]) / 1e6)
        detect.append((cam["analysed_ns"][sel] - cam["received_ns"][sel]) / 1e6)
        display.append((cam["shown_ns"][sel] - cam["analysed_ns"][sel]) / 1e6)
        t = cam["t"][sel]
        t = t[t >= start + SETTLE_FPS_S]
        if len(t) > 1:
            bins = np.floor(t - t[0]).astype(int)
            fps.append(np.bincount(bins)[:-1] if bins[-1] > 0 else np.bincount(bins))   # drop the partial last second
        if s.meta.get("video"):
            warnings.append(f"{s.name}: video was recorded too, which slows the detector; consider leaving it out.")
    cat = lambda xs: np.concatenate(xs) if xs else np.array([])
    return cat(total), cat(wait), cat(detect), cat(display), cat(fps), warnings


def endurance(sessions):
    rows = []
    for s in sessions:
        b = read_csv(os.path.join(s.folder, "battery.csv"))
        cam = s.camera
        dur_min = (s.meta.get("duration_s") or (cam["t"][-1] if len(cam["t"]) else 0)) / 60
        row = {"name": s.name, "minutes": dur_min, "complete": s.meta.get("status") == "complete",
               "finished": bool(s.event_times("test_complete"))}
        if b and b["time_ns"]:
            pctv, temp = num(b["tablet_pct"]), num(b["tablet_temp_c"])
            plugged = num(b["plugged"], int)
            row.update(battery_start=pctv[0], battery_end=pctv[-1], temp_start=temp[0], temp_max=np.nanmax(temp),
                       plugged=bool((plugged == 1).any()))
            for side in ("l", "r"):
                mv = num(b[f"band_{side}_mv"])
                mv = mv[mv > 0]
                row[f"band_{side}"] = (mv[0], mv[-1]) if len(mv) else None
        t = cam["t"]
        if len(t) > 1:
            gaps = np.diff(t)
            row["longest_gap_s"] = float(gaps.max())
            first = t[t < t[0] + 120]
            last = t[t > t[-1] - 120]
            row["fps_first"] = (len(first) - 1) / max(first[-1] - first[0], 1e-9) if len(first) > 1 else np.nan
            row["fps_last"] = (len(last) - 1) / max(last[-1] - last[0], 1e-9) if len(last) > 1 else np.nan
        rows.append(row)
    return rows


def stats_ms(x):
    return (f"median {np.median(x):.0f} ms, 95th percentile {np.percentile(x, 95):.0f} ms, "
            f"worst {np.max(x):.0f} ms" if len(x) else "no data")


# ---------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="?", default=os.path.join(HERE, "recordings"))
    ap.add_argument("--tols", type=float, nargs="+", default=[1.0, 1.3, 1.6], help="tolerance scales to compare")
    ap.add_argument("--reference", default=REFERENCE, help="reference.json the app was built with")
    ap.add_argument("--out", default=os.path.join(HERE, "performance_results.md"))
    args = ap.parse_args()

    sessions = find_sessions(args.recordings)
    if not sessions:
        sys.exit(f"No performance-test sessions in {args.recordings}. Record them with the app (PERFORMANCE_TESTS.txt) "
                 "and copy them over with  tablet.cmd pull  (or ./tablet.sh pull).")
    by = {k: [s for s in sessions if s.test == k] for k in ("correct_form", "wrong_poses", "smoothness", "endurance")}
    print(f"Found {len(sessions)} test sessions: " + ", ".join(f"{len(v)} {k}" for k, v in by.items()))

    ref = load_reference(args.reference)
    kfs = ref["keyframes"]
    ids = [k["id"] for k in kfs]
    for s in by["correct_form"] + by["wrong_poses"]:
        rec = s.meta.get("reference_ids") or []
        if rec and rec != ids:
            sys.exit(f"{s.name} was recorded with different reference poses than {args.reference}.\n"
                     f"  recorded:  {' '.join(rec)}\n  reference: {' '.join(ids)}\n"
                     "Check out the version of the repository the app was built from, or pass --reference.")

    tols = sorted(set(args.tols))
    print("Replaying the pose tests (a few seconds per session)...")
    correct = [PoseRun(s, kfs, tols) for s in by["correct_form"]]
    wrong = [PoseRun(s, kfs, tols) for s in by["wrong_poses"]]
    live_tol = (correct + wrong)[0].live_tol if correct + wrong else 1.3

    out = ["# tAI-Chi performance results", "",
           f"From {len(sessions)} test sessions in `{os.path.relpath(args.recordings, HERE)}`: "
           + ", ".join(f"{len(v)} × {k.replace('_', ' ')}" for k, v in by.items() if v) + ".", ""]

    out += ["## 1. Pose detection", ""]
    if correct or wrong:
        lines, notes = pose_table(correct, wrong, kfs, tols)
        out += lines + [""] + [f"- {n}" for n in notes] + [
            "- Hit rate: poses passed out of poses attempted, over all Test 1 runs. False matches: poses passed "
            "although the performer was making a deliberate mistake (Test 2). Time to match: from when the pose "
            "could first be held to when it was passed, for the poses passed.",
            "- Other tolerances are a replay of the same recordings. The performer was following the app at "
            f"{live_tol:g}, so a stricter replay gets only the time the performer actually spent on each pose.", ""]
    else:
        out += ["No Test 1 or Test 2 sessions.", ""]

    out += ["## 2. Smoothness (wristbands)", ""]
    lines, detail, n = smoothness_tables(by["smoothness"])
    out += lines + [""]
    if n:
        out += [f"- Decisions from the first {PHASE_SETTLE_S:g} s of each phase are left out: the bands judge the "
                "last 2 s of movement, so they still see the previous phase.",
                "- 'Jerky' message: on screen when either band said jerky with at least "
                f"{JERKY_MIN_CONFIDENCE}% confidence in the last {JERKY_SHOW_S:g} s, as in the app.", ""] + detail + [""]
    else:
        out += ["No Test 3 data (no smoothness sessions, or the bands sent no decisions).", ""]

    out += ["## 3. System", ""]
    total, wait, detect, display, fps, warnings = latency_and_rate(by["correct_form"] + by["wrong_poses"] + by["endurance"])
    out += ["| Measure | Result |", "|---|---|",
            f"| Feedback latency (camera frame → feedback on screen) | {stats_ms(total)} |",
            f"| Feedback rate (updates per second) | " + (
                f"median {np.median(fps):.1f}, 5th percentile {np.percentile(fps, 5):.1f}, lowest {fps.min():.0f}"
                if len(fps) else "no data") + " |"]
    for r in endurance(by["endurance"]):
        out.append(f"| Run time ({r['name']}) | {r['minutes']:.1f} min, "
                   + ("finished normally" if r["finished"] else "stopped by hand" if r["complete"]
                      else "**the app closed before Stop**") + " |")
        if "battery_start" in r:
            drop = r["battery_start"] - r["battery_end"]
            per10 = drop / max(r["minutes"], 1e-9) * 10
            out.append(f"| Tablet battery | {r['battery_start']:.0f}% → {r['battery_end']:.0f}% "
                       f"({per10:.1f}% per 10 min)" + (" **plugged in during the test**" if r["plugged"] else "") + " |")
            out.append(f"| Tablet temperature | {r['temp_start']:.1f} °C at the start, {r['temp_max']:.1f} °C at most |")
            for side in ("l", "r"):
                if r.get(f"band_{side}"):
                    a, b = r[f"band_{side}"]
                    out.append(f"| {'Left' if side == 'l' else 'Right'} band battery | {a / 1000:.2f} V → {b / 1000:.2f} V |")
        if "fps_first" in r:
            out.append(f"| Frame rate, first vs last 2 minutes | {r['fps_first']:.1f} → {r['fps_last']:.1f} per s "
                       f"(longest pause between frames {r['longest_gap_s']:.2f} s) |")
    out += ["", "Latency broken down (median / 95th percentile):", "",
            f"- Waiting for the detector (camera → detector): " + (
                f"{np.median(wait):.0f} / {np.percentile(wait, 95):.0f} ms" if len(wait) else "not measured"),
            f"- Pose detection and coaching: {np.median(detect):.0f} / {np.percentile(detect, 95):.0f} ms" if len(detect)
            else "- Pose detection and coaching: no data",
            f"- Handing the feedback to the screen: {np.median(display):.0f} / {np.percentile(display, 95):.0f} ms"
            if len(display) else "- Handing the feedback to the screen: no data",
            "- Plus up to 17 ms until the screen's next refresh (not measured).",
            "- Latency is the delay of the feedback itself. Before a pose is passed the coach also waits, on purpose, "
            "for the pose's hold time (0.25–0.6 s) and 1.5 s after the previous pass.", ""]
    out += [f"- Note: {w}" for w in warnings] + ([""] if warnings else [])

    if correct or wrong:
        out += [f"## Appendix: each pose at tolerance {live_tol:g}", ""] + per_pose_table(correct, wrong, kfs, live_tol) + [""]

    out += ["## Sessions used", ""] + [f"- `{s.name}`: {s.test.replace('_', ' ')}" for s in sessions] + [""]
    text = "\n".join(out)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    print()
    print(text)
    print(f"Written to {os.path.relpath(args.out, HERE)}")


if __name__ == "__main__":
    main()
