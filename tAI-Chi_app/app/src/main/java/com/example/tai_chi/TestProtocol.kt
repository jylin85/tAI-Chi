package com.example.tai_chi

import android.os.SystemClock
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.poseengine.PoseFeedbackEngine
import kotlinx.coroutines.delay

/**
 * The performance tests for the final report (instructions for the performer: PERFORMANCE_TESTS.txt in the
 * repository; analysis: measure_performance.py). Each test is a recorded session; the app guides the
 * performer and writes what it asked them to do to events.csv, so the analysis knows the right answer.
 *
 * [id] is saved as "test" in session.json ("" = an ordinary recording, e.g. training data).
 */
enum class PerfTest(val id: String, val label: String, val hint: String) {
    NONE("", "No test: practice or training data", "Records everything, as before."),
    CORRECT("correct_form", "Test 1: Correct form",
        "Do the whole form correctly. A pose not passed in $CORRECT_GIVE_UP_S s is skipped for you."),
    WRONG("wrong_poses", "Test 2: Wrong poses",
        "Each pose is shown with one deliberate mistake to make. The app moves on every $WRONG_POSE_S s."),
    SMOOTHNESS("smoothness", "Test 3: Smoothness (bands on)",
        "Follow the prompts: stand still, move smoothly, move jerkily. About 2 minutes."),
    ENDURANCE("endurance", "Test 4: Endurance (unplugged)",
        "Keep practising. Stops by itself after ${ENDURANCE_STOP_S / 60} minutes."),
}

const val CORRECT_GIVE_UP_S = 30
const val WRONG_POSE_S = 10
const val READY_S = 5
const val ENDURANCE_TARGET_S = 10 * 60
const val ENDURANCE_STOP_S = 15 * 60
private const val BATTERY_EVERY_S = 30

/** Smoothness test script: (label written to events.csv, prompt, how to do it, seconds). Labels match the bands' classes. */
val SMOOTHNESS_PHASES: List<SmoothPhase> = List(2) {
    listOf(
        SmoothPhase("still", "STAND STILL", "Hold a pose. Don't move your arms.", 15),
        SmoothPhase("smooth", "MOVE SMOOTHLY", "Tai Chi arm movements: slow, continuous, relaxed.", 25),
        SmoothPhase("jerky", "MOVE JERKILY", "The same movements done badly: stop-start, sudden, shaky.", 25),
    )
}.flatten()

data class SmoothPhase(val label: String, val prompt: String, val how: String, val seconds: Int)

/** What the overlay shows. [big] is meant to be read from 2-3 m away. */
data class TestOverlayState(val heading: String, val big: String, val small: String, val color: Color)

private val Amber = Color(0xFFFFD27A)
private val Coral = Color(0xFFFF9188)
private val Mint = Color(0xFF78D6A1)
private val Sky = Color(0xFF8CC8FF)

/** Extra fields for session.json, so the analysis knows how the test was set up. */
fun testInfo(test: PerfTest): Map<String, Any?> = when (test) {
    PerfTest.CORRECT -> mapOf("give_up_s" to CORRECT_GIVE_UP_S)
    PerfTest.WRONG -> mapOf("give_up_s" to WRONG_POSE_S)
    else -> emptyMap()
}

/**
 * Runs [test] until it is finished (then calls [finish], which stops the recording) or until the coroutine is
 * cancelled (the recording was stopped by hand). Logs the battery every 30 s for every recording.
 */
