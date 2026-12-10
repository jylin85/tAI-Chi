package com.example.poseengine

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.roundToInt

/*
 * Port of coach v2 (matching.py, tracking.py, joints.problem_key, and the main loop of coach_v2.py).
 * Pure Kotlin (no Android types) so it can be unit-tested on the JVM.
 *
 * Each keyframe has its own target angle, tolerance and weight per joint:
 *   weight 1   -> critical joint, must be within its tolerance
 *   weight 0.5 -> secondary joint, gets `lenient` (1.5x) the tolerance
 *   weight 0   -> ignored
 * The score is the WORST joint's points (100 at the target, 70 at the edge of the allowed range, 0 at 3x),
 * so score >= 70 exactly when the pose matches.
 *
 * WHAT'S NEW in this version (all of it defaults to the forgiving side, so nothing gets stricter):
 *   - JointTracker: a joint that briefly disappears keeps its last value for [holdLostS] seconds, and one-frame
 *     glitches (>45 deg in a frame) are ignored. Optional One Euro smoothing ([smoothingHz], OFF by default).
 *   - A joint that stays hidden longer than [lostGraceS] stops blocking the match (at least 3 other joints must
 *     still be checked). It is reported in V2State.hidden so the UI can say so.
 *   - The hold timer survives up to [dropoutS] of bad frames instead of resetting on the first one.
 *   - tolScale / holdScale / lenient are now live-adjustable properties (e.g. from a settings slider).
 *   - Optional UI-layer helpers at the bottom (framing check, feet monitor). They are NOT used by the coach.
 *
 * HOW TO TUNE TOLERANCE (loosest -> strictest). Per-joint allowed error = keyframe.tol[j] * tolScale
 * (x [lenient] for weight-0.5 joints). A pose passes when every critical joint is inside that window.
 *   tolScale   1.0 -> 0.8 -> 0.6      global; the quickest dial (0.8 = 20% tighter)
 *   lenient    1.5 -> 1.25 -> 1.0     how forgiving the secondary (weight 0.5) joints are
 *   holdScale  1.0 -> 1.5 -> 2.0      how long the pose must be held (multiplies each keyframe's holdS)
 *   dropoutS   0.25 -> 0.0            how long a bad moment is forgiven while holding
 *   lostGraceS 1.5 -> large           how long a hidden joint is waited for before it is skipped
 * Per-pose tolerances come from reference.json (build_reference.py: --base-tol, tolerance_scale column,
 * critical_joints column, 'overrides' sheet); see the notes that came with this file.
 */

/** One keyframe of reference_v2/reference.json (made by build_reference.py). Arrays are in [JOINT_NAMES] order. */
internal class V2Keyframe(
    val id: String,
    val movementNo: Int,
    val movementName: String,
    val subName: String,
    val holdS: Double,
    val instruction: String,
    val keyPoints: String,
    val mistakes: String,
    val target: DoubleArray,
    val tol: DoubleArray,
    val weight: DoubleArray,
    /** Expert-written cues keyed by (joint name, problem key), e.g. ("L_knee", "too_straight"); "any" matches every problem. */
    val cues: Map<Pair<String, String>, String> = emptyMap(),
    val thumbnail: String? = null,
    val thumbnailFlip: Boolean = false,
) {
    val poseName: String get() = "$movementName $subName".trim()
}

internal class PoseScore(
    val z: DoubleArray,          // |live - target| / tolerance, NaN where not judged or not seen
    val bad: List<Int>,          // seen joints outside their allowed range, ascending index
    val unseen: List<Int>,       // critical joints that are not visible
    val score: Double,           // 0..100
    val matched: Boolean,
)

/** Problem key used by the expert cue table. [diff] = live angle - target angle. */
internal fun problemKey(joint: String, diff: Double): String =
    if (joint.endsWith("shoulder")) (if (diff > 0) "arm_too_high" else "arm_too_low")
    else (if (diff > 0) "too_straight" else "too_bent")

