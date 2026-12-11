package com.example.poseengine

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeliberateMistakeTest {
    private val nan = Double.NaN

    private fun kf(target: DoubleArray, weight: DoubleArray) = V2Keyframe(
        "M02.1", 2, "Beginning", "Hands up", 0.25, "", "", "",
        target, DoubleArray(8) { 18.0 }, weight)

    // Joint order: L_elbow, R_elbow, L_shoulder, R_shoulder, L_hip, R_hip, L_knee, R_knee
    private val allCritical = DoubleArray(8) { 1.0 }
    private val target = doubleArrayOf(144.0, 100.0, 73.0, 120.0, 170.0, 170.0, 165.0, 120.0)

    @Test fun rotatesThroughTheCriticalJointsLeavingOutHipsAndBentKnees() {
        val k = kf(target, allCritical)
        // Usable: both elbows, both shoulders, L_knee. R_knee wants a bent knee; hips are never used.
        val joints = (0 until 5).map { deliberateMistake(k, it)!!.joint }
        assertEquals(listOf("L_elbow", "R_elbow", "L_shoulder", "R_shoulder", "L_knee"), joints)
        assertEquals("L_elbow", deliberateMistake(k, 5)!!.joint)   // wraps around
    }

    @Test fun movesEachJointAwayFromWhereThePoseWantsIt() {
        val k = kf(target, allCritical)
        assertEquals("Bend your left elbow sharply, hand up to your shoulder", deliberateMistake(k, 0)!!.text)
        assertEquals("Lock your right arm completely straight", deliberateMistake(k, 1)!!.text)
        assertEquals("Raise your left arm straight up above your head", deliberateMistake(k, 2)!!.text)
        assertEquals("Let your right arm hang straight down by your side", deliberateMistake(k, 3)!!.text)
        assertEquals("Bend your left knee deeply", deliberateMistake(k, 4)!!.text)
    }

    @Test fun ignoresSecondaryIgnoredAndTargetlessJoints() {
        val k = kf(doubleArrayOf(nan, 100.0, 73.0, 120.0, 170.0, 170.0, 165.0, 165.0),
            doubleArrayOf(1.0, 0.5, 0.0, 1.0, 1.0, 1.0, 0.5, 0.5))
        assertTrue((0 until 4).all { deliberateMistake(k, it)!!.joint == "R_shoulder" })
    }

    @Test fun noneWhenOnlyHipsAreCritical() {
        val k = kf(DoubleArray(8) { 150.0 }, doubleArrayOf(0.5, 0.5, 0.5, 0.5, 1.0, 1.0, 0.5, 0.5))
        assertNull(deliberateMistake(k, 0))
    }
}
