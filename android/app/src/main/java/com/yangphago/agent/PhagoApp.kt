package com.yangphago.agent

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import com.yangphago.agent.data.SettingsStore
import com.yangphago.agent.data.UploadHistoryStore

class PhagoApp : Application() {
    lateinit var settingsStore: SettingsStore
        private set
    lateinit var historyStore: UploadHistoryStore
        private set

    override fun onCreate() {
        super.onCreate()
        settingsStore = SettingsStore(this)
        historyStore = UploadHistoryStore(this)
        createNotificationChannels()
    }

    private fun createNotificationChannels() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val monitorChannel = NotificationChannel(
            CHANNEL_MONITOR,
            "녹음 감시 서비스",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "갤럭시 음성 녹음 종료를 백그라운드에서 감지합니다."
        }
        val statusChannel = NotificationChannel(
            CHANNEL_STATUS,
            "회의록 업로드 알림",
            NotificationManager.IMPORTANCE_DEFAULT,
        ).apply {
            description = "녹음 전사 및 Slack 회의록 게시 결과를 알립니다."
        }
        manager.createNotificationChannel(monitorChannel)
        manager.createNotificationChannel(statusChannel)
    }

    companion object {
        const val CHANNEL_MONITOR = "phago_monitor"
        const val CHANNEL_STATUS = "phago_status"
    }
}