/** "left knee", "right shoulder" ... */
internal fun jointLabel(joint: String): String =
    (if (joint.startsWith("L_")) "left " else "right ") + joint.substring(2)

/** Fallback correction when the expert wrote none for this joint. [diff] = live - target. */
internal fun autoCue(joint: String, diff: Double): String {
    val side = if (joint.startsWith("L_")) "left" else "right"
    val part = joint.substring(2)
    val off = abs(diff).roundToInt()
    return if (part == "shoulder") "${if (diff > 0) "Lower" else "Raise"} your $side arm ($off° off)"
    else "${if (diff > 0) "Bend" else "Straighten"} your $side $part more ($off° off)"
}

/**
 * @param skip joints the camera has not seen for a while. They are left out of the verdict so a hidden joint can
 *   never block progress, but the "at least 3 joints checked" rule still counts every judged joint of the keyframe.
 */
internal fun scorePose(
    live: DoubleArray,
    kf: V2Keyframe,
    lenient: Double = 1.5,
    tolScale: Double = 1.0,
    skip: BooleanArray? = null,
): PoseScore {
    val n = kf.target.size
    val z = DoubleArray(n) { Double.NaN }
    val bad = ArrayList<Int>()
    val unseen = ArrayList<Int>()
    var judgedAll = 0
    var seen = 0
    var minPts = Double.POSITIVE_INFINITY
    for (j in 0 until n) {
        val w = kf.weight[j]
        val tgt = kf.target[j]
        val tol = kf.tol[j] * tolScale
        if (w <= 0 || tgt.isNaN() || tol.isNaN()) continue
        judgedAll++
        if (skip != null && skip[j]) continue
        if (live[j].isNaN()) {
            if (w >= 1) unseen += j
            continue
        }
        seen++
        z[j] = abs(live[j] - tgt) / tol
        val limit = if (w >= 1) 1.0 else lenient
        if (z[j] > limit) bad += j
        val ze = z[j] / limit
        val pts = if (ze <= 1) 100 - 30 * ze else (70 * (3 - ze) / 2).coerceIn(0.0, 70.0)
        if (pts < minPts) minPts = pts
    }
    val score = if (seen > 0) minPts else 0.0
    val need = minOf(3, judgedAll)
    val matched = need > 0 && seen >= need && bad.isEmpty() && unseen.isEmpty()
    return PoseScore(z, bad, unseen, score, matched)
}

/** A correction to show, and whether the expert wrote it (true) or it was generated (false). */
internal data class Cue(val text: String, val expert: Boolean)

/** For each out-of-range joint, critical and worst first: expert cue for (joint, problem) -> (joint, "any") -> auto cue. */
internal fun selectCues(kf: V2Keyframe, live: DoubleArray, res: PoseScore, maxCues: Int = 2): List<Cue> =
    res.bad.sortedWith(compareBy<Int>({ -kf.weight[it] }, { -res.z[it] }))
        .take(maxCues)
        .map { j ->
            val name = JOINT_NAMES[j]
            val diff = live[j] - kf.target[j]
            val msg = kf.cues[name to problemKey(name, diff)] ?: kf.cues[name to "any"]
            if (msg != null) Cue(msg, true) else Cue(autoCue(name, diff), false)
        }

/**
 * Temporal memory for joint angles (port of tracking.py). MediaPipe estimates every frame fresh, so a joint can
 * flicker out of "visible" and its angle can jitter. This sits on top and adds:
 *   - DROPOUT: if a joint's raw value is NaN, keep reporting its last value for [holdS] seconds, then declare it lost.
 *   - SPIKES:  a jump bigger than [maxJump] degrees (+ [maxRate] deg/s for each second since the last good sample, so
 *     real movement during a short dropout is not mistaken for a glitch) is ignored unless it persists for [jumpFrames] frames.
 *   - SMOOTHING (One Euro filter): heavy while the angle is still, light while it moves. Pass
 *     minCutoff = Double.POSITIVE_INFINITY (and beta = 0) for no smoothing at all.
 * It filters the absolute estimate; it never integrates frame-to-frame changes (that would accumulate error).
 */
