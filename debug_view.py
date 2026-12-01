"""
debug_view.py - find out WHY joints are "not detected" and how noisy the angles are.

Usage:   python debug_view.py            (options: --model lite|full|heavy, --min-vis 0.3, --camera 0)

Window:
  * skeleton with every landmark coloured by MediaPipe's VISIBILITY score
        green >= 0.6   orange = between --min-vis and 0.6   red < --min-vis (the coach would drop this joint)
  * table of the 8 joint angles: raw, smoothed, lowest visibility among the joint's 3 landmarks, status
  * plot of one joint over the last 6 s: red = raw, green = smoothed   (keys 1-8 choose the joint)
Keys:  t = 6-second STILL TEST (stand still, full body in view)
       m = 20-second MOVEMENT TEST (do a slow stretch of the form)         q = quit
Both tests print a report and save it (debug_still_test.txt / debug_movement_test.txt).
The numbers next to the ankle/knee/hip/shoulder dots are their visibility scores.

If the skeleton is drawn but landmarks go red, the problem is VISIBILITY (occlusion/clothing/view angle/light),
not person detection. If "pose: NOT FOUND" flashes, MediaPipe itself is losing you (distance/light/resolution).
"""
import argparse
import time
from collections import deque

import cv2
import numpy as np

from joints import CONNECTIONS, JOINT_NAMES, JOINTS
from pose_common import create_landmarker, detect, joint_angles
from tracking import FRESH, HELD, JointTracker

PANEL_W, H = 470, 700


def joint_vis(landmarks):
    """Lowest visibility among each joint's three landmarks (what the coach gates on)."""
    v = np.array([l.visibility for l in landmarks])
    return np.array([min(v[a], v[b], v[c]) for a, b, c in JOINTS.values()])


KEY_LM = {0: "nose", 11: "L_shoulder", 12: "R_shoulder", 23: "L_hip", 24: "R_hip",
          25: "L_knee", 26: "R_knee", 27: "L_ankle", 28: "R_ankle"}


def _framing_lines(rec, det):
    """Landmark-level visibility + position: separates 'feet cut off' from 'feet in frame but low-confidence'."""
    lv, ly = np.asarray(rec["lm_vis"]), np.asarray(rec["lm_y"])
    out = [f"{'landmark':11s} {'mean vis':>8s} {'mean y':>7s} {'%y>0.95':>8s}   (y: 0=top edge, 1=bottom edge)"]
    for i, name in KEY_LM.items():
        if not det.any():
            break
        v, y = lv[det, i], ly[det, i]
        out.append(f"{i:2d} {name:8s} {v.mean():8.2f} {y.mean():7.2f} {100 * np.mean(y > 0.95):7.0f}%")
    if det.any():
        ank_v = lv[det][:, [27, 28]].mean()
        ank_cut = 100 * np.mean(ly[det][:, [27, 28]].max(axis=1) > 0.95)
        if ank_v < 0.6 and ank_cut > 20:
            out.append(" -> FEET ARE AT/BELOW THE BOTTOM EDGE: step back and/or lower the camera until head AND feet are in frame.")
        elif ank_v < 0.6:
            out.append(" -> Feet are inside the frame but the ankle landmarks are low-confidence: try brighter/even light,")
            out.append("    footwear or trousers that contrast with the floor, or a plainer floor/background.")
        else:
            out.append(" -> Framing looks fine (ankles confident and inside the frame).")
    return out


def _run_tracker(rec, min_vis, tracker_kwargs=None):
    t, det, vis, ang = (np.asarray(rec[k]) for k in ("t", "detected", "vis", "angles"))
    gated = np.where(det[:, None] & (vis >= min_vis), ang, np.nan)
    tr = JointTracker(len(JOINT_NAMES), **(tracker_kwargs or {}))
    filt, st = np.full_like(gated, np.nan), np.zeros(gated.shape, int)
    for i in range(len(t)):
        filt[i], st[i] = tr.update(gated[i], t[i])
    return t, det, vis, ang, gated, filt, st


