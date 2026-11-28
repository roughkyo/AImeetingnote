# AImeetingnote (phago_Agent) — 갤럭시 녹음 자동 전사 · 회의록 3모드 Slack 봇

안드로이드 스마트폰(Galaxy)에서 기본 음성 녹음이 종료되면, 백그라운드에서 완료된 녹음 파일을 감지해 **Google Gemini API**로 한국어 전체 전사와 **회의록 3종(상세 / 기본 / 약식)**을 생성하고 지정된 **Slack 채널**에 자동 게시하는 개인 자동화 시스템입니다.

- **모바일 앱 (`android/`)**: Kotlin + Jetpack Compose (`phago_Agent`)
- **백엔드 서버 (`backend/`)**: Python 3.12 + FastAPI + `google-genai` + Slack Web API
- **운영 방식**: 로컬 PC 테스트 후 **Google Cloud Run** 24시간 무중단 배포 (무저장 모드 `STORE_TRANSCRIPT=false` · 동기 처리 `SYNC_PROCESSING=true`)

---

## 주요 기능

1. **녹음 종료 자동 감지 (`IS_PENDING=0`)**
   - `MediaStore.Audio`의 `ContentObserver`와 `ForegroundService`로 녹음 저장 완료 시점만 감지합니다.
   - 녹음 진행 중(`IS_PENDING=1`)이거나 0바이트 파일은 무시하며, 로컬 SQLite로 중복 업로드를 차단합니다.
2. **30초 미만 짧은 녹음 선택 전송**
   - **30초 이상**: 녹음 종료 즉시 자동 업로드 및 Slack 게시
   - **30초 미만**: 실수 녹음이나 불필요한 메모를 걸러낼 수 있도록 상단 알림과 앱 화면에 **`전송하기` / `전송안하기`** 버튼을 제공합니다.
3. **완료 자동 숨김 & `전송안하기`**
   - 정상 완료된 녹음과 건너뛴 녹음은 대기 목록에서 자동으로 숨겨져 처리 필요한 항목만 남습니다.
   - 네트워크 오류 시 `WorkManager` 지수 백오프 자동 재시도 및 수동 재전송을 지원합니다.
4. **전체 전사 + 회의록 3모드 (`detailed` / `standard` / `brief` / `all`)**
   - Slack 채널 본문에 선택한 회의록을 게시하고, 스레드에 전체 전사본(3,400자 단위 자동 분할)을 첨부합니다.
5. **보안 및 무저장(Zero-Retention) 설계**
   - 업로드된 임시 오디오와 Gemini Files API 원격 파일은 처리 완료·실패 즉시 `finally` 블록에서 삭제합니다.
   - Cloud Run 배포 시 `STORE_TRANSCRIPT=false`를 기본 적용해 서버 DB에 전사본·회의록 원문을 남기지 않습니다.
   - 모든 보호 API는 `X-API-Key` 헤더(`hmac.compare_digest`) 검증을 통과해야 합니다.

---

## 폴더 구조

```text
AImeetingnote/
├── backend/                          # FastAPI 백엔드 (로컬 & Cloud Run 공용)
│   ├── app/
│   │   ├── main.py                   # REST API & X-API-Key 인증
│   │   ├── config.py                 # 환경변수 설정
│   │   ├── db.py                     # SQLite 작업·멱등성 저장소
│   │   ├── models.py                 # Pydantic 스키마 (회의록 3모드)
│   │   └── services/
│   │       ├── transcriber.py        # Gemini Files API 오디오 전사·요약 + Mock
│   │       ├── slack_poster.py       # Slack 본문 + 스레드 분할 게시 + Mock
│   │       ├── formatter.py          # 회의록 마크다운 포매터
│   │       └── recording_processor.py# 상태 전이·임시파일 즉시 삭제
│   ├── tests/                        # pytest 자동화 테스트 (18개)
│   ├── Dockerfile                    # Cloud Run 무저장·동기 처리 이미지
│   ├── .dockerignore / .gcloudignore # .env 및 임시파일 업로드 차단
│   ├── .env.example                  # 환경변수 템플릿
│   └── requirements.txt
├── android/                          # phago_Agent 안드로이드 앱 (Kotlin + Compose)
│   ├── app/src/main/java/com/yangphago/agent/
│   │   ├── PhagoApp.kt
│   │   ├── data/                     # SettingsStore, UploadHistoryStore, MediaStoreScanner, RecordingFilter, PhagoApiClient
│   │   ├── service/                  # RecordingMonitorService, UploadRecordingWorker, RecordingActionReceiver, BootReceiver
│   │   └── ui/MainActivity.kt        # 설정·권한·절전제외·확인대기/실패 목록 UI
│   └── app/src/test/                 # JVM 단위 테스트 (6개)
└── docs/                             # PRD / TRD / 설계명세서 (민감정보 제거본)
```

