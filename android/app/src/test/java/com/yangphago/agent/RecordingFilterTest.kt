package com.yangphago.agent

import com.yangphago.agent.data.RecordingFilter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class RecordingFilterTest {

    @Test
    fun ignoresPendingRecordings() {
        val accepted = RecordingFilter.isTargetRecording(
            relativePath = "Recordings/Voice Recorder/",
            displayName = "20261128_meeting.m4a",
            isPending = 1,
            sizeBytes = 204800L,
            folderFilter = "Recordings/Voice Recorder",
        )
        assertFalse(accepted)
    }

    @Test
    fun acceptsCompletedSamsungVoiceRecording() {
        val accepted = RecordingFilter.isTargetRecording(
            relativePath = "Recordings/Voice Recorder/",
            displayName = "20261128_meeting.m4a",
            isPending = 0,
            sizeBytes = 204800L,
            folderFilter = "Recordings/Voice Recorder",
        )
        assertTrue(accepted)
    }

    @Test
    fun rejectsZeroByteAndNonAudioFiles() {
        assertFalse(
            RecordingFilter.isTargetRecording(
                relativePath = "Recordings/Voice Recorder/",
                displayName = "empty.m4a",
                isPending = 0,
                sizeBytes = 0L,
                folderFilter = "Recordings/Voice Recorder",
            ),
        )
        assertFalse(
            RecordingFilter.isTargetRecording(
                relativePath = "Recordings/Voice Recorder/",
                displayName = "notes.txt",
                isPending = 0,
                sizeBytes = 1024L,
                folderFilter = "Recordings/Voice Recorder",
            ),
        )
    }

    @Test
    fun respectsFolderFilterAndEmptyFilterWildcard() {
        assertFalse(
            RecordingFilter.isTargetRecording(
                relativePath = "Music/Downloads/",
                displayName = "song.mp3",
                isPending = 0,
                sizeBytes = 50000L,
                folderFilter = "Recordings/Voice Recorder",
            ),
        )
        assertTrue(
            RecordingFilter.isTargetRecording(
                relativePath = "Recordings/Call/",
                displayName = "call_01.m4a",
                isPending = 0,
                sizeBytes = 50000L,
                folderFilter = "",
            ),
        )
    }

    @Test
    fun buildsDeterministicIdempotencyKey() {
        val k1 = RecordingFilter.buildIdempotencyKey("content://media/external/audio/media/42", 1024L, 1732800000L)
        val k2 = RecordingFilter.buildIdempotencyKey("content://media/external/audio/media/42", 1024L, 1732800000L)
        val k3 = RecordingFilter.buildIdempotencyKey("content://media/external/audio/media/42", 2048L, 1732800000L)
        assertEquals(k1, k2)
        assertNotEquals(k1, k3)
    }

    @Test
    fun requiresConfirmationOnlyForRecordingsUnder30Seconds() {
        assertTrue(RecordingFilter.shouldRequireConfirmation(1_000L))
        assertTrue(RecordingFilter.shouldRequireConfirmation(15_000L))
        assertTrue(RecordingFilter.shouldRequireConfirmation(29_999L))
        assertFalse(RecordingFilter.shouldRequireConfirmation(30_000L))
        assertFalse(RecordingFilter.shouldRequireConfirmation(120_000L))
        assertFalse(RecordingFilter.shouldRequireConfirmation(0L))
    }
}