def summarize_still(rec, min_vis, tracker_kwargs=None):
    """rec: arrays t (n,), detected (n,), vis (n,8), angles (n,8) ungated, lm_vis (n,33), lm_y (n,33)."""
    t, det, vis, ang, gated, filt, st = _run_tracker(rec, min_vis, tracker_kwargs)
    n = len(t)
    lines = [f"STILL TEST: {n} frames over {t[-1] - t[0]:.1f} s ({n / max(t[-1] - t[0], 1e-3):.0f} fps)",
             f"pose NOT found in {100 * np.mean(~det):.1f}% of frames"]
    lines.append(f"{'joint':11s} {'mean vis':>9s} {'%vis<' + str(min_vis):>9s} {'raw std':>8s} {'smooth std':>10s} {'avail%':>7s}")
    fmt = lambda v, w: f"{'n/a':>{w}s}" if np.isnan(v) else f"{v:{w - 1}.1f}d"
    worst_vis, worst_std = 0.0, 0.0
    for j, name in enumerate(JOINT_NAMES):
        mv = np.nanmean(np.where(det, vis[:, j], np.nan)) if det.any() else np.nan
        low = 100 * np.mean(vis[det, j] < min_vis) if det.any() else 100.0
        rs = np.nanstd(np.where(det, ang[:, j], np.nan)) if det.any() else np.nan
        fs = np.nanstd(filt[:, j]) if (~np.isnan(filt[:, j])).sum() > 1 else np.nan
        av = 100 * np.mean(~np.isnan(filt[:, j]))
        worst_vis, worst_std = max(worst_vis, low), max(worst_std, 0 if np.isnan(rs) else rs)
        lines.append(f"{name:11s} {mv:9.2f} {low:8.0f}% {fmt(rs, 8)} {fmt(fs, 10)} {av:6.0f}%")
    lines += _framing_lines(rec, det)
    lines.append("READING IT:")
    if np.mean(~det) > 0.05:
        lines.append(" - MediaPipe loses you entirely: more light, step closer/farther, higher camera resolution.")
    if worst_vis > 10:
        lines.append(" - Some joints often fall below the visibility threshold (see framing lines above).")
    if worst_std > 4:
        lines.append(f" - Raw jitter up to {worst_std:.0f} deg while standing still: use --model full/heavy and keep smoothing on.")
    if lines[-1] == "READING IT:":
        lines.append(" - Detection and jitter look healthy at rest; now run the MOVEMENT test (m) while doing the form.")
    return lines


def summarize_motion(rec, min_vis, spike_deg=30.0, tracker_kwargs=None):
    """Statistics while performing the form: dropouts, spikes (impossibly fast jumps) and smoothing effect."""
    t, det, vis, ang, gated, filt, st = _run_tracker(rec, min_vis, tracker_kwargs)
    n, dur = len(t), t[-1] - t[0]
    lines = [f"MOVEMENT TEST: {n} frames over {dur:.1f} s ({n / max(dur, 1e-3):.0f} fps)",
             f"pose NOT found in {100 * np.mean(~det):.1f}% of frames",
             f"{'joint':11s} {'%vis<' + str(min_vis):>8s} {'%held':>6s} {'%LOST':>6s} {'jumps':>7s} {'p95 step raw':>13s} {'smoothed':>9s}"]
    events = []
    for j, name in enumerate(JOINT_NAMES):
        d = np.abs(np.diff(np.where(det, ang[:, j], np.nan)))                 # deg per frame, ungated
        dg = np.abs(np.diff(filt[:, j]))
        spikes = np.flatnonzero(d > spike_deg)
        events += [(float(d[i]), name, float(t[i + 1] - t[0])) for i in spikes]
        low = 100 * np.mean(vis[det, j] < min_vis) if det.any() else 100.0
        p = lambda a: "n/a" if np.all(np.isnan(a)) else f"{np.nanpercentile(a, 95):.1f}"
        lines.append(f"{name:11s} {low:7.0f}% {100 * np.mean(st[:, j] == 1):5.0f}% {100 * np.mean(st[:, j] == 2):5.0f}% "
                     f"{len(spikes):7d} {p(d):>13s} {p(dg):>9s}")
    lines += _framing_lines(rec, det)
    if events:
        lines.append(f"BIGGEST JUMPS (>{spike_deg:.0f} deg between two frames):")
        for dv_, name, tt in sorted(events, reverse=True)[:5]:
            lines.append(f"   {name} jumped {dv_:.0f} deg at t={tt:.1f}s  (what move were you doing then?)")
    lines.append("READING IT:")
    lost = [JOINT_NAMES[j] for j in range(len(JOINT_NAMES)) if np.mean(st[:, j] == 2) > 0.10]
    if lost:
        lines.append(f" - Joints lost >10% of the time: {', '.join(lost)} (framing / occlusion; see landmark lines).")
    if events:
        lines.append(f" - {len(events)} big frame-to-frame jump(s). A one-frame glitch shows as a jump out AND a jump back, so")
        lines.append("   roughly half this many glitches/depth flips. The tracker ignores these in the coach.")
    if not lost and not events:
        lines.append(" - Few dropouts or spikes. If angles still feel wrong, the issue is systematic bias (e.g. feet/knees), not noise.")
    return lines


