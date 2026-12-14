# 보안 뉴스 클리핑

Orca의 Codex 봇이 한국어 보안 뉴스를 검증하고 Discord 정기판과 속보를 발송한다. 정기판은 최대 3건의 모바일 카드와 UTF-8 Markdown을 같은 채널에 순서대로 올린다. 금요일 13:00 전문에는 최근 7일 종합을 추가한다. [포트폴리오와 검증 결과](PORTFOLIO.md) · [출처 검토](SOURCES.md)

## 키 없이 시작하기

Git과 Python 3.10 이상이 필요합니다. Python 표준 라이브러리만 사용합니다. 가상 예제와 단위 테스트는 로컬에서 실행되며 Codex, Orca, Discord 계정이나 API 키가 필요 없습니다. Linux에서 가상 환경 생성이 실패하면 배포판의 Python venv 패키지를 설치하세요.

**Windows PowerShell**

```powershell
git clone https://github.com/dhkstnrh/SecurityNewsClipping.git
Set-Location SecurityNewsClipping
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -B -m unittest -v
& .\.venv\Scripts\python.exe -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
& .\.venv\Scripts\python.exe -B urgent_collector.py --state .smoke/queue.sqlite3 pending
```

**Linux**

```bash
git clone https://github.com/dhkstnrh/SecurityNewsClipping.git
cd SecurityNewsClipping
python3 -m venv .venv
./.venv/bin/python -B -m unittest -v
./.venv/bin/python -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
./.venv/bin/python -B urgent_collector.py --state .smoke/queue.sqlite3 pending
```

테스트는 `OK`, 발송 형식 검사는 `valid briefing`, 새 수집 대기열은 `[]`를 출력합니다. `.smoke/`에는 새 실습용 SQLite만 생성됩니다. 예시 카드는 **예시 기관 고객정보 노출**에 대한 한 건의 가상 사례이며, 전문에는 조치와 최근 7일 타임라인이 들어갑니다. [카드 JSON](examples/card.json) · [Markdown 전문](examples/report.md)

```mermaid
flowchart LR
    A[공개 RSS·API·권고 목록] --> B[Python 수집기]
    B --> C[(SQLite 후보·발송 이력)]
    C --> D[Orca 예약과 Codex 검토]
    D --> E[카드·Markdown]
    E --> F[선택적 Discord 발송]
    F --> C
```

수집·대기열과 모의 발송 검증은 Python CLI로 독립 실행합니다. 공개 피드 상태를 확인하려면 인터넷이 연결된 환경에서 아래의 `scan --probe`를 실행하세요. 정기판·속보 편집과 예약 실행에는 Orca와 인증된 Codex 봇이 필요합니다. 발송 helper는 Orca 없이도 사용할 수 있으며 실발송에만 Discord 웹훅 설정이 필요합니다.

## Orca 자동화 설정

1. 위 키 없는 시작 절차를 완료한다. 아래 예제의 `python`은 준비한 가상 환경의 Python 실행 파일로 바꿀 수 있다.
2. Orca 대상 호스트에서 Codex 봇을 생성·선택한다. CLI 인증 환경과 봇 실행 환경 양쪽에서 Codex 로그인 상태를 확인한다. `codex login status`로 CLI를 확인하고 필요하면 대상 계정에서 로그인한다. Orca에서 봇 채팅의 무해한 일반 응답으로 에이전트 로그인도 확인한다. 봇 홈에 [스킬](skills/daily-security-brief/SKILL.md)을 같은 상대 경로로 복사하고 아래 운영 계약을 봇 README에 추가한다.
3. Discord 서버의 연동에서 웹훅을 만들고 대상 채널 ID를 복사한다. [설정 예제](.env.example)를 프로젝트의 `.env`로 복사해 `DISCORD_WEBHOOK_URL`, `DISCORD_CHANNEL_ID`를 채우거나 두 값을 봇 실행 환경에 설정한다. helper가 전송 직전에 웹훅의 채널을 GET으로 대조한다. 비밀은 사설 파일 또는 환경에 두고 ZIP·로그·채팅에 넣지 않는다.
4. Orca CLI가 로컬 런타임에 연결되는지 확인하고 `orca automations trigger-options --bot <봇 이름> --environment local --json`을 먼저 실행한다. Linux에서는 Orca가 제공한 CLI 이름을 사용한다. 보통 `orca-ide`이며 GNOME의 화면 읽기 프로그램과 구분한다. 속보 전용 봇 채팅을 만든 뒤 `orca bot chats`에서 새 채팅 ID를 얻는다.
5. 아래 명령은 기본적으로 로컬 플랫폼의 Python·절대 경로로 생성 인수를 출력한다. 대상 경로와 채팅을 검토한 뒤 `--create-disabled`로 각 예약을 비활성 상태로 복원한다. 기존 일정이 있다면 새 예약 생성 대신 기존 설정에 필요한 프롬프트와 precheck만 반영한다.

