package io.github.jarvis.companion.health

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.ui.CompanionTheme

/** Shown by Health Connect when the user asks why the app wants health data (privacy policy / rationale). */
class RationaleActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            CompanionTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(
                        Modifier.verticalScroll(rememberScrollState()).padding(24.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Text("Why Jarvis reads health data", style = MaterialTheme.typography.headlineSmall)
                        Text(
                            "Jarvis is your own, self-hosted assistant. With your permission the app reads sleep, " +
                                "heart rate, resting heart rate, steps, workouts, blood oxygen, weight and active " +
                                "calories from Health Connect and sends daily summaries (plus 5-minute heart-rate " +
                                "averages) only to your own Jarvis server over your private network.",
                        )
                        Text(
                            "It is used for your morning briefing, short context hints (for example after a short " +
                                "night) and trends you ask about. Nothing goes to third parties, there is no analytics, " +
                                "and the app never writes to Health Connect.",
                        )
                        Text(
                            "History access lets the app import older data once; background access lets it sync " +
                                "every few hours without opening the app. You can revoke any permission in Health " +
                                "Connect at any time; data already on your server stays there until you delete it.",
                        )
                        Button(onClick = { finish() }) { Text("Close") }
                    }
                }
            }
        }
    }
}
