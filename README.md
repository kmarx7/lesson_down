# Lecture Archive

소속 기관 LMS의 강의 영상을 오프라인 보관용으로 내려받는 도구입니다.
로그인 세션을 유지한 브라우저로 강의 페이지를 열어 스트림 정보를 확보한 뒤,
허용된 강의만 저장합니다.

> 접근 권한이 있는 본인의 강의에만 사용하세요. 기관 정책과 저작권을 따릅니다.

**현재 상태: 계획한 12단계 전부 구현됨** — 브라우저 · 세션 · 탐지 · 그룹화 · 판별 ·
판정 · 저장 · 병합 · 이름 · 목록 · 순차 처리 · 웹 UI.

## 요구 사항

- Python 3.11 이상
- FFmpeg — 스트림 판별에 `ffprobe`를 사용합니다 (`brew install ffmpeg`)

## 설치

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Playwright Chromium 설치

의존성 설치 후 브라우저 바이너리를 따로 받아야 합니다.

```bash
playwright install chromium
```

### 환경 변수

```bash
cp .env.example .env
```

`.env`를 열어 `LMS_BASE_URL`을 채웁니다. `.env`는 gitignore 대상입니다.

## 실행

CLI:

```bash
python -m app.main
```

웹 UI:

```bash
python -m app.web          # http://127.0.0.1:8765
python -m app.web --port 9000
```

메뉴가 뜹니다.

```text
Lecture Archive
  1. 브라우저 열기
  2. 강의 페이지 열기 (분석·저장)
  3. 강의 목록 보기
  4. 여러 강의 내려받기
  5. 종료

로그인 세션: 새 프로필 (.../data/browser-profile)
선택>
```

`1`을 고르면 Chromium 창이 열립니다. 창에서 직접 LMS에 로그인한 뒤 콘솔에서
Enter를 누르면 브라우저가 닫히고, 로그인 세션은 프로필에 남습니다.

`2`를 고르면 강의 URL을 묻고, **현재 로그인 세션 그대로** 그 페이지를 연 다음
브라우저가 어떤 미디어를 요청하는지 관찰합니다.

```text
강의 URL (그냥 Enter를 누르면 취소)
> https://example.com/lesson/123

Opening lecture page... https://example.com/lesson/123
```

`http://`와 `https://`만 받습니다. 도메인은 하드코딩되어 있지 않으므로 접근 권한이
있는 어떤 교육 사이트에도 쓸 수 있습니다.

URL의 query string에는 세션 토큰이나 수강 식별자가 들어 있을 수 있어서,
콘솔에는 **query와 fragment를 가린 형태만** 출력됩니다. 라이브러리가 뱉는 오류
메시지에 섞여 나오는 URL도 같은 규칙으로 가려집니다.

## 로그인 유지 확인

1. `python -m app.main` → 헤더에 `새 프로필`이 보입니다.
2. `1`을 눌러 브라우저를 열고, LMS에 **직접 로그인**합니다.
3. 콘솔에서 Enter → 브라우저가 닫힙니다.
4. `2`로 프로그램을 종료합니다.
5. 다시 `python -m app.main` → 헤더가 `이전 세션 있음`으로 바뀝니다.
6. `1`을 눌러 브라우저를 엽니다. **로그인 화면 없이 로그인된 상태여야 합니다.**

`.env`에 `LMS_BASE_URL`을 넣어두면 6번에서 해당 페이지가 바로 열려 확인이 쉽습니다.

세션이 풀렸다면 브라우저에서 다시 로그인하면 됩니다. 이 도구는 아이디·비밀번호·
OTP·토큰을 저장하지 않습니다. 로그인 상태는 Chromium 프로필 안에만 존재합니다.

프로필을 초기화하려면 `data/browser-profile/`을 지우면 됩니다.

## 테스트

```bash
pytest
```

브라우저 창을 실제로 띄우는 부분은 자동 테스트 대상이 아닙니다. 위의
"로그인 유지 확인" 절차가 그 부분의 수동 테스트입니다.

## 네트워크 분석 확인

1. `python -m app.main` → `2` → 접근 권한이 있는 강의 URL 입력.
2. `Network monitoring...`이 뜨면 **브라우저에서 영상을 직접 재생**합니다.
3. 재생이 시작되면 콘솔에 탐지 블록이 뜹니다.

