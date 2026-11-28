package com.yangphago.agent.service

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.yangphago.agent.PhagoApp
import com.yangphago.agent.data.UploadStatus

class RecordingActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val key = intent.getStringExtra(EXTRA_IDEMPOTENCY_KEY) ?: return
        val notificationId = intent.getIntExtra(EXTRA_NOTIFICATION_ID, -1)
        val app = context.applicationContext as PhagoApp

        when (intent.action) {
            ACTION_APPROVE_UPLOAD -> {
                app.historyStore.updateStatus(
                    idempotencyKey = key,
                    status = UploadStatus.QUEUED,
                    errorMessage = null,
                )
                UploadRecordingWorker.enqueue(context, key, replaceExisting = true)
            }
            ACTION_SKIP_UPLOAD -> {
                UploadRecordingWorker.cancel(context, key)
                app.historyStore.updateStatus(
                    idempotencyKey = key,
                    status = UploadStatus.SKIPPED,
                    errorMessage = null,
                )
            }
        }

        if (notificationId != -1) {
            context.getSystemService(NotificationManager::class.java)?.cancel(notificationId)
        }
    }

    companion object {
        const val ACTION_APPROVE_UPLOAD = "com.yangphago.agent.ACTION_APPROVE_UPLOAD"
        const val ACTION_SKIP_UPLOAD = "com.yangphago.agent.ACTION_SKIP_UPLOAD"
        const val EXTRA_IDEMPOTENCY_KEY = "extra_idempotency_key"
        const val EXTRA_NOTIFICATION_ID = "extra_notification_id"
    }
}
