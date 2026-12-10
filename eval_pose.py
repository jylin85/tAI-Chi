"""
Offline evaluation of pose detection + matching, using the reference videos and the annotation workbook.

    python eval_pose.py extract                     # run the detector over every video once (cached in eval_cache/)
    python eval_pose.py report                      # leave-one-video-out accuracy with the current settings
    python eval_pose.py report --tol-scale 1.2 --smooth 0.5
    python eval_pose.py noise --a V1 --b reference/source.mp4   # same clip at two resolutions: angle disagreement

How `report` works (leave-one-video-out, LOVO): for each video H, a reference is merged from the OTHER videos
exactly as build_reference.py does it (same refdata.merge_keyframe, overrides and workbook settings). H is then
played through the scorer frame by frame with the live model, as if the instructor in H were the student.
Because H's instructor is doing the form correctly, a good detector + reference should:
  - match each keyframe H annotates, near the annotated time           -> "hit rate"
  - not match it far away from that time                               -> "false-match rate"
  - when the full coach (hold timers, sequential order) is run over H,
    advance through the routine roughly in step with H's annotations   -> "coach run"
This measures the whole pipeline (detection noise, model choice, tolerances, smoothing) on real footage, so any
change to it can be checked with numbers instead of by eye.
"""
import argparse
import os
import warnings
from collections import defaultdict

import cv2
import numpy as np

import refdata
from joints import JOINT_NAMES, LIVE_MIN_VIS

CACHE = "eval_cache"


