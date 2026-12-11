"""
Trains the wristbands' on-device movement classifier (still / smooth / jerky) and writes it into the
band firmware.

Each band looks at its last 2 seconds of accelerometer + gyroscope samples, computes 8 features and
runs a small neural network on them, twice a second (XIAOinterfaceAppTablet/smoothness.h). This script
learns that network's weights from sessions recorded with the tablet app and writes them to
XIAOinterfaceAppTablet/smoothness_model.h. Then upload the sketch to both bands again.

Recording the training data (tablet app, "Record session", bands on the wrists):
    Put ONE of these words in the session's Notes box; it is the label for the whole session:
        still     standing or holding a pose without moving
        smooth    Tai Chi done well: slow, continuous, relaxed
        jerky     the same moves done badly: stop-start, stiff, rushed, shaky
    Aim for 2+ minutes per label, from more than one person, in separate sessions.
    Copy the sessions to the computer with  ./tablet.sh pull  (they land in recordings/).

Usage:
    python train_smoothness.py                         # every labelled session in recordings/
    python train_smoothness.py --label 2026-12-05_14-02-11_Jace=jerky    # label (or relabel) a session by hand
    python train_smoothness.py --dry-run               # show the data and accuracy, write nothing

Needs only numpy.
"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SKETCH = os.path.join(HERE, "XIAOinterfaceAppTablet")

# Must match smoothness.h.
CLASSES = ["still", "smooth", "jerky"]
RATE_HZ, WINDOW, HOP, HIDDEN = 20, 40, 10, 12
FEATURE_NAMES = ["gyro mean", "gyro spread", "gyro max", "gyro change mean", "gyro change max",
                 "accel change mean", "accel change max", "accel size spread"]
# Sessions with a labels.csv (move start times, RECORDINGS.md "Labelling") are cut to the form itself:
# from the start of move 2 (move 1 is the still opening stance) to this long after the last labelled move.
LAST_MOVE_S = 5.0
# A vibration shakes the band, so windows touching one are left out (the band skips them too).
HAPTIC_BEFORE_S, HAPTIC_AFTER_S = 0.1, 0.6


def features(w):
    """w: (n, WINDOW, 6) packed samples (milli-g, tenths of deg/s). Returns (n, 8). Same maths as smFeatures()."""
    a = w[:, :, :3] / 1000.0
    g = w[:, :, 3:] / 10.0
    gm = np.linalg.norm(g, axis=2)
    am = np.linalg.norm(a, axis=2)
    dg = np.linalg.norm(np.diff(g, axis=1), axis=2) * RATE_HZ
    da = np.linalg.norm(np.diff(a, axis=1), axis=2) * RATE_HZ
    raw = np.stack([gm.mean(1), gm.std(1), gm.max(1), dg.mean(1), dg.max(1),
                    da.mean(1), da.max(1), am.std(1) * 100.0], axis=1)
    return np.log1p(raw)


def label_of(meta):
    """The class named in the session's notes (or performer), or None. Two different words = unclear = None.
    Performance-test sessions (PERFORMANCE_TESTS.txt) are never training data: they are how the model is tested."""
    if meta.get("test"):
        return None
    text = (meta.get("notes", "") + " " + meta.get("performer", "")).lower()
    found = [c for c in CLASSES if c in text or (c == "jerky" and "jerk" in text)]
    return found[0] if len(found) == 1 else None


def labelled_span(folder, meta):
    """(from, to) in seconds into the session covered by labels.csv, or None if there is no usable labels.csv."""
    path = os.path.join(folder, "labels.csv")
    if not os.path.exists(path):
        return None
    starts = {}
    for r in csv.DictReader(open(path)):
        if (r.get("start_s") or "").strip():
            starts[int(r["move_no"])] = float(r["start_s"])
    if len(starts) < 2:
        return None
    # start_s is seconds into the video; the video began a fraction of a second after the session.
    shift = (meta.get("video_start_ns", meta.get("started_ns", 0)) - meta.get("started_ns", 0)) / 1e9
    first = min(t for k, t in starts.items() if k > 1)
    return first + shift, max(starts.values()) + LAST_MOVE_S + shift


def load_session(folder):
    """Returns (windows (n, WINDOW, 6) int, start time of each window in seconds into the session)."""
    meta = json.load(open(os.path.join(folder, "session.json")))
    t0 = meta.get("started_ns", 0)
    span = labelled_span(folder, meta)
    buzz = []
    hp = os.path.join(folder, "haptics.csv")
    if os.path.exists(hp):
        buzz = [(int(r["time_ns"]) - t0) / 1e9 for r in csv.DictReader(open(hp))]
    rows = {"L": [], "R": []}
    with open(os.path.join(folder, "imu.csv")) as f:
        for r in csv.DictReader(f):
            if int(r["seq"]) < 0:
                continue                      # old firmware: no sample numbers, cannot check for gaps
            rows[r["side"]].append((
                int(r["time_ns"]), int(r["seq"]),
                round(float(r["ax_g"]) * 1000), round(float(r["ay_g"]) * 1000), round(float(r["az_g"]) * 1000),
                round(float(r["gx_dps"]) * 10), round(float(r["gy_dps"]) * 10), round(float(r["gz_dps"]) * 10)))
    wins, times = [], []
    for side_rows in rows.values():
        if not side_rows:
            continue
        arr = np.array(sorted(side_rows), dtype=np.int64)
        # Cut wherever a sample was lost, so every window is 40 samples in a row, as on the band.
        cuts = np.where((np.diff(arr[:, 1]) & 0xFFFF) != 1)[0] + 1
        for run in np.split(arr, cuts):
            for s in range(0, len(run) - WINDOW + 1, HOP):
                start = (run[s, 0] - t0) / 1e9
                end = (run[s + WINDOW - 1, 0] - t0) / 1e9
                if any(start - HAPTIC_AFTER_S < b < end + HAPTIC_BEFORE_S for b in buzz):
                    continue
                if span and not (span[0] <= start and end <= span[1]):
                    continue
                wins.append(run[s:s + WINDOW, 2:])
                times.append(start)
    if not wins:
        return np.zeros((0, WINDOW, 6), dtype=np.int64), np.zeros(0)
    return np.stack(wins), np.array(times)


def train(x, y, seed=0, epochs=3000, lr=0.01, decay=1e-3):
    """Small network, 8 -> HIDDEN (tanh) -> 3 (softmax), trained with Adam. x is already standardised."""
    rng = np.random.default_rng(seed)
    n, k = len(x), len(CLASSES)
    p = [rng.normal(0, 0.5, (HIDDEN, x.shape[1])), np.zeros(HIDDEN), rng.normal(0, 0.5, (k, HIDDEN)), np.zeros(k)]
    m = [np.zeros_like(a) for a in p]
    v = [np.zeros_like(a) for a in p]
    counts = np.bincount(y, minlength=k)
    weight = (n / (k * np.maximum(counts, 1)))[y]          # every class counts equally, whatever its size
    onehot = np.eye(k)[y]
    for step in range(1, epochs + 1):
        h = np.tanh(x @ p[0].T + p[1])
        z = h @ p[2].T + p[3]
        z -= z.max(1, keepdims=True)
        prob = np.exp(z) / np.exp(z).sum(1, keepdims=True)
        dz = (prob - onehot) * weight[:, None] / n
        dh = (dz @ p[2]) * (1 - h * h)
        grads = [dh.T @ x + decay * p[0], dh.sum(0), dz.T @ h + decay * p[2], dz.sum(0)]
        for i, gr in enumerate(grads):
            m[i] = 0.9 * m[i] + 0.1 * gr
            v[i] = 0.999 * v[i] + 0.001 * gr * gr
            p[i] -= lr * (m[i] / (1 - 0.9 ** step)) / (np.sqrt(v[i] / (1 - 0.999 ** step)) + 1e-8)
    return p


def predict(p, x):
    h = np.tanh(x @ p[0].T + p[1])
    z = h @ p[2].T + p[3]
    z -= z.max(1, keepdims=True)
    prob = np.exp(z) / np.exp(z).sum(1, keepdims=True)
    return prob.argmax(1), prob.max(1)


def c_array(name, a):
    a = np.asarray(a, dtype=np.float32)
    if a.ndim == 1:
        return f"static const float {name}[{len(a)}] = {{{', '.join(f'{v:.8g}f' for v in a)}}};\n"
    rows = ",\n".join("  {" + ", ".join(f"{v:.8g}f" for v in r) + "}" for r in a)
    return f"static const float {name}[{a.shape[0]}][{a.shape[1]}] = {{\n{rows}\n}};\n"


def model_header(p, mean, std, summary):
    out = "// smoothness_model.h\n// Written by train_smoothness.py. Do not edit: retrain instead.\n"
    out += "".join(f"// {line}\n" for line in summary)
    out += f"#pragma once\n#define SM_TRAINED 1\n#define SM_HIDDEN {HIDDEN}\n"
    out += c_array("SM_MEAN", mean) + c_array("SM_STD", std)
    out += c_array("SM_W1", p[0]) + c_array("SM_B1", p[1]) + c_array("SM_W2", p[2]) + c_array("SM_B2", p[3])
    return out


def parity_check(header_text, windows, feats, cls, conf):
    """Compiles smoothness.h on this computer and checks the band's C code gives the same answers."""
    cxx = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        return "skipped (no C++ compiler on this computer)"
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(os.path.join(SKETCH, "smoothness.h"), d)
        open(os.path.join(d, "smoothness_model.h"), "w").write(header_text)
        body = ",\n".join("{" + ",".join("{" + ",".join(str(int(v)) for v in s) + "}" for s in w) + "}" for w in windows)
        open(os.path.join(d, "t.cpp"), "w").write(
            '#include <stdio.h>\n#include "smoothness.h"\n'
            f"static const int16_t W[{len(windows)}][SM_WINDOW][6] = {{\n{body}\n}};\n"
            "int main() { for (auto& w : W) { float f[SM_FEATURES], c; smFeatures(w, f);\n"
            '  int k = smClassify(f, &c); for (float x : f) printf("%.6f ", x); printf("%d %.6f\\n", k, c); } }\n')
        exe = os.path.join(d, "t")
        subprocess.run([cxx, "-std=c++11", "-O1", "-o", exe, os.path.join(d, "t.cpp")], check=True)
        got = np.array([[float(v) for v in line.split()] for line in
                        subprocess.run([exe], check=True, capture_output=True, text=True).stdout.splitlines()])
    if not np.allclose(got[:, :8], feats, atol=2e-3):
        raise SystemExit("PARITY CHECK FAILED: smoothness.h computes different features from this script.")
    # A window right on the border between two classes may flip from rounding; anything else must agree.
    sure = conf > 0.6
    if not (np.array_equal(got[sure, 8].astype(int), cls[sure]) and np.allclose(got[sure, 9], conf[sure], atol=0.02)):
        raise SystemExit("PARITY CHECK FAILED: smoothness.h classifies differently from this script.")
    return f"passed on {len(windows)} windows"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--recordings", default=os.path.join(HERE, "recordings"))
    ap.add_argument("--label", action="append", default=[], metavar="SESSION=CLASS",
                    help="label a session folder by hand (overrides its notes); CLASS 'skip' leaves it out")
    ap.add_argument("--out", default=os.path.join(SKETCH, "smoothness_model.h"))
    ap.add_argument("--dry-run", action="store_true", help="report only, do not write the model")
    args = ap.parse_args()

    manual = dict(item.split("=", 1) for item in args.label)
    for name, c in manual.items():
        if c not in CLASSES + ["skip"]:
            sys.exit(f"--label {name}={c}: class must be one of {', '.join(CLASSES)} or skip")

    sessions = []   # (name, class index, windows, times)
    print(f"Sessions in {args.recordings}:")
    for name in sorted(os.listdir(args.recordings)) if os.path.isdir(args.recordings) else []:
        folder = os.path.join(args.recordings, name)
        if not os.path.exists(os.path.join(folder, "imu.csv")) or not os.path.exists(os.path.join(folder, "session.json")):
            continue
        meta = json.load(open(os.path.join(folder, "session.json")))
        label = manual.get(name) or label_of(meta)
        if meta.get("test") and name not in manual:
            print(f"  {name:40s} skipped: performance test (measure_performance.py uses it)")
            continue
        if label in (None, "skip"):
            print(f"  {name:40s} skipped: no label (put still / smooth / jerky in the notes, or use --label)")
            continue
        w, t = load_session(folder)
        trimmed = "  (cut to the moves in labels.csv)" if os.path.exists(os.path.join(folder, "labels.csv")) else ""
        print(f"  {name:40s} {label:7s} {len(w):5d} windows" + ("   <- no usable IMU data" if len(w) == 0 else trimmed))
        if len(w):
            sessions.append((name, CLASSES.index(label), w, t))

    have = {c: sum(len(s[2]) for s in sessions if s[1] == i) for i, c in enumerate(CLASSES)}
    missing = [c for c, n in have.items() if n < 40]
    if missing:
        sys.exit(f"\nNot enough data for: {', '.join(missing)}. Need at least 40 windows (about 30 s of one band) "
                 f"per class; 2+ minutes is better. See the top of this file for how to record.")

    # Test data the network never trains on: a whole session where a class has two or more (the honest
    # test, especially if it is a different person), otherwise the last quarter of the class's one session.
    train_x, train_y, test_x, test_y, how = [], [], [], [], []
    for ci, c in enumerate(CLASSES):
        mine = [s for s in sessions if s[1] == ci]
        if len(mine) >= 2:
            held = min(mine, key=lambda s: len(s[2]))     # the smallest one, to keep the most for training
            how.append(f"{c}: session {held[0]}")
            for s in mine:
                (test_x if s is held else train_x).append(features(s[2]))
                (test_y if s is held else train_y).append(np.full(len(s[2]), ci))
        else:
            _, _, w, t = mine[0]
            cut = t.min() + 0.75 * (t.max() - t.min())
            tr, te = t < cut - WINDOW / RATE_HZ, t >= cut   # the gap stops windows overlapping the border
            how.append(f"{c}: last quarter of its only session")
            train_x.append(features(w[tr])); train_y.append(np.full(tr.sum(), ci))
            test_x.append(features(w[te])); test_y.append(np.full(te.sum(), ci))
    train_x, train_y = np.concatenate(train_x), np.concatenate(train_y)
    test_x, test_y = np.concatenate(test_x), np.concatenate(test_y)

    mean, std = train_x.mean(0), train_x.std(0) + 1e-6
    got, _ = predict(train(( train_x - mean) / std, train_y), (test_x - mean) / std)
    acc = (got == test_y).mean()
    print(f"\nTest on data held out from training ({'; '.join(how)}):")
    print(f"  accuracy {acc:.0%} on {len(test_y)} windows")
    print("  rows = what it really was, columns = what the model said")
    print("  " + " " * 8 + "".join(f"{c:>8s}" for c in CLASSES))
    for i, c in enumerate(CLASSES):
        print(f"  {c:8s}" + "".join(f"{((test_y == i) & (got == j)).sum():8d}" for j in range(len(CLASSES))))

    # The model for the bands is trained on everything.
    all_w = np.concatenate([s[2] for s in sessions])
    all_x = features(all_w)
    all_y = np.concatenate([np.full(len(s[2]), s[1]) for s in sessions])
    mean, std = all_x.mean(0), all_x.std(0) + 1e-6
    p = train((all_x - mean) / std, all_y)
    cls, conf = predict(p, (all_x - mean) / std)
    summary = [f"Classes: {', '.join(f'{i} = {c}' for i, c in enumerate(CLASSES))}",
               f"Trained on {len(all_y)} windows from {len(sessions)} sessions ("
               + ", ".join(f"{c} {have[c]}" for c in CLASSES) + ").",
               f"Held-out test accuracy {acc:.0%} on {len(test_y)} windows."]
    header = model_header(p, mean, std, summary)

    pick = np.random.default_rng(0).choice(len(all_w), size=min(60, len(all_w)), replace=False)
    print(f"\nBand code check (smoothness.h against this script): "
          f"{parity_check(header, all_w[pick], all_x[pick], cls[pick], conf[pick])}")

    if args.dry_run:
        print("\n--dry-run: model not written.")
        return
    open(args.out, "w").write(header)
    print(f"\nWrote {os.path.relpath(args.out, HERE)}. Now upload XIAOinterfaceAppTablet to BOTH bands "
          f"(tAI-Chi_app/README.md, section 5).")


if __name__ == "__main__":
    main()
