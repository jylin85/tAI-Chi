package com.example.tai_chi

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.RadioButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private const val PREFS = "recording"
private const val KEY_PERFORMER = "performer"

fun formatDuration(ns: Long): String {
    val total = (ns / 1_000_000_000L).coerceAtLeast(0)
    return "%d:%02d".format(total / 60, total % 60)
}

/** Record / Stop button for the side rail, with the elapsed time and the last saved session. */
@Composable
fun RecordControls(
    recording: Boolean,
    elapsedNs: Long,
    hasVideo: Boolean,
    message: String?,
    onRecord: () -> Unit,
    onStop: () -> Unit,
) {
    Column(Modifier.fillMaxWidth().padding(bottom = 6.dp)) {
        if (recording) {
            Row(
                Modifier.fillMaxWidth().background(Color(0x33FF5A4E), RoundedCornerShape(8.dp)),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    "● REC  ${formatDuration(elapsedNs)}",
                    color = Color(0xFFFF9188),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.padding(start = 12.dp)
                )
                TextButton(onClick = onStop) { Text("■ Stop", color = Color.White, fontSize = 16.sp) }
            }
            if (!hasVideo) {
                Text("Recording data only: this tablet cannot record video at the same time.",
                    color = Color(0xFFFFD27A), fontSize = 12.sp)
            }
        } else {
            TextButton(onClick = onRecord, modifier = Modifier.fillMaxWidth()) {
                Text("● Record session", color = Color(0xFFFF9188), fontSize = 16.sp)
            }
            if (message != null) Text(message, color = Color(0xFF78D6A1), fontSize = 12.sp)
        }
    }
}

/**
 * Asks who is performing, and whether this is one of the performance tests, before a recording starts.
 * The name is remembered for next time. Video is off by default for tests: recording video slows the pose
 * detector down, and the tests measure its speed.
 */
@Composable
fun RecordDialog(
    onStart: (performer: String, notes: String, test: PerfTest, video: Boolean) -> Unit,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences(PREFS, Context.MODE_PRIVATE) }
    var performer by remember { mutableStateOf(prefs.getString(KEY_PERFORMER, "") ?: "") }
    var notes by remember { mutableStateOf("") }
    var test by remember { mutableStateOf(PerfTest.NONE) }
    var video by remember { mutableStateOf(true) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Record a session") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Saves the video, the detected pose for every frame and both bands' readings to this tablet.")
                OutlinedTextField(
                    value = performer, onValueChange = { performer = it },
                    label = { Text("Performer (required)") }, singleLine = true,
                )
                OutlinedTextField(
                    value = notes, onValueChange = { notes = it },
                    label = { Text("Notes, e.g. \"normal speed\", \"mistakes on purpose\"") },
                )
                Text("Performance test", fontWeight = FontWeight.Bold)
                for (t in PerfTest.values()) {
                    Row(
                        Modifier.fillMaxWidth().clickable { test = t; video = t == PerfTest.NONE },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = test == t, onClick = { test = t; video = t == PerfTest.NONE })
                        Column {
                            Text(t.label)
                            Text(t.hint, fontSize = 12.sp, color = Color.Gray)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth().clickable { video = !video }, verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = video, onCheckedChange = { video = it })
                    Text("Also record video (slows the pose detector down)")
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = performer.isNotBlank(),
                onClick = {
                    prefs.edit().putString(KEY_PERFORMER, performer.trim()).apply()
                    onStart(performer, notes, test, video)
                },
            ) { Text("Start recording") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
