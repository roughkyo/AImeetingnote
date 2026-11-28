# YangphagoAgent 설계명세서

2026-11-28 · v1.0 확정 · Phase 1–3 통합 구현 계약

---

## 1. 전체 시스템 아키텍처

```mermaid
flowchart TB
    subgraph Phone["Galaxy Z Flip6 (국내 통신사(예: LG U+ 망)) · phago_Agent 안드로이드 앱"]
        REC["삼성 기본 음성 녹음기<br/>Recordings/Voice Recorder (.m4a)"]
        OBS["MediaStore 감시 + WorkManager<br/>(Phase 1)"]
        CALLUI["수신 전화 3모드 UI<br/>직접받기 / AI비서 / 문자 (Phase 3)"]
        REC -->|"IS_PENDING=0"| OBS
    end

    subgraph Backend["YangphagoAgent 백엔드 (FastAPI · Python 3.12)"]
        API["REST & WebSocket Gateway<br/>(X-API-Key 인증 · SQLite 상태/멱등성)"]
        P1["Phase 1: 오디오 전사·회의록 3모드 서비스"]
        P2["Phase 2: Drive 동기화 · RAG 질의 서비스"]
        P3["Phase 3: 전화 스트림 · AI비서 상태머신"]
        API --> P1
        API --> P2
        API --> P3
    end

    subgraph External["Google & 통신 · 메신저 연동"]
        GDRIVE["Google Drive 지정 RAG 폴더"]
        GEM_AUDIO["Gemini API (오디오 전사 · 회의록)"]
        GEM_RAG["Gemini File Search Store / Context Cache"]
        GEM_VOICE["Gemini Live STT + Gemini TTS (본인 복제 음성)"]
        TEL["국내 통신사(예: LG U+ 망) 착신전환 → VoIP/SIP 회선"]
        SLACK["Slack 채널 YOUR_SLACK_CHANNEL_ID<br/>(기존 Hermes 에이전트 연결)"]
    end

    OBS -->|"HTTPS 멀티파트 업로드"| API
    P1 <--> GEM_AUDIO
    P1 -->|"회의록 본문 + 전사 스레드"| SLACK

    GDRIVE -->|"증분 동기화"| P2
    P2 <--> GEM_RAG
    P2 -.->|"Slack RAG 테스트"| SLACK

    CALLUI -->|"AI비서모드(착신) / 문자모드(Intent)"| TEL
    CALLUI -.->|"Intent 선등록"| API
    TEL <-->|"양방향 오디오 WSS"| P3
    P3 <--> GEM_VOICE
    P3 <-->|"자료 한정 질의"| P2
    P3 -->|"통화 요약 · Q&A"| SLACK
```

---

## 2. Phase 1 상세 설계: 갤럭시 녹음 → 전사·회의록 3모드 → Slack

### 2.1 데이터 흐름 및 상태 전이

```
[녹음 종료 (IS_PENDING=0)]
   → 앱 MediaStore ContentObserver 감지 (2초 디바운스)
   → 앱 SQLite 중복 키(content_uri|size|modified) 검사
   → WorkManager 백그라운드 업로드 (POST /api/v1/recordings)
   → 서버: QUEUED → TRANSCRIBING → SUMMARIZING → POSTING_SLACK → COMPLETED
                                                      └─ 오류 시 FAILED (재시도 가능)
```

### 2.2 REST API 계약 (Phase 1)

모든 요청(헬스체크 제외)은 헤더 `X-API-Key: <API_AUTH_TOKEN>` 필수.

| 메서드 및 경로 | 요청 | 응답 | 비고 |
|---|---|---|---|
| `GET /health` | 없음 | `{"status":"ok","version":"1.0.0","providers":{...}}` | 인증 제외, 연결 테스트용 |
| `POST /api/v1/recordings` | `multipart/form-data`: `file`(오디오), `mode`(`detailed`\|`standard`\|`brief`\|`all`, 기본 `standard`), `idempotency_key`(필수), `recorded_at`(ISO8601 선택), `title`(선택), `device_name`(선택) | `202 Accepted` (또는 기존 완료 시 `200 OK`): `RecordingJobResponse` | 동일 `idempotency_key` 재요청 시 기존 작업 반환(Slack 중복 게시 0건) |
| `GET /api/v1/recordings` | 쿼리 `limit`(기본 20), `status`(선택) | `{"items":[RecordingJobSummary,...]}` | 앱 이력 화면 목록 조회 |
| `GET /api/v1/recordings/{job_id}` | 경로 `job_id` | `RecordingJobDetail` (전사본·3종 회의록·Slack permalink 포함) | 처리 상태 폴링 및 상세 보기 |
| `POST /api/v1/recordings/{job_id}/regenerate` | JSON `{"mode":"detailed"\|"standard"\|"brief","post_to_slack":true}` | `200 OK`: 생성된 회의록 + Slack 결과 | 이미 확보된 전사본으로 다른 모드 회의록 즉시 재생성 |
| `POST /api/v1/recordings/{job_id}/retry` | 없음 | `202 Accepted` | `FAILED` 상태 작업 재실행(원본 오디오 삭제 후라면 재업로드 필요 안내 `409`) |

