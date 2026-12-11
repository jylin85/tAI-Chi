package com.example.poseengine

/**
 * One clearly wrong version of a pose, for the "wrong poses" performance test (PERFORMANCE_TESTS.txt).
 * The performer copies the pose as shown but changes [joint] (a [POSE_JOINT_NAMES] entry) as [text] says.
 * A coach that accepts the pose anyway has made a false match.
 */
data class DeliberateMistake(val joint: String, val text: String)

/**
 * A mistake for keyframe number [index]: one critical joint, moved far from where the pose wants it (40 to
 * 150 degrees), so it is wrong at any reasonable tolerance. The joint rotates with [index] so the test covers
 * arms, elbows and knees. Hips are left out: they are hard to change on their own. Knees are used only when
 * the pose wants them nearly straight (the tablet reads a straight knee as about 145 degrees, so
 * "straighten a bent knee" would not be wrong enough).
 * Null if the keyframe has no critical joint that could be used.
 */
internal fun deliberateMistake(kf: V2Keyframe, index: Int): DeliberateMistake? {
    val usable = JOINT_NAMES.indices.filter { j ->
        val name = JOINT_NAMES[j]
        kf.weight[j] >= 1 && !kf.target[j].isNaN() && !name.endsWith("hip") &&
            !(name.endsWith("knee") && kf.target[j] < 140)
    }
    if (usable.isEmpty()) return null
    val j = usable[index % usable.size]
    val name = JOINT_NAMES[j]
    val side = if (name.startsWith("L_")) "left" else "right"
    val target = kf.target[j]
    val text = when {
        name.endsWith("shoulder") ->
            if (target < 90) "Raise your $side arm straight up above your head"
            else "Let your $side arm hang straight down by your side"
        name.endsWith("elbow") ->
            if (target < 130) "Lock your $side arm completely straight"
            else "Bend your $side elbow sharply, hand up to your shoulder"
        else -> "Bend your $side knee deeply"   // knee, wanted nearly straight
    }
    return DeliberateMistake(name, text)
}
