# YangphagoAgent 기술 요구사항 문서(TRD)

2026-11-28 · v1.0 확정 · 대상 [PRD v1.0](../02-제품기획/2026-11-28-YangphagoAgent-PRD.md)

---

## 1. 기술 스택 및 아키텍처 결정 근거

| 영역 | 확정 기술 스택 | 선택 근거 및 제외 대안 |
|---|---|---|
| **안드로이드 앱 (`phago_Agent`)** | Kotlin, Jetpack Compose, Android SDK 35 (minSdk 29), OkHttp, WorkManager, SQLite(`UploadHistoryStore`) | 갤럭시 Z 플립6(Android 14–16) 개인용 사이드로드 APK. 1단계 녹음 감지(`MediaStore` + Foreground Service + `WorkManager`)와 3단계 수신 3모드 UI(`InCallService` / `CallScreeningService`)를 단일 앱에 통합. *Windows Phone Link 제외: 공식 API 부재, Bluetooth HFP 오디오 점유 충돌, 외출 시 사용 불가.* |
| **백엔드 서버 (`backend/`)** | Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLite(작업·멱등성·동기화 상태), `google-genai` SDK, `httpx` | 단일 프로세스 비동기 API 서버로 시작. 1단계 오디오 전사/회의록, 2단계 Drive→File Search 동기화·RAG 질의, 3단계 전화 WebSocket 스트림 및 Hermes/Slack 전달을 모듈별로 분리해 단계적 확장. |
| **전사·회의록 LLM (1단계)** | Google Gemini API (`gemini-2.5-flash` 기본, 환경변수로 모델 교체 가능) + Files API 오디오 업로드 + Structured Output(JSON) | `.m4a` 장시간 녹음 파일을 별도 FFmpeg 변환 없이 Gemini Files API로 직접 입력해 한국어 전체 전사 + 3종 회의록을 안정적으로 생성. |
| **RAG 엔진 (2단계)** | Google Drive API v3 (`changes.list` / 폴더 감시) → **Gemini API `File Search Store`** (`gemini-embedding-2`) + 소용량 문서 **Context Caching** 옵션 | 별도 벡터 DB 없이 2초 미만 검색 및 인용 근거 반환. *Google NotebookLM 제외: Enterprise 포함 공식 질의 엔드포인트(`.query`) 미제공, UI 우회 시 실시간 전화 불가.* |
| **실시간 전화 음성 (3단계)** | Gemini Live STT(`gemini-3.5-transcribe-live` 후보) + Google Cloud **Gemini TTS Voice Replication(Preview)** + 양방향 오디오 VoIP/SIP 회선 | Android OS 보안(`CAPTURE_AUDIO_OUTPUT` 시스템 전용)으로 앱 직접 통화 오디오 주입 불가 → **국내 통신사(예: LG U+ 망) 착신전환 + 서버 회선**으로 양방향 스트림 처리. |
| **메신저 허브 (전 단계)** | Slack Web API (`chat.postMessage`, `files.uploadV2` 또는 스레드 답글) → 지정 채널 `YOUR_SLACK_CHANNEL_ID` + 기존 Hermes 에이전트 연동 | 워크스페이스 `YOUR_WORKSPACE_ID`, 채널 `YOUR_SLACK_CHANNEL_ID` 중심. Hermes 게이트웨이와 동일 채널을 공유해 후속 지시·알림을 한 곳에서 처리. |

---

## 2. 단계별 기술 요구사항

### 2.1 Phase 1 (1단계): 갤럭시 녹음 자동 감지 → 전사·회의록 3모드 → Slack

#### 안드로이드 앱 (`android/`)
- **대상 녹음 경로**: 삼성 기본 '음성 녹음' 앱 저장소(`Recordings/Voice Recorder`, 확장자 `.m4a` / `.mp3` / `.wav` / `.3gp` / `.ogg`, `RELATIVE_PATH` 필터링 설정 가능).
- **완료 감지 계약 (`IS_PENDING`)**:
  - `ContentObserver`로 `MediaStore.Audio.Media.EXTERNAL_CONTENT_URI` 변경을 감지.
  - 쿼리 시 `MediaStore.Audio.Media.IS_PENDING == 0` AND `SIZE > 0` 인 항목만 처리 대상으로 확정.
  - 녹음 중 발생하는 다중 `onChange` 이벤트는 디바운스(기본 2초) + 로컬 SQLite(`content_uri` + `file_size` + `date_modified` 조합의 결정적 `idempotency_key`)로 중복 방지.
