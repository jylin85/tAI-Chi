package com.example.poseengine

import android.graphics.Bitmap
import androidx.camera.core.ImageProxy

/**
 * Stable boundary between the camera/UI app and the replaceable pose detector.
 *
 * Implementations should consume the camera frame synchronously or copy its data
 * before returning. The caller owns ImageProxy and closes it after analyze() returns.
 * Keep model files and detector-specific dependencies inside this module so the
 * engine can be replaced/upgraded without changing the UI.
 */
interface PoseFeedbackEngine {
    fun analyze(frame: ImageProxy): List<PoseFeedback>
    fun close() {}

    /** Practice-sequence controls. Engines without a sequence can ignore them. */
    fun restart() {}
    fun next() {}
    fun previous() {}

    /**
     * The pose the user is currently asked to copy, independent of what this frame's feedback says
     * (so it is available even when no person is detected). Null if the engine has no reference.
     */
    fun currentReference(): ReferenceImage? = null

    /**
     * Raw detector output for the frame most recently passed to [analyze], for recording training data.
     * Call it on the same thread right after [analyze]. Null if the engine does not provide it.
     */
    fun lastFrame(): PoseFrame? = null

    /** The pose the coach is on (0-based; equals the number of poses once the routine is complete), or -1. */
    fun poseIndex(): Int = -1

    /** The reference poses' ids (e.g. "M02.1"), in order. Empty if the engine has no reference yet. */
    fun poseIds(): List<String> = emptyList()

    /** A clearly wrong version of pose [index], for the wrong-poses performance test. Null if none. */
    fun deliberateMistake(index: Int): DeliberateMistake? = null
}

/** Names of the joint angles in [PoseFrame.angles], in order. */
val POSE_JOINT_NAMES: List<String> get() = JOINT_NAMES

/** Number of body landmarks per person (BlazePose). */
const val POSE_LANDMARK_COUNT = 33

/**
 * Everything the detector found in one camera frame. Arrays are null when no person was detected.
 *
 * @param imageTimestampNs the camera frame's own timestamp (ImageInfo.timestamp)
 * @param poseIndex the reference pose the coach was on (0-based); equals [poseTotal] once the routine is complete
 * @param angles joint angles in degrees, in [POSE_JOINT_NAMES] order, NaN where a joint was not visible
 * @param world landmark positions in metres, x,y,z per landmark, centred on the hips
 * @param image landmark positions in the upright, unmirrored frame, x,y per landmark, 0..1
 * @param visibility per-landmark visibility, 0..1
 * @param posePassed true only for the frame in which the user finished holding a pose correctly and the
 *   coach moved on (never for the Skip button). The app uses it to buzz the wristbands.
 * @param status the coach's verdict on this frame: NO_PERSON, CANT_SEE, ADJUST, HOLDING or COMPLETE
 * @param score the match score, 0-100 (70 = edge of the allowed range), NaN when not computed
 */
class PoseFrame(
    val imageTimestampNs: Long,
    val poseIndex: Int,
    val poseTotal: Int,
    val angles: DoubleArray?,
    val world: FloatArray?,
    val image: FloatArray?,
    val visibility: FloatArray?,
    val posePassed: Boolean = false,
    val status: String = "",
    val score: Double = Double.NaN,
)

/**
 * The pose the user is asked to copy.
 *
 * @param label position and full name in one line, e.g. "Pose 2/41 · Beginning Hands up"
 * @param bitmap the picture to copy, or null if this pose has none
 * @param title what to do, in a few words, e.g. "Hands up"
 * @param movement the movement the pose belongs to, e.g. "Beginning"
 * @param instruction how to do it, in a sentence or two
 * @param step position in the routine, e.g. "Pose 2/41"
 */
data class ReferenceImage(
    val label: String,
    val bitmap: Bitmap?,
    val title: String = "",
    val movement: String = "",
    val instruction: String = "",
    val step: String = "",
)

data class PoseFeedback(
    val title: String,
    val detail: String,
    val severity: Severity = Severity.INFO,
    /** Optional picture shown on the card (e.g. the pose to copy). Engines keep the instance stable between frames. */
    val thumbnail: Bitmap? = null,
    /** What this item is, so the UI can place it (e.g. the live score above the camera, guidance in a side panel). */
    val role: FeedbackRole = FeedbackRole.OTHER,
)

enum class Severity { INFO, GOOD, TIP, WARNING }

enum class FeedbackRole {
    /** Where the user is right now: match score, holding, "can't see you", sequence complete. At most one per frame. */
    STATUS,
    /** A correction to make, e.g. "Bend your left knee more". */
    CUE,
    /** A short-lived announcement, e.g. "Matched! Next: ...". */
    BANNER,
    /** Reference text for the current pose: instruction, key points, common mistakes. */
    GUIDANCE,
    OTHER,
}

/**
 * Deliberately does not invent form corrections. Replace this implementation with
 * an adapter around the actual Tai-Chi pose detector.
 */
class UnconfiguredPoseFeedbackEngine : PoseFeedbackEngine {
    override fun analyze(frame: ImageProxy): List<PoseFeedback> = listOf(
        PoseFeedback(
            title = "Pose engine not connected",
            detail = "Connect the Tai-Chi detector in the pose-engine module to enable live form feedback."
        )
    )
}