---

## 작업 순서 및 설치·실행 가이드

### 사전 준비물
- Python 3.12+, Android Studio (Java 17, Android SDK 35)
- **Google Gemini API 키** (Google AI Studio 발급 — 개인 대화 학습 제외를 위해 유료 결제 연결 권장)
- **Slack Bot Token (`xoxb-...`)**: `chat:write` 권한 부여 후 대상 채널에 Bot 초대
- **Slack 채널 ID**: Slack 웹 URL `https://app.slack.com/client/<WORKSPACE_ID>/<CHANNEL_ID>` 끝부분

---

### 1단계: 백엔드 로컬 실행 및 테스트

```bash
cd backend
python -m pip install -r requirements.txt
```

1. `backend/.env.example`을 `backend/.env`로 복사하고 아래 값을 입력합니다.
   - `API_AUTH_TOKEN`: 앱과 서버가 공유할 임의의 비밀번호(8자 이상)
   - `GEMINI_API_KEY`: Google AI Studio API 키 (`GEMINI_MODEL=gemini-4-hydrogen` 권장)
   - `SLACK_BOT_TOKEN`: `xoxb-...` 봇 토큰
   - `SLACK_CHANNEL_ID`: 게시할 Slack 채널 ID
2. 자동 테스트로 파이프라인 검증 (API 키 없이 Mock 모드로 실행됨):
   ```bash
   python -m pytest -v tests/test_recordings_api.py
   ```
3. 로컬 서버 실행:
   ```bash
   python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
4. **Windows 방화벽 8000 포트 허용** *(방화벽 전체를 끄지 말고 8000 포트만 허용)*:
   ```powershell
   # 관리자 권한 PowerShell에서 실행
   New-NetFirewallRule -DisplayName PhagoAgent_Backend_8000 -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
   ```

---

### 2단계: 안드로이드 앱(`phago_Agent`) 빌드 및 설치

1. Android Studio에서 `android/` 폴더를 열고 **Gradle Sync** 완료 확인
2. 갤럭시 스마트폰에서 **개발자 옵션 → USB 디버깅** 활성화 후 PC와 연결
3. Android Studio 상단 실행(`▷` / `Shift+F10`)으로 기기에 설치
4. 앱 초기 설정:
   - **백엔드 서버 URL**: 로컬 테스트 시 `http://<PC_로컬_IP>:8000` (같은 Wi-Fi)
   - **X-API-Key**: `backend/.env`의 `API_AUTH_TOKEN`과 동일한 문자열
   - **감시 폴더**: `Recordings/Voice Recorder` (삼성 기본 음성 녹음기 경로)
   - **기본 회의록 모드**: `기본` / `상세` / `약식` / `전체(3종)` 중 선택
   - `설정 저장` → `연결 테스트`로 `연결 성공` 확인
   - **`배터리 절전 제외`** 허용 후 **`녹음 자동 감시`** 스위치 ON (오디오·알림 권한 허용)

---

### 3단계: Google Cloud Run 24시간 무중단 배포 (PC 꺼져 있어도 동작)