- **백그라운드 생존성 (Galaxy Z Flip6 One UI 대응)**:
  - Android 13+ `READ_MEDIA_AUDIO` 및 `POST_NOTIFICATIONS` 런타임 권한 요청.
  - 삼성 절전(Deep Sleep)에 의한 감지 누락 방지를 위해 경량 `ForegroundService`(상단 고정 알림) + 배터리 최적화 제외 안내 제공.
  - 실제 파일 업로드는 `ContentResolver.openInputStream(uri)` → `WorkManager`(`NetworkType.CONNECTED`, 지수 백오프 재시도)로 위임.
- **모드 선택 UX**:
  - 앱 설정에서 기본 회의록 모드(`detailed` / `standard` / `brief` / `all`) 선택 가능.
  - 기본값 `standard` 또는 `all` 선택 시 백엔드에 `mode` 파라미터로 전달하며, 앱 이력 화면에서 기존 녹음을 다른 모드로 즉시 재요청 가능.

#### 백엔드 (`backend/`)
- **오디오 처리 파이프라인**:
  1. 멀티파트 업로드 수신 (`POST /api/v1/recordings`) → `idempotency_key` 검사(이미 완료된 키면 기존 결과 반환, 중복 Slack 게시 차단).
  2. 파일 검증: 허용 오디오 MIME/확장자, 최대 용량 제한(기본 200MB), SHA-256 해시 계산.
  3. 백그라운드 태스크로 처리 상태 전이(`QUEUED → TRANSCRIBING → SUMMARIZING → POSTING_SLACK → COMPLETED | FAILED`).
  4. **전사 + 회의록 생성**:
     - Gemini Files API에 오디오 업로드 → 전체 한국어 전사 추출(타임스탬프·화자 구분 가능 시 반영) → `detailed`, `standard`, `brief` 3종 회의록을 구조화된 JSON 스키마로 생성(또는 요청 모드 우선 생성 + 캐싱으로 다른 모드 즉시 전환).
     - Gemini 업로드 임시 파일은 처리 완료/실패 시 `finally` 블록에서 즉시 삭제(원격·로컬 임시 파일 잔존 0건).
  5. **Slack 게시 (`YOUR_SLACK_CHANNEL_ID`)**:
     - 메인 메시지: 녹음 제목·일시·길이·선택된 회의록(Block Kit / Markdown 포맷).
     - 스레드 답글: 전체 전사본(Slack 메시지 3,800자 초과 시 자동 분할 게시) + 요청 시 나머지 모드 회의록 요약.
  6. **Mock/Dry-run 모드 지원**: `LLM_PROVIDER=mock` / `SLACK_PROVIDER=mock` 환경 설정으로 API 키 없이도 전체 E2E 파이프라인·멱등성·오류 복구를 자동 테스트 가능.

---

### 2.2 Phase 2 (2단계): Google Drive 폴더 → Gemini File Search RAG

- **Drive 동기화 계약**:
  - 지정된 `GOOGLE_DRIVE_FOLDER_ID`의 파일 목록을 Google Drive API v3(Service Account 또는 OAuth2 리프레시 토큰)로 주기 폴링(기본 5분) + 수동 즉시 동기화 엔드포인트(`POST /api/v1/rag/sync`) 제공.
  - 지원 포맷: PDF, DOCX, TXT, MD, CSV, Google Docs(텍스트/PDF export).
  - SQLite `rag_documents` 테이블에 `drive_file_id`, `modified_time`, `md5_checksum`, `gemini_document_name`, `status`를 기록해 변경된 파일만 증분 업로드/교체, Drive에서 삭제된 파일은 Store에서도 삭제.
- **인덱싱·검색 계층**:
  - **기본 경로**: Gemini API `File Search Store`(`client.file_search_stores`)에 업로드·인덱싱.
  - **초저지연 옵션**: 전체 문서 토큰 합계가 임계치(예: 100k 토큰) 이하이면 Explicit Context Caching으로 메모리 상주시켜 전화 통화 TTFT를 1.5초 이내로 단축.