### 2.3 회의록 3모드 JSON 스키마

```json
{
  "transcript": "전체 한국어 전사 원문...",
  "duration_hint": "약 12분",
  "minutes": {
    "detailed": {
      "title": "회의 제목",
      "overview": "전체 배경 및 요약",
      "agenda_details": [
        {"topic": "안건명", "discussion": "상세 논의 내용", "evidence": "발언 근거"}
      ],
      "decisions": ["확정된 사항"],
      "action_items": [{"owner": "담당자 또는 미정", "task": "할 일", "due": "기한 또는 미정"}],
      "open_questions": ["추가 확인 필요 사항"]
    },
    "standard": {
      "title": "회의 제목",
      "summary_3lines": ["요약 1", "요약 2", "요약 3"],
      "key_points": ["핵심 요점"],
      "decisions": ["결정 사항"],
      "action_items": ["[담당] 할 일 (기한)"]
    },
    "brief": {
      "title": "회의 제목",
      "one_line_summary": "한 줄 핵심 요약",
      "bullets": ["핵심 포인트 1", "핵심 포인트 2", "핵심 포인트 3"],
      "next_action": "당장 해야 할 일 1가지 또는 없음"
    }
  }
}
```

### 2.4 Slack 게시 포맷 (`YOUR_SLACK_CHANNEL_ID`)
1. **메인 메시지 (`chat.postMessage`)**:
   - 헤더: `🎙️ [회의록 · <모드명>] <제목>`
   - 메타: 녹음 일시, 기기(`Galaxy Z Flip6`), 작업 ID
   - 본문: 요청한 모드(`detailed` / `standard` / `brief`)의 구조화된 Markdown. (`mode=all`이면 `standard`를 본문에, `detailed`·`brief`를 스레드에 게시)
2. **스레드 답글 (`thread_ts = 메인 메시지 ts`)**:
   - `📝 전체 전사본`을 3,500자 단위로 안전하게 분할해 순서대로 게시 (`[1/N]`, `[2/N]` 표기).
   - `mode=all`인 경우 상세·약식 회의록도 각각 스레드 답글로 정리.

### 2.5 안드로이드 앱 (`android/`) 내부 구조 (Phase 1 구현 + Phase 3 확장 슬롯)

```
android/
├── settings.gradle.kts
├── build.gradle.kts
└── app/
    ├── build.gradle.kts                     # compileSdk 35, minSdk 29, Compose, WorkManager, SQLite, OkHttp
    └── src/main/
        ├── AndroidManifest.xml              # READ_MEDIA_AUDIO, POST_NOTIFICATIONS, FOREGROUND_SERVICE_DATA_SYNC, INTERNET
        └── java/com/yangphago/agent/
            ├── PhagoApp.kt                  # 알림 채널 초기화, 싱글톤 의존성
            ├── data/
            │   ├── SettingsStore.kt         # 서버 URL, API Key, 기본 회의록 모드, 감시 폴더 필터 (SharedPreferences)
            │   ├── UploadHistoryStore.kt    # SQLite: 감지된 녹음 상태·중복 방지(idempotency_key)
            │   ├── RecordingFilter.kt       # IS_PENDING=0·확장자·폴더 필터 및 멱등 키 생성 (JVM 단위 테스트)
            │   ├── PhagoApiClient.kt        # OkHttp 멀티파트 업로드, 헬스체크, 이력/재생성 호출
            │   └── MediaStoreScanner.kt     # IS_PENDING=0 및 삼성 녹음 경로 필터 쿼리
            ├── service/
            │   ├── RecordingMonitorService.kt # Foreground Service + MediaStore ContentObserver (2초 디바운스)
            │   ├── UploadRecordingWorker.kt   # WorkManager 백그라운드 업로드 + 지수 백오프 재시도
            │   └── BootReceiver.kt            # 재부팅 시 감시 서비스 자동 복원
            └── ui/
                └── MainActivity.kt          # Jetpack Compose: 감시 ON/OFF, 서버 설정, 기본 모드(상세/기본/약식/전체), 업로드 이력 및 수동 전송
```

---

## 3. Phase 2 상세 설계: Google Drive → Gemini File Search RAG

### 3.1 동기화 및 질의 API 계약 (Phase 2)

| 메서드 및 경로 | 요청 | 응답 | 비고 |
|---|---|---|---|
| `POST /api/v1/rag/sync` | `{"force": false}` | `{"added": int, "updated": int, "deleted": int, "total_indexed": int, "store_name": str}` | 지정 Drive 폴더 증분 동기화 |
| `GET /api/v1/rag/documents` | 없음 | `{"documents": [{"drive_file_id", "name", "mime_type", "modified_time", "status"}]}` | 현재 인덱싱된 RAG 자료 목록 |
| `POST /api/v1/rag/query` | `{"question": str, "channel": "voice"\|"slack"\|"api", "max_sentences": int}` | `{"grounded": bool, "answer": str, "citations": [...], "fallback_used": bool, "latency_ms": int}` | `channel="voice"`일 때 전화 응대용 2~3문장 구어체 요약 |
| `POST /api/v1/rag/slack-test` | `{"question": str}` | `200 OK` | 질의 결과를 Slack `YOUR_SLACK_CHANNEL_ID`로 전송해 검수 |

