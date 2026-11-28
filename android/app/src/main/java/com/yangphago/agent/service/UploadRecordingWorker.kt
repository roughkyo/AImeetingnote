package com.yangphago.agent.service

import android.app.NotificationManager
import android.content.Context
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import com.yangphago.agent.PhagoApp
import com.yangphago.agent.data.PhagoApiClient
import com.yangphago.agent.data.UploadStatus
import java.io.IOException
import java.util.concurrent.TimeUnit

class UploadRecordingWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val key = inputData.getString(KEY_IDEMPOTENCY) ?: return Result.failure()
        val app = applicationContext as PhagoApp
        val settings = app.settingsStore
        val history = app.historyStore

        val record = history.getByKey(key) ?: return Result.failure()
        if (record.status == UploadStatus.COMPLETED || record.status == UploadStatus.SKIPPED) {
            return Result.success()
        }

        val serverUrl = settings.serverUrl
        val apiKey = settings.apiKey
        if (serverUrl.isBlank() || apiKey.isBlank()) {
            history.updateStatus(
                idempotencyKey = key,
                status = UploadStatus.FAILED,
                errorMessage = "서버 URL 또는 API Key가 설정되지 않았습니다.",
            )
            return Result.failure()
        }

        history.updateStatus(idempotencyKey = key, status = UploadStatus.UPLOADING)

        return try {
            val api = PhagoApiClient(applicationContext)
            val remote = api.uploadRecording(
                serverUrl = serverUrl,
                apiKey = apiKey,
                record = record,
            )
            history.updateStatus(
                idempotencyKey = key,
                status = UploadStatus.COMPLETED,
                remoteJobId = remote.jobId,
                slackPermalink = remote.slackPermalink,
                errorMessage = null,
            )
            notifyUser(
                title = "Slack 회의록 전송 완료",
                message = "${record.displayName} (${record.mode}) → YOUR_SLACK_CHANNEL_ID",
            )
            Result.success()
        } catch (exc: IOException) {
            val shouldRetry = runAttemptCount < MAX_RETRIES
            history.updateStatus(
                idempotencyKey = key,
                status = if (shouldRetry) UploadStatus.QUEUED else UploadStatus.FAILED,
                errorMessage = exc.message ?: "네트워크 업로드 오류",
            )
            if (shouldRetry) {
                Result.retry()
            } else {
                notifyUser(
                    title = "녹음 업로드 실패",
                    message = "${record.displayName}: 앱에서 재전송하거나 전송안하기를 선택할 수 있습니다.",
                )
                Result.failure()
            }
        } catch (exc: Exception) {
            history.updateStatus(
                idempotencyKey = key,
                status = UploadStatus.FAILED,
                errorMessage = exc.message ?: exc.javaClass.simpleName,
            )
            Result.failure()
        }
    }

    private fun notifyUser(title: String, message: String) {
        val manager = applicationContext.getSystemService(NotificationManager::class.java) ?: return
        val notification = NotificationCompat.Builder(applicationContext, PhagoApp.CHANNEL_STATUS)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(title)
            .setContentText(message)
            .setAutoCancel(true)
            .build()
        manager.notify(System.currentTimeMillis().toInt(), notification)
    }

    companion object {
        const val KEY_IDEMPOTENCY = "idempotency_key"
        private const val MAX_RETRIES = 3

        private fun uniqueWorkName(idempotencyKey: String): String =
            "upload_${idempotencyKey.hashCode()}"

        fun enqueue(
            context: Context,
            idempotencyKey: String,
            replaceExisting: Boolean = false,
        ) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val request = OneTimeWorkRequestBuilder<UploadRecordingWorker>()
                .setInputData(workDataOf(KEY_IDEMPOTENCY to idempotencyKey))
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                uniqueWorkName(idempotencyKey),
                if (replaceExisting) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP,
                request,
            )
        }

        fun cancel(context: Context, idempotencyKey: String) {
            WorkManager.getInstance(context).cancelUniqueWork(uniqueWorkName(idempotencyKey))
        }
    }
}
