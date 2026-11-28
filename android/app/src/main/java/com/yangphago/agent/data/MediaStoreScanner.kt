package com.yangphago.agent.data

import android.content.ContentUris
import android.content.Context
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.MediaStore

class MediaStoreScanner(private val context: Context) {

    fun scanCompletedRecordings(
        folderFilter: String,
        minModifiedSec: Long = 0L,
        limit: Int = 20,
    ): List<DetectedRecording> {
        val projection = arrayOf(
            MediaStore.Audio.Media._ID,
            MediaStore.Audio.Media.DISPLAY_NAME,
            MediaStore.Audio.Media.RELATIVE_PATH,
            MediaStore.Audio.Media.SIZE,
            MediaStore.Audio.Media.DURATION,
            MediaStore.Audio.Media.DATE_MODIFIED,
            MediaStore.Audio.Media.IS_PENDING,
        )
        val selection = "${MediaStore.Audio.Media.DATE_MODIFIED} >= ?"
        val selectionArgs = arrayOf(minModifiedSec.toString())
        val sortOrder = "${MediaStore.Audio.Media.DATE_MODIFIED} DESC"

        val results = mutableListOf<DetectedRecording>()
        context.contentResolver.query(
            MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
            projection,
            selection,
            selectionArgs,
            sortOrder,
        )?.use { cursor ->
            val idIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media._ID)
            val nameIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DISPLAY_NAME)
            val pathIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.RELATIVE_PATH)
            val sizeIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.SIZE)
            val durationIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DURATION)
            val modIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DATE_MODIFIED)
            val pendingIdx = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.IS_PENDING)

            while (cursor.moveToNext() && results.size < limit) {
                val id = cursor.getLong(idIdx)
                val displayName = cursor.getString(nameIdx)
                val relativePath = cursor.getString(pathIdx)
                val sizeBytes = cursor.getLong(sizeIdx)
                val rawDurationMs = cursor.getLong(durationIdx)
                val dateModifiedSec = cursor.getLong(modIdx)
                val isPending = cursor.getInt(pendingIdx)

                if (!RecordingFilter.isTargetRecording(
                        relativePath = relativePath,
                        displayName = displayName,
                        isPending = isPending,
                        sizeBytes = sizeBytes,
                        folderFilter = folderFilter,
                    )
                ) {
                    continue
                }

                val uriObj = ContentUris.withAppendedId(
                    MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
                    id,
                )
                val durationMs = if (rawDurationMs > 0L) {
                    rawDurationMs
                } else {
                    resolveDurationFallback(uriObj)
                }
                val uri = uriObj.toString()

                results.add(
                    DetectedRecording(
                        contentUri = uri,
                        displayName = displayName.orEmpty(),
                        relativePath = relativePath.orEmpty(),
                        sizeBytes = sizeBytes,
                        durationMs = durationMs,
                        dateModifiedSec = dateModifiedSec,
                        idempotencyKey = RecordingFilter.buildIdempotencyKey(
                            contentUri = uri,
                            sizeBytes = sizeBytes,
                            dateModifiedSec = dateModifiedSec,
                        ),
                    ),
                )
            }
        }
        return results
    }

    private fun resolveDurationFallback(uri: Uri): Long {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(context, uri)
            retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)
                ?.toLongOrNull() ?: 0L
        } catch (_: Exception) {
            0L
        } finally {
            runCatching { retriever.release() }
        }
    }
}