def vis_color(v, min_vis):
    return (0, 200, 0) if v >= 0.6 else (0, 165, 255) if v >= min_vis else (0, 0, 255)


def draw_plot(img, hist, sel, x0, y0, w, h):
    cv2.rectangle(img, (x0, y0), (x0 + w, y0 + h), (60, 60, 60), 1)
    for deg in (0, 90, 180):
        y = y0 + h - int(deg / 180 * h)
        cv2.line(img, (x0, y), (x0 + w, y), (50, 50, 50), 1)
        cv2.putText(img, str(deg), (x0 + 2, y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (120, 120, 120), 1)
    if len(hist) < 2:
        return
    t_end, span = hist[-1][0], 6.0
    prev = None
    for tt, raw, flt, ung in hist:
        x = x0 + int((tt - (t_end - span)) / span * w)
        if x < x0:
            continue
        if not np.isnan(ung):
            cv2.circle(img, (x, y0 + h - int(np.clip(ung, 0, 180) / 180 * h)), 1, (80, 80, 255), -1)
        if not np.isnan(flt):
            p = (x, y0 + h - int(np.clip(flt, 0, 180) / 180 * h))
            if prev is not None:
                cv2.line(img, prev, p, (0, 220, 0), 2)
            prev = p
        else:
            prev = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="full", choices=["lite", "full", "heavy"])
    ap.add_argument("--conf", type=float, default=0.5)
    ap.add_argument("--min-vis", type=float, default=0.3)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--still-seconds", type=float, default=6.0)
    ap.add_argument("--move-seconds", type=float, default=20.0)
    args = ap.parse_args()

    landmarker = create_landmarker(args.model, conf=args.conf)
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise RuntimeError("Could not open webcam")
    if args.width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    tracker, hist, sel = JointTracker(), deque(maxlen=400), 0
    rec, rec_start, rec_kind, report = None, 0.0, "", []
    t0, fps, last = time.time(), 0.0, time.time()

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        now = time.time()
        fps = 0.9 * fps + 0.1 / max(now - last, 1e-3)
        last = now
        tin = time.perf_counter()
        res = detect(landmarker, frame, int((now - t0) * 1000))
        infer_ms = (time.perf_counter() - tin) * 1000

        n_j = len(JOINT_NAMES)
        if res:
            vis = joint_vis(res[0])
            ang = joint_angles(res[0], res[1], min_vis=0.0)          # ungated, to see the true jitter
            lm_vis = np.array([l.visibility for l in res[0]])
            lm_y = np.array([l.y for l in res[0]])
        else:
            vis, ang = np.full(n_j, np.nan), np.full(n_j, np.nan)
            lm_vis, lm_y = np.full(33, np.nan), np.full(33, np.nan)
        raw = np.where(vis >= args.min_vis, ang, np.nan)           # what the coach would use
        filt, st = tracker.update(raw, now)
        hist.append((now, raw[sel], filt[sel], ang[sel]))
        if rec is not None:
            rec["t"].append(now); rec["detected"].append(res is not None)
            rec["vis"].append(vis); rec["angles"].append(ang)
            rec["lm_vis"].append(lm_vis); rec["lm_y"].append(lm_y)
            length = args.still_seconds if rec_kind == "still" else args.move_seconds
            if now - rec_start >= length:
                arrays = {k: np.array(v) for k, v in rec.items()}
                report = (summarize_still if rec_kind == "still" else summarize_motion)(arrays, args.min_vis)
                fname = "debug_still_test.txt" if rec_kind == "still" else "debug_movement_test.txt"
                print("\n".join(report))
                with open(fname, "w") as f:
                    f.write("\n".join(report))
                print(f"(saved to {fname})")
                rec = None

        # ---- left: mirrored video with visibility-coloured landmarks
        view = cv2.flip(frame, 1)
        sc = 540 / view.shape[0]
        view = cv2.resize(view, (int(view.shape[1] * sc), 540))
        vh, vw = view.shape[:2]
        if res:
            lms = res[0]
            px = [(int((1 - l.x) * vw), int(l.y * vh)) for l in lms]
            for a, b in CONNECTIONS:
                cv2.line(view, px[a], px[b], (150, 150, 150), 1)
            for i, (p, l) in enumerate(zip(px, lms)):
                cv2.circle(view, p, 5, vis_color(l.visibility, args.min_vis), -1)
                if i in KEY_LM and i != 0:
                    cv2.putText(view, f"{l.visibility:.2f}", (p[0] + 7, p[1] + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                                vis_color(l.visibility, args.min_vis), 1)
        left = np.zeros((H, vw, 3), np.uint8)
        left[:vh] = view
        cv2.putText(left, f"pose: {'found' if res else 'NOT FOUND'}   {fps:.0f} fps   inference {infer_ms:.0f} ms   model {args.model}",
                    (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0) if res else (0, 0, 255), 2)
        if rec is not None:
            length = args.still_seconds if rec_kind == "still" else args.move_seconds
            msg = "stand still, whole body in view" if rec_kind == "still" else "do a slow stretch of the form"
            cv2.putText(left, f"{rec_kind.upper()} TEST {length - (now - rec_start):.1f}s - {msg}",
                        (8, vh - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        for i, line in enumerate(report[:18]):
            cv2.putText(left, line, (8, vh + 22 + i * 17), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (230, 230, 230), 1)

        # ---- right: joint table + plot
        panel = np.zeros((H, PANEL_W, 3), np.uint8)
        cv2.putText(panel, "joint        raw   smooth   vis   state", (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
        for j, name in enumerate(JOINT_NAMES):
            y = 52 + j * 26
            col = vis_color(vis[j], args.min_vis) if not np.isnan(vis[j]) else (0, 0, 255)
            state = "ok" if st[j] == FRESH else "held" if st[j] == HELD else "LOST"
            f = lambda v: "  - " if np.isnan(v) else f"{v:4.0f}"
            mark = ">" if j == sel else " "
            cv2.putText(panel, f"{mark}{j + 1} {name:11s}{f(raw[j])}   {f(filt[j])}    {np.nan_to_num(vis[j]):.2f}   {state}",
                        (4, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1)
        draw_plot(panel, hist, sel, 10, 290, PANEL_W - 20, 150)
        cv2.putText(panel, f"{JOINT_NAMES[sel]}: red = raw, green = smoothed (last 6 s)", (10, 285),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1)
        cv2.putText(panel, "keys: 1-8 joint   t still   m movement   q quit", (10, 470), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (150, 150, 150), 1)
        cv2.imshow("pose debug", np.hstack([left, panel]))

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if ord("1") <= key <= ord("8"):
            sel = key - ord("1")
            hist.clear()
        if key in (ord("t"), ord("m")) and rec is None:
            rec_kind = "still" if key == ord("t") else "movement"
            rec = {k: [] for k in ("t", "detected", "vis", "angles", "lm_vis", "lm_y")}
            rec_start, report = now, []
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
