# Orca 자동화

저장소 루트에서 [빠른 시작](../README.md)의 가상 환경을 만든 뒤 해당 플랫폼의 명령을 사용합니다.

1. 위 가상 환경을 준비한다.
2. Orca 대상 호스트에서 Codex 봇을 생성·선택한다. CLI 인증 환경과 봇 실행 환경 양쪽에서 Codex 로그인 상태를 확인한다. `codex login status`로 CLI를 확인하고 필요하면 대상 계정에서 로그인한다. Orca에서 봇 채팅의 무해한 일반 응답으로 에이전트 로그인도 확인한다. 봇 홈에 [스킬](../skills/daily-security-brief/SKILL.md)을 같은 상대 경로로 복사하고 아래 운영 계약을 봇 README에 추가한다.
3. Discord 서버의 연동에서 웹훅을 만들고 대상 채널 ID를 복사한다. [설정 예제](../.env.example)를 프로젝트의 `.env`로 복사해 `DISCORD_WEBHOOK_URL`, `DISCORD_CHANNEL_ID`를 채우거나 두 값을 봇 실행 환경에 설정한다. helper가 전송 직전에 웹훅의 채널을 GET으로 대조한다. 비밀은 사설 파일 또는 환경에 두고 ZIP·로그·채팅에 넣지 않는다.
4. Orca CLI가 로컬 런타임에 연결되는지 확인하고 `orca automations trigger-options --bot <봇 이름> --environment local --json`을 먼저 실행한다. Linux에서는 Orca가 제공한 CLI 이름을 사용한다. 보통 `orca-ide`이며 GNOME의 화면 읽기 프로그램과 구분한다. 속보 전용 봇 채팅을 만든 뒤 `orca bot chats`에서 새 채팅 ID를 얻는다.
5. 아래 명령은 기본적으로 로컬 플랫폼의 Python·절대 경로로 생성 인수를 출력한다. 대상 경로와 채팅을 검토한 뒤 `--create-disabled`로 각 예약을 비활성 상태로 복원한다. 기존 일정이 있다면 새 예약 생성 대신 기존 설정에 필요한 프롬프트와 precheck만 반영한다.

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -B restore_schedule.py daily --bot "<봇 이름>"
& .\.venv\Scripts\python.exe -B restore_schedule.py urgent --bot "<봇 이름>" --chat "<대상 호스트의 전용 채팅 ID>"
```

**Linux**

```bash
./.venv/bin/python -B restore_schedule.py daily --bot "<봇 이름>"
./.venv/bin/python -B restore_schedule.py urgent --bot "<봇 이름>" --chat "<대상 호스트의 전용 채팅 ID>"
```

| 예약 | KST | 대화 | 사전 검사 |
| --- | --- | --- | --- |
| 일간 | 07:30, 13:00 | 매회 독립 | `schedule_health.py --gate`, 60초. cron의 07:00·13:30 휴지 시도는 gate가 건너뜀 |
| 속보 | 02·06·10·14·18·22시 | 기존 전용 채팅 | `urgent_collector.py scan`, 45초 |

두 예약은 `results-to none`이다. 모니터는 45분 유예가 지난 최근 7일 슬롯을 Orca 최근 실행 최대 100건과 대조하고 수동 실행을 제외한다. 휴지·누락·로그인 실패·잠금·30분 이상 지연·사전 검사 실패를 구분한다. 정기판은 카드와 첨부 영수증을 확인한다. 속보 실행은 최종 응답의 `DISCORD_RECEIPT 사건키 버전키`를 장부와 대조하며 근거가 없는 완료는 확인 보류로 표시한다. `--probe`는 현재 조회, `--recorded`는 저장한 최근 100개 슬롯과 최초 장애를 읽는다. 슬롯 기록은 30일간 보존한다. 예정 시각을 제공하는 호출자는 gate에 `--scheduled-at`과 오프셋 포함 ISO 시각을 넘길 수 있다. 현행 cron gate는 실행 시각을 사용하며, 충돌하는 휴지 시각에는 Orca의 `scheduledFor` 이력으로 지연을 판별한다.

### 봇 README에 넣을 운영 계약

> 예약이 가리키는 프로젝트의 daily_prompt.txt와 urgent_prompt.txt, 배포 스킬의 공통 편집 계약을 적용한다. 일간 07:30·13:00 KST는 독립 대화, 속보는 02·06·10·14·18·22시 전용 대화에서 실행한다. 금요일 오후 전문에 고정 순서의 7일 종합을 추가한다. 월요일 오전과 금요일 오후의 재인용은 전문에 싣는다. 공식 변경 시각과 이전 공지 대비 차이를 남기고, 불확실한 Discord 단계는 장부와 영수증을 확인한다.

Linux에서 표준 Python 수집·SQLite·Discord 모의 테스트는 동일한 컴포넌트를 사용한다. 원격 환경을 연결한 경우 그 호스트 내부에서 같은 절차로 새 채팅·경로를 구성한다. 모니터가 확인하는 `local`의 의미는 실행 호스트의 Orca다. 원격 실행 계정, 대화 유지, Orca 서비스 설치, 셸·따옴표, 네트워크와 실예약은 대상 호스트에서 별도로 확인한다. 복원 전에는 `automations create --help`에서 timezone·precheck·runs-in 옵션을 확인한다.
