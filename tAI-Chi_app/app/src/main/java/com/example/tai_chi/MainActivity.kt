package com.example.tai_chi

import android.Manifest
import com.example.poseengine.Severity
import com.example.poseengine.FeedbackRole
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.activity.compose.BackHandler
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.MirrorMode
import androidx.camera.core.Preview
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.unit.em
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import com.example.poseengine.PoseFeedback
import com.example.poseengine.MediaPipePoseFeedbackEngine
import com.example.poseengine.PoseFeedbackEngine
import com.example.poseengine.ReferenceImage
import com.example.tai_chi.ui.theme.TAiChiTheme
import java.io.File
import java.util.concurrent.ExecutorService
import kotlinx.coroutines.delay
import java.util.concurrent.Executors

class MainActivity : ComponentActivity() {
    private val permissionRequest = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { setContentViewForCamera(hasCamera()) }

    private fun hasCamera() =
        ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    // Camera for the pose detector; Bluetooth for the two IMU boards.
    private fun requiredPermissions(): List<String> =
        listOf(Manifest.permission.CAMERA) +
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S)
                listOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
            else listOf(Manifest.permission.ACCESS_FINE_LOCATION)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Practice and recording sessions run for minutes without anyone touching the screen.
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentViewForCamera(hasCamera())
        val missing = requiredPermissions().filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) permissionRequest.launch(missing.toTypedArray())
    }

    private fun setContentViewForCamera(hasPermission: Boolean) {
        setContent {
            TAiChiTheme {
                if (hasPermission) {
                    TaiChiCameraScreen()
                } else {
                    Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF101512)) {
                        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            Text(
                                "Camera access is needed to give Tai-Chi form feedback.",
                                color = Color.White,
                                modifier = Modifier.padding(24.dp)
                            )
                        }
                    }
                }
            }
        }
    }
}

/** Multiplies every joint tolerance of the coach (>1 is more forgiving). Saved with each recording as tol_scale. */
private const val LIVE_TOL_SCALE = 1.3