```text
python -B restore_schedule.py daily --bot "<봇 이름>"
python -B restore_schedule.py urgent --bot "<봇 이름>" --chat "<대상 호스트의 전용 채팅 ID>"
```

| 예약 | KST | 대화 | 사전 검사 |
| --- | --- | --- | --- |
| 일간 | 07:30, 13:00 | 매회 독립 | `schedule_health.py --gate`, 60초. cron의 07:00·13:30 휴지 시도는 gate가 건너뜀 |
| 속보 | 02·06·10·14·18·22시 | 기존 전용 채팅 | `urgent_collector.py scan`, 45초 |

두 예약은 `results-to none`이다. 모니터는 45분 유예가 지난 최근 7일 슬롯을 Orca 최근 실행 최대 100건과 대조하고 수동 실행을 제외한다. 휴지·누락·로그인 실패·잠금·30분 이상 지연·사전 검사 실패를 구분한다. 정기판은 카드와 첨부 영수증을 확인한다. 속보 실행은 최종 응답의 `DISCORD_RECEIPT 사건키 버전키`를 장부와 대조하며 근거가 없는 완료는 확인 보류로 표시한다. `--probe`는 현재 조회, `--recorded`는 저장한 최근 100개 슬롯과 최초 장애를 읽는다. 슬롯 기록은 30일간 보존한다. 예정 시각을 제공하는 호출자는 gate에 `--scheduled-at`과 오프셋 포함 ISO 시각을 넘길 수 있다. 현행 cron gate는 실행 시각을 사용하며, 충돌하는 휴지 시각에는 Orca의 `scheduledFor` 이력으로 지연을 판별한다.

### 봇 README에 넣을 운영 계약

> 예약이 가리키는 프로젝트의 daily_prompt.txt와 urgent_prompt.txt, 배포 스킬의 공통 편집 계약을 적용한다. 일간 07:30·13:00 KST는 독립 대화, 속보는 02·06·10·14·18·22시 전용 대화에서 실행한다. 금요일 오후 전문에 고정 순서의 7일 종합을 추가한다. 월요일 오전과 금요일 오후의 재인용은 전문에 싣는다. 공식 변경 시각과 이전 공지 대비 차이를 남기고, 불확실한 Discord 단계는 장부와 영수증을 확인한다.

Linux에서 표준 Python 수집·SQLite·Discord 모의 테스트는 동일한 컴포넌트를 사용한다. 원격 환경을 연결한 경우 그 호스트 내부에서 같은 절차로 새 채팅·경로를 구성한다. 모니터가 확인하는 `local`의 의미는 실행 호스트의 Orca다. 원격 실행 계정, 대화 유지, Orca 서비스 설치, 셸·따옴표, 네트워크와 실예약은 대상 호스트에서 별도로 확인한다. 복원 전에는 `automations create --help`에서 timezone·precheck·runs-in 옵션을 확인한다.

## 선택적 SQLite 이전 및 전환

