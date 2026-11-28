package com.yangphago.agent.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

enum class UploadStatus {
    PENDING_CONFIRM,
    QUEUED,
    UPLOADING,
    COMPLETED,
    FAILED,
    SKIPPED,
}

data class UploadRecord(
    val idempotencyKey: String,
    val contentUri: String,
    val displayName: String,
    val sizeBytes: Long,
    val durationMs: Long,
    val dateModifiedSec: Long,
    val mode: String,
    val status: UploadStatus,
    val remoteJobId: String?,
    val slackPermalink: String?,
    val errorMessage: String?,
    val updatedAtMs: Long,
)

class UploadHistoryStore(context: Context) :
    SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION) {

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE $TABLE_UPLOADS (
                idempotency_key TEXT PRIMARY KEY,
                content_uri TEXT NOT NULL,
                display_name TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                date_modified_sec INTEGER NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                remote_job_id TEXT,
                slack_permalink TEXT,
                error_message TEXT,
                updated_at_ms INTEGER NOT NULL
            )
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) {
            db.execSQL(
                "ALTER TABLE $TABLE_UPLOADS ADD COLUMN duration_ms INTEGER NOT NULL DEFAULT 0",
            )
        }
    }

    @Synchronized
    fun insertIfAbsent(
        recording: DetectedRecording,
        mode: String,
        initialStatus: UploadStatus = UploadStatus.QUEUED,
    ): Boolean {
        val existing = getByKey(recording.idempotencyKey)
        if (existing != null) return false

        val values = ContentValues().apply {
            put("idempotency_key", recording.idempotencyKey)
            put("content_uri", recording.contentUri)
            put("display_name", recording.displayName)
            put("size_bytes", recording.sizeBytes)
            put("duration_ms", recording.durationMs)
            put("date_modified_sec", recording.dateModifiedSec)
            put("mode", mode)
            put("status", initialStatus.name)
            put("updated_at_ms", System.currentTimeMillis())
        }
        val rowId = writableDatabase.insertWithOnConflict(
            TABLE_UPLOADS,
            null,
            values,
            SQLiteDatabase.CONFLICT_IGNORE,
        )
        return rowId != -1L
    }

    @Synchronized
    fun updateStatus(
        idempotencyKey: String,
        status: UploadStatus,
        remoteJobId: String? = null,
        slackPermalink: String? = null,
        errorMessage: String? = null,
    ) {
        val values = ContentValues().apply {
            put("status", status.name)
            if (remoteJobId != null) put("remote_job_id", remoteJobId)
            if (slackPermalink != null) put("slack_permalink", slackPermalink)
            put("error_message", errorMessage)
            put("updated_at_ms", System.currentTimeMillis())
        }
        writableDatabase.update(
            TABLE_UPLOADS,
            values,
            "idempotency_key = ?",
            arrayOf(idempotencyKey),
        )
    }

    @Synchronized
    fun getByKey(idempotencyKey: String): UploadRecord? {
        readableDatabase.query(
            TABLE_UPLOADS,
            null,
            "idempotency_key = ?",
            arrayOf(idempotencyKey),
            null,
            null,
            null,
            "1",
        ).use { cursor ->
            return if (cursor.moveToFirst()) readCursor(cursor) else null
        }
    }

    /** Returns only items requiring attention or in progress (hides COMPLETED and SKIPPED). */
    @Synchronized
    fun listActive(limit: Int = 50): List<UploadRecord> {
        val items = mutableListOf<UploadRecord>()
        readableDatabase.query(
            TABLE_UPLOADS,
            null,
            "status NOT IN (?, ?)",
            arrayOf(UploadStatus.COMPLETED.name, UploadStatus.SKIPPED.name),
            null,
            null,
            "updated_at_ms DESC",
            limit.toString(),
        ).use { cursor ->
            while (cursor.moveToNext()) {
                items.add(readCursor(cursor))
            }
        }
        return items
    }

    private fun readCursor(cursor: android.database.Cursor): UploadRecord {
        return UploadRecord(
            idempotencyKey = cursor.getString(cursor.getColumnIndexOrThrow("idempotency_key")),
            contentUri = cursor.getString(cursor.getColumnIndexOrThrow("content_uri")),
            displayName = cursor.getString(cursor.getColumnIndexOrThrow("display_name")),
            sizeBytes = cursor.getLong(cursor.getColumnIndexOrThrow("size_bytes")),
            durationMs = cursor.getLong(cursor.getColumnIndexOrThrow("duration_ms")),
            dateModifiedSec = cursor.getLong(cursor.getColumnIndexOrThrow("date_modified_sec")),
            mode = cursor.getString(cursor.getColumnIndexOrThrow("mode")),
            status = UploadStatus.valueOf(cursor.getString(cursor.getColumnIndexOrThrow("status"))),
            remoteJobId = cursor.getString(cursor.getColumnIndexOrThrow("remote_job_id")),
            slackPermalink = cursor.getString(cursor.getColumnIndexOrThrow("slack_permalink")),
            errorMessage = cursor.getString(cursor.getColumnIndexOrThrow("error_message")),
            updatedAtMs = cursor.getLong(cursor.getColumnIndexOrThrow("updated_at_ms")),
        )
    }

    companion object {
        private const val DB_NAME = "phago_agent_local.db"
        private const val DB_VERSION = 2
        private const val TABLE_UPLOADS = "uploads"
    }
}