internal class JointTracker(
    private val n: Int,
    private val minCutoff: Double = 1.0,
    private val beta: Double = 0.03,
    private val dCutoff: Double = 1.0,
    private val holdS: Double = 0.7,
    private val maxJump: Double = 45.0,
    private val jumpFrames: Int = 4,
    private val maxRate: Double = 150.0,
) {
    companion object {
        const val FRESH = 0
        const val HELD = 1
        const val LOST = 2
        private fun alpha(cutoff: Double, dt: Double): Double = 1.0 / (1.0 + (1.0 / (2 * PI * cutoff)) / dt)
    }

    private val est = DoubleArray(n)
    private val dx = DoubleArray(n)
    private val lastGood = DoubleArray(n)
    private val jumps = IntArray(n)

    /** FRESH / HELD / LOST per joint after the latest [update]. */
    val state = IntArray(n)

    init { reset() }

    fun reset() {
        est.fill(Double.NaN); dx.fill(0.0); lastGood.fill(Double.NEGATIVE_INFINITY); jumps.fill(0); state.fill(LOST)
    }

    /** [raw]: angles (NaN = not measurable this frame); [t]: seconds, monotonic. Returns smoothed angles (NaN where LOST). */
    fun update(raw: DoubleArray, t: Double): DoubleArray {
        for (j in 0 until n) {
            val v = raw[j]
            val age = t - lastGood[j]
            state[j] = LOST
            if (!v.isNaN()) {
                if (est[j].isNaN() || age > holdS) {                      // (re)start after a gap
                    est[j] = v; dx[j] = 0.0; lastGood[j] = t; jumps[j] = 0; state[j] = FRESH
                } else if (abs(v - est[j]) > maxJump + maxRate * age) {   // spike, or a genuine jump?
                    jumps[j]++
                    if (jumps[j] >= jumpFrames) {
                        est[j] = v; dx[j] = 0.0; lastGood[j] = t; jumps[j] = 0; state[j] = FRESH
                    } else state[j] = HELD
                } else {
                    jumps[j] = 0
                    val dt = maxOf(t - lastGood[j], 1e-3)
                    val rate = (v - est[j]) / dt
                    val aD = alpha(dCutoff, dt)
                    dx[j] = aD * rate + (1 - aD) * dx[j]
                    val a = alpha(minCutoff + beta * abs(dx[j]), dt)
                    est[j] = a * v + (1 - a) * est[j]
                    lastGood[j] = t
                    state[j] = FRESH
                }
            } else if (!est[j].isNaN() && age <= holdS) {
                state[j] = HELD
            }
        }
        return DoubleArray(n) { if (state[it] < LOST) est[it] else Double.NaN }
    }

    /** Seconds since each joint last had a good raw sample (+infinity if never). */
    fun lostFor(t: Double): DoubleArray = DoubleArray(n) { t - lastGood[it] }

    fun anyPresent(): Boolean = state.any { it < LOST }
}

internal enum class V2Status { NO_PERSON, CANT_SEE, ADJUST, HOLDING, COMPLETE }

internal data class V2State(
    val index: Int,                  // 0-based current keyframe (== total when finished)
    val total: Int,
    val status: V2Status,
    val score: Double,               // NaN when not computed
    val cues: List<Cue>,
    val unseen: List<String>,        // labels of critical joints that cannot be seen (max 2)
    val holdFraction: Float,         // 0..1 while HOLDING
    val banner: String?,             // "Matched! Next: ..." / "Sequence complete - well done!"
    val averageMatched: Double,      // average best score over matched poses (for the COMPLETE screen)
    /** NEW: joints hidden for longer than lostGraceS that are no longer being checked for this pose (max 3). */
    val hidden: List<String> = emptyList(),
    val justPassed: Boolean = false, // true only on the update in which a pose was held long enough (not for Skip)
)

