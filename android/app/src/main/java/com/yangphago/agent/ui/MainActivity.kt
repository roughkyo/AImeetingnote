package com.yangphago.agent.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.yangphago.agent.PhagoApp
import com.yangphago.agent.data.PhagoApiClient
import com.yangphago.agent.data.UploadRecord
import com.yangphago.agent.data.UploadStatus
import com.yangphago.agent.service.RecordingMonitorService
import com.yangphago.agent.service.UploadRecordingWorker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = application as PhagoApp
        setContent {
            MaterialTheme {
                PhagoMainScreen(app = app)
            }
        }
    }
}

private val MODE_OPTIONS = listOf(
    "standard" to "기본",
    "detailed" to "상세",
    "brief" to "약식",
    "all" to "전체(3종)",
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PhagoMainScreen(app: PhagoApp) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val scope = rememberCoroutineScope()
    val settings = app.settingsStore
    val history = app.historyStore

    var serverUrl by remember { mutableStateOf(settings.serverUrl) }
    var apiKey by remember { mutableStateOf(settings.apiKey) }
    var folderFilter by remember { mutableStateOf(settings.folderFilter) }
    var selectedMode by remember { mutableStateOf(settings.defaultMode) }
    var monitorEnabled by remember { mutableStateOf(settings.monitorEnabled) }
    var statusMessage by remember { mutableStateOf("준비됨 · Slack 채널 YOUR_SLACK_CHANNEL_ID") }
    var records by remember { mutableStateOf(history.listActive()) }

    fun refreshRecords() {
        scope.launch {
            records = withContext(Dispatchers.IO) { history.listActive() }
        }
    }

    val requiredPermissions = remember {
        buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                add(Manifest.permission.READ_MEDIA_AUDIO)
                add(Manifest.permission.POST_NOTIFICATIONS)
            } else {
                add(Manifest.permission.READ_EXTERNAL_STORAGE)
            }
        }.toTypedArray()
    }

    fun hasRequiredPermissions(): Boolean {
        return requiredPermissions.all { perm ->
            ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { result ->
        val allGranted = result.values.all { it }
        statusMessage = if (allGranted) {
            "권한 허용 완료. 이제 자동 감시를 켤 수 있습니다."
        } else {
            "오디오 읽기 또는 알림 권한이 필요합니다."
        }
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                refreshRecords()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    // Auto-refresh while uploads are in flight so completed items disappear immediately.
    LaunchedEffect(records) {
        val hasInFlight = records.any {
            it.status == UploadStatus.QUEUED || it.status == UploadStatus.UPLOADING
        }
        if (hasInFlight) {
            delay(2000L)
            records = withContext(Dispatchers.IO) { history.listActive() }
        }
    }

    Scaffold { padding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                Text(
                    text = "phago_Agent · Phase 1",
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    text = "30초 이상 자동 전송 · 30초 미만 선택 전송 · Slack(YOUR_SLACK_CHANNEL_ID)",
                    style = MaterialTheme.typography.bodySmall,
                )
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = statusMessage,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.primary,
                )
            }

            item {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text("녹음 자동 감시", fontWeight = FontWeight.SemiBold)
                                Text(
                                    "삼성 음성 녹음 종료 시 자동 감지 (30초 미만은 확인 후 전송)",
                                    style = MaterialTheme.typography.bodySmall,
                                )
                            }
                            Switch(
                                checked = monitorEnabled,
                                onCheckedChange = { enable ->
                                    if (enable && !hasRequiredPermissions()) {
                                        permissionLauncher.launch(requiredPermissions)
                                        return@Switch
                                    }
                                    monitorEnabled = enable
                                    settings.monitorEnabled = enable
                                    if (enable) {
                                        if (settings.watchBaselineSec == 0L) {
                                            settings.watchBaselineSec = System.currentTimeMillis() / 1000L
                                        }
                                        RecordingMonitorService.start(context)
                                        statusMessage = "녹음 자동 감시를 시작했습니다."
                                    } else {
                                        RecordingMonitorService.stop(context)
                                        statusMessage = "녹음 자동 감시를 중지했습니다."
                                    }
                                },
                            )
                        }

                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            OutlinedButton(onClick = {
                                if (!hasRequiredPermissions()) {
                                    permissionLauncher.launch(requiredPermissions)
                                } else {
                                    RecordingMonitorService.scanNow(context)
                                    statusMessage = "새 녹음 파일을 스캔했습니다."
                                    scope.launch {
                                        delay(800L)
                                        records = withContext(Dispatchers.IO) { history.listActive() }
                                    }
                                }
                            }) {
                                Text("지금 스캔")
                            }
                            OutlinedButton(onClick = {
                                val intent = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS).apply {
                                    data = Uri.parse("package:${context.packageName}")
                                }
                                runCatching { context.startActivity(intent) }.onFailure {
                                    context.startActivity(
                                        Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS),
                                    )
                                }
                            }) {
                                Text("배터리 절전 제외")
                            }
                            OutlinedButton(onClick = { refreshRecords() }) {
                                Text("새로고침")
                            }
                        }
                    }
                }
            }

            item {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text("서버 및 회의록 설정", fontWeight = FontWeight.SemiBold)

                        OutlinedTextField(
                            value = serverUrl,
                            onValueChange = { serverUrl = it },
                            label = { Text("백엔드 서버 URL") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )

                        OutlinedTextField(
                            value = apiKey,
                            onValueChange = { apiKey = it },
                            label = { Text("X-API-Key") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            modifier = Modifier.fillMaxWidth(),
                        )

                        OutlinedTextField(
                            value = folderFilter,
                            onValueChange = { folderFilter = it },
                            label = { Text("감시 폴더 (비우면 전체 녹음)") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )

                        Text("기본 회의록 모드", style = MaterialTheme.typography.labelLarge)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            MODE_OPTIONS.forEach { (code, label) ->
                                FilterChip(
                                    selected = selectedMode == code,
                                    onClick = { selectedMode = code },
                                    label = { Text(label) },
                                )
                            }
                        }

                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Button(onClick = {
                                settings.serverUrl = serverUrl
                                settings.apiKey = apiKey
                                settings.folderFilter = folderFilter
                                settings.defaultMode = selectedMode
                                statusMessage = "설정을 저장했습니다."
                            }) {
                                Text("설정 저장")
                            }
                            OutlinedButton(onClick = {
                                scope.launch {
                                    statusMessage = "서버 연결 확인 중..."
                                    val res = withContext(Dispatchers.IO) {
                                        PhagoApiClient(context).checkHealth(serverUrl)
                                    }
                                    statusMessage = res.fold(
                                        onSuccess = { it },
                                        onFailure = { "연결 실패: ${it.message}" },
                                    )
                                }
                            }) {
                                Text("연결 테스트")
                            }
                        }
                    }
                }
            }

            item {
                Text(
                    text = "처리 대기 · 확인 필요 녹음 (${records.size}건)",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                )
            }

            if (records.isEmpty()) {
                item {
                    Text(
                        text = "대기 중인 녹음이 없습니다. 완료된 항목은 목록에서 자동으로 숨겨집니다.",
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            } else {
                items(records, key = { it.idempotencyKey }) { rec ->
                    UploadRecordCard(
                        record = rec,
                        onSendNow = {
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    history.updateStatus(
                                        idempotencyKey = rec.idempotencyKey,
                                        status = UploadStatus.QUEUED,
                                        errorMessage = null,
                                    )
                                }
                                UploadRecordingWorker.enqueue(
                                    context = context,
                                    idempotencyKey = rec.idempotencyKey,
                                    replaceExisting = true,
                                )
                                records = withContext(Dispatchers.IO) { history.listActive() }
                                statusMessage = "${rec.displayName} 전송을 시작했습니다."
                            }
                        },
                        onSkip = {
                            scope.launch {
                                UploadRecordingWorker.cancel(context, rec.idempotencyKey)
                                withContext(Dispatchers.IO) {
                                    history.updateStatus(
                                        idempotencyKey = rec.idempotencyKey,
                                        status = UploadStatus.SKIPPED,
                                        errorMessage = null,
                                    )
                                }
                                records = withContext(Dispatchers.IO) { history.listActive() }
                                statusMessage = "${rec.displayName} 전송을 건너뛰었습니다."
                            }
                        },
                    )
                }
            }
        }
    }
}