```text
[MEDIA DETECTED]

Host: vod-adaptive-ak.vimeocdn.com
Resource: 51936d55-****.mp4
Status: 206
Content-Type: video/mp4
Range request: yes
Chunk size: 323.0 KB
```

같은 파일의 후속 chunk는 블록을 다시 찍지 않고 `… +25 chunks` 형태로만 알립니다.

Enter를 누르면 감시를 끝내고, 같은 resource UUID로 들어온 range 요청들을 하나의
스트림으로 묶어 요약합니다.

```text
Detected Streams: 2

Stream #1
Resource ID: 51936d55-****.mp4
Kind: unknown
Host: vod-adaptive-ak.vimeocdn.com
Content-Type: video/mp4
Requests: 12
Average chunk: 323.0 KB
Total observed: 3.8 MB / 48.0 MB
Byte range: 0 - 3,969,023

Stream #2
Resource ID: 638e18fe-****.mp4
Kind: unknown
...
```

`Type:`은 MIME이 아니라 **ffprobe가 읽은 컨테이너 메타데이터**로 판정합니다.
`video/mp4`는 컨테이너 형식일 뿐 안에 무엇이 들었는지 알려주지 않기 때문입니다.

| Type | 뜻 |
|---|---|
| `VIDEO` / `AUDIO` | 해당 트랙만 들어 있음 |
| `MUXED` | 영상과 음성이 한 파일에 |
| `UNKNOWN` | 판별 불가. `Reason:` 참조 |
| `PROTECTED` | DRM 감지됨. 다운로드 대상에서 제외 |

`Reason: insufficient MP4 metadata`는 `moov` 박스가 파일 뒤쪽에 있어서
선두 조각만으로는 읽을 수 없다는 뜻입니다.

각 스트림에는 저장 대상으로 쓸 수 있는지에 대한 판정이 함께 붙습니다.

| Eligibility | 뜻 |
|---|---|
| `DOWNLOADABLE` | 보호 신호 없는 일반 미디어, 트랙 확인됨 |
| `PROTECTED` | DRM 감지. 저장 기능 비활성화 |
| `UNSUPPORTED` | 처리하지 않는 포맷 (매니페스트, 미지원 코덱 등) |
| `UNKNOWN` | 정보 부족. **DOWNLOADABLE로 간주하지 않습니다** |

서명된 URL(`exp`·`pathsig`·`hmac`·`token`·`signature`)은 **DRM이 아닙니다.**
평범한 MP4에 걸린 접근 제어일 뿐이라, 이를 보호 신호로 오판하면 모든 강의가
`PROTECTED`가 됩니다. 판정 모듈은 URL을 아예 인자로 받지 않습니다. 서명을
생성·위조·갱신하는 코드는 어디에도 없습니다.

## 스트림 저장

`DOWNLOADABLE`로 판정된 스트림만 저장 대상으로 제시됩니다. 번호를 고르면
`downloads/temp/stream_001.mp4`에 저장됩니다.

브라우저는 하나의 파일을 수백 개의 byte range로 나눠 받습니다. **관찰된 range
요청 하나를 그대로 저장하면 파일의 일부일 뿐입니다.** 그래서 저장 전에 먼저
서버에 물어봅니다.

```text
Access strategy: query-range
Total size: 7,654,763 bytes
Range query parameter: range
```

| 전략 | 뜻 |
|---|---|
| `whole` | 한 번의 GET으로 전체가 옴 |
| `http-range` | `Range:` 헤더를 받아줌 |
| `query-range` | URL의 `?range=start-end`로만 접근 가능 |
| `unavailable` | 일반 HTTP로 전체를 받을 수 없음 |

전략은 **실제 응답으로 판별**하며 추측하지 않습니다. `unavailable`이면 우회를
시도하지 않고 그대로 보고합니다.

다운로드 중에는 `stream_001.mp4.part`로 쓰다가 완료 시에만 이름을 바꿉니다.
중단·만료 시 `.part`가 남고, 잘린 파일이 최종 이름을 갖는 일은 없습니다.

URL이 만료되면 다음과 같이 안내하고 멈춥니다. 우회하지 않습니다.

```text
Media URL expired.
Reload the authorized lecture page and retry.
```

## 병합

VIDEO 스트림과 AUDIO 스트림이 모두 `DOWNLOADABLE`이면 `m`을 골라 둘 다 받아
하나의 MP4로 합칠 수 있습니다. 재인코딩 없이 stream copy만 합니다.