@Composable
private fun TaiChiCameraScreen() {
    val context = LocalContext.current
    val activity = context as ComponentActivity
    val feedback = remember {
        mutableStateListOf(
            PoseFeedback(
                "Ready to practice",
                "Stand far enough back for your whole body to fit in the frame.",
                role = FeedbackRole.STATUS
            )
        )
    }
    // The reference picture comes straight from the engine (not from the per-frame feedback), and the
    // last one received is kept, so it stays on screen whether or not a person is detected.
    var pinnedReference by remember { mutableStateOf<ReferenceImage?>(null) }
    // Width / height of the upright camera image (4:3 on most tablets, but e.g. 3:4 on the emulator), so the
    // camera pane can take exactly that shape instead of showing black bars.
    var cameraAspect by remember { mutableFloatStateOf(4f / 3f) }
    val cameraExecutor = remember { Executors.newSingleThreadExecutor() }
    val engine: PoseFeedbackEngine = remember { MediaPipePoseFeedbackEngine(context, tolScale = LIVE_TOL_SCALE) }

    val imu = remember { ImuClient(context) }

    // Walkthrough: shown automatically the first time, and again from the Help button.
    val tutorialAnchors = remember { TutorialAnchors() }
    val firstRun = remember { !TutorialPrefs.seen(context) }
    var showTutorial by rememberSaveable { mutableStateOf(firstRun) }
    var showDetails by rememberSaveable { mutableStateOf(false) }

    // Session recording (training data). Files go to the app's folder on the tablet; see RECORDINGS.md.
    val recorder = remember {
        val version = runCatching { context.packageManager.getPackageInfo(context.packageName, 0).versionName }
            .getOrNull() ?: "unknown"
        SessionRecorder(context, version)
    }
    var videoCapture by remember { mutableStateOf<VideoCapture<Recorder>?>(null) }   // null: no video on this device
    var activeVideo by remember { mutableStateOf<Recording?>(null) }
    var session by remember { mutableStateOf<SessionRecorder.Session?>(null) }
    var recordMessage by remember { mutableStateOf<String?>(null) }
    var showRecordDialog by remember { mutableStateOf(false) }
    var activeTest by remember { mutableStateOf(PerfTest.NONE) }
    var testOverlay by remember { mutableStateOf<TestOverlayState?>(null) }
    var nowNs by remember { mutableLongStateOf(0L) }
    LaunchedEffect(session) {
        while (session != null) { nowNs = SystemClock.elapsedRealtimeNanos(); delay(500) }
    }

    fun startRecording(performer: String, notes: String, test: PerfTest, withVideo: Boolean) {
        val info = mapOf(
            "test" to test.id.ifEmpty { null },
            "tol_scale" to LIVE_TOL_SCALE,
            "reference_ids" to engine.poseIds(),
            "video" to withVideo,
        ) + testInfo(test)
        val s = recorder.start(performer, notes, SystemClock.elapsedRealtimeNanos(), info)
        activeTest = test
        session = s
        nowNs = s.startedNs
        recordMessage = null
        activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LOCKED   // turning would end the session
        if (!withVideo) {
            recorder.videoUnavailable(s.id, "video turned off for this recording")
            return
        }
        val vc = videoCapture
        if (vc == null) {
            recorder.videoUnavailable(s.id, "this tablet cannot record video while the pose detector runs")
            return
        }
        recorder.expectVideo(s.id)
        try {
            activeVideo = vc.output
                .prepareRecording(context, FileOutputOptions.Builder(File(s.dir, "video.mp4")).build())
                .start(ContextCompat.getMainExecutor(context)) { e ->
                    when (e) {
                        is VideoRecordEvent.Start -> recorder.videoStarted(s.id, "video.mp4", SystemClock.elapsedRealtimeNanos())
                        is VideoRecordEvent.Finalize -> recorder.videoFinished(
                            s.id, s.dir, e.recordingStats.recordedDurationNanos,
                            if (e.hasError()) "error ${e.error}: ${e.cause?.message ?: "unknown"}" else null
                        )
                    }
                }
        } catch (e: Exception) {
            recorder.videoUnavailable(s.id, e.message ?: e.javaClass.simpleName)
        }
    }

    fun stopRecording() {
        activeVideo?.stop()
        activeVideo = null
        val end = SystemClock.elapsedRealtimeNanos()
        val s = recorder.stop(end) ?: return
        session = null
        activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        recordMessage = "Saving ${s.id} · ${formatDuration(end - s.startedNs)} · " +
            "${recorder.frames.get()} frames · IMU L ${recorder.imuLeft.get()} / R ${recorder.imuRight.get()}…"
    }

    // Tablet battery (and the bands' battery voltage) for battery.csv.
    fun logBattery() {
        val b = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = b?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = b?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val pct = if (level >= 0 && scale > 0) level * 100 / scale else -1
        val tempC = (b?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -10) ?: -10) / 10.0
        val plugged = (b?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        recorder.battery(SystemClock.elapsedRealtimeNanos(), pct, tempC, plugged,
            imu.left.value.battery?.millivolts ?: -1, imu.right.value.battery?.millivolts ?: -1)
    }

    // Guides the performer through a performance test (TestProtocol.kt) while a session is recorded.
    // Cancelled when the recording stops, whether the test finished it or Stop was pressed.
    LaunchedEffect(session) {
        if (session == null) return@LaunchedEffect
        runPerformanceTest(activeTest, engine, recorder, ::logBattery, { testOverlay = it }) { stopRecording() }
    }

    DisposableEffect(Unit) {
        recorder.onSaved = { id, location ->
            activity.runOnUiThread {
                recordMessage = recordMessage?.takeIf { it.contains(id) }?.removePrefix("Saving ")?.removeSuffix("…")
                    .let { summary -> "Saved ${summary ?: id}\nTablet folder: $location" }
            }
        }
        recorder.moveLeftovers()
        imu.onReading = { side, r -> recorder.imu(side, r) }
        imu.onMotion = { side, m, t -> recorder.motion(side, m, t) }
        imu.start()
        onDispose {
            if (recorder.isRecording) { activeVideo?.stop(); recorder.stop(SystemClock.elapsedRealtimeNanos()) }
            imu.onReading = null
            imu.onMotion = null
            imu.stop()
            recorder.close()
            engine.close()
            cameraExecutor.shutdown()
        }
    }

    val status = feedback.firstOrNull { it.role == FeedbackRole.STATUS }

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        // Laid out to be read from where the student stands, 2-3 m away: one big message line on top, the pose
        // to copy and the camera view side by side as large as the screen allows, and a slim control bar.
        // Everything meant to be read up close (instructions, IMU readings, recording) is in the Details panel.
        Column(Modifier.fillMaxSize().systemBarsPadding()) {
            MessageBar(feedback, imu.left.value, imu.right.value, Modifier.fillMaxWidth().height(128.dp).padding(horizontal = 16.dp, vertical = 8.dp))
            Row(
                Modifier.weight(1f).fillMaxWidth().padding(horizontal = 16.dp),
                horizontalArrangement = Arrangement.spacedBy(16.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                // Each pane's width is in proportion to its picture's shape, so both pictures end up the same
                // height and fill their panes with no black bars.
                val referenceAspect = pinnedReference?.bitmap?.let { it.width.toFloat() / it.height } ?: (4f / 3f)
                ReferencePane(
                    pinnedReference,
                    referenceAspect,
                    Modifier.weight(referenceAspect).fillMaxHeight().tutorialAnchor(tutorialAnchors, TutorialTarget.REFERENCE)
                )
                Column(Modifier.weight(cameraAspect).fillMaxHeight()) {
                    PaneLabel(
                        "YOU",
                        statusLine(status),
                        statusColor(status),
                        Modifier.tutorialAnchor(tutorialAnchors, TutorialTarget.FEEDBACK)
                    )
                    // The camera shows its whole image (FIT, not FILL: filling cropped off the top and bottom,
                    // so users stood further back than the detector needs to see their feet).
                    Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                        AndroidView(
                            modifier = Modifier.aspectRatio(cameraAspect).clip(RoundedCornerShape(10.dp)).background(Color(0xFF101713)),
                            factory = { ctx ->
                                PreviewView(ctx).apply {
                                    scaleType = PreviewView.ScaleType.FIT_CENTER
                                    implementationMode = PreviewView.ImplementationMode.PERFORMANCE
                                    val cameraProviderFuture = ProcessCameraProvider.getInstance(ctx)
                                    cameraProviderFuture.addListener({
                                        val provider = cameraProviderFuture.get()
                                        val preview = Preview.Builder().build().also {
                                            it.surfaceProvider = surfaceProvider
                                        }
                                        val analysis = ImageAnalysis.Builder()
                                            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                                            // RGBA frames convert to a Bitmap cheaply, which is what the pose detector reads.
                                            .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                                            .build()
                                        analysis.setAnalyzer(cameraExecutor) { image ->
                                            val receivedNs = SystemClock.elapsedRealtimeNanos()
                                            val upright = image.imageInfo.rotationDegrees % 180 == 0
                                            val aspect = if (upright) image.width.toFloat() / image.height
                                                else image.height.toFloat() / image.width
                                            try {
                                                val latest = engine.analyze(image)
                                                val analysedNs = SystemClock.elapsedRealtimeNanos()
                                                val frame = engine.lastFrame()
                                                // One buzz on both wristbands when a pose has been held correctly.
                                                if (frame?.posePassed == true) {
                                                    imu.vibrate(ImuClient.HapticPattern.POSE_PASSED)
                                                    recorder.haptic(SystemClock.elapsedRealtimeNanos(), ImuClient.HapticPattern.POSE_PASSED.code)
                                                }
                                                val reference = engine.currentReference()
                                                activity.runOnUiThread {
                                                    if (cameraAspect != aspect) cameraAspect = aspect
                                                    if (reference != null) pinnedReference = reference
                                                    feedback.clear()
                                                    feedback.addAll(latest)
                                                    // Recorded here, so the row has when the feedback reached the screen.
                                                    recorder.frame(receivedNs, frame, analysedNs, SystemClock.elapsedRealtimeNanos())
                                                }
                                            } catch (e: Exception) {
                                                activity.runOnUiThread {
                                                    if (feedback.none { it.title == "Detector error" }) {
                                                        feedback.add(
                                                            PoseFeedback(
                                                                "Detector error",
                                                                "The pose engine could not process this frame: ${e.message ?: e.javaClass.simpleName}",
                                                                com.example.poseengine.Severity.WARNING
                                                            )
                                                        )
                                                    }
                                                }
                                            } finally {
                                                image.close()
                                            }
                                        }
                                        // Video for recorded sessions. Mirrored like the preview, so it looks like what the
                                        // performer saw. No audio.
                                        val video = VideoCapture.Builder(
                                            Recorder.Builder().setQualitySelector(
                                                QualitySelector.from(Quality.HD, FallbackStrategy.lowerQualityOrHigherThan(Quality.SD))
                                            ).build()
                                        ).setMirrorMode(MirrorMode.MIRROR_MODE_ON_FRONT_ONLY).build()
                                        try {
                                            provider.unbindAll()
                                            try {
                                                provider.bindToLifecycle(activity, CameraSelector.DEFAULT_FRONT_CAMERA, preview, analysis, video)
                                                videoCapture = video
                                            } catch (_: Exception) {
                                                // Some cameras cannot run preview, analysis and video at once: keep coaching,
                                                // record data without video.
                                                provider.unbindAll()
                                                provider.bindToLifecycle(activity, CameraSelector.DEFAULT_FRONT_CAMERA, preview, analysis)
                                                videoCapture = null
                                            }
                                        } catch (_: Exception) {
                                            activity.runOnUiThread {
                                                feedback.clear()
                                                feedback.add(
                                                    PoseFeedback(
                                                        "Camera unavailable",
                                                        "Could not start the front camera on this device.",
                                                        com.example.poseengine.Severity.WARNING
                                                    )
                                                )
                                            }
                                        }
                                    }, ContextCompat.getMainExecutor(ctx))
                                }
                            }
                        )
                    }
                }
            }
            // How to do the pose, across the full width under both pictures. Up to 3 lines; long instructions
            // shrink (22 sp down to 16 sp) to fit instead of being cut off. The full text is also in Details.
            BasicText(
                pinnedReference?.instruction.orEmpty(),
                style = TextStyle(color = Color(0xFFF2F5F2), lineHeight = 1.25.em),
                autoSize = TextAutoSize.StepBased(minFontSize = 16.sp, maxFontSize = 22.sp, stepSize = 1.sp),
                minLines = 2,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 10.dp)
                    .tutorialAnchor(tutorialAnchors, TutorialTarget.INSTRUCTION)
            )
            BottomBar(
                onPrev = { recorder.event(SystemClock.elapsedRealtimeNanos(), "button_previous", engine.poseIndex()); engine.previous() },
                onRestart = { recorder.event(SystemClock.elapsedRealtimeNanos(), "button_restart", engine.poseIndex()); engine.restart() },
                onSkip = { recorder.event(SystemClock.elapsedRealtimeNanos(), "button_skip", engine.poseIndex()); engine.next() },
                onHelp = { showTutorial = true },
                onDetails = { showDetails = true },
                imuLeft = imu.left.value,
                imuRight = imu.right.value,
                recordingNs = session?.let { nowNs - it.startedNs },
                anchors = tutorialAnchors,
            )
        }

        if (showDetails) {
            DetailsPanel(feedback = feedback, imu = imu, onClose = { showDetails = false }) {
                RecordControls(
                    recording = session != null,
                    elapsedNs = session?.let { nowNs - it.startedNs } ?: 0L,
                    hasVideo = videoCapture != null,
                    message = recordMessage,
                    onRecord = { showRecordDialog = true },
                    onStop = { stopRecording() },
                )
            }
        }

        testOverlay?.let {
            TestOverlay(it, Modifier.align(Alignment.TopCenter).padding(top = 140.dp, start = 16.dp, end = 16.dp))
        }

        if (showRecordDialog) {
            RecordDialog(
                onStart = { performer, notes, test, video ->
                    showRecordDialog = false
                    if (test != PerfTest.NONE) showDetails = false   // the performer needs to see the prompts
                    startRecording(performer, notes, test, video)
                },
                onDismiss = { showRecordDialog = false },
            )
        }

        // Drawn last so it covers everything else.
        if (showTutorial) {
            TutorialOverlay(tutorialAnchors) {
                showTutorial = false
                TutorialPrefs.markSeen(context)
                // The coach keeps running behind the tour; after the first-run tour, start from pose 1.
                if (firstRun) engine.restart()
            }
        }
    }
}