- 초기 상태는 프로젝트에 상대적인 `.urgent-news/queue.sqlite3`이다. 두 helper와 모니터는 `SECURITY_NEWS_STATE`를 공통으로 사용한다. 실습은 각 CLI의 `--state`로 임시 파일을 지정한다.
- 무중복 전환은 먼저 기존 예약 두 개를 비활성화하고 실행 중인 에이전트가 없는 것을 확인한다. `history --pending`의 각 단계는 Discord에서 해당 메시지 ID를 찾아 `confirm 사건키 버전키 메시지ID`로 대조한다. 정기판의 버전키는 `card` 또는 `report`이다. 확인에는 채널·웹훅·메시지 ID·시도별 참조와 카드 제목·설명·행 또는 첨부 이름·크기가 필요하다. 영수증 근거가 없는 구형 pending은 운영 검토 대상으로 보존한다.
- SQLite는 Python의 `Connection.backup()`을 써 잠금·WAL을 포함한 일관된 사본을 만든다. 다음 명령에서 파일 경로는 프로젝트 외부의 보호된 절대 경로로 바꾸고 목적지가 비어 있는지 확인한다.

```text
python -c "import sqlite3,sys; from pathlib import Path; src=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro', uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); print(dst.execute('PRAGMA integrity_check').fetchone()[0]); dst.close(); src.close()" OLD.sqlite3 NEW.sqlite3
```

- 새 호스트의 장부에서 이전·이후 `history`, `pending`, `timeline`을 비교한 뒤 한 호스트의 두 예약만 활성화한다. DB 이전을 생략하면 이전 발송은 자동으로 대조할 수 없다. 기존 Discord 및 Orca 이력을 확인해 마지막 전달 구간 이후부터 새 환경을 한 번만 재개한다. 과거 회차를 수동 실행하지 않는다. 장부 확인이 불가능할 때는 발송 재개를 유예한다.
- 롤백할 때도 두 쪽을 일단 중지한다. 전환 중 성공·pending 데이터를 포함한 **최신 DB**를 이전 런타임으로 돌려 두고 이전 프롬프트·precheck를 복원한다. 이전 시점의 사본을 덮어쓰면 전환 중 전송한 메시지를 다시 보낼 수 있다. 새 호스트가 비활성인지 확인한 뒤 이전 예약을 켠다.

## 운영과 검증

```text
python -B -m unittest -v
python -B urgent_collector.py scan --probe --details
python -B urgent_collector.py --state isolated.sqlite3 scan --details
python -B urgent_collector.py --state isolated.sqlite3 health
python -B urgent_collector.py --state isolated.sqlite3 pending
python -B schedule_health.py --probe
python -B schedule_health.py --recorded
python -B urgent_discord.py history
python -B urgent_discord.py history --pending
python -B urgent_discord.py timeline
python -B urgent_discord.py timeline --scope legacy
python -B urgent_discord.py timeline --scope pending
python -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
python -B package_release.py release.zip
python -B package_release.py release.zip --check
```

처음 보는 피드 사례의 기본 수집 범위는 36시간이다. KISA 권고는 목록에 표시된 최근 7일의 상세를 다시 확인한다. 상세 조회는 실패 시 한 번 더 요청하고 실패가 남으면 partial로 기록한다. GHSA 후보 지문에는 영향 패키지와 버전 범위, 최초 수정 버전, 공식 철회 및 등급 정보를 포함한다. 수집 단계 마감은 30초, 응답 상한은 8 MiB다. CERT-EU의 소켓 대기는 최대 14초다. 수집 상태는 마지막 완전 성공, 최신 발행 시각과 연속 실패를 보관한다. 실패 또는 부분 실패가 6회 연속이면 장기 장애로 기록한다. 자료 발행이 뜸한 정상 출처는 quiet로 표시한다.

속보는 `claim` → `ack processed/rejected ... --claim ...` 또는 `defer ... --claim ...` 흐름이다. claim은 최대 25건을 시도 횟수가 적은 순서와 오래된 관측 순서로 돌려준다. 4·8·16·24시간 뒤 보류 검토를 재개하며, 만료된 30분 임대의 토큰은 이후 처리에 사용할 수 없다. pending·history·timeline 조회는 최대 200건을 반환한다. 특정 사건·회차는 `history --event`로 찾는다. collector 사전 검사 반환값은 검토 대상 있음 0, 정상·대상 없음 1, 전체 실패 2, 부분 실패 3이다. 코드 0일 때도 health와 stderr에서 부분 실패를 확인할 수 있다.

