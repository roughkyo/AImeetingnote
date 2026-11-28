package com.yangphago.agent.data

import android.content.Context

class SettingsStore(context: Context) {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString(KEY_SERVER_URL, DEFAULT_SERVER_URL).orEmpty().trimEnd('/')
        set(value) = prefs.edit().putString(KEY_SERVER_URL, value.trim().trimEnd('/')).apply()

    var apiKey: String
        get() = prefs.getString(KEY_API_KEY, "").orEmpty()
        set(value) = prefs.edit().putString(KEY_API_KEY, value.trim()).apply()

    var defaultMode: String
        get() = prefs.getString(KEY_DEFAULT_MODE, DEFAULT_MODE) ?: DEFAULT_MODE
        set(value) = prefs.edit().putString(KEY_DEFAULT_MODE, value).apply()

    var folderFilter: String
        get() = prefs.getString(KEY_FOLDER_FILTER, DEFAULT_FOLDER_FILTER) ?: DEFAULT_FOLDER_FILTER
        set(value) = prefs.edit().putString(KEY_FOLDER_FILTER, value.trim()).apply()

    var monitorEnabled: Boolean
        get() = prefs.getBoolean(KEY_MONITOR_ENABLED, false)
        set(value) = prefs.edit().putBoolean(KEY_MONITOR_ENABLED, value).apply()

    /** Epoch seconds baseline so enabling monitoring does not flood Slack with old recordings. */
    var watchBaselineSec: Long
        get() = prefs.getLong(KEY_WATCH_BASELINE_SEC, 0L)
        set(value) = prefs.edit().putLong(KEY_WATCH_BASELINE_SEC, value).apply()

    companion object {
        private const val PREFS_NAME = "phago_agent_settings"
        private const val KEY_SERVER_URL = "server_url"
        private const val KEY_API_KEY = "api_key"
        private const val KEY_DEFAULT_MODE = "default_mode"
        private const val KEY_FOLDER_FILTER = "folder_filter"
        private const val KEY_MONITOR_ENABLED = "monitor_enabled"
        private const val KEY_WATCH_BASELINE_SEC = "watch_baseline_sec"

        const val DEFAULT_SERVER_URL = "http://192.168.0.10:8000"
        const val DEFAULT_MODE = "standard"
        const val DEFAULT_FOLDER_FILTER = "Recordings/Voice Recorder"
    }
}