@Composable
private fun ImuCard(title: String, state: ImuClient.State, modifier: Modifier = Modifier) {
    val r = state.reading
    Column(
        modifier = modifier
            .background(Color(0xE6101713), RoundedCornerShape(12.dp))
            .padding(12.dp)
    ) {
        // Title, with the band's battery on the right once it is connected.
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(title, color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f))
            if (r != null) BatteryIndicator(state.battery, state.batterySupported)
        }
        Text(
            state.status,
            color = if (r != null) Color(0xFF78D6A1) else Color(0xFFFFD27A),
            fontSize = 14.sp
        )
        state.battery?.takeIf { r != null }?.let { b ->
            val low = b.percent < BatteryLevel.LOW_PERCENT && !b.charging
            Text(
                when {
                    b.charging -> "Battery %.2f V · charging".format(b.volts)
                    low -> "Battery low (%.2f V): charge this band soon".format(b.volts)
                    else -> "Battery %.2f V".format(b.volts)
                },
                color = if (low) batteryColor(b.percent) else Color(0xFFB8D9C3),
                fontSize = 12.sp
            )
        }
        // The band's own neural network, running on the band: what it thinks this wrist is doing.
        state.motion?.takeIf { r != null }?.let { m ->
            val trained = m.label != ImuClient.Motion.NONE
            Text(
                "MOVEMENT (on-band model)",
                color = Color(0xFFB8D9C3),
                fontSize = 12.sp,
                modifier = Modifier.padding(top = 6.dp)
            )
            Text(
                if (trained) "${m.text}  ${m.confidence}%" else m.text,
                color = when (m.label) {
                    1 -> Color(0xFF78D6A1)      // smooth
                    2 -> Color(0xFFFF9188)      // jerky
                    else -> Color.White
                },
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold
            )
        }
        if (r != null) {
            Text(
                "ACCEL (g)",
                color = Color(0xFFB8D9C3),
                fontSize = 12.sp,
                modifier = Modifier.padding(top = 6.dp)
            )
            Text(
                "x %+.2f  y %+.2f  z %+.2f".format(r.ax, r.ay, r.az),
                color = Color.White,
                fontSize = 20.sp,
                fontFamily = FontFamily.Monospace
            )
            Text(
                "GYRO (°/s)",
                color = Color(0xFFB8D9C3),
                fontSize = 12.sp,
                modifier = Modifier.padding(top = 4.dp)
            )
            Text(
                "x %+.1f  y %+.1f  z %+.1f".format(r.gx, r.gy, r.gz),
                color = Color.White,
                fontSize = 20.sp,
                fontFamily = FontFamily.Monospace
            )
        }
        // Time-sync debug line: measured drift, Bluetooth delay of the latest packet, lost packets.
        state.clock?.let {
            Text(
                it,
                color = Color(0xFFB8D9C3),
                fontSize = 12.sp,
                modifier = Modifier.padding(top = 6.dp)
            )
        }
    }
}

