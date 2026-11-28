package com.yangphago.agent.service

import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.database.ContentObserver
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.yangphago.agent.PhagoApp
import com.yangphago.agent.data.DetectedRecording
import com.yangphago.agent.data.MediaStoreScanner
import com.yangphago.agent.data.RecordingFilter
import com.yangphago.agent.data.UploadStatus
import com.yangphago.agent.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class RecordingMonitorService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var debounceJob: Job? = null
    private var observer: ContentObserver? = null

    override fun onCreate() {
        super.onCreate()
        startAsForeground()
        registerAudioObserver()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_SCAN_NOW) {
            scheduleScan(immediate = true)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        observer?.let { contentResolver.unregisterContentObserver(it) }
        observer = null
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun startAsForeground() {
        val openAppIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(this, PhagoApp.CHANNEL_MONITOR)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("phago_Agent 녹음 감시 중")
            .setContentText("갤럭시 녹음 종료 시 Slack으로 자동 전사·회의록을 전송합니다.")
            .setOngoing(true)
            .setContentIntent(openAppIntent)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun registerAudioObserver() {
        val audioObserver = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean, uri: Uri?) {
                scheduleScan(immediate = false)
            }
        }
        contentResolver.registerContentObserver(
            MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
            true,
            audioObserver,
        )
        observer = audioObserver
    }

    private fun scheduleScan(immediate: Boolean) {
        debounceJob?.cancel()
        debounceJob = scope.launch {
            if (!immediate) {
                delay(DEBOUNCE_MS)
            }
            scanAndEnqueue()
        }
    }

    private fun scanAndEnqueue() {
        val app = application as PhagoApp
        val settings = app.settingsStore
        val history = app.historyStore
        val scanner = MediaStoreScanner(this)

        val completed = scanner.scanCompletedRecordings(
            folderFilter = settings.folderFilter,
            minModifiedSec = settings.watchBaselineSec,
        )
        val mode = settings.defaultMode
        for (recording in completed) {
            val needsConfirm = RecordingFilter.shouldRequireConfirmation(recording.durationMs)
            val initialStatus = if (needsConfirm) {
                UploadStatus.PENDING_CONFIRM
            } else {
                UploadStatus.QUEUED
            }
            val inserted = history.insertIfAbsent(recording, mode, initialStatus)
            if (inserted) {
                if (needsConfirm) {
                    notifyShortRecordingConfirm(recording)
                } else {
                    UploadRecordingWorker.enqueue(this, recording.idempotencyKey)
                }
            }
        }
    }

    private fun notifyShortRecordingConfirm(recording: DetectedRecording) {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val notifId = (recording.idempotencyKey.hashCode() and 0x7FFFFFFF) + 2000
        val seconds = (recording.durationMs / 1000L).coerceAtLeast(1L)

        val openAppIntent = PendingIntent.getActivity(
            this,
            notifId,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val approveIntent = PendingIntent.getBroadcast(
            this,
            notifId + 1,
            Intent(this, RecordingActionReceiver::class.java).apply {
                action = RecordingActionReceiver.ACTION_APPROVE_UPLOAD
                putExtra(RecordingActionReceiver.EXTRA_IDEMPOTENCY_KEY, recording.idempotencyKey)
                putExtra(RecordingActionReceiver.EXTRA_NOTIFICATION_ID, notifId)
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val skipIntent = PendingIntent.getBroadcast(
            this,
            notifId + 2,
            Intent(this, RecordingActionReceiver::class.java).apply {
                action = RecordingActionReceiver.ACTION_SKIP_UPLOAD
                putExtra(RecordingActionReceiver.EXTRA_IDEMPOTENCY_KEY, recording.idempotencyKey)
                putExtra(RecordingActionReceiver.EXTRA_NOTIFICATION_ID, notifId)
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val notification = NotificationCompat.Builder(this, PhagoApp.CHANNEL_STATUS)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("짧은 녹음 감지 (${seconds}초)")
            .setContentText("${recording.displayName} — Slack으로 전송할까요?")
            .setContentIntent(openAppIntent)
            .addAction(0, "전송하기", approveIntent)
            .addAction(0, "전송안하기", skipIntent)
            .setAutoCancel(true)
            .build()

        manager.notify(notifId, notification)
    }

    companion object {
        private const val NOTIFICATION_ID = 1001
        private const val DEBOUNCE_MS = 2000L
        const val ACTION_SCAN_NOW = "com.yangphago.agent.ACTION_SCAN_NOW"

        fun start(context: Context) {
            val intent = Intent(context, RecordingMonitorService::class.java)
            ContextCompat.startForegroundService(context, intent)
        }

        fun scanNow(context: Context) {
            val intent = Intent(context, RecordingMonitorService::class.java).apply {
                action = ACTION_SCAN_NOW
            }
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, RecordingMonitorService::class.java))
        }
    }
}
