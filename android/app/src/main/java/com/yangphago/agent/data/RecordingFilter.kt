package com.yangphago.agent.data

import java.util.Locale

data class DetectedRecording(
    val contentUri: String,
    val displayName: String,
    val relativePath: String,
    val sizeBytes: Long,
    val durationMs: Long,
    val dateModifiedSec: Long,
    val idempotencyKey: String,
)

object RecordingFilter {
    const val SHORT_RECORDING_THRESHOLD_MS = 30_000L

    private val ALLOWED_EXTENSIONS = setOf(
        "m4a", "mp3", "wav", "ogg", "3gp", "aac", "flac", "webm", "mp4",
    )

    fun isTargetRecording(
        relativePath: String?,
        displayName: String?,
        isPending: Int,
        sizeBytes: Long,
        folderFilter: String,
    ): Boolean {
        if (isPending != 0 || sizeBytes <= 0L) return false
        val name = displayName?.trim().orEmpty()
        if (name.isEmpty()) return false

        val ext = name.substringAfterLast('.', "").lowercase(Locale.ROOT)
        if (ext !in ALLOWED_EXTENSIONS) return false

        val normalizedFilter = folderFilter.trim().replace('\\', '/').trim('/')
        if (normalizedFilter.isEmpty()) return true

        val normalizedPath = relativePath.orEmpty().replace('\\', '/').trim('/')
        return normalizedPath.contains(normalizedFilter, ignoreCase = true)
    }

    /** Returns true when recording is shorter than 30 seconds and requires user confirmation. */
    fun shouldRequireConfirmation(
        durationMs: Long,
        thresholdMs: Long = SHORT_RECORDING_THRESHOLD_MS,
    ): Boolean {
        return durationMs in 1L until thresholdMs
    }

    fun buildIdempotencyKey(
        contentUri: String,
        sizeBytes: Long,
        dateModifiedSec: Long,
    ): String {
        return "$contentUri|size=$sizeBytes|mod=$dateModifiedSec"
    }
}
