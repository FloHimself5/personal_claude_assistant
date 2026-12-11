package io.github.jarvis.companion

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.OrbGallery

/** Debug builds only: the orb debug gallery without pairing, to judge transitions on an emulator (extra "tour"). */
class OrbGalleryActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val tour = intent.getBooleanExtra("tour", false)
        setContent {
            CompanionTheme {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { OrbGallery(startTour = tour) }
            }
        }
    }
}
