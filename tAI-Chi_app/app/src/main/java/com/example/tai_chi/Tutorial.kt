package com.example.tai_chi

import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/*
 * First-run walkthrough of the practice screen. It dims the screen and outlines the real part of the
 * screen each step is about (see [tutorialAnchor]). Shown once automatically, and again from the Help button.
 */

/** Parts of the practice screen a tutorial step can point at. */
internal enum class TutorialTarget { REFERENCE, INSTRUCTION, FEEDBACK, CONTROLS, HELP }

/** Where each [TutorialTarget] is on screen, in root coordinates. Filled in by [tutorialAnchor]. */
internal class TutorialAnchors {
    val bounds = mutableStateMapOf<TutorialTarget, Rect>()
}

/** Marks this element as the part of the screen that [target] steps point at. */
internal fun Modifier.tutorialAnchor(anchors: TutorialAnchors, target: TutorialTarget): Modifier =
    onGloballyPositioned { anchors.bounds[target] = it.boundsInRoot() }

/** Remembers on the tablet whether the walkthrough has been seen. Bump the key to show a new version again. */
internal object TutorialPrefs {
    private const val FILE = "tutorial"
    private const val KEY = "seen_v1"
    fun seen(context: Context): Boolean =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).getBoolean(KEY, false)
    fun markSeen(context: Context) =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().putBoolean(KEY, true).apply()
}

private val Green = Color(0xFF78D6A1)
private val Sage = Color(0xFFB8D9C3)
private val Yellow = Color(0xFFFFD27A)
private val Red = Color(0xFFFF9188)
private val Panel = Color(0xFF101713)
private val CardBg = Color(0xFF26332B)

private class TutorialStep(
    val title: String,
    val body: String,
    val target: TutorialTarget? = null,
    val example: (@Composable () -> Unit)? = null,
)

private val STEPS = listOf(
    TutorialStep(
        "Welcome to tAI-Chi",
        "The tablet's front camera watches how you move and coaches you through a Tai Chi routine, " +
            "one pose at a time.\n\nThis short tour shows you how to practice. It takes about a minute.",
    ),
    TutorialStep(
        "Set up your space",
        "•  Stand the tablet up sideways (landscape), at about waist height.\n" +
            "•  Step back about 2–3 meters (6–10 feet), until your whole body, head to feet, is on screen.\n" +
            "•  Practice in good light, with no one else in view.",
    ),
    TutorialStep(
        "Copy the pose",
        "This is the pose to copy, shown large so you can see it from where you stand, with your own " +
            "camera view right beside it.\n\n" +
            "The camera view works like a mirror, and the picture is turned to match, so simply copy what you see.",
        TutorialTarget.REFERENCE,
    ),
    TutorialStep(
        "Read what to do",
        "Each pose's name, above its picture, tells you what to do with your body, like \"Hands up\" or " +
            "\"Push\". Under the pictures, a short instruction explains how to move into the pose.",
        TutorialTarget.INSTRUCTION,
    ),
    TutorialStep(
        "Watch your match score",
        "Above your camera view you'll see how close you are to the pose. When you reach 70%, hold still: " +
            "once the hold fills up, the coach moves you on to the next pose by itself. Quick in-between poses " +
            "only need a moment.",
        TutorialTarget.FEEDBACK,
    ) { ExampleScore() },
    TutorialStep(
        "Fix what the coach points out",
        "When part of your body is off, the coach shows up to two corrections in large text across the " +
            "top of the screen, so you can read them from where you stand.\n\n" +
            "If it says it can't see part of you, step back or move the tablet.",
    ) { ExampleAdjust() },
    TutorialStep(
        "Move through the routine",
        "Prev goes back one pose, Skip moves on if a pose isn't working for you, and Restart starts " +
            "the routine again from the beginning.\n\n" +
            "Details, at the bottom right, has each pose's written instructions, key points and common " +
            "mistakes, plus the motion sensor readings and session recording.",
        TutorialTarget.CONTROLS,
    ),
    TutorialStep(
        "You're ready",
        "Tap Help at any time to see this tour again.\n\nMove slowly, breathe, and enjoy your practice.",
        TutorialTarget.HELP,
    ),
)

/**
 * The walkthrough, drawn over the whole practice screen. [onFinish] is called when the user finishes or
 * skips it (or presses Back on the first step).
 */