- **무환각(Strict Grounding) 강제 규칙**:
  - 시스템 지침에 자료 외 추론·창작 금지 명시.
  - 응답 스키마: `{ "grounded": bool, "answer": str, "citations": [{"file_name": str, "snippet": str}], "fallback_used": bool, "latency_ms": int }`.
  - 근거 청크가 없거나 `grounded == false`이면 백엔드가 강제로 안전 문구(*"제시된 자료에 해당 내용이 없어 확인 후 회신드리겠습니다."*)를 반환.
- **Slack 연동 검증**:
  - Slack 채널(`YOUR_SLACK_CHANNEL_ID`) 또는 API(`POST /api/v1/rag/query`)에서 질문 테스트 및 출처 확인 가능.

---

### 2.3 Phase 3 (3단계): 본인 음성 AI 전화 비서 + `phago_Agent` 수신 3모드 UI

- **통신사(국내 이동통신사/알뜰폰) 제약 및 사전 실측 의무 (`CW01`)**:
  - LG U+ 망 착신전환 부가서비스는 **'미응답시 연결'(무응답 조건부 착신)**은 지원하나, **'통화중/거절 시' 단독 착신 메뉴는 공식 미제공**.
  - 따라서 Phase 3 착수 직전 다음 2가지 동작을 실기기(갤럭시 Z 플립6 + 국내 통신사(예: LG U+ 망))에서 반드시 실측한다:
    1. '미응답시 연결' 활성 상태에서 앱이 `Call.reject()` 호출 시 즉시 착신되는지, 아니면 벨소리 무음(`silenceRinger`) 후 무응답 대기 시간 뒤 착신되는지.
    2. 국내 수신 번호(070/SIP/Twilio 등)로 국내 통신사(예: LG U+ 망) 착신전환이 정상 연결되는지 및 발신번호(Caller ID) 보존 여부.
- **문자보내기 vs AI비서모드 충돌 방지 프로토콜**:
  - 사용자가 `phago_Agent`에서 **'문자보내기'** 선택 시:
    1. 앱이 백엔드 `POST /api/v1/calls/intent`에 `{ caller_number_hash, intent: "SMS_ONLY", ttl_sec: 30 }` 선전송.
    2. 앱이 통화 거절 + `SmsManager`로 선택 템플릿 SMS 발송.
    3. 혹시 착신전환이 트리거되어 전화 서버로 호가 넘어오더라도, 서버가 30초 TTL의 `SMS_ONLY` 의도를 확인하고 AI 응대 없이 즉시 종료(Hangup).
- **통화 오디오 및 AI 응대 파이프라인**:
  - 오디오 변환: 회선 8 kHz μ-law ↔ 16 kHz 16-bit PCM (Gemini Live STT) / 24 kHz PCM (Gemini TTS) → 8 kHz μ-law.
  - **AI 고지 강제**: 통화 수락 직후 사전 합성된 본인 복제 음성 고지 파일(*"안녕하세요. 양파고의 목소리를 바탕으로 만든 AI 비서입니다..."*)을 100% 선재생. 고지 완료·동의 전에는 RAG 질의 금지.
  - **끼어들기(Barge-in)**: 발신자 음성 감지 시 진행 중인 TTS 합성 취소 및 스트림 재생 큐 즉시 비우기.
  - **종료 후 Hermes–Slack 전달**: `call_id` 기준 멱등 처리하여 발신자·용건 요약·RAG Q&A·회신 필요 여부를 Slack 채널(`YOUR_SLACK_CHANNEL_ID`) 및 Hermes에 1건만 게시.

---

## 3. 보안·데이터·운영 요구사항

| ID | 항목 | 구현 기준 |
|---|---|---|
| **T01** | 인증·네트워크 경계 | 앱 ↔ 백엔드 모든 API 요청에 `X-API-Key`(공유 비밀 토큰) 필수 검증. 실운용 시 HTTPS(Tailscale / Cloudflare Tunnel / reverse proxy) 적용. |
| **T02** | 비밀값 관리 | `GEMINI_API_KEY`, `SLACK_BOT_TOKEN`, `API_AUTH_TOKEN`, Google Drive/Cloud 인증 정보는 `.env` 또는 비밀 저장소에만 보관. `.gitignore`에 `.env`, `*.db`, `*.keystore`, 임시 오디오 폴더 명시. |
| **T03** | 임시 파일 정리 | 업로드된 오디오 임시 파일과 Gemini Files API 임시 객체는 처리 완료·실패 즉시 삭제. 작업 종료 시 불필요한 중간 파일 잔존 0건. |
| **T04** | 멱등성 및 장애 격리 | 녹음 업로드(`idempotency_key`), RAG 동기화(`drive_file_id + md5`), 통화 종료(`call_id`) 모두 SQLite 유니크 키로 중복 실행 차단. |
| **T05** | 로그 위생 | 구조화 로그에는 `job_id`, 상태, 경과시간, 오류코드만 기록. API 키, 전체 녹음/통화 원문, 개인 전화번호 원문은 로그에 남기지 않음. |

