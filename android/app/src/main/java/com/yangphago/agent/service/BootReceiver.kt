package com.yangphago.agent.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.yangphago.agent.data.SettingsStore

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val settings = SettingsStore(context)
        if (settings.monitorEnabled) {
            RecordingMonitorService.start(context)
        }
    }
}