/** Mirrors the main loop of coach_v2.py: per-keyframe hold time, skip/previous/restart, best score per pose. */
internal class TaiChiCoachV2(
    private val keyframes: List<V2Keyframe>,
    tolScale: Double = 1.0,              // coach_v2.py --tol-scale (>1 more forgiving, <1 stricter)
    holdScale: Double = 1.0,             // coach_v2.py --hold-scale (>1 = hold longer = stricter)
    private val matchBannerMs: Long = 3000,
    private val completeBannerMs: Long = 4000,
    // ---- new in this version; every default keeps or increases forgiveness ----
    lenient: Double = 1.5,               // multiplier on the tolerance of weight-0.5 joints
    private val smoothingHz: Double? = null,  // null = no smoothing (like before). 1.0 = coach_v2.py default; lower = smoother, laggier
    private val holdLostS: Double = 0.7,     // coach_v2.py --hold-lost
    private val lostGraceS: Double = 1.5,    // coach_v2.py --lost-grace
    private val dropoutS: Double = 0.25,     // coach_v2.py --dropout
    // After a pose is passed, the next one cannot start its hold for this long, or until the student no longer
    // matches the pose just passed, whichever comes first. Stops the coach rushing through consecutive poses that
    // look alike while the student stands still, without slowing quick moves such as "Hands up" (eval_pose.py --dwell).
    private val nextPoseDelayS: Double = 1.5,
) {
    enum class PoseResult { NOT_REACHED, MATCHED, SKIPPED }

    /** Live-adjustable (e.g. from a debug slider). */
    @Volatile var tolScale: Double = tolScale
    @Volatile var holdScale: Double = holdScale
    @Volatile var lenient: Double = lenient

    private val nJoints = JOINT_NAMES.size
    private val tracker = JointTracker(
        nJoints,
        minCutoff = smoothingHz ?: Double.POSITIVE_INFINITY,
        beta = if (smoothingHz == null) 0.0 else 0.03,
        holdS = holdLostS,
    )
    private var idx = 0
    private var holdStart = -1L
    private var lastMatchMs = 0L
    private var readyAtMs = Long.MIN_VALUE   // the current pose can start its hold from this time (nextPoseDelayS)
    private var banner: String? = null
    private var bannerUntil = Long.MIN_VALUE
    private val best = DoubleArray(keyframes.size)
    private val results = Array(keyframes.size) { PoseResult.NOT_REACHED }

    val total: Int get() = keyframes.size
    val movementCount: Int get() = keyframes.map { it.movementNo }.distinct().size
    @get:Synchronized val index: Int get() = idx

    /** Keyframe to show: the current one, or the last one after the routine is complete. */
    fun keyframe(i: Int = idx): V2Keyframe = keyframes[i.coerceIn(0, keyframes.size - 1)]

    @Synchronized fun bestScore(i: Int): Double = best[i]
    @Synchronized fun result(i: Int): PoseResult = results[i]

    @Synchronized fun restart() {
        idx = 0; holdStart = -1; banner = null; readyAtMs = Long.MIN_VALUE
        best.fill(0.0); results.fill(PoseResult.NOT_REACHED)
        tracker.reset()
    }

    @Synchronized fun next() { if (idx < keyframes.size) advance(idx + 1, PoseResult.SKIPPED, Long.MIN_VALUE) }
    @Synchronized fun previous() { if (idx > 0) { idx -= 1; holdStart = -1; readyAtMs = Long.MIN_VALUE } }

    private fun advance(to: Int, how: PoseResult, nowMs: Long) {
        results[idx] = how
        idx = to
        holdStart = -1
        readyAtMs = Long.MIN_VALUE
        if (nowMs == Long.MIN_VALUE) return       // manual skip (Skip button): no banner, no delay
        if (how == PoseResult.MATCHED) readyAtMs = nowMs + (nextPoseDelayS * 1000).toLong()
        if (how == PoseResult.MATCHED && to < keyframes.size) {
            banner = "Matched!  Next: ${keyframes[to].poseName}".trim()
            bannerUntil = nowMs + matchBannerMs
        } else if (to >= keyframes.size) {
            banner = "Sequence complete - well done!"
            bannerUntil = nowMs + completeBannerMs
        }
    }

    private fun averageMatched(): Double {
        val matched = best.indices.filter { results[it] == PoseResult.MATCHED }
        return if (matched.isEmpty()) 0.0 else matched.sumOf { best[it] } / matched.size
    }

    /**
     * [live] = RAW joint angles in [JOINT_NAMES] order (NaN where unseen), or null when no person was detected.
     * Pass the raw values: smoothing, dropout bridging and spike rejection are done in here.
     */
    @Synchronized
    fun update(live: DoubleArray?, nowMs: Long): V2State {
        fun state(status: V2Status, score: Double = Double.NaN, cues: List<Cue> = emptyList(),
                  unseen: List<String> = emptyList(), hold: Float = 0f, hidden: List<String> = emptyList()) =
            V2State(idx, keyframes.size, status, score, cues, unseen, hold,
                if (nowMs < bannerUntil) banner else null, averageMatched(), hidden)

        // ---- memory layer (runs every frame, even when finished, so it stays warm)
        val t = nowMs / 1000.0
        val smooth = tracker.update(live ?: DoubleArray(nJoints) { Double.NaN }, t)
        val lostFor = tracker.lostFor(t)
        val skip = BooleanArray(nJoints) { lostFor[it] > lostGraceS }     // hidden too long: stop requiring it

        if (idx >= keyframes.size) return state(V2Status.COMPLETE)
        if (!tracker.anyPresent()) { holdStart = -1; return state(V2Status.NO_PERSON) }

        val kf = keyframes[idx]
        val res = scorePose(smooth, kf, lenient = lenient, tolScale = tolScale, skip = skip)
        if (res.score > best[idx]) best[idx] = res.score

        // The pause after a pass ends early once the student has moved out of the pose just passed.
        if (nowMs < readyAtMs && idx > 0 &&
            !scorePose(smooth, keyframes[idx - 1], lenient = lenient, tolScale = tolScale, skip = skip).matched) {
            readyAtMs = nowMs
        }

        // ---- hold timer: tolerate brief glitches (dropoutS), not real misses
        if (res.matched && nowMs >= readyAtMs) {
            lastMatchMs = nowMs
            if (holdStart < 0) holdStart = nowMs
        } else if (holdStart >= 0 && (nowMs - lastMatchMs) > dropoutS * 1000) {
            holdStart = -1
        }

        if (holdStart >= 0) {
            val needMs = kf.holdS * holdScale * 1000
            val frac = if (needMs <= 0) 1f else ((nowMs - holdStart) / needMs).toFloat().coerceIn(0f, 1f)
            if (frac >= 1f && res.matched) {                 // must match NOW to complete (a forgiven glitch can't finish the pose)
                advance(idx + 1, PoseResult.MATCHED, nowMs)
                return state(if (idx >= keyframes.size) V2Status.COMPLETE else V2Status.ADJUST, res.score)
                    .copy(justPassed = true)
            }
            return state(V2Status.HOLDING, res.score, hold = frac)
        }

        val hidden = (0 until nJoints)
            .filter { skip[it] && kf.weight[it] > 0 && !kf.target[it].isNaN() }
            .take(3).map { jointLabel(JOINT_NAMES[it]) }
        if (res.unseen.isNotEmpty()) {
            return state(V2Status.CANT_SEE, res.score,
                unseen = res.unseen.take(2).map { jointLabel(JOINT_NAMES[it]) }, hidden = hidden)
        }
        return state(V2Status.ADJUST, res.score, selectCues(kf, smooth, res), hidden = hidden)
    }
}

