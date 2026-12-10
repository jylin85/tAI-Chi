"""
Tai Chi coach v2: walks the student through every keyframe, shows the expert's guidance,
and gives corrective cues (expert-written where available).

Usage:
    python coach_v2.py                         # uses reference_v2/reference.json
    python coach_v2.py --tol-scale 1.3         # more forgiving (beginners)
    python coach_v2.py --model heavy           # most accurate (needs a faster machine)

Keys (click the video window first):  n skip pose   p previous pose   r restart   f framing check   s skip setup   q quit

Robustness (see tracking.py): joint angles are smoothed over time, brief dropouts are bridged with the last
good value, and a joint that stays hidden for more than --lost-grace seconds is left out of the check
(with a note) instead of blocking you.
"""
import argparse
import csv
import os
import time
from collections import Counter
from datetime import datetime

import cv2
import numpy as np

from joints import JOINT_NAMES
from matching import label, load_reference, score_pose, select_cues
from pose_common import create_landmarker, detect, draw_skeleton, joint_angles
from tracking import LOST, JointTracker
from ui import GREEN, ORANGE, RED, WHITE, Renderer


def framing_status(res):
    """Setup-phase check. Returns (ok, message). y is 0 at the top edge of the frame and 1 at the bottom edge."""
    if res is None:
        return False, "Step into view so the camera can see you"
    lm = res[0]
    ankle_y = max(lm[27].y, lm[28].y)
    ankle_v = min(lm[27].visibility, lm[28].visibility)
    nose_y = lm[0].y
    xs = [lm[i].x for i in (11, 12, 15, 16, 23, 24, 27, 28)]
    if ankle_y > 0.92 or ankle_v < 0.5:
        return False, "Step back: your feet are at or below the bottom of the frame (or hard to see)"
    if nose_y < 0.06:
        return False, "Step back: your head is cut off at the top of the frame"
    if min(xs) < 0.02 or max(xs) > 0.98:
        return False, "Move toward the middle of the frame"
    if ankle_y - nose_y < 0.45:
        return False, "Step a little closer so you fill more of the frame"
    return True, "Good framing - hold still..."


def load_thumb(kf):
    if not kf["thumb_path"]:
        return None
    img = cv2.imread(kf["thumb_path"])
    # The student's view is a mirror. A front-facing instructor image is flipped to match it.
    return cv2.flip(img, 1) if (img is not None and kf.get("thumbnail_flip")) else img


