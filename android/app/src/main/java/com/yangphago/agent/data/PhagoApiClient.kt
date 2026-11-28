package com.yangphago.agent.data

import android.content.Context
import android.net.Uri
import android.os.Build
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

data class RemoteJobResult(
    val jobId: String,
    val status: String,
    val slackPermalink: String?,
)

class PhagoApiClient(private val context: Context) {

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .writeTimeout(180, TimeUnit.SECONDS)
        .readTimeout(300, TimeUnit.SECONDS)
        .build()

    fun checkHealth(serverUrl: String): Result<String> {
        return runCatching {
            val request = Request.Builder()
                .url("${serverUrl.trimEnd('/')}/health")
                .get()
                .build()
            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    throw IOException("HTTP ${response.code}: $body")
                }
                val json = JSONObject(body)
                val providers = json.optJSONObject("providers")
                val channel = providers?.optString("slack_channel_id").orEmpty()
                val llm = providers?.optString("llm_provider").orEmpty()
                "연결 성공 (LLM=$llm, Slack=$channel)"
            }
        }
    }

    fun uploadRecording(
        serverUrl: String,
        apiKey: String,
        record: UploadRecord,
    ): RemoteJobResult {
        val uri = Uri.parse(record.contentUri)
        val safeExt = record.displayName.substringAfterLast('.', "m4a")
        val tempFile = File.createTempFile("phago_upload_", ".$safeExt", context.cacheDir)

        try {
            context.contentResolver.openInputStream(uri)?.use { input ->
                tempFile.outputStream().use { output -> input.copyTo(output) }
            } ?: throw IOException("녹음 파일을 열 수 없습니다: ${record.displayName}")

            if (tempFile.length() == 0L) {
                throw IOException("녹음 파일 크기가 0바이트입니다.")
            }

            val recordedAtIso = Instant.ofEpochSecond(record.dateModifiedSec)
                .atZone(ZoneId.systemDefault())
                .format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

            val multipart = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart(
                    "file",
                    record.displayName,
                    tempFile.asRequestBody("audio/*".toMediaType()),
                )
                .addFormDataPart("idempotency_key", record.idempotencyKey)
                .addFormDataPart("mode", record.mode)
                .addFormDataPart("title", record.displayName.substringBeforeLast('.'))
                .addFormDataPart("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
                .addFormDataPart("recorded_at", recordedAtIso)
                .build()

            val request = Request.Builder()
                .url("${serverUrl.trimEnd('/')}/api/v1/recordings")
                .header("X-API-Key", apiKey)
                .post(multipart)
                .build()

            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    throw IOException("업로드 실패 HTTP ${response.code}: $body")
                }
                val json = JSONObject(body)
                return RemoteJobResult(
                    jobId = json.getString("job_id"),
                    status = json.optString("status", "QUEUED"),
                    slackPermalink = json.optString("slack_permalink").ifBlank { null },
                )
            }
        } finally {
            if (tempFile.exists()) {
                tempFile.delete()
            }
        }
    }

    fun regenerateMode(
        serverUrl: String,
        apiKey: String,
        jobId: String,
        mode: String,
    ): Result<String> {
        return runCatching {
            val payload = JSONObject()
                .put("mode", mode)
                .put("post_to_slack", true)
                .toString()
                .toRequestBody("application/json; charset=utf-8".toMediaType())

            val request = Request.Builder()
                .url("${serverUrl.trimEnd('/')}/api/v1/recordings/$jobId/regenerate")
                .header("X-API-Key", apiKey)
                .post(payload)
                .build()

            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    throw IOException("HTTP ${response.code}: $body")
                }
                "Slack 채널에 '$mode' 모드 회의록을 게시했습니다."
            }
        }
    }
}