@Composable
internal fun TutorialOverlay(anchors: TutorialAnchors, onFinish: () -> Unit) {
    var page by rememberSaveable { mutableIntStateOf(0) }
    val step = STEPS[page]
    val last = page == STEPS.lastIndex
    BackHandler { if (page > 0) page-- else onFinish() }

    val hole = step.target?.let { anchors.bounds[it] }
    var screenWidth by remember { mutableIntStateOf(0) }

    Box(
        Modifier
            .fillMaxSize()
            .onSizeChanged { screenWidth = it.width }
            // Swallow touches so the practice screen underneath can't be used while the tour is open.
            .pointerInput(Unit) { awaitPointerEventScope { while (true) awaitPointerEvent() } }
    ) {
        // Dim everything, and cut a window around the part of the screen this step is about.
        Canvas(Modifier.fillMaxSize().graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }) {
            drawRect(Color(0xD9000000))
            if (hole != null) {
                val r = hole.inflate(8.dp.toPx())
                val corner = CornerRadius(14.dp.toPx())
                drawRoundRect(Color.Black, r.topLeft, r.size, corner, blendMode = BlendMode.Clear)
                drawRoundRect(Green, r.topLeft, r.size, corner, style = Stroke(3.dp.toPx()))
            }
        }

        // The card sits beside the outlined area, on the side it doesn't cover; steps without one are centred.
        val area = when {
            hole == null -> Modifier.fillMaxSize()
            hole.center.x > screenWidth / 2f -> Modifier.align(Alignment.CenterStart).fillMaxHeight().fillMaxWidth(0.66f)
            else -> Modifier.align(Alignment.CenterEnd).fillMaxHeight().fillMaxWidth(0.55f)
        }
        Box(area.systemBarsPadding().padding(24.dp), contentAlignment = Alignment.Center) {
            Column(
                Modifier
                    .widthIn(max = 600.dp)
                    .background(Panel, RoundedCornerShape(18.dp))
                    .padding(28.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                Text("STEP ${page + 1} OF ${STEPS.size}", color = Sage, fontSize = 14.sp, letterSpacing = 2.sp,
                    fontWeight = FontWeight.SemiBold)
                Text(step.title, color = Color.White, fontSize = 30.sp, lineHeight = 36.sp, fontWeight = FontWeight.Bold)
                Text(step.body, color = Color(0xFFF2F5F2), fontSize = 19.sp, lineHeight = 27.sp)
                step.example?.invoke()

                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
                    STEPS.indices.forEach { i ->
                        Box(
                            Modifier
                                .padding(end = 6.dp)
                                .size(if (i == page) 10.dp else 8.dp)
                                .background(if (i == page) Green else Color(0xFF4A5A50), CircleShape)
                        )
                    }
                    Spacer(Modifier.weight(1f))
                    if (!last) {
                        TextButton(onClick = onFinish) { Text("Skip tour", color = Sage, fontSize = 16.sp) }
                    }
                    if (page > 0) {
                        TextButton(onClick = { page-- }) { Text("Back", color = Sage, fontSize = 16.sp) }
                    }
                    Button(
                        onClick = { if (last) onFinish() else page++ },
                        colors = ButtonDefaults.buttonColors(containerColor = Green, contentColor = Panel)
                    ) {
                        Text(if (last) "Start practicing" else "Next", fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }
    }
}

/** What the score card looks like while a pose is being held. */
@Composable
private fun ExampleScore() {
    Column(
        Modifier.fillMaxWidth().background(CardBg, RoundedCornerShape(10.dp)).padding(12.dp)
    ) {
        Text("YOU", color = Sage, fontSize = 14.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold)
        Text("Match 82% - hold it... (60%)", color = Green, fontSize = 20.sp, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(top = 4.dp))
    }
}

/** What the corrections banner looks like. */
@Composable
private fun ExampleAdjust() {
    Column(
        Modifier.fillMaxWidth().background(CardBg, RoundedCornerShape(12.dp)).padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        Text("ADJUST", color = Yellow, fontSize = 14.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold)
        Text("Bend your left knee more (12° off)", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold)
        Text("I can't see your right elbow. Step back or adjust the camera.", color = Red, fontSize = 16.sp,
            fontWeight = FontWeight.Bold)
    }
}