# ------------------------------------------------------------------------------------------- extraction
def extract_video(path, model, fps, t_from, t_to):
    """Run the landmarker in VIDEO mode (as the live coach does) at ~fps over [t_from, t_to]."""
    from pose_common import create_landmarker, detect, joint_angles  # MediaPipe only needed here

    lm = create_landmarker(model, mode="video")
    cap = cv2.VideoCapture(path)
    vfps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    first = max(0, int(t_from * vfps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    times, angles, world, image, vis = [], [], [], [], []
    i, next_t = first, first / vfps
    while True:
        ok, frame = cap.read()
        if not ok or i / vfps > t_to:
            break
        if i / vfps >= next_t - 1e-6:          # time-based, so 15 fps and 30 fps videos both give ~fps samples
            t = i / vfps
            next_t += 1.0 / fps
            res = detect(lm, frame, int(t * 1000))
            times.append(t)
            if res:
                L, Wl = res
                angles.append(joint_angles(L, Wl))
                world.append([[p.x, p.y, p.z] for p in Wl])
                image.append([[p.x, p.y] for p in L])
                vis.append([p.visibility for p in L])
            else:
                angles.append(np.full(len(JOINT_NAMES), np.nan))
                world.append(np.full((33, 3), np.nan))
                image.append(np.full((33, 2), np.nan))
                vis.append(np.zeros(33))
        i += 1
    cap.release()
    lm.close()
    return {"t": np.array(times), "angles": np.array(angles), "world": np.array(world, np.float32),
            "image": np.array(image, np.float32), "vis": np.array(vis, np.float32)}


def cache_path(name, model, fps):
    return os.path.join(CACHE, f"{name}_{model}_{fps:g}fps.npz")


def load_track(name, model, fps):
    p = cache_path(name, model, fps)
    if not os.path.exists(p):
        raise SystemExit(f"{p} missing: run  python eval_pose.py extract --models {model} --fps {fps:g}")
    return dict(np.load(p))


def cmd_extract(args, data):
    os.makedirs(CACHE, exist_ok=True)
    for v in data["videos"]:
        if args.videos and v["video_id"] not in args.videos:
            continue
        ts = [refdata.parse_time(a["time"]) for a in data["annotations"] if a["video_id"] == v["video_id"]]
        if not ts:
            continue
        for model in args.models:
            p = cache_path(v["video_id"] + args.tag, model, args.fps)
            if os.path.exists(p) and not args.force:
                print(f"{p} exists (use --force to redo)")
                continue
            print(f"{v['video_id']} {model}: {min(ts) - 5:.0f}-{max(ts) + 5:.0f}s ...", flush=True)
            np.savez_compressed(p, **extract_video(refdata.video_file(v, args.video_dir), model, args.fps, max(0, min(ts) - 5), max(ts) + 5))


# ------------------------------------------------------------------------------------------- reference building
def smooth_angles(A, alpha):
    """Causal exponential smoothing (what a live coach can do). alpha = weight of the OLD value (0 = off).
    NaN frames don't reset the filter; a joint that reappears restarts from its new value."""
    if alpha <= 0:
        return A
    out = A.copy()
    prev = np.full(A.shape[1], np.nan)
    for i in range(len(A)):
        x = A[i]
        new = np.where(np.isnan(prev), x, np.where(np.isnan(x), np.nan, alpha * prev + (1 - alpha) * x))
        out[i] = new
        prev = np.where(np.isnan(x), prev, new)
    return out


def sample_at(track, t, window):
    sel = np.abs(track["t"] - t) <= window
    A = track["angles"][sel]
    if (~np.isnan(A).all(1)).sum() < 2:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(A, 0)


def build_kfs(data, tracks, exclude, cfg, window=0.3):
    """Same as build_reference.py's merge, from cached tracks, leaving out video `exclude`."""
    samples = defaultdict(list)
    vids = {v["video_id"]: v for v in data["videos"]}
    for a in data["annotations"]:
        if a["type"] != "keyframe" or a["video_id"] == exclude or a["video_id"] not in tracks:
            continue
        ang = sample_at(tracks[a["video_id"]], refdata.parse_time(a["time"]), window)
        if ang is None:
            continue
        if refdata.yes(vids[a["video_id"]]["swap_left_right"]):
            from joints import mirror_vector
            ang = mirror_vector(ang)
        samples[a["keyframe_id"]].append({"video": a["video_id"], "angles": ang,
                                          "quality": (a.get("quality") or "good").lower()})
    ov = defaultdict(list)
    for o in data["overrides"]:
        ov[o["keyframe_id"]].append(o)
    kfs = []
    for row in data["keyframes"]:
        kid = row["keyframe_id"]
        tgt, tol, w, _, _ = refdata.merge_keyframe(row, samples[kid], ov[kid], cfg)
        kfs.append({"id": kid, "target": tgt, "tol": tol, "weight": w,
                    "hold_s": cfg.pass_s if row.get("hold_type") == "pass" else cfg.hold_s})
    return kfs


# ------------------------------------------------------------------------------------------- evaluation
def run_coach(t, M, kfs, hold_scale=1.0, give_up_s=20.0, dwell_s=0.0):
    """Sequential coach over a match matrix M[frame, kf]. Keyframes with no target are skipped. A pose not
    matched within give_up_s is skipped (like a student pressing Skip), so one miss doesn't end the run.
    After a pose is passed, the next one cannot start its hold for dwell_s seconds, or until the pose just
    passed stops matching (as the app's coach does)."""
    idx, hold_start, entered = 0, None, t[0]
    log = []  # (kf index, 'matched'/'skipped', time)
    n = len(kfs)
    while idx < n and np.isnan(kfs[idx]["target"]).all():
        log.append((idx, "no_target", t[0])); idx += 1
    for f in range(len(t)):
        if idx >= n:
            break
        ready = t[f] - entered >= dwell_s or idx == 0 or not M[f, idx - 1]   # waited, or left the pose passed
        if M[f, idx] and ready:
            hold_start = t[f] if hold_start is None else hold_start
            if t[f] - hold_start >= kfs[idx]["hold_s"] * hold_scale:
                log.append((idx, "matched", t[f])); idx += 1; hold_start, entered = None, t[f]
        else:
            hold_start = None
            if t[f] - entered > give_up_s:
                log.append((idx, "skipped", t[f])); idx += 1; entered = t[f]
        while idx < n and np.isnan(kfs[idx]["target"]).all():
            log.append((idx, "no_target", t[f])); idx += 1
    return log


def closer_to_next(A, prev, nxt, k=1.0):
    """Per frame: True if the student is nearer the next keyframe than the one just passed, judged only on
    joints where the two targets differ by more than the next keyframe's tolerance (the majority of those that
    are seen must be closer to the next target). All True when no joint tells the two poses apart."""
    t0, t1, tol = prev["target"], nxt["target"], nxt["tol"]
    with np.errstate(invalid="ignore"):
        dist = (nxt["weight"] > 0) & (np.abs(t1 - t0) > k * tol)
    if not dist.any():
        return np.ones(len(A), bool)
    a = A[:, dist]
    with np.errstate(invalid="ignore"):
        closer = np.abs(a - t1[dist]) < np.abs(a - t0[dist])
    seen = ~np.isnan(a)
    n_seen = seen.sum(1)
    return (n_seen > 0) & (2 * (closer & seen).sum(1) > n_seen)


def score_frames(A, kf, lenient=1.5, tol_scale=1.0, rule="worst", cap=2.0):
    """matching.score_pose for many frames at once: A is (frames, joints). Returns (score, matched) arrays.
    Kept identical to score_pose (checked in tests/test_eval_pose.py)."""
    tgt, tol, w = kf["target"], kf["tol"] * tol_scale, kf["weight"]
    judged = (w > 0) & ~np.isnan(tgt) & ~np.isnan(tol)
    seen = judged & ~np.isnan(A)
    unseen = (judged & (w >= 1) & np.isnan(A)).any(1)
    limit = np.where(w >= 1, 1.0, lenient)
    with np.errstate(invalid="ignore"):
        ze = np.abs(A - tgt) / tol / limit
        pts = np.where(ze <= 1, 100 - 30 * ze, np.clip(70 * (3 - ze) / 2, 0, 70))
    bad = (seen & (ze > 1)).any(1)
    score = np.where(seen, pts, np.inf).min(1)
    score[~seen.any(1)] = 0.0
    need = min(3, int(judged.sum()))
    matched = (need > 0) & (seen.sum(1) >= need) & ~unseen
    if rule == "worst":      # current coach: every judged joint inside its range
        matched &= ~bad
    else:                    # experimental: average joint inside its range, no joint beyond `cap` x its range
        with np.errstate(invalid="ignore"):
            zs = np.where(seen, ze, np.nan)
            mean_z = np.nanmean(zs, 1)
            matched &= (mean_z <= 1) & ~(np.where(seen, ze, 0) > cap).any(1)
    return score, matched


def evaluate(data, tracks, live, args, cfg, verbose=True):
    totals = defaultdict(float)
    rows = []
    for H, track in live.items():
        kfs = build_kfs(data, tracks, H, cfg)
        idx_of = {k["id"]: i for i, k in enumerate(kfs)}
        t = track["t"]
        A = smooth_angles(track["angles"], args.smooth)
        S = np.zeros((len(t), len(kfs)))
        M = np.zeros((len(t), len(kfs)), bool)
        for i, k in enumerate(kfs):
            if np.isnan(k["target"]).all():
                continue
            S[:, i], M[:, i] = score_frames(A, k, tol_scale=args.tol_scale, rule=args.rule, cap=args.cap)
        if args.gate:  # the coach only: annotation hits and false matches stay ungated
            Mc = M.copy()
            for i in range(1, len(kfs)):
                Mc[:, i] &= closer_to_next(A, kfs[i - 1], kfs[i], args.gate_k)
        else:
            Mc = M
        ann = sorted((refdata.parse_time(a["time"]), a["keyframe_id"]) for a in data["annotations"]
                     if a["video_id"] == H and a["type"] == "keyframe" and (a.get("quality") or "").lower() != "poor")
        hits = n_ann = fm_frames = far_frames = 0
        misses = []
        for ta, kid in ann:
            i = idx_of[kid]
            if np.isnan(kfs[i]["target"]).all():
                continue  # no other video measured it; nothing to test against
            near = np.abs(t - ta) <= args.window
            far = np.abs(t - ta) > 4.0
            n_ann += 1
            hit = M[near, i].any()
            hits += hit
            if not hit:
                misses.append(f"{kid}@{ta:.0f}s best {S[near, i].max():.0f}")
            # false matches: this keyframe matched >4 s from where H performs it (excluding other annotated
            # occurrences of the same keyframe, e.g. repeated moves)
            others = [tb for tb, kb in ann if kb == kid]
            far &= np.all([np.abs(t - tb) > 4.0 for tb in others], 0)
            fm_frames += M[far, i].sum()
            far_frames += far.sum()
        log = run_coach(t, Mc, kfs, args.hold_scale, dwell_s=args.dwell)
        matched = [(i, tm) for i, how, tm in log if how == "matched"]
        ann_t = {kid: ta for ta, kid in ann}
        early = [kfs[i]["id"] for i, tm in matched if kfs[i]["id"] in ann_t and tm < ann_t[kfs[i]["id"]] - 4]
        n_judged = sum(not np.isnan(k["target"]).all() for k in kfs)
        rec = {"video": H, "hit": hits / max(1, n_ann), "n_ann": n_ann, "fm": fm_frames / max(1, far_frames),
               "coach_matched": len(matched), "coach_total": n_judged, "coach_early": len(early)}
        rows.append(rec)
        for k in ("hit", "fm"):
            totals[k] += rec[k] / len(live)
        if verbose:
            print(f"{H}: hit {hits}/{n_ann} ({rec['hit']:.0%})  false-match {rec['fm']:.1%}  "
                  f"coach matched {len(matched)}/{n_judged} poses ({len(early)} >4s early)")
            if args.show_misses and misses:
                print("     misses:", ", ".join(misses))
            if args.show_misses:
                print("     coach:", " ".join(f"{kfs[i]['id']}@{tm:.0f}" if how == "matched" else f"({kfs[i]['id']} {how})"
                                           for i, how, tm in log))
            if args.show_misses and early:
                print("     passed >4s early:", ", ".join(early))
    if verbose:
        print(f"MEAN: hit {totals['hit']:.0%}  false-match {totals['fm']:.1%}  "
              f"(model={args.model} tol_scale={args.tol_scale} smooth={args.smooth})")
    return rows, totals


def recompute_angles(track, min_vis):
    """Joint angles from the cached world landmarks with a different visibility gate (same maths as
    pose_common.joint_angles)."""
    from joints import JOINTS
    W, V = track["world"].astype(float), track["vis"]
    out = np.full((len(W), len(JOINTS)), np.nan)
    for k, (a, b, c) in enumerate(JOINTS.values()):
        ba, bc = W[:, a] - W[:, b], W[:, c] - W[:, b]
        cos = (ba * bc).sum(1) / (np.linalg.norm(ba, axis=1) * np.linalg.norm(bc, axis=1) + 1e-9)
        ang = np.degrees(np.arccos(np.clip(cos, -1, 1)))
        ok = np.minimum(np.minimum(V[:, a], V[:, b]), V[:, c]) >= min_vis
        out[:, k] = np.where(ok, ang, np.nan)
    return {**track, "angles": out}


def cmd_report(args, data):
    cfg = refdata.MergeConfig(base_tol=args.base_tol)
    vids = [v["video_id"] for v in data["videos"]]
    # reference angles come from the accurate model, as build_reference.py does; the student side uses --model
    def tagged(v, model):  # e.g. V1_hd if it was extracted, else V1
        return v + args.tag if os.path.exists(cache_path(v + args.tag, model, args.fps)) else v
    tracks = {v: load_track(tagged(v, args.ref_model), args.ref_model, args.fps) for v in vids}
    live = {v: load_track(tagged(v, args.model), args.model, args.fps) for v in (args.videos or vids)}
    if args.min_vis is not None:   # student side only; the reference keeps build_reference.py's 0.5
        live = {v: recompute_angles(tr, args.min_vis) for v, tr in live.items()}
    evaluate(data, tracks, live, args, cfg)


def cmd_noise(args, data):
    """Angle disagreement between two runs over the same footage (e.g. 144p vs 480p, lite vs full)."""
    def track(spec, model):
        if os.path.exists(spec):
            p = cache_path(os.path.splitext(os.path.basename(spec))[0], model, args.fps)
            if not os.path.exists(p):
                os.makedirs(CACHE, exist_ok=True)
                np.savez_compressed(p, **extract_video(spec, model, args.fps, 0, 1e9))
            return dict(np.load(p))
        return load_track(spec, model, args.fps)
    a, b = track(args.a, args.model_a), track(args.b, args.model_b)
    n = min(len(a["t"]), len(b["t"]))
    tb_idx = np.searchsorted(b["t"], a["t"][:n]).clip(0, len(b["t"]) - 1)
    d = np.abs(a["angles"][:n] - b["angles"][tb_idx])
    print(f"{args.a} ({args.model_a}) vs {args.b} ({args.model_b}), {n} frames")
    print("joint        median  p90   (abs deg difference)   seen in both")
    for j, name in enumerate(JOINT_NAMES):
        x = d[:, j][~np.isnan(d[:, j])]
        if len(x):
            print(f"{name:12s} {np.median(x):6.1f} {np.percentile(x, 90):5.1f}   {len(x) / n:5.0%}")
    for label, tr in ((f"{args.a} ({args.model_a})", a), (f"{args.b} ({args.model_b})", b)):
        # frame-to-frame jitter: an instructor moves slowly, so large jumps between frames 0.1 s apart are noise
        dd = np.abs(np.diff(tr["angles"], axis=0))
        print(f"jitter {label}: median frame-to-frame change {np.nanmedian(dd):.1f} deg, p90 {np.nanpercentile(dd, 90):.1f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workbook", default="tai_chi_annotations.xlsx")
    ap.add_argument("--fps", type=float, default=10)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--models", nargs="+", default=["lite", "full"])
    e.add_argument("--force", action="store_true")
    e.add_argument("--videos", nargs="*", help="only these video_ids (default all)")
    e.add_argument("--video-dir", default=None, help="use <dir>/<video_id>.mp4 when present (as build_reference.py)")
    e.add_argument("--tag", default="", help="suffix for the cache names, e.g. _hd")
    r = sub.add_parser("report")
    r.add_argument("--model", default="lite", help="model on the student side (the app uses lite)")
    r.add_argument("--ref-model", default="full", help="model used to measure the reference")
    r.add_argument("--videos", nargs="*", help="held-out videos to test (default all)")
    r.add_argument("--tag", default="", help="use caches extracted with this --tag where they exist (e.g. _hd)")
    r.add_argument("--tol-scale", type=float, default=1.0)
    r.add_argument("--hold-scale", type=float, default=1.0)
    r.add_argument("--base-tol", type=float, default=12.0)
    r.add_argument("--smooth", type=float, default=0.0, help="EMA weight of the previous value, 0-0.9")
    r.add_argument("--window", type=float, default=1.5, help="seconds either side of an annotation that count as a hit")
    r.add_argument("--show-misses", action="store_true")
    r.add_argument("--dwell", type=float, default=0.0, help="seconds after a pass before the next pose can start its hold")
    r.add_argument("--gate-k", type=float, default=1.0, help="--gate: joints differing by more than k x tolerance decide")
    r.add_argument("--gate", action="store_true",
                   help="coach only counts the next pose once the student is closer to it than to the one just passed")
    r.add_argument("--min-vis", type=float, default=LIVE_MIN_VIS,
                   help="visibility cut-off on the student side (default: the live coach's, joints.LIVE_MIN_VIS)")
    r.add_argument("--rule", default="worst", choices=["worst", "mean"], help="match rule (worst = current coach)")
    r.add_argument("--cap", type=float, default=2.0, help="--rule mean: no joint may exceed cap x its tolerance")
    n = sub.add_parser("noise")
    n.add_argument("--a", required=True)
    n.add_argument("--b", required=True)
    n.add_argument("--model-a", default="full")
    n.add_argument("--model-b", default="full")
    args = ap.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # openpyxl data-validation warning
        data = refdata.load(args.workbook)
    # Skip rows for keyframes no longer in the keyframes sheet, as build_reference.py does.
    kf_ids = {k["keyframe_id"] for k in data["keyframes"]}
    data["annotations"] = [a for a in data["annotations"] if a["type"] != "keyframe" or a["keyframe_id"] in kf_ids]
    data["overrides"] = [o for o in data["overrides"] if o["keyframe_id"] in kf_ids]
    {"extract": cmd_extract, "report": cmd_report, "noise": cmd_noise}[args.cmd](args, data)


if __name__ == "__main__":
    main()