private fun PoseFeedback.isAdjustment() =
    severity == com.example.poseengine.Severity.TIP || severity == com.example.poseengine.Severity.WARNING

@Composable
private fun FeedbackCard(item: PoseFeedback) {
    val accent = when (item.severity) {
        com.example.poseengine.Severity.GOOD -> Color(0xFF78D6A1)
        com.example.poseengine.Severity.TIP -> Color(0xFFFFD27A)
        com.example.poseengine.Severity.WARNING -> Color(0xFFFF9188)
        com.example.poseengine.Severity.INFO -> Color(0xFFB8D9C3)
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF26332B), RoundedCornerShape(10.dp))
            .padding(12.dp)
    ) {
        Text(
            item.title,
            color = accent,
            fontSize = 20.sp,
            fontWeight = FontWeight.SemiBold
        )
        Text(
            item.detail,
            color = Color(0xFFF2F5F2),
            fontSize = 17.sp,
            lineHeight = 23.sp,
            modifier = Modifier.padding(top = 5.dp)
        )
    }
}

/** Two-line heading above each of the side-by-side panes, sized to read from a few meters away. */
@Composable
private fun PaneLabel(
    title: String,
    subtitle: String,
    subtitleColor: Color = Color.White,
    modifier: Modifier = Modifier,
) {
    Column(modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        Text(title, color = Sage, fontSize = 16.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold,
            maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            subtitle,
            color = subtitleColor,
            fontSize = 30.sp,
            lineHeight = 35.sp,
            fontWeight = FontWeight.SemiBold,
            minLines = 2,   // both panes keep the same heading height, so the pictures line up
            maxLines = 2,
            overflow = TextOverflow.Ellipsis
        )
    }
}