def write_log(kfs, status, best, seconds, problems, directory="sessions"):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, datetime.now().strftime("session_%Y%m%d_%H%M%S.csv"))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["keyframe_id", "status", "best_score", "seconds_on_pose", "most_common_problem"])
        for i, kf in enumerate(kfs):
            top = problems[i].most_common(1)
            w.writerow([kf["id"], status[i], f"{best[i]:.0f}", f"{seconds[i]:.1f}", top[0][0] if top else ""])
    print(f"Session saved to {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="reference_v2/reference.json")
    ap.add_argument("--tol-scale", type=float, default=1.0, help=">1 is more forgiving, <1 stricter")
    ap.add_argument("--hold-scale", type=float, default=1.0)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--width", type=int, default=1280, help="camera width (0 = leave at camera default)")
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--font", default=None, help="path to a .ttf/.ttc font (for non-Latin text)")
    ap.add_argument("--model", default="full", choices=["lite", "full", "heavy"])
    ap.add_argument("--conf", type=float, default=0.5, help="MediaPipe detection/presence/tracking confidence")
    ap.add_argument("--min-vis", type=float, default=0.3,
                    help="a joint needs all 3 landmarks above this visibility (was 0.5; lower = fewer dropouts)")
    ap.add_argument("--smooth", type=float, default=1.0,
                    help="smoothing cutoff in Hz: lower = smoother but laggier (0.5 very smooth, 2.5 light)")
    ap.add_argument("--no-smooth", action="store_true", help="disable smoothing (keeps dropout/spike handling)")
    ap.add_argument("--hold-lost", type=float, default=0.7, help="seconds to keep a vanished joint's last value")
    ap.add_argument("--lost-grace", type=float, default=1.5,
                    help="after a joint is hidden this long it stops blocking the match")
    ap.add_argument("--skip-setup", action="store_true", help="skip the framing check at the start")
    ap.add_argument("--setup-timeout", type=float, default=25.0,
                    help="seconds before the framing check gives up and lets you continue")
    ap.add_argument("--feet-vis", type=float, default=0.5,
                    help="show a 'move back / lower the camera' hint when ankle visibility stays below this")
    ap.add_argument("--dropout", type=float, default=0.25,
                    help="seconds of bad frames tolerated before the hold timer resets")
    ap.add_argument("--next-delay", type=float, default=1.5,
                    help="seconds after a pose is passed before the next one can start its hold, ended early once "
                         "you leave the pose just passed (stops rushing through poses that look alike)")
    args = ap.parse_args()

    ref = load_reference(args.ref)
    kfs = ref["keyframes"]
    n = len(kfs)
    n_moves = len({k["movement_no"] for k in kfs})
    thumbs = [load_thumb(k) for k in kfs]
    renderer = Renderer(args.font)
    landmarker = create_landmarker(args.model, conf=args.conf)
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise RuntimeError("Could not open webcam")
    if args.width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    print(f"Camera {int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}, "
          f"model={args.model}, min_vis={args.min_vis}")

    def make_tracker():
        return JointTracker(len(JOINT_NAMES), min_cutoff=1e6 if args.no_smooth else args.smooth,
                            beta=0.0 if args.no_smooth else 0.03, hold_s=args.hold_lost)

    tracker = make_tracker()

    def reset():
        return {"idx": 0, "hold": None, "last_match": 0.0, "banner": None, "banner_until": 0.0, "ready_at": 0.0,
                "entered": time.time(), "status": ["not_reached"] * n, "best": [0.0] * n, "secs": [0.0] * n,
                "problems": [Counter() for _ in range(n)]}

    S = reset()
    t0 = time.time()
    fps, last_t = 0.0, t0
    ankle_ema = 1.0          # running average of the ankle landmarks' visibility (in-session framing hint)
    low_feet = False
    setup, setup_start, setup_ok_since, setup_last_ok = not args.skip_setup, t0, None, 0.0

    def advance(to, how):
        i = S["idx"]
        S["status"][i] = how
        S["secs"][i] += time.time() - S["entered"]
        S["idx"], S["hold"], S["entered"] = to, None, time.time()
        S["ready_at"] = time.time() + args.next_delay if how == "matched" else 0.0
        if how == "matched" and to < n:
            nxt = kfs[to]
            S["banner"] = f"Matched!  Next: {nxt['movement_name']} {nxt['sub_name']}".strip()
            S["banner_until"] = time.time() + 3.0
        elif to >= n:
            S["banner"], S["banner_until"] = "Sequence complete - well done!", time.time() + 4.0

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        now = time.time()
        fps = 0.9 * fps + 0.1 / max(now - last_t, 1e-3)
        last_t = now
        res = detect(landmarker, frame, int((now - t0) * 1000))  # unflipped frame: true left/right
        view = cv2.flip(frame, 1)                                   # mirror view for the student

        if res is not None:
            a_vis = 0.5 * (res[0][27].visibility + res[0][28].visibility)
            ankle_ema = 0.9 * ankle_ema + 0.1 * a_vis
            low_feet = ankle_ema < args.feet_vis or max(res[0][27].y, res[0][28].y) > 0.94

        # ---- memory layer: smooth, bridge dropouts, reject spikes
        raw = np.full(len(JOINT_NAMES), np.nan) if res is None else joint_angles(*res, min_vis=args.min_vis)
        live, jstate = tracker.update(raw, now)
        skip = tracker.lost_for(now) > args.lost_grace          # hidden too long: stop requiring it
        present = bool((jstate < LOST).any())

        idx = S["idx"]
        done = idx >= n
        kf = kfs[min(idx, n - 1)]
        status, color, cues, frac = "", WHITE, [], None

        if setup:
            ok_f, msg = framing_status(res)
            box_color = (0, 220, 0) if ok_f else (0, 165, 255)
            if res is not None:
                draw_skeleton(view, res[0], flip_x=True, color=box_color)
            vh_, vw_ = view.shape[:2]
            cv2.rectangle(view, (int(0.02 * vw_), int(0.06 * vh_)), (int(0.98 * vw_), int(0.92 * vh_)), box_color, 2)
            if ok_f:
                setup_ok_since = setup_ok_since or now
                setup_last_ok = now
            elif setup_ok_since is not None and now - setup_last_ok > 0.3:
                setup_ok_since = None                              # tolerate a brief glitch, not a real miss
            if setup_ok_since is not None:
                frac = min(1.0, (now - setup_ok_since) / 1.5)
                status, color = "Good framing - hold still...", GREEN
                if frac >= 1.0:
                    setup = False
                    S["entered"] = now
                    S["banner"], S["banner_until"] = "Framing looks good - starting at pose 1", now + 2.5
            else:
                status, color = msg, ORANGE
            if setup and now - setup_start > args.setup_timeout:
                setup = False
                S["entered"] = now
                S["banner"], S["banner_until"] = "Continuing without ideal framing (press f to check again)", now + 3.0
        elif done:
            avg = np.mean([b for b, st in zip(S["best"], S["status"]) if st == "matched"] or [0])
            status, color = f"Complete. Average match on matched poses: {avg:.0f}%.  Press r to restart.", GREEN
        elif not present:
            status, color = "Step into view so your whole body is visible", RED
            S["hold"] = None
        else:
            sc = score_pose(live, kf, tol_scale=args.tol_scale, skip=skip)
            if now < S["ready_at"] and idx > 0 and not score_pose(live, kfs[idx - 1], tol_scale=args.tol_scale, skip=skip)["matched"]:
                S["ready_at"] = now                                # left the pose just passed: no need to wait
            S["best"][idx] = max(S["best"][idx], sc["score"])
            if res is not None:
                draw_skeleton(view, res[0], flip_x=True, color=(0, 220, 0) if sc["matched"] else (0, 165, 255))

            if sc["matched"] and now >= S["ready_at"]:
                S["last_match"] = now
                S["hold"] = S["hold"] or now
            elif S["hold"] is not None and now - S["last_match"] > args.dropout:
                S["hold"] = None                                   # tolerate brief glitches, not real misses

            if S["hold"] is not None:
                frac = min(1.0, (now - S["hold"]) / (kf["hold_s"] * args.hold_scale))
                status, color = f"Match {sc['score']:.0f}% - hold it...", GREEN
                if frac >= 1.0:
                    advance(idx + 1, "matched")
            elif len(sc["unseen"]):
                names = ", ".join(label(JOINT_NAMES[j]) for j in sc["unseen"][:2])
                status, color = f"Can't see your {names} right now - keep moving, or turn slightly toward the camera", ORANGE
            else:
                status, color = f"Match {sc['score']:.0f}%", ORANGE
                cues = select_cues(kf, live, sc)
                for j in sc["bad"]:
                    S["problems"][idx][JOINT_NAMES[j]] += 1

            if low_feet and S["hold"] is None:
                cues.insert(0, ("Your feet look cut off or hard to see: step back or lower the camera so "
                                "you're in frame from head to toe", False))
            hidden = [JOINT_NAMES[j] for j in np.flatnonzero(skip) if kf["weight"][j] > 0 and not np.isnan(kf["target"][j])]
            if hidden and S["hold"] is None:
                cues.append((f"Hidden from the camera, not checked: {', '.join(label(h) for h in hidden[:3])}", False))
            cues = cues[:3]

        progress = ["done" if st == "matched" else "skipped" if st == "skipped" else "pending" for st in S["status"]]
        if not done:
            progress[idx] = "current"
        frame_out = renderer.render(view, {
            "title": ("Get ready: check your framing" if setup
                      else f"Movement {kf['movement_no']} of {n_moves}: {kf['movement_name']}"),
            "step_text": "Setup (s = skip)" if setup else f"Pose {min(idx + 1, n)} / {n}",
            "thumb": thumbs[min(idx, n - 1)], "pose_name": f"{kf['movement_name']} {kf['sub_name']}".strip(),
            "instruction": kf["instruction"], "key_points": kf["key_points"], "mistakes": kf["mistakes"],
            "status": status, "status_color": color, "matched_frac": frac, "cues": cues,
            "banner": S["banner"] if now < S["banner_until"] else None, "progress": progress,
            "footer": f"n skip   p previous   r restart   f framing check   q quit        {fps:.0f} fps  model: {args.model}",
        })
        cv2.imshow("Tai Chi coach", frame_out)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        elif key == ord("r"):
            if any(st != "not_reached" for st in S["status"]):
                write_log(kfs, S["status"], S["best"], S["secs"], S["problems"])
            S = reset()
            tracker = make_tracker()
        elif key == ord("s") and setup:
            setup = False
        elif key == ord("f"):
            setup, setup_start, setup_ok_since = True, now, None
        elif key == ord("n") and not done and not setup:
            advance(idx + 1, "skipped")
        elif key == ord("p") and idx > 0:
            S["idx"], S["hold"], S["entered"], S["ready_at"] = idx - 1, None, now, 0.0

    if any(st != "not_reached" for st in S["status"]):
        write_log(kfs, S["status"], S["best"], S["secs"], S["problems"])
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