/* ======================================================================================================
 * OPTIONAL UI-layer helpers (port of framing_status / the setup phase / the feet hint in coach_v2.py).
 * TaiChiCoachV2 does NOT use these; call them from the camera/UI layer if you want a "get in frame" step.
 * ====================================================================================================== */

/** What the framing check needs from a pose result. y is 0 at the TOP edge of the image and 1 at the BOTTOM edge. */
internal class FramingInput(
    val noseY: Double,
    val ankleY: Double,            // max(left ankle y, right ankle y)
    val ankleVisibility: Double,   // min(left ankle visibility, right ankle visibility)
    val minX: Double,              // min and max x over landmarks 11,12,15,16,23,24,27,28
    val maxX: Double,
)

internal data class FramingResult(val ok: Boolean, val message: String)

internal fun framingStatus(f: FramingInput?): FramingResult = when {
    f == null -> FramingResult(false, "Step into view so the camera can see you")
    f.ankleY > 0.92 || f.ankleVisibility < 0.5 ->
        FramingResult(false, "Step back: your feet are at or below the bottom of the frame (or hard to see)")
    f.noseY < 0.06 -> FramingResult(false, "Step back: your head is cut off at the top of the frame")
    f.minX < 0.02 || f.maxX > 0.98 -> FramingResult(false, "Move toward the middle of the frame")
    f.ankleY - f.noseY < 0.45 -> FramingResult(false, "Step a little closer so you fill more of the frame")
    else -> FramingResult(true, "Good framing - hold still...")
}