1. Google Cloud CLI(`gcloud`) 설치 후 로그인 및 GCP 프로젝트 지정:
   ```bash
   gcloud auth login
   gcloud config set project YOUR_GCP_PROJECT_ID
   ```
2. *(AI Studio에서 생성된 프로젝트에서 빌드 권한 오류가 발생할 경우)* 기본 Compute 서비스 계정에 Cloud Build 권한 부여:
   ```bash
   PROJECT_ID="YOUR_GCP_PROJECT_ID"
   PROJECT_NUM=$(gcloud projects describe "$PROJECT_ID" --format="value(projectNumber)")
   SA="${PROJECT_NUM}-compute@developer.gserviceaccount.com"
   for ROLE in roles/cloudbuild.builds.builder roles/serviceusage.serviceUsageConsumer roles/artifactregistry.writer roles/logging.logWriter roles/storage.objectAdmin; do
     gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${SA}" --role="$ROLE" --condition=None
   done
   ```
3. 서울 리전(`asia-northeast3`)으로 Cloud Run 배포:
   ```bash
   gcloud run deploy phago-agent      --source ./backend      --region asia-northeast3      --allow-unauthenticated      --timeout 300      --memory 1Gi      --max-instances 3      --set-env-vars "API_AUTH_TOKEN=YOUR_SECRET_TOKEN,GEMINI_API_KEY=YOUR_GEMINI_KEY,GEMINI_MODEL=gemini-4-hydrogen,SLACK_BOT_TOKEN=YOUR_SLACK_BOT_TOKEN,SLACK_CHANNEL_ID=YOUR_SLACK_CHANNEL_ID"
   ```
4. 배포 완료 후 출력된 `https://...run.app` 주소를 `phago_Agent` 앱의 **백엔드 서버 URL**에 입력하고 저장합니다. 이제 PC를 꺼 두어도 LTE/5G 어디서나 24시간 동작합니다.

---

## 실전 구축 시 주의점 (트러블슈팅 기록)

1. **절대 민감정보 커밋 금지**: `.env`, `*.db`, `local.properties`, `*.keystore`는 `.gitignore` / `.dockerignore` / `.gcloudignore`로 차단되어 있으며, 실제 API 키·Slack 토큰은 로컬 `.env` 또는 Cloud Run 환경변수에만 저장해야 합니다.
2. **Windows 방화벽**: 방화벽 전체를 끄지 말고 TCP 8000 포트 인바운드 규칙만 추가합니다. 공용 네트워크 프로필 상태에서도 8000 포트 규칙을 추가하면 로컬 Wi-Fi 테스트가 통과합니다.
3. **Cloud Run `BackgroundTasks` 중단 주의**: Cloud Run 기본 과금 모델은 HTTP 응답 종료 즉시 CPU를 정지하므로 `SYNC_PROCESSING=true` 동기 처리와 타임아웃 300초 설정이 필수입니다.
4. **Linux 슬림 컨테이너 `.m4a` MIME 판별 오류 (`ValueError`)**: `python:3.12-slim` 이미지에는 OS MIME 사전이 없어 `client.files.upload()`만 호출하면 `.m4a` 업로드가 실패합니다. `transcriber.py`의 `AUDIO_MIME_BY_EXT`로 `mime_type="audio/mp4"` 등을 명시해 해결했습니다.
5. **삼성 One UI 절전(Deep Sleep) 대응**: 앱에서 반드시 **배터리 절전 제외**를 허용하고 `ForegroundService`를 유지해야 화면이 꺼진 상태에서도 녹음 종료를 놓치지 않습니다.
6. **Cloud Run 단일 요청 크기 제한**: HTTP/1.1 기준 단일 요청은 최대 32 MiB입니다. 일반적인 `.m4a` 녹음 1시간 이하는 15~25 MB 수준으로 정상 통과합니다.

---

## 라이선스 및 안내
개인 업무 자동화 목적으로 제작된 프로젝트입니다. 실제 사용 시 본인의 API 키·Slack 봇 권한·데이터 보관 정책(Gemini 유료 API 약관 등)을 확인하세요.