```text
Merge completed.

Video:
H.264
1920x1080

Audio:
AAC
48000 Hz
Stereo

Duration:
00:32:14

Output:
downloads/lecture.mp4
```

FFmpeg가 성공 코드를 반환한 것만으로 끝내지 않습니다. 결과 파일을 다시 ffprobe로
읽어 **video 트랙 1개 이상, audio 트랙 1개 이상, duration 0 초과**를 확인한 뒤에만
최종 이름을 붙입니다. 검증에 실패하면 결과물을 지우고 원본 임시 파일은 남깁니다.

임시 스트림 파일은 병합에 성공해도 기본적으로 **유지**합니다.
`.env`에서 `KEEP_TEMP_FILES=false`로 바꾸면 성공 시에만 삭제합니다.
실패했을 때는 이 설정과 무관하게 항상 남깁니다.

판별에는 각 스트림 **첫 조각의 앞부분 최대 256 KB만** 사용합니다(실측 최소 16 KB).
브라우저가 이미 받은 바이트를 재사용할 뿐, 다시 요청하지 않습니다.

이 단계는 **관찰만** 합니다. 어떤 요청도 재실행하지 않고, 아무것도 내려받지 않습니다.

### 출력에 나오지 않는 것

서명된 CDN URL 전체, `pathsig`·`hmac`·`signature`·`sig`·`token`·`auth`·
`authorization`·`expires`·`exp` 파라미터 값, Cookie 헤더, Authorization 헤더.
파일 이름도 앞 8자만 남기고 가립니다. 이 값들은 콘솔뿐 아니라 **메모리에 저장되는
데이터 모델에도 들어가지 않습니다.**

## 강의 페이지 열기 확인

1. 위의 "로그인 유지 확인"을 마쳐 로그인된 프로필을 만듭니다.
2. `python -m app.main` → `2` 선택.
3. `example.com/lesson` 처럼 스킴이 없는 값을 넣어봅니다 → 거부되고 다시 묻습니다.
4. 접근 권한이 있는 강의 URL을 넣습니다 → 브라우저가 그 페이지를 엽니다.
5. **로그인 화면으로 튕기지 않고 강의 페이지가 그대로 보이면** 세션이 살아 있는 것입니다.
6. 콘솔 출력에 query string이 그대로 찍히지 않는지 확인합니다.

## 디렉터리

| 경로 | 용도 |
|---|---|
| `app/` | 애플리케이션 코드 |
| `data/browser-profile/` | 로그인 세션이 담긴 Playwright 프로필 (커밋 금지) |
| `downloads/` | 내려받은 강의 파일 (커밋 금지) |
| `tests/` | 테스트 |

`data/browser-profile/`과 `downloads/`는 `.gitignore`에 포함되어 있습니다.
로그인 세션과 강의 파일이 저장소에 올라가지 않습니다.

## 강의 목록 보기

메뉴 `3`은 과정 페이지에서 lesson 목록만 읽습니다. **각 lesson을 열지 않고,
영상을 재생하지 않고, 아무것도 내려받지 않습니다.**

```text
Course:
AI 어시스턴트 업무 자동화 실습

Lessons found: 6

[01] 1-1 AI Assistant 이해
[02] 1-2 GPTs
[03] 2-1 LangChain 구조 이해하기
[04] 2-2 PromptTemplate
[05] 3-1 RAG 파이프라인  (접근 불가)
[06] 3-2 벡터 DB  (접근 불가)
```

로그인한 사용자에게 **이미 보이는 DOM의 링크만** 수집합니다. 숨겨진 URL을
추측하거나, lesson ID를 증가시키며 대입하거나, 권한 없는 lesson을 우회하지
않습니다. 접근 불가 항목은 숨기지 않고 그렇게 표시만 합니다.

저장 URL에서는 세션·토큰·서명 파라미터와 fragment를 제거하고, 같은 lesson이
여러 번 링크돼 있으면 처음 것만 남깁니다.

선택적으로 `data/course.json`에 저장할 수 있습니다. **제목과 정규화된 URL만**
들어가며 쿠키·authorization·서명 URL·세션 토큰은 저장하지 않습니다. 이 파일은
gitignore 대상입니다.

### 사이트 어댑터