/** The pose to copy, as large as the camera view beside it. [aspect] is the picture's width / height. */
@Composable
private fun ReferencePane(ref: ReferenceImage?, aspect: Float, modifier: Modifier = Modifier) {
    Column(modifier) {
        // e.g. "POSE 2/41 · BEGINNING" over "Hands up": the pose's name says what to do with your body.
        val heading = listOfNotNull(ref?.step?.ifEmpty { null }, ref?.movement?.ifEmpty { null })
            .joinToString("  ·  ").uppercase().ifEmpty { "POSE TO COPY" }
        PaneLabel(heading, ref?.title ?: "")
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            Box(
                Modifier.aspectRatio(aspect).clip(RoundedCornerShape(10.dp)).background(PanelBg),
                contentAlignment = Alignment.Center
            ) {
                val bitmap = ref?.bitmap
                if (bitmap != null) {
                    Image(
                        bitmap = bitmap.asImageBitmap(),
                        contentDescription = "Pose to copy",
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxSize()
                    )
                } else {
                    Text(if (ref == null) "Loading…" else "No picture for this pose:\nfollow the instruction below",
                        color = Sage, fontSize = 20.sp, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

/** The live status shown above the camera view: the match score, or that the student isn't fully in view. */
private fun statusLine(status: PoseFeedback?): String = when {
    status == null -> ""
    status.severity == Severity.WARNING -> "Not fully in view"   // the details are in the message bar
    else -> status.detail
}

private fun statusColor(status: PoseFeedback?): Color = when (status?.severity) {
    Severity.GOOD -> Green
    Severity.WARNING -> Red
    else -> Color.White
}

/**
 * One big message across the top, readable from across the room: a "Matched!" announcement, else up to two
 * corrections, else the hold progress while a pose is matched. On the right, the wristbands' verdict on how
 * smoothly the student is moving.
 */
@Composable
private fun MessageBar(
    feedback: List<PoseFeedback>,
    imuLeft: ImuClient.State,
    imuRight: ImuClient.State,
    modifier: Modifier = Modifier,
) {
    val banner = feedback.firstOrNull { it.role == FeedbackRole.BANNER }
    val adjustments = feedback.filter { it.isAdjustment() }.take(2)
    val holding = feedback.firstOrNull { it.role == FeedbackRole.STATUS && it.severity == Severity.GOOD }
    Row(
        modifier.background(PanelBg, RoundedCornerShape(14.dp)).padding(horizontal = 20.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            when {
                banner != null -> BigLine(banner.detail, Green, maxLines = 2)
                adjustments.isNotEmpty() -> Column {
                    adjustments.forEach {
                        BigLine(it.detail, if (it.severity == Severity.WARNING) Red else Color.White,
                            maxLines = if (adjustments.size == 1) 2 else 1)
                    }
                }
                holding != null -> BigLine(holding.detail, Green, maxLines = 2)
            }
        }
        SmoothnessBadge(imuLeft, imuRight)
    }
}

/**
 * The wristbands' own movement classifier (still / smooth / jerky), summed up for both bands. "Jerky" wins if
 * either band said so recently, and names the wrist when only one did. Hidden when no band is streaming or the
 * bands carry no trained model.
 */
@Composable
private fun SmoothnessBadge(left: ImuClient.State, right: ImuClient.State) {
    fun trained(s: ImuClient.State) = s.reading != null && s.motion?.label?.let { it != ImuClient.Motion.NONE } == true
    val bands = listOf(left, right).filter(::trained)
    if (bands.isEmpty()) return
    val jerkyL = trained(left) && left.jerky
    val jerkyR = trained(right) && right.jerky
    val (value, hint, color) = when {
        jerkyL && jerkyR -> Triple("Jerky", "Move more smoothly", Red)
        jerkyL -> Triple("Jerky", "Smooth out your left arm", Red)
        jerkyR -> Triple("Jerky", "Smooth out your right arm", Red)
        bands.any { it.motion?.label == 1 } -> Triple("Smooth", "Nice and steady", Green)
        else -> Triple("Still", "", Sage)
    }
    Column(
        Modifier.padding(start = 16.dp).width(260.dp),
        horizontalAlignment = Alignment.End
    ) {
        Text("MOVEMENT", color = Sage, fontSize = 14.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold)
        Text(value, color = color, fontSize = 34.sp, lineHeight = 38.sp, fontWeight = FontWeight.Bold, maxLines = 1)
        if (hint.isNotEmpty()) {
            Text(hint, color = color, fontSize = 18.sp, lineHeight = 22.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun BigLine(text: String, color: Color, maxLines: Int) {
    Text(
        text,
        color = color,
        fontSize = 42.sp,
        lineHeight = 48.sp,
        fontWeight = FontWeight.Bold,
        maxLines = maxLines,
        overflow = TextOverflow.Ellipsis
    )
}

/** Slim bar along the bottom: sequence controls, recording and sensor status, Help and Details. */
@Composable
private fun BottomBar(
    onPrev: () -> Unit,
    onRestart: () -> Unit,
    onSkip: () -> Unit,
    onHelp: () -> Unit,
    onDetails: () -> Unit,
    imuLeft: ImuClient.State,
    imuRight: ImuClient.State,
    recordingNs: Long?,
    anchors: TutorialAnchors,
) {
    Row(
        Modifier.fillMaxWidth().height(64.dp).padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Row(Modifier.tutorialAnchor(anchors, TutorialTarget.CONTROLS)) {
            BarButton("Prev", onPrev)
            BarButton("Restart", onRestart)
            BarButton("Skip", onSkip)
        }
        Spacer(Modifier.weight(1f))
        if (recordingNs != null) {
            Text(
                "● REC ${formatDuration(recordingNs)}",
                color = Red,
                fontSize = 18.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.padding(end = 20.dp)
            )
        }
        ImuDot("IMU L", imuLeft)
        ImuDot("IMU R", imuRight)
        BarButton("? Help", onHelp, Modifier.tutorialAnchor(anchors, TutorialTarget.HELP))
        BarButton("Details", onDetails)
    }
}

@Composable
private fun BarButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    TextButton(onClick = onClick, modifier = modifier) {
        Text(label, color = Sage, fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
    }
}

/** Green when the board is streaming, yellow while searching or connecting. */
@Composable
private fun ImuDot(label: String, state: ImuClient.State) {
    Row(Modifier.padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(12.dp).background(if (state.reading != null) Green else Yellow, CircleShape))
        Text(label, color = Sage, fontSize = 16.sp, modifier = Modifier.padding(start = 6.dp))
    }
}

/**
 * Panel that slides over the right of the screen with everything meant to be read up close: the pose's
 * instructions, key points and common mistakes, session recording, and the live IMU readings.
 */
@Composable
private fun DetailsPanel(
    feedback: List<PoseFeedback>,
    imu: ImuClient,
    onClose: () -> Unit,
    recordControls: @Composable () -> Unit,
) {
    BackHandler(onBack = onClose)
    Box(Modifier.fillMaxSize()) {
        // Tapping the dimmed area closes the panel.
        Box(
            Modifier
                .fillMaxSize()
                .background(Color(0x99000000))
                .pointerInput(Unit) { detectTapGestures { onClose() } }
        )
        Column(
            Modifier
                .align(Alignment.CenterEnd)
                .fillMaxHeight()
                .fillMaxWidth(0.42f)
                .background(Color(0xFF101713))
                .systemBarsPadding()
                .padding(20.dp)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("DETAILS", color = Color.White, fontSize = 22.sp, fontWeight = FontWeight.Bold,
                    modifier = Modifier.weight(1f))
                TextButton(onClick = onClose) { Text("Close", color = Sage, fontSize = 18.sp) }
            }
            feedback
                .filter { it.role == FeedbackRole.GUIDANCE || (it.role == FeedbackRole.OTHER && !it.isAdjustment()) }
                .forEach { FeedbackCard(it) }
            SectionTitle("SESSION RECORDING")
            recordControls()
            SectionTitle("SENSORS")
            ImuCard("LEFT IMU", imu.left.value, Modifier.fillMaxWidth())
            ImuCard("RIGHT IMU", imu.right.value, Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, color = Sage, fontSize = 14.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold,
        modifier = Modifier.padding(top = 8.dp))
}

private val Sage = Color(0xFFB8D9C3)
private val Green = Color(0xFF78D6A1)
private val Yellow = Color(0xFFFFD27A)
private val Red = Color(0xFFFF9188)
private val PanelBg = Color(0xE6101713)
