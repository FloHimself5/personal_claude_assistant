package io.github.jarvis.companion.health

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.kit.Button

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
                        Text(stringResource(R.string.hr_title), style = MaterialTheme.typography.headlineSmall)
                        Text(stringResource(R.string.hr_p1))
                        Text(stringResource(R.string.hr_p2))
                        Text(stringResource(R.string.hr_p3))
                        Button(onClick = { finish() }) { Text(stringResource(R.string.ui_close)) }
                    }
                }
            }
        }
    }
}