suspend fun runPerformanceTest(
    test: PerfTest,
    engine: PoseFeedbackEngine,
    recorder: SessionRecorder,
    logBattery: () -> Unit,
    show: (TestOverlayState?) -> Unit,
    finish: () -> Unit,
) {
    val startNs = SystemClock.elapsedRealtimeNanos()
    var lastBatteryNs = Long.MIN_VALUE
    fun now() = SystemClock.elapsedRealtimeNanos()
    fun secondsSince(ns: Long) = (now() - ns) / 1e9
    fun tick() {
        if (now() - lastBatteryNs >= BATTERY_EVERY_S * 1_000_000_000L) { logBattery(); lastBatteryNs = now() }
    }
    try {
        if (test == PerfTest.NONE) {
            while (true) { tick(); delay(1000) }
        }
        val heading = test.label.uppercase()

        // Get ready: time to walk back from the tablet.
        while (secondsSince(startNs) < READY_S) {
            tick()
            val left = READY_S - secondsSince(startNs).toInt()
            show(TestOverlayState(heading, "Get ready: $left", "Stand in your place, whole body in view.", Amber))
            delay(200)
        }
        if (test == PerfTest.CORRECT || test == PerfTest.WRONG) engine.restart()
        recorder.event(now(), "test_start", if (test == PerfTest.CORRECT || test == PerfTest.WRONG) 0 else -1, test.id)

        when (test) {
            PerfTest.CORRECT, PerfTest.WRONG -> {
                val limitS = if (test == PerfTest.CORRECT) CORRECT_GIVE_UP_S else WRONG_POSE_S
                var index = -2
                var sinceNs = now()
                var mistake = ""
                var completeNs = -1L
                while (true) {
                    tick()
                    val i = engine.poseIndex()
                    val total = engine.poseIds().size
                    if (i != index) {
                        index = i
                        sinceNs = now()
                        mistake = ""
                        if (test == PerfTest.WRONG && i in 0 until total) {
                            engine.deliberateMistake(i)?.let {
                                mistake = it.text
                                recorder.event(now(), "mistake", i, "${it.joint}: ${it.text}")
                            }
                        }
                    }
                    if (total > 0 && i >= total) {
                        if (completeNs < 0) { completeNs = now(); recorder.event(completeNs, "test_complete", i) }
                        show(TestOverlayState(heading, "Done!", "Saving the recording…", Mint))
                        if (secondsSince(completeNs) >= 3) { finish(); return }
                    } else if (total > 0) {
                        val left = limitS - secondsSince(sinceNs)
                        if (left <= 0) {
                            recorder.event(now(), "auto_skip", i)
                            engine.next()
                        }
                        val step = "Pose ${i + 1}/$total · next in ${maxOf(0, left.toInt())} s"
                        show(
                            if (test == PerfTest.CORRECT) TestOverlayState(heading, "", "$step unless you pass it", Sky)
                            else TestOverlayState(heading, "Do it WRONG: ${mistake.ifEmpty { "any clear mistake" }}",
                                "$step · keep the rest of the pose as shown", Coral)
                        )
                    }
                    delay(200)
                }
            }
            PerfTest.SMOOTHNESS -> {
                for ((n, phase) in SMOOTHNESS_PHASES.withIndex()) {
                    val phaseStart = now()
                    recorder.event(phaseStart, "phase", -1, phase.label)
                    while (secondsSince(phaseStart) < phase.seconds) {
                        tick()
                        val left = phase.seconds - secondsSince(phaseStart).toInt()
                        val color = when (phase.label) { "still" -> Sky; "smooth" -> Mint; else -> Coral }
                        show(TestOverlayState("$heading · ${n + 1}/${SMOOTHNESS_PHASES.size}", phase.prompt,
                            "${phase.how}  $left s", color))
                        delay(200)
                    }
                }
                recorder.event(now(), "test_complete")
                finish()
                return
            }
            PerfTest.ENDURANCE -> {
                while (true) {
                    tick()
                    val s = secondsSince(startNs).toInt()
                    if (s >= ENDURANCE_STOP_S) {
                        recorder.event(now(), "test_complete")
                        finish()
                        return
                    }
                    val clock = formatDuration(s * 1_000_000_000L)
                    show(
                        if (s < ENDURANCE_TARGET_S) TestOverlayState(heading, "",
                            "$clock of ${ENDURANCE_TARGET_S / 60}:00 · keep practising", Sky)
                        else TestOverlayState(heading, "",
                            "$clock · target reached; stops by itself at ${ENDURANCE_STOP_S / 60}:00", Mint)
                    )
                    delay(1000)
                }
            }
            PerfTest.NONE -> Unit
        }
    } finally {
        logBattery()
        show(null)
    }
}

/** The test's prompt, over the camera area. It takes no touches, so the buttons underneath still work. */
@Composable
fun TestOverlay(state: TestOverlayState, modifier: Modifier = Modifier) {
    Column(
        modifier
            .widthIn(max = 900.dp)
            .background(Color(0xE6101713), RoundedCornerShape(14.dp))
            .padding(horizontal = 20.dp, vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(state.heading, color = state.color, fontSize = 15.sp, fontWeight = FontWeight.Bold)
        if (state.big.isNotEmpty()) {
            Text(state.big, color = state.color, fontSize = 34.sp, fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center, lineHeight = 40.sp)
        }
        Text(state.small, color = Color(0xFFF2F5F2), fontSize = 18.sp, textAlign = TextAlign.Center)
    }
}
