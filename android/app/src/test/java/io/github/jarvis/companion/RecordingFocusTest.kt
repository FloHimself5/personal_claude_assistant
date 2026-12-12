package io.github.jarvis.companion

import io.github.jarvis.companion.voice.FocusControl
import io.github.jarvis.companion.voice.RecordingFocus
import org.junit.Assert.assertEquals
import org.junit.Test

class RecordingFocusTest {
    private class Fake(val failRequest: Boolean = false) : FocusControl {
        var requests = 0
        var abandons = 0
        override fun request() { requests++; if (failRequest) error("boom") }
        override fun abandon() { abandons++ }
    }

    @Test fun requestsOnStartAndAbandonsOnStop() {
        val f = Fake()
        val rf = RecordingFocus(f) { true }
        rf.begin(); rf.begin()
        assertEquals(1, f.requests)
        rf.end(); rf.end()
        assertEquals(1, f.abandons)
    }

    @Test fun abandonsOnCancelOrErrorPath() {
        val f = Fake()
        val rf = RecordingFocus(f) { true }
        rf.begin()
        rf.end() // same call the recorder makes when start fails or cancel runs
        assertEquals(1, f.abandons)
    }

    @Test fun switchOffMeansNoRequest() {
        val f = Fake()
        val rf = RecordingFocus(f) { false }
        rf.begin(); rf.end()
        assertEquals(0, f.requests)
        assertEquals(0, f.abandons)
    }

    @Test fun failingRequestDoesNotBreakRecording() {
        val f = Fake(failRequest = true)
        val rf = RecordingFocus(f) { true }
        rf.begin(); rf.end()
        assertEquals(1, f.abandons)
    }

    @Test fun canRecordAgainAfterEnd() {
        val f = Fake()
        val rf = RecordingFocus(f) { true }
        rf.begin(); rf.end(); rf.begin()
        assertEquals(2, f.requests)
    }
}