private fun formatDurationLabel(durationMs: Long): String {
    if (durationMs <= 0L) return ""
    val totalSec = durationMs / 1000L
    val min = totalSec / 60L
    val sec = totalSec % 60L
    return if (min > 0L) " · ${min}분 ${sec}초" else " · ${sec}초"
}

private fun statusLabel(status: UploadStatus): String = when (status) {
    UploadStatus.PENDING_CONFIRM -> "30초 미만 확인 대기"
    UploadStatus.QUEUED -> "전송 대기"
    UploadStatus.UPLOADING -> "전송 중"
    UploadStatus.FAILED -> "실패"
    UploadStatus.COMPLETED -> "완료"
    UploadStatus.SKIPPED -> "전송 안 함"
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun UploadRecordCard(
    record: UploadRecord,
    onSendNow: () -> Unit,
    onSkip: () -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = "${record.displayName}  [${statusLabel(record.status)}]",
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                text = "모드: ${record.mode} · 크기: ${record.sizeBytes / 1024} KB${formatDurationLabel(record.durationMs)}",
                style = MaterialTheme.typography.bodySmall,
            )
            if (record.status == UploadStatus.PENDING_CONFIRM) {
                Text(
                    text = "30초 미만의 짧은 녹음입니다. Slack으로 전송할지 선택하세요.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
            if (!record.errorMessage.isNullOrBlank()) {
                Text(
                    text = "오류: ${record.errorMessage}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                when (record.status) {
                    UploadStatus.PENDING_CONFIRM -> {
                        Button(onClick = onSendNow) {
                            Text("전송하기")
                        }
                        OutlinedButton(onClick = onSkip) {
                            Text("전송안하기")
                        }
                    }
                    UploadStatus.FAILED -> {
                        Button(onClick = onSendNow) {
                            Text("수동 재전송")
                        }
                        OutlinedButton(onClick = onSkip) {
                            Text("전송안하기")
                        }
                    }
                    UploadStatus.QUEUED, UploadStatus.UPLOADING -> {
                        OutlinedButton(onClick = onSkip) {
                            Text("전송안하기")
                        }
                    }
                    UploadStatus.COMPLETED, UploadStatus.SKIPPED -> Unit
                }
            }
        }
    }
}