internal data class FramingProgress(
    val ok: Boolean, val message: String,
    val fraction: Float,           // 0..1 progress of the "hold still" confirmation
    val finished: Boolean,         // framing confirmed, timed out, or skipped
    val timedOut: Boolean,
)

/** The setup phase: needs [holdMs] of continuous good framing, forgives [glitchMs] gaps, never traps ([timeoutMs]). */
internal class FramingCheck(
    private val holdMs: Long = 1500,
    private val glitchMs: Long = 300,
    private val timeoutMs: Long = 25_000,
) {
    private var startMs = -1L
    private var okSince = -1L
    private var lastOk = 0L
    private var done = false
    val finished: Boolean get() = done

    fun restart() { startMs = -1; okSince = -1; done = false }
    fun skip() { done = true }

    fun update(input: FramingInput?, nowMs: Long): FramingProgress {
        if (done) return FramingProgress(true, "", 1f, finished = true, timedOut = false)
        if (startMs < 0) startMs = nowMs
        val r = framingStatus(input)
        if (r.ok) { if (okSince < 0) okSince = nowMs; lastOk = nowMs }
        else if (okSince >= 0 && nowMs - lastOk > glitchMs) okSince = -1
        val frac = if (okSince >= 0) ((nowMs - okSince).toFloat() / holdMs).coerceIn(0f, 1f) else 0f
        if (frac >= 1f) { done = true; return FramingProgress(true, r.message, 1f, finished = true, timedOut = false) }
        if (nowMs - startMs > timeoutMs) { done = true; return FramingProgress(false, r.message, frac, finished = true, timedOut = true) }
        return FramingProgress(okSince >= 0, if (okSince >= 0) "Good framing - hold still..." else r.message, frac,
            finished = false, timedOut = false)
    }
}

/** In-session hint: true when the feet look cut off / low-confidence ("step back or lower the camera"). */
internal class FeetMonitor(private val feetVis: Double = 0.5) {
    private var ema = 1.0
    /** [meanAnkleVisibility] = average of the two ankle visibilities; [maxAnkleY] = lower of the two ankles in the image. */
    fun update(meanAnkleVisibility: Double, maxAnkleY: Double): Boolean {
        ema = 0.9 * ema + 0.1 * meanAnkleVisibility
        return ema < feetVis || maxAnkleY > 0.94
    }
}