`app/sites/`에 있습니다. 목록을 셀렉터가 아니라 **URL 모양**으로 찾습니다 —
`/course/*/lecture/*` 처럼 식별자만 다른 링크 무리가 곧 강의 목록입니다. 덕분에
사이트별 마크업을 몰라도 동작하고, 페이지가 개편돼도 잘 깨지지 않습니다.

`goorm.py`는 호스트만 인식하고 추출은 아직 범용 로직에 위임합니다. 로그인된
Goorm DOM을 확인한 적이 없어서, 확인 없이 셀렉터를 지어내지 않았습니다.
목록 조회 시 구조 조사를 켜면 실제 페이지가 어떤 모양인지 출력합니다.

## 여러 강의 내려받기

메뉴 `4`는 과정 페이지에서 목록을 읽고, 고른 강의를 **한 번에 하나씩** 처리합니다.

```text
Course:
AI 어시스턴트 업무 자동화 실습

[x] 01. 1-1 AI Assistant 이해
[ ] 02. 1-2 GPTs
[ ] 03. 2-1 LangChain 구조 이해하기
[-] 04. 3-1 RAG 파이프라인

[x] 이미 받음   [-] 접근 불가   [ ] 미다운로드

선택 (예: 2-4, 2,3,4, all / Enter로 취소)
> 2-3
```

각 강의마다 lesson 페이지를 열고 → 미디어 요청 탐지 → 스트림 그룹화 →
Video/Audio 판별 → 보호 검사 → 저장 → 병합 → **강의 제목으로 저장**합니다.

### 동시 다운로드를 하지 않습니다

강의 하나를 끝내고 다음으로 넘어갑니다. 브라우저 세션과 플레이어 감지가
안정적이고, 서명 URL을 신선할 때 쓰고, 실패 원인이 한 강의로 좁혀지고,
사이트에 주는 부하가 사람이 수강하는 정도에 머뭅니다.

### 자동 재생을 하지 않습니다

사이트나 브라우저 정책이 사용자 동작을 요구하면 우회하지 않고 요청합니다.

```text
Please start the lesson video in the browser.
Press Enter after playback begins.
```

### 실패해도 멈추지 않습니다

```text
Lesson 03 FAILED
Reason: media stream not detected

Continue with Lesson 04.
```

마지막에 요약이 나옵니다.

```text
Course download completed.

Selected: 10
Completed: 8
Skipped: 1
Failed: 1
```

### 이어받기

바이트 단위 resume은 만들지 않았습니다. 서명 URL은 어차피 만료되고, 다시 받는
쪽이 단순합니다. 대신 최종 MP4가 이미 있고 **ffprobe 검증까지 통과하면**
건너뜁니다 — 크래시로 반쯤 쓰인 파일을 완료로 착각하지 않기 위해 검증합니다.

```text
Already downloaded.
Skip.
```

### manifest

`downloads/course-manifest.json`에 강의마다 한 줄씩 기록합니다. 강의 하나가 끝날
때마다 다시 쓰므로 중간에 끊겨도 기록이 남습니다.

제목, canonical lesson URL, 상태, 출력 파일명, 완료 시각만 저장합니다.
**서명 Vimeo URL·쿠키·authorization·세션 토큰은 저장하지 않습니다** — URL에
그런 파라미터가 보이면 쿼리 전체를 떼고 씁니다.

## 웹 UI

```bash
python -m app.web
```

`http://127.0.0.1:8765`에 제어판이 열립니다. 과정 URL을 넣고, 목록에서 체크박스로
고르고, 진행 상황을 실시간으로 봅니다.

**브라우저 창은 여전히 필요합니다.** 로그인과 재생은 사람만 할 수 있는 일이라
웹 UI가 대신하지 않습니다. 이 페이지는 제어판이지 대체물이 아닙니다. 기다려야
하는 지점에서는 프롬프트가 뜨고, 브라우저에서 처리한 뒤 "계속"을 누릅니다.

CLI와 웹 UI는 **같은 러너를 공유**합니다. 사용자 대기 지점만 추상화되어 있어
(`app/prompts.py`) CLI는 stdin에서, 웹은 HTTP 요청에서 기다립니다.

### 로컬 전용입니다

`127.0.0.1`에 바인딩하고 인증이 없습니다. 이 서버는 **LMS 로그인 세션이 담긴
브라우저 프로필을 조작**하므로, 네트워크에 노출하면 그 세션을 넘겨주는 것과
같습니다. `--host`로 바꾸면 경고가 출력됩니다.