### 3.2 SQLite 스키마 확장 (Phase 2)
- `rag_documents(drive_file_id PK, name, mime_type, md5_checksum, modified_time, gemini_doc_name, status, updated_at)`
- `rag_query_logs(query_id PK, channel, grounded, fallback_used, latency_ms, citation_count, created_at)` *(질문/답변 원문은 정책에 따라 마스킹 또는 미저장 옵션)*

### 3.3 무환각 프롬프트·후처리 계약
1. 모델에 전달하는 시스템 규칙: *"오직 제공된 File Search 문서에 명시된 사실만 사용하여 한국어로 답하라. 문서에 없는 정보는 절대 추측하지 말고 `grounded=false`로 응답하라."*
2. 서버 후처리 검증: `citations`가 비어 있거나 `grounded == false`이면 응답 본문을 고정 문구(*"제시된 자료에 해당 내용이 없어 확인 후 회신드리겠습니다."*)로 강제 치환.

---

## 4. Phase 3 상세 설계: 본인 음성 AI 전화 비서 + 수신 3모드 UI

### 4.1 전화 상태 머신 (`backend/app/services/call_agent.py`)
```
RINGING
  ├─ [App: 직접받기] → USER_ANSWERED (서버 개입 없음)
  ├─ [App: 문자보내기] → POST /api/v1/calls/intent(SMS_ONLY) → 앱 SMS 발송
  │                      (혹시 착신 진입 시 서버가 SMS_ONLY 확인 후 즉시 HANGUP)
  └─ [App: AI비서모드 → 국내 통신사(예: LG U+ 망) 착신전환]
       → CALL_CONNECTED
       → PLAY_DISCLOSURE ("안녕하세요. 양파고의 목소리를 바탕으로 만든 AI 비서입니다...")
       → WAIT_CONSENT (동의 또는 발화 시작)
       → CONVERSATION_LOOP:
            발신자 음성(8kHz μ-law → 16kHz PCM) → Gemini Live STT
            → Phase 2 RAG 질의 (channel="voice", p95 < 2s)
            → Gemini TTS (본인 복제 음성 24kHz PCM → 8kHz μ-law)
            (발신자 끼어들기 시 즉시 TTS 취소 + 재생 큐 flush)
       → CALL_ENDED → 통화 요약 생성 → Hermes / Slack(YOUR_SLACK_CHANNEL_ID) 1회 게시 (call_id 멱등)
```

### 4.2 Phase 3 API 및 앱 확장 계약
- **백엔드 API**:
  - `POST /api/v1/calls/intent`: 앱에서 `SMS_ONLY` / `AI_ASSISTANT` 의도를 30초 TTL로 사전 등록.
  - `POST /api/v1/calls/webhook/incoming`: VoIP/SIP 회선 착신 웹훅(서명 검증 필수) → Media Stream WebSocket URL 반환.
  - `WS /api/v1/calls/stream/{call_id}`: 양방향 오디오 스트림(8 kHz μ-law) 처리.
- **안드로이드 앱 확장 (`android/.../call/`)**:
  - `PhagoInCallService` (`ROLE_DIALER` 또는 오버레이) + `IncomingCallActivity`: 수신 시 **직접 전화받기 / AI비서모드 / 문자보내기** 3버튼 제공.
  - 갤럭시 Z 플립6 접힘 상태 대응: 시스템 알림 액션 버튼(`직접받기` / `AI비서` / `문자`)을 함께 제공해 커버 화면에서도 선택 가능하도록 설계.

---

## 5. 확정 프로젝트 폴더 구조

```
Agent-phago/
├── 01-영상분석/                       # 초기 영상 분석 및 흐름도 문서
├── 02-제품기획/                       # PRD v1.0
├── 03-기술설계/                       # TRD v1.0, 설계명세서 v1.0, 보완명세
├── 04-작업관리/                       # 작업명세서, 단계별 작업기록 (Claude Code 검수 이력 포함)
├── backend/                           # Python FastAPI 통합 백엔드 (Phase 1→2→3 모듈화)
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── db.py
│   │   ├── models/
│   │   ├── routers/
│   │   └── services/
│   ├── tests/                         # pytest 단위·통합 테스트
│   ├── requirements.txt
│   └── .env.example
├── android/                           # phago_Agent 안드로이드 앱 (Kotlin + Compose)
│   ├── app/
│   ├── gradle/
│   ├── build.gradle.kts
│   └── settings.gradle.kts
└── .gitignore
```

---

[제품 요구사항(PRD)](../02-제품기획/2026-11-28-YangphagoAgent-PRD.md) · [기술 요구사항(TRD)](2026-11-28-YangphagoAgent-TRD.md) · [프로젝트 안내](../2026-11-28-YangphagoAgent-프로젝트안내.md)