정기판은 `brief YYYY-MM-DD 0730 카드.json 전문.md` 또는 회차 `1300`을 사용한다. 카드가 명확히 거절된 경우 같은 회차에 수정 카드와 전문을 전달한다. 카드가 성공했고 첨부가 미시도 또는 명확히 거절된 경우 `brief-resume`으로 저장된 첨부를 이어 보낸다. 불확실한 단계는 재전송 전에 영수증을 대조한다. 카드의 각 행은 events의 사건 키로 연결한다. events는 공식 발표 시각 `official_at`, 확인된 `aliases` 및 필요한 경우 구체적인 `canonical_title`을 담는다. 같은 사건과 변경 조합의 발송을 차단한다. 금요일 오후와 월요일 오전의 digest는 전문에 인용한다. `timeline --as-of`는 오프셋이 포함된 기준 시각에서 최근 7일 공식 변경을 조회한다. 날짜만 공개된 항목은 KST 달력 날짜 기준으로 포함한다.

ZIP은 허용목록의 소스·예제·스킬·설정과 예약 템플릿만 담는다. 실사용 DB, .env, 로그, Orca 관리 파일, 운영 ID와 개인 경로를 제외한다. [카드 예제](examples/card.json) · [Markdown 예제](examples/report.md)

## 선택적 Discord 발송

전용 테스트 텍스트 채널에서 웹훅을 설정하세요. PowerShell에서는 `Copy-Item .env.example .env`, Linux에서는 `cp .env.example .env && chmod 600 .env`를 실행하고 로컬 편집기로 두 값을 채웁니다. 환경 변수 값이 같은 이름의 파일 설정보다 우선합니다. Windows에서도 실행 계정만 파일을 읽을 수 있도록 접근 권한을 제한하세요. 웹훅이 노출되면 폐기하고 교체하세요. [Discord 웹훅 문서](https://docs.discord.com/developers/resources/webhook)

위 키 없는 dry-run을 먼저 실행합니다. 테스트 채널에 실제 메시지 두 건(카드와 첨부)을 보내려면 같은 명령에서 `--dry-run`을 제거하고 `brief` 앞에 `--state .smoke/discord.sqlite3`를 넣습니다. 카드와 첨부 두 단계에 같은 장부를 사용하세요. 운영에 적용할 때는 실제 발송 장부를 두 예약이 공유하도록 구성합니다.

## 문제 해결

- 피드 실패 또는 지연은 `scan --probe`로 확인하세요. 일부 출처가 실패해도 다른 출처에서 후보가 있으면 수집 코드는 0일 수 있습니다.
- 예약이 실행되지 않으면 대상 호스트의 Orca 연결, Codex 로그인, KST 예약과 대화 잠금을 확인하세요. `schedule_health.py --probe`에는 Orca 런타임이 필요합니다.
- 발송에 실패하면 웹훅과 채널 ID가 동일한 채널을 가리키는지 확인하세요. 처리 여부가 불확실할 때는 `history --pending`으로 영수증을 대조한 뒤 재개 여부를 판단하세요.

## 라이선스와 외부 자료

저장소의 코드는 기존 [MIT 라이선스](LICENSE)와 저작권 표시를 따릅니다. 기사, 외부 피드와 권고문은 각 발행자의 권리와 이용조건을 따릅니다. 수집·공유 전에 해당 출처의 이용조건과 요청 제한을 확인하고, 배포에는 직접 링크와 독자적으로 작성한 요약을 사용하세요. [수집원과 출처 표기](SOURCES.md)

## 기여 및 보안 신고

변경을 제안할 때 사용 환경, 재현에 필요한 가상 입력, 테스트 결과를 이슈나 PR에 남겨 주세요. 민감한 자료가 포함된 문제는 보안 신고 안내를 따릅니다. [보안 신고](SECURITY.md)

## English overview

SecurityNewsClipping collects public security advisories into SQLite and provides a Korean briefing workflow. The Windows PowerShell and Linux quickstart above runs the Python 3.10+ test suite, validates a fictional Discord briefing offline, and inspects an empty queue. Live feed collection requires internet access. Orca and an authenticated Codex bot are used for scheduled editorial workflows. Discord delivery is optional and requires a dedicated webhook and matching channel ID. Schedules use Asia/Seoul. Keep webhook credentials and local state private. [Sample report](examples/report.md) · [MIT license](LICENSE) · [Security reporting](SECURITY.md)