---

## 4. 단계별 인수 시험 (Acceptance Tests)

### Phase 1 인수 시험 (1차 Claude Code 검수 기준)
| ID | 시험 항목 | 합격 기준 |
|---|---|---|
| **Q1-01** | 녹음 감지 및 `IS_PENDING` 필터링 | `IS_PENDING=1` 무시, `IS_PENDING=0` 감지 후 1회만 업로드 큐 등록. 동일 파일 중복 이벤트 시 추가 업로드 0건. |
| **Q1-02** | 전사 + 회의록 3모드 생성 | 샘플 오디오(모의·실제)에서 전체 전사본 및 `detailed`/`standard`/`brief` 3종 스키마 유효성 검증 통과. 빈 오디오·손상 파일·허용 외 확장자는 400/422 반환. |
| **Q1-03** | Slack 게시 및 멱등성 | `YOUR_SLACK_CHANNEL_ID`에 본문(회의록) + 스레드(전사본, 장문 자동 분할) 게시. 동일 `idempotency_key` 재요청 시 Slack 중복 게시 0건. |
| **Q1-04** | 인증·장애 복구·임시파일 정리 | `X-API-Key` 누락/오류 시 401 반환. Gemini/Slack 오류 시 `FAILED` 상태 기록 및 재시도 엔드포인트로 복구. 처리 후 서버 임시 오디오 잔존 0건. |

### Phase 2 인수 시험 (2차 Claude Code 검수 기준)
| ID | 시험 항목 | 합격 기준 |
|---|---|---|
| **Q2-01** | Drive 폴더 증분 동기화 | 파일 추가·수정·삭제 시 `File Search Store`와 SQLite 상태 일치. 미변경 파일 불필요 재업로드 0건. |
| **Q2-02** | 무환각(Strict Grounding) | 자료 내 질문 10건 정확 응답 + 출처 파일명 포함. 자료 밖 질문 10건에 대해 `grounded=false` 및 지정 보류 문구 100% 반환. |
| **Q2-03** | RAG 응답 지연 | 20회 연속 질의 p95 지연 2.0초 이내(Context Cache 모드 1.5초 이내) 기록. |

### Phase 3 인수 시험 (3차 Claude Code 검수 기준)
| ID | 시험 항목 | 합격 기준 |
|---|---|---|
| **Q3-01** | 국내 통신사(예: LG U+ 망) 착신전환 및 3모드 UI | 플립6에서 3모드 선택 동작, AI비서모드 착신 전환 성공, 문자보내기 시 SMS 발송 + AI 오작동 0건. |
| **Q3-02** | AI 고지·복제 음성·끼어들기 | 연결 직후 AI 고지 100% 재생, 본인 복제 음성 청취 확인, 발화 끼어들기 시 기존 음성 즉시 중단. |
| **Q3-03** | 통화 지연 및 보안 | 발화 종료 → 첫 응답 음성 p95 3.0초 이내, 프롬프트 인젝션(임의 도구 실행 유도) 방어. |
| **Q3-04** | Hermes–Slack 통화 요약 | 정상·끊김·중복 종료 이벤트에서 `YOUR_SLACK_CHANNEL_ID`에 통화 요약 1건만 게시. |

### 공통 보안 시험
| ID | 시험 항목 | 합격 기준 |
|---|---|---|
| **Q0-01** | 비밀값 및 저장소 위생 | Git/코드/로그/작업기록 내 API 키·토큰·음성 키 노출 0건. 불필요 중간 파일 0건. |

---

[제품 요구사항(PRD)](../02-제품기획/2026-11-28-YangphagoAgent-PRD.md) · [설계명세서](2026-11-28-YangphagoAgent-설계명세서.md)
