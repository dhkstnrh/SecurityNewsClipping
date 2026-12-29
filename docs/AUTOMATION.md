# Orca 자동화

운영 예약의 프롬프트는 매회 프로젝트의 최신 daily_prompt.txt 또는 urgent_prompt.txt를 읽도록 하는 진입점이다. 구체적인 원문 검증과 이월은 [감사 절차](AUDIT.md)를 참조하고 홈 SOUL, README와 스킬에 동일 절차를 복제하지 않는다. 승인된 정기 및 속보 발송과 일반 채팅의 요청을 구분한다. 후보 도입은 독립 검증 뒤 홈에서 별도로 판단하고, 공개 소스와 홈 전용 지침을 각각 같은 승인 버전으로 반영한다.

새 규칙은 최근 8일 중 두 단계가 모두 확정된 정기판의 이월을 마감순으로 대조한다. 7일 미해결은 review_log의 coverage:queue 내 expired에 남고 자동 완료로 바뀌지 않는다. 누락 판정, 기간 만료, 출처 장애와 불확실한 Discord 전송을 서로 다른 상태로 인계한다. 이번 회차를 장시간 기다려서 해결하지 않는다. 기존 pending 영수증 대조, 명확한 거절 수정, 첨부 재개와 롤백 절차를 유지한다. 운영 DB 이전은 항상 최신 전달 장부를 보존한다.

저장소 루트에서 [빠른 시작](../README.md)의 가상 환경을 만든 뒤 해당 플랫폼의 명령을 사용합니다.

1. 위 가상 환경을 준비한다.
2. Orca 대상 호스트에서 Codex 봇을 생성·선택한다. CLI 인증 환경과 봇 실행 환경 양쪽에서 Codex 로그인 상태를 확인한다. `codex login status`로 CLI를 확인하고 필요하면 대상 계정에서 로그인한다. Orca에서 봇 채팅의 무해한 일반 응답으로 에이전트 로그인도 확인한다. 봇 홈에 [스킬](../skills/daily-security-brief/SKILL.md)을 같은 상대 경로로 복사하고 아래 운영 계약을 봇 README에 추가한다.
3. 운영 예약은 기존 실행 설정과 지정 채널을 사용한다. 프로젝트 helper만 Discord 설정을 읽고 원고를 검사한 뒤 자동 발송한다. [Discord 권한과 선택형 독립 게시 설정](CONFIGURATION.md)
4. Orca CLI가 로컬 런타임에 연결되는지 확인하고 `orca automations trigger-options --bot <봇 이름> --environment local --json`을 먼저 실행한다. Linux에서는 Orca가 제공한 CLI 이름을 사용한다. 보통 `orca-ide`이며 GNOME의 화면 읽기 프로그램과 구분한다. 정기판과 속보에 각각 유휴 전용 봇 대화를 지정하고 `orca bot chats`에서 각 ID를 확인한다.
5. 아래 명령은 기본적으로 로컬 플랫폼의 Python·절대 경로로 생성 인수를 출력한다. 대상 경로와 채팅을 검토한 뒤 `--create-disabled`로 각 예약을 비활성 상태로 복원한다. 기존 일정이 있다면 새 예약 생성 대신 기존 예약 ID에 대화 대상, 프롬프트, 사전 검사 및 유예 설정을 반영한다.

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -B restore_schedule.py daily --bot "<봇 이름>" --chat "<정기 전용 채팅 ID>"
& .\.venv\Scripts\python.exe -B restore_schedule.py urgent --bot "<봇 이름>" --chat "<대상 호스트의 전용 채팅 ID>"
```

**Linux**

```bash
./.venv/bin/python -B restore_schedule.py daily --bot "<봇 이름>" --chat "<정기 전용 채팅 ID>"
./.venv/bin/python -B restore_schedule.py urgent --bot "<봇 이름>" --chat "<대상 호스트의 전용 채팅 ID>"
```

| 예약 | KST | 대화 | 사전 검사 |
| --- | --- | --- | --- |
| 일간 | 07:30, 13:00 | 동일한 정기 전용 대화 | `schedule_health.py --gate`, 60초. cron의 07:00·13:30 휴지 시도는 gate가 건너뜀 |
| 속보 | 02·06·10·14·18·22시 | 기존 전용 채팅 | `schedule_health.py --urgent-scan`, 45초. 수집과 모니터를 동시에 실행하고 수집기의 반환값을 유지 |

두 예약은 `results-to none`이다. 두 사전 검사가 45분 이상 지난 최근 7일 슬롯을 Orca 최근 실행 최대 100건과 대조한다. 정기판은 카드·첨부 영수증, 속보는 `URGENT_RESULT`와 실제 `DISCORD_RECEIPT 사건키 버전키`를 확인한다. 수동 실행은 슬롯 집계에서 제외한다. 20분 이상 지연을 표시하며 휴지·누락·로그인 실패·잠금·사전 검사 자체 오류를 구분한다. 속보의 출처 장애는 사전 검사 stderr에 근거가 있을 때 분류한다. `--probe`는 조회만 수행하고 `--recorded`는 저장된 최근 100개 슬롯과 최초 장애를 읽는다. 슬롯 관측은 30일 동안 보존한다.

정기 gate는 시작 시각을 먼저 잡고 Orca 이력에 현재 사전 검사가 노출되면 `scheduledFor`를 쓴다. 호출자가 예정 시각을 알고 있으면 `--scheduled-at`에 오프셋 포함 ISO 시각으로 전달한다. 이력이 현재 사전 검사를 아직 노출하지 않는 호스트에서는 실행 시작이 20분 창 안에 있는지만 사전 검사한다. 에이전트는 실제 실행의 예정 시각을 다시 확인한 뒤 회차를 확정한다. 모니터 로그의 `scheduled_at: null`은 창만 확인했다는 뜻이다. 정기 20분, 속보 720분의 Orca 놓친 실행 유예는 그대로 사용한다. 운영 계정의 PATH 차이는 절대 `--orca-cli` 경로로 해소하며, SQLite 경로는 두 helper와 모니터에서 동일해야 한다. 조회나 쓰기가 실패하면 Orca 사전 검사 stderr의 오류를 먼저 확인한다.

기존 예약의 공통 프롬프트와 사전 검사를 반영할 때는 복원 명령에 `--edit-existing <예약 ID>`를 추가한다. 대상 예약, 봇, 지정 대화, 시간, 유예, 전달 설정이 템플릿과 일치해야 한다. 적용 후에는 `automations show`에서 확인한다.

### 봇 README에 넣을 운영 계약

> 예약이 가리키는 프로젝트의 daily_prompt.txt와 urgent_prompt.txt, 배포 스킬의 공통 편집 계약을 적용한다. 일간 07:30·13:00 KST는 동일한 정기 전용 대화, 속보는 02·06·10·14·18·22시 전용 대화에서 실행한다. 금요일 오후 전문에 고정 순서의 7일 종합을 추가한다. 월요일 오전과 금요일 오후의 재인용은 전문에 싣는다. 공식 변경 시각과 이전 공지 대비 차이를 남기고, 불확실한 Discord 단계는 장부와 영수증을 확인한다.

- 정기판의 첫 화면에는 결정적 변화만 요약하고, 국내·해외와 유형별 전문에는 피해·대응 또는 연구 근거와 실무 함의를 짧은 문단으로 정리한다. 사건별 직접 원문과 장부를 대조하고 카드·전문 dry-run을 완료한다. 프로젝트의 `docs/EDITORIAL-GUIDE.md`를 참고한다.

Linux에서 표준 Python 수집·SQLite·Discord 모의 테스트는 동일한 컴포넌트를 사용한다. 원격 환경을 연결한 경우 그 호스트 내부에서 같은 절차로 새 채팅·경로를 구성한다. 모니터가 확인하는 `local`의 의미는 실행 호스트의 Orca다. 원격 실행 계정, 대화 유지, Orca 서비스 설치, 셸·따옴표, 네트워크와 실예약은 대상 호스트에서 별도로 확인한다. 복원 전에는 `automations create --help`에서 timezone·precheck·runs-in 옵션을 확인한다.

기존 두 예약은 실행 때마다 프로젝트의 프롬프트와 스킬을 다시 읽는다. 정기 후보 수집은 신규 회차 지침에서 호출하며 독립 예약을 사용하지 않는다. 변경 전에는 코드·프롬프트·스킬·예약 설정과 SQLite 온라인 백업을 비공개 위치에 보존한다. 배포 검증은 실환경과 다른 SQLite 경로와 모의 발송을 사용한다. 과거 코드로 되돌릴 때는 현재 운영 DB와 발송 영수증을 보존하고 새 별칭·이력 자동 판정이 필요한 회차는 먼저 이력을 수동 대조한다.

## 전용 대화 관리

기본 대화는 홈, 정기판, 속보, 개발·유지보수 네 개다. 간단한 문의는 홈에서 바로 처리한다. 정기판은 07:30과 13:00 KST에 같은 대화를 쓰고, 속보는 별도 대화를 재사용한다.

개발·테스트·배포는 같은 워커가 이어서 맡는 것을 우선한다. 잠금이 걸리면 진행 상태를 확인하고 중복 실행을 보류한다. 워커 재사용이 불가능하거나 독립 검토가 필수이거나 기존 작업을 복구할 수 없을 때만 별도 워커를 사용한다. 이때 사유, 완료한 작업, 검증 결과와 남은 작업을 로컬 인계 기록에 남긴다. 예약 대화 교체 기준에 도달하면 운영자가 교체 여부를 직접 검토한다.

각 실행은 현재 프롬프트와 SQLite 장부에서 시작한다. 이전 채팅의 명령, 발송 요청, 청구 및 원고는 이어받지 않는다.

`schedule_health.py --sessions`는 일반 사전 검사에서 관측한 예약·대화별 횟수를 보여 준다. 실제 검토 60회 또는 Orca 실행 오류에 명시적인 컨텍스트 한도 실패 2회가 기록되면 교체를 권고한다. 정기판은 실제 검토의 `DAILY_REVIEW`를 날짜·회차별로, 속보는 claim 검토의 `URGENT_RESULT`를 예정 회차별로 한 번씩 센다. 확인된 수동 정기 검토는 같은 날짜·회차에 합친다. 수동 속보는 검토가 확인된 고유 실행 ID를 사용한다. 휴지, 후보 없음, 이미 완료, 첨부만 재개, 로그인 실패는 실제 검토에서 제외한다. 이력에 실행 또는 최종 표식이 노출되지 않으면 집계에서 빠질 수 있다. 토큰 사용량은 추산하지 않는다.

현재 지원 CLI에는 메시지를 보내지 않고 유휴 전용 봇 채팅을 생성하고, 작성자 유휴 상태를 확인한 뒤 조건부로 대상을 바꾸는 조작이 없다. 교체 권고는 로컬에 기록하며 새 예약이나 주기 채팅은 추가하지 않는다. 실제 교체는 다음 순서로 진행한다.

1. 다음 실행까지 30분 이상 남은 시간에 작업자를 한 명으로 정한다. Orca에서 해당 봇의 전용 대화를 마련할 수 있는 정식 UI를 사용할 수 있을 때만 한 개를 준비한다. 기존 대화, Home, 다른 예약 대상은 재사용하지 않는다. 기존 예약의 `show` 출력, 이전·새 ID, 사유와 시각을 로컬 운영 기록으로 남긴다. 도구의 지원 범위 밖이면 기존 설정을 유지한다.
2. `python -B rotation_check.py --bot "<봇>" --schedule "<예약 ID>" --current "<기존 대화 ID>" --proposed "<새 대화 ID>"`로 같은 로컬 봇의 열린 전용 대상, 다른 예약과 공유 여부, 진행 중 실행, 청구, 발송 보류 및 교체 기준을 점검한다. 두 대화의 작성자 유휴와 최근 두 회차 영수증은 운영자가 Orca와 장부에서 확인한다. 검증할 수 없으면 중지한다. 도구는 예약과 DB를 조회만 한다.
3. 실제 변경 전 `orca automations trigger-options --bot "<봇>" --environment local --json`을 실행하고 직전 검증을 다시 한다. 기존 ID에 `orca automations edit <예약 ID> --runs-in chat:<새 ID> --environment local --json`을 한 번 적용하고 `show`를 다시 읽는다. 타임아웃이면 먼저 조회한다. 원래 ID면 현재 설정을 유지한다. 새 ID가 확인되어도 다른 설정이 달라졌다면 추가 실행 없이 운영 기록과 대조한다. 같은 예약과 두 대화가 계속 유휴임을 재확인한 뒤 필요하면 같은 edit로 원래 대상을 복원하고 다시 조회한다. 새 채팅을 중복 생성하거나 강제로 예약을 실행하지 않는다.
4. 다음 자연 실행의 `chatSessionId`, 예정 시각과 결과, 필요한 영수증을 대조한다. 이전·새 대상, 변경 결과와 검증 시각을 로컬에 남기고 두 대화 및 예약 이력을 보존한다.

active writer 오류는 같은 Codex 대화를 다른 창, 터미널 또는 작업이 쓰는 동안의 출동 충돌이다. 진행 중인 작성자와 당해 회차의 장부를 확인한다. 불확실한 pending에는 GET 검증만 사용한다. 카드가 sent이고 첨부 단계가 비어 있으면 `brief-resume`으로 기존 파일만 재개한다. 카드가 명시적으로 거절된 경우 장부에 pending이나 sent가 없고 대상 회차가 명확할 때만 원인을 수정한 뒤 재시도한다. `brief-recover 날짜 회차 카드.json 전문.md 카드ID 첨부ID`는 파일과 같은 웹훅의 두 과거 영수증, 회차, 첨부 본문을 대조해 원래 전송 시각을 한 트랜잭션으로 등록한다. 불확실한 과거 회차는 관측 상태로 남긴다.

정기 예약의 놓친 실행 유예는 20분이다. 07:00부터 07:30까지의 간격보다 짧게 제한해 이전 휴지 실행의 시계 기반 gate 오인 가능성을 줄인다. 날짜와 회차는 KST로 해석한다. 운영 서비스의 PATH와 대화 셸의 PATH가 다를 수 있으므로 `--orca-cli`에는 예약 실행 계정이 읽을 수 있는 절대 CLI 경로를 사용한다. `--probe`는 서버를 조회하되 SQLite에 기록하지 않는다. CLI 연결이 끊기면 `orca_unavailable`로 표시하며 빈 슬롯을 추정하지 않는다.

### 내부 주간 품질 통계

금요일 13:00 정기판 첨부 영수증을 장부에 확정할 때 같은 트랜잭션에서 `weekly_quality`에 마감별 한 행을 저장한다. 내부 DB의 JSON만 갱신하며 기존 카드와 전문에는 품질 통계를 포함하지 않는다. 수집 및 속보 집계는 직전 금요일 13:00 이상 이번 금요일 13:00 미만 KST다. 정기판 집계는 직전 금요일 오후판을 제외하고 이번 금요일 오후판을 포함한다.

`python -B schedule_health.py --weekly`로 보존된 금요일 통계를 확인한다. 첨부 확인 이후 행이 없으면 helper 오류와 해당 회차 카드·첨부 상태를 확인한다. 발송이 불확실하면 원래 영수증을 검증한다. 운영 원본을 확보하지 못한 과거 회차는 장부와 통계에 소급하지 않는다.

수집량은 최신성 필터를 통과한 관측 행과 후보 ID 중복 제거 횟수다. 정기 선정은 manifest에서 종합 재인용을 제외한 사건 수와 측정 회차 수다. 실제 속보는 장부에서 영수증이 있는 발송 건수다. 출처별 성공률의 분모는 수집 시도 횟수이고 분자는 전 항목 처리가 완료된 시도 횟수다. 원문 검증 실패는 원문 근거 불충분으로 명시적으로 보류한 후보·청구 쌍을 센다. 예약 발송 성공률은 주간 14개 계획 회차 중 카드와 첨부 영수증이 모두 확인된 회차를 센다. 측정 기록이 없는 수집, 정기 선정, 원문 검증 항목은 JSON null로 둔다. 과거 추정 자료는 채우지 않는다.

## 조정과 롤백

배포 전 두 예약과 작성자의 유휴 상태 및 다음 실행 여유를 확인하고 SQLite 온라인 백업과 코드·지침·스킬 백업을 남긴다. 동일 버전 전체를 반영한 뒤 격리 장부로 예약 예행 검사를 한다. `python -B urgent_discord.py unresolved`에서 미확정과 미검증 종결을 구분한다. ledger_unverified는 전달 성공이 아니다. 첨부 종결만으로 교체 점검을 막지는 않으며 사람이 경고를 검토한다. 구버전은 abandoned_unverified를 모를 수 있으므로 롤백 전 사건·버전·영수증과 이후 후속을 수동 대조한다. 새 발송이 있는 장부를 옛 백업으로 덮어쓰지 않는다.

예약은 abandon-unverified를 실행하지 않는다. 수동 조정은 --reviewer와 --reason, --evidence를 지정하고 --dry-run으로 대상을 검토한다. isolated 모드에서 동일한 검토 입력의 --approved-sha256도 필요하다. 종결에는 --accept-duplicate-risk와 화면 확인이 필요하다. 계정과 검토자 기록, 터미널 및 해시는 사람 신원이나 독립성을 증명하지 못한다. OS 권한을 분리한다. 실제 비밀을 사유에 쓰지 않는다. 원본 재전송은 금지한다.

`python -B urgent_discord.py stats-retry`로 통계 실패만 조회한다. 원인 수정 후 담당자가 --recompute YYYY-MM-DD로 대기 중인 금요일 통계만 복구한다. 전달을 반복하지 않는다.

## 정기판 자료와 편집

`python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json`으로 해당 회차 자료를 JSON으로 확인합니다. 오후판은 `1300`을 사용합니다. 기존 보안 11곳과 정기 전용 33개 피드의 후보, 출처별 성공·신선도와 회차 경계를 확인할 수 있습니다. 정기판 AI는 이 자료와 추가 검색으로 원문을 확인하고 실제 악용·국내 영향·피해 규모·연구 가치의 근거를 설명합니다. `urgent_discord.py rank`는 점수와 미확인 항목을 출력하고 `timeline --scope event --event 사건키`는 장기 이력을 보여 줍니다. [편집 가이드](EDITORIAL-GUIDE.md)

정기판은 기존 보안 출처 11곳과 정기 전용 33개 피드를 확인한다. GeekNews와 GitHub Trending 일간을 포함하고, 필요한 회차에만 --weekly로 주간 목록도 조회한다. 보안 뉴스는 기존 선정 범위를 유지하고 중대 사건과 취약점은 카드에 다 담지 못해도 전문에 포함한다. 카드 최대 3행은 보안 우선이다. 주요 IT 동향은 AI·개발 도구·인프라·오픈소스의 실질 변화와 사용자 영향을 원 발표에서 확인한 경우에만 보안 본문 뒤에 적격 건을 모두 덧붙인다. 없으면 생략한다. 보안 관련 동향은 security로 분류한다. 최근 7일 고유 이슈 비율은 관찰에만 사용하며 편집 목표나 할당량으로 쓰지 않는다.

정기 편집은 한 번 수집한 JSON을 150건씩 나눕니다. pages의 index를 모두 읽고 count 합계를 eligible_count와 대조한 뒤 임시 파일을 정리합니다. 기본 출력은 2 MiB 초과 시 누락을 표시합니다. Google 보안 공식 RSS와 카카오 기술 블로그를 수집하고 매체별 검색 결과와 제한을 기록합니다. [수집 범위](SOURCES.md)

## 대화 운영

기본 대화는 홈, 정기판, 속보, 개발·유지보수 네 개다. 간단한 문의는 홈에서 바로 처리한다. 정기판은 07:30과 13:00 KST에 같은 대화를 쓰고, 속보는 별도 대화를 재사용한다.

개발·테스트·배포는 같은 워커가 이어서 맡는 것을 우선한다. 잠금이 걸리면 진행 상태를 확인하고 중복 실행을 보류한다. 워커 재사용이 불가능하거나 독립 검토가 필수이거나 기존 작업을 복구할 수 없을 때만 별도 워커를 사용한다. 이때 사유, 완료한 작업, 검증 결과와 남은 작업을 로컬 인계 기록에 남긴다. 예약 대화 교체 기준에 도달하면 운영자가 교체 여부를 직접 검토한다. [교체 기준](#전용-대화-관리)

## 선택적 Discord 발송

Orca 예약은 원고를 작성하고 기존 지정 채널로 자동 발송합니다. 게시 helper가 회차·청구·장부·원고를 확인합니다. 별도 계정과 자격 증명을 준비한 환경에서는 독립 게시를 선택할 수 있습니다. [Discord 설정과 DB 이전](CONFIGURATION.md)

## 저장소 구성

- [수집과 편집 구조](ARCHITECTURE.md) · [공통 로직](../src/) · [운영 도구](../tools/)
- [회귀 테스트](../tests/) · [카드와 전문 예제](../examples/) · [예약 템플릿](../schedules/) · [편집 스킬](../skills/daily-security-brief/SKILL.md)

저장소 루트에서 기존 명령을 실행합니다. 회귀 검사는 `python -B -m unittest discover`, 공개 ZIP 생성과 검증은 `python -B package_release.py release.zip`을 사용합니다.

공개 커밋 전에는 변경을 스테이징한 뒤 `python -B package_release.py release.zip --check-git`으로 허용 파일, 스테이징 내용과 GitHub 비공개 이메일 설정을 확인합니다.

## 정기판 검토 절차

마감 후 회차마다 새 비공개 경로에서 `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json`을 실행합니다. 오후에는 1300을 사용합니다. 출처 일부가 실패하면 종료 코드 2와 함께 생성된 스냅샷에서 실패 내역을 확인합니다. 수집 시작 전 오류로 파일이 없다면 이전 파일을 재사용하지 않습니다.

1. 모든 pages의 index(JSONL)를 읽습니다. 각 줄은 0부터 시작하는 행 번호, 출처, 제목, URL, 대상 시각, 시간창 구분입니다. 같은 페이지의 file(JSON 배열)에서 해당 번호로 전체 후보를 확인합니다. 페이지별 count와 총 eligible_count를 대조하고 review_pages는 review_count와 별도 대조합니다. 부분 열람은 표시합니다. `timeline --brief`로 먼저 살피고 선택한 사건은 `timeline --scope event --event 사건키`로 전체 변경 근거를 확인합니다.
2. ok는 파싱 성공입니다. coverage_unknown과 backfill_limited는 조사 범위가 불명확하다는 뜻입니다. false도 완전성을 보증하지 않습니다. review_from부터 oldest 사이와 coverage_tasks의 이전 공백을 우선 보완 검색합니다. github·geeknews 피드 하한은 2시간만 겹치고 과거 미확인 구간은 coverage_gaps에 보존합니다. late_overlap_verify와 daily_review는 원문·사건·사실 변경을 재검증합니다. 중복은 제외하고 구간 밖의 지연 발견은 별도로 표시합니다. 실패·부분 출처 키를 모두 전문 수집 상태에 남깁니다.
3. 카드 제목과 전문 첫 줄에 YYYY-MM-DD와 HH:MM KST를 씁니다. 카드 설명 첫머리와 전문 셋째 줄에 같은 기간을 씁니다. 당일은 `07:30~13:00 KST`, 날짜를 넘으면 양쪽 모두 날짜를 붙입니다. 날짜 인용은 official_at의 KST 날짜와 일치시킵니다. Critical은 3건까지 모두 카드에 넣고 초과분은 편집자가 우선순위를 검토해 전문에 남깁니다. 보안 우선과 주요 IT 별도 0~2건을 유지합니다.
4. `python -B -m src.checkpoints --inventory PRIVATE/YYYY-MM-DD-0730/inventory.json PRIVATE/YYYY-MM-DD-0730/draft.json PRIVATE/YYYY-MM-DD-0730/run.json PRIVATE/YYYY-MM-DD-0730/card.json`으로 수집 기록을 결합합니다. 생성된 PRIVATE/YYYY-MM-DD-0730/card.json으로 예약 예행 검사와 승인 절차를 진행합니다. `python -B urgent_discord.py brief YYYY-MM-DD 0730 PRIVATE/YYYY-MM-DD-0730/card.json PRIVATE/YYYY-MM-DD-0730/report.md --scheduled --dry-run`은 장부 사본에서 충돌을 검사합니다. 실전 예약은 동일 파일을 사용하며 실제 발송 직전에도 장부를 재검사합니다. collection은 Discord로 보내지 않습니다. 검토가 끝난 임시 페이지만 같은 환경에서 `python -B -m src.checkpoints --cleanup PRIVATE/YYYY-MM-DD-0730/run.json`으로 정리합니다. 원본 장부나 다른 실행의 파일은 지우지 않습니다.

## 불확실한 전달

`python -B urgent_discord.py unresolved`로 pending과 abandoned_unverified를 확인합니다. 영수증이 있다면 기존 confirm을 먼저 사용합니다. 예약 에이전트는 미확정 종결 명령을 실행하지 않습니다. 담당자가 사건과 버전, 증거를 독립 검토하고 중복 가능성을 명시적으로 수용할 때만 별도 터미널에서 `abandon-unverified EVENT REVISION --reviewer 검토자 --reason 사유 --evidence 증거참조 --accept-duplicate-risk`를 사용하고 화면의 승인 문구를 직접 입력합니다. 비밀이나 개인정보를 인수에 넣지 않습니다. 터미널 확인은 독립 인증을 대신하지 않으므로 실행 권한은 운영자가 분리합니다.

기존 예상 영수증과 조정 기록은 남습니다. 미도착을 확정한 것이 아니므로 원본을 다시 보내지 않습니다. 새 버전과 실질 변화가 있는 후속만 update로 검토하고 이전 발송의 확인 여부를 명시합니다. 뒤늦게 찾은 영수증도 confirm으로 원본에 연결합니다. 금요일 통계 오류는 stats_retry에 재계산 필요로 기록합니다. 통계 오류를 이유로 발송을 반복하지 않습니다.

회차 파일은 예시의 PRIVATE/YYYY-MM-DD-0730 부분을 새 비공개 절대 경로로 바꾸고 경로를 인용한다. 오후는 폴더 이름과 슬롯 모두 1300으로 바꾼다. 충돌하면 이전 결과를 덮어쓰지 말고 이력부터 확인한다. 같은 수집의 카드 초안만 수정하는 경우 기존 run.json을 재사용하고 새 출력 이름을 쓴다. 수집과 발송을 자동 반복하지 않는다.

예약 카드 설명과 전문 셋째 줄의 기간 첫머리는 같은 날이면 `07:30~13:00 KST`, 날짜가 다르면 `YYYY-MM-DD 13:00~YYYY-MM-DD 07:30 KST` 형식으로 실제 start·cutoff를 쓴다. 전문 마지막 **📡 수집 현황**에 모든 coverage_unknown 출처별로 한 줄씩 `- 범위 미확인 · 출처키 · 미확인 · 구체적 사유`를 쓴다. github-trending과 github-trending-weekly는 `- 날짜 없음 · 출처키 · 미확인 · 출시일 대조 결과`로 구분한다. 결과는 검색 확인, 미확인, 제한, 실패 중 실제 수행에 맞춰 쓴다. 확인하지 못한 범위를 실제 기사 누락으로 단정하지 않는다. review_pages는 완료 회차 최대 네 번까지만 표시한다. 보류 건수와 확인 결과를 검토한다.

## Operations

### Briefing inputs and editorial decisions

Run `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json` (or `1300`) for the briefing's feed candidates, collection window, and freshness across the security and IT feeds. The assistant supplements the feed with web research and verifies original sources. Cards record evidence for exploitation, Korean impact, damage, and research value, plus material changes to an event. Use `urgent_discord.py rank` to inspect scores and unknowns, or `timeline --scope event --event EVENT` for the full event record. [Editorial guide](EDITORIAL-GUIDE.md)

Daily briefings use 44 feeds including GeekNews and daily GitHub Trending. Add `--weekly` for the weekly list. Keep the full security selection and prioritize security in the three card slots. Append all qualifying major IT changes only when the original announcement establishes a material change and user impact. Omit that section otherwise. Seven-day topic shares are observational. Urgent alerts remain security-only.

Read every JSONL index listed in pages (up to 150 rows each), reconcile the counts against eligible_count and remove the temporary files after review. The default inline output flags truncation at 2 MiB. Daily sources include Google Security and Kakao Tech. Editors record individual search outcomes and access restrictions. [Source policy](SOURCES.md)

### Chat management

Use four chats by default. Handle simple questions directly in Home. Reuse one chat for both daily briefings at 07:30 and 13:00 KST, a separate chat for urgent alerts, and a fourth for development and maintenance.

Prefer the same worker for development, testing, and deployment. If a lock is held, check progress and avoid duplicate runs. Use another worker only when reuse is unavailable, independent review is required, or the existing task cannot be recovered. Record the reason, completed work, verification results, and remaining steps in a local handoff. An operator manually reviews any recommendation to rotate a scheduled chat. [Rotation criteria (Korean)](#전용-대화-관리)

### Optional Discord delivery

Scheduled editors hand structured drafts to the project publisher, which validates the slot or claim, ledger, and payload before sending to the configured channel. Deployments with a separate publisher account may opt into independent approval. [Discord configuration and DB migration](CONFIGURATION.md)

### Repository layout

- [Architecture](ARCHITECTURE.md) · [Shared logic](../src/) · [Operations tools](../tools/)
- [Tests](../tests/) · [Examples](../examples/) · [Schedule templates](../schedules/) · [Editorial skill](../skills/daily-security-brief/SKILL.md)

Run existing commands from the repository root. Use `python -B -m unittest discover` for regression tests and `python -B package_release.py release.zip` to build and verify the public archive.

Before publishing, stage the changes and run `python -B package_release.py release.zip --check-git` to check the allowlist, staged content, and GitHub no-reply addresses.

### Collection and delivery review

After cutoff, use a fresh private path for `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json` (or 1300). Read every JSONL index and use its zero-based row number in the corresponding full JSON file. Check page totals, including review_pages separately. Use `timeline --brief` for triage and full event history for decisions. An ok feed can still have unknown coverage. Check late arrivals and failed sources against primary publications. Daily overlap is two hours with up to seven days of additional catch-up. For github and geeknews, unknown coverage does not extend the feed floor; unresolved earlier intervals remain in coverage_gaps until feed or search confirmation; seven-day expiry closes only the older portion and preserves recent failures. Only two verified receipts advance collection checkpoints.

Use `python -B -m src.checkpoints --inventory PRIVATE/YYYY-MM-DD-0730/inventory.json PRIVATE/YYYY-MM-DD-0730/draft.json PRIVATE/YYYY-MM-DD-0730/run.json PRIVATE/YYYY-MM-DD-0730/card.json` before scheduled validation. Both headers must match the KST date, slot and interval. Include failed and partial source keys in the footer. Test with `python -B urgent_discord.py brief YYYY-MM-DD 0730 PRIVATE/YYYY-MM-DD-0730/card.json PRIVATE/YYYY-MM-DD-0730/report.md --scheduled --dry-run`. After review, remove only this run's page files with `python -B -m src.checkpoints --cleanup PRIVATE/YYYY-MM-DD-0730/run.json`.

Inspect `urgent_discord.py unresolved` and verify receipts with confirm. Only a human operator may close an unverified reservation with `abandon-unverified`, evidence, a reason, explicit acceptance of duplicate risk and interactive approval. Restrict terminal access separately. Never retry the original. A new material follow-up may proceed and a verified late receipt can still be linked. Preserve the four reusable chats, existing alert rules and manual review thresholds.

Use a new private directory for each date and slot. Replace PRIVATE and the date, quote paths and use 1300 throughout for afternoon runs. An existing snapshot is refused before collection. Reuse a completed snapshot only for its own slot. The Korean report footer must explain each unknown coverage interval and distinguish undated Trending lists. See the [example](../examples/report.md). Review candidates appear in at most four completed editions. Interactive approval records a reviewer and local account but cannot authenticate a human. Isolated mode also requires the digest from an independent dry run. See [operations](AUTOMATION.md) before rollback.

## 발송 식별과 복구

신규 메시지는 카드 본문을 비우고 첨부 메시지에 Markdown 전문만 표시한다. 카드와 첨부마다 별도 UUID를 delivery_refs에 보관한다. 같은 사건과 버전의 중복은 기존 deliveries와 편집 장부가 차단한다. 전송 후 결과가 불확실하면 같은 내용을 다시 보내지 않는다.

confirm은 지정된 메시지 ID로 조회한다. 웹훅·채널·메시지 ID와 카드 내용 또는 파일 이름·크기·SHA-256을 검증한다. 새 기록은 예약 시각 30초 전부터 120초 후까지 생성된 메시지만 받는다. 조회 시각은 제한하지 않는다. 이 시간대에 구별할 수 없는 미확정 중복 요청은 거절한다. 서버로 내부 UUID를 보내지 않으므로 별도 환경에서 같은 웹훅으로 동일한 내용을 동시에 보낸 경우에는 자동으로 구별할 수 없다. ID에 확신이 없으면 보류한다. 구형 미확정 기록은 기존 표시 문구를 정확히 대조하고 기존 카드를 원래 양식으로 복구한다.


[검색·채택 기록과 속보 후보 처리](EDITORIAL-GUIDE.md)를 따른다. 기존 DB는 첫 저장 시 review_log를 추가하며 과거 기록은 소급 생성하지 않는다.

## Feed recovery

Oracle maps only the exact April 2016 advisory to its verified archive URL. For CERT-EU, the 30-second scan allows socket waits of up to 14 seconds initially and 8 seconds on one retry. Retry requires at least 3 seconds remaining and a timeout, connection reset, or HTTP 502/503/504 without Retry-After. Never retry redirects, access restrictions, size limits or invalid XML. Inspect `attempts` for open (through response headers), read (body) or complete (download only). The urgent precheck retains its 45-second limit.

For either failed or partial daily feed, keep usable rows, perform the official-site query and log the outcome separately. Only completed card and attachment receipts count. Failed or partial checks do not advance these feeds’ last good cutoff. The next daily scan overlaps by two hours and caps additional lookback at seven days. Check older gaps separately because search dates follow the regular window and feed archives may be shorter. See [source details](SOURCES.md#부분-응답과-일시-장애).

카드 입력에는 이모지를 넣지 않는다. 표시기가 기사 제목 앞에 🔴 Critical, 🟠 High, 🟡 Medium, 🔵 Info 중 원형 표시 하나를 붙이고 지역·유형·등급·상태는 다음 줄에 글자로 적는다. 가장 높은 등급의 색을 유지한다. 영향과 대응을 2~3개 짧은 문장으로 나누고 회사명·핵심 수치·CVE를 **굵게** 쓴다. 제목은 자동으로 굵게 표시된다. 입력에 빈 줄을 넣지 않는다. 표시기가 글머리 사이를 띄운다.

전문은 예제처럼 큰 제목에 이모지를 쓰지 않는다. 일반 크기 굵은 한 줄로 **📌 핵심**을 열고 **📡 수집 현황**으로 마친다. 기사 사이에는 빈 줄과 ---를 둔다. 날짜 인용과 **개요** 뒤에 짧은 글머리로 본문 핵심어를 굵게 강조한다. 사고는 **🕒 경위**·**📊 피해**·**🛡️ 대응**과 2차 피해를 구분한다. **🐛 취약점**은 해당 버전·실제 악용·패치를, 연구는 **🔬 기술 분석**에 방법·분모·한계·실무 영향을, **📈 IT 동향**은 변화와 사용자 영향을 담는다. 필요한 항목만 선택하고 기사마다 **🔗 참고자료** 아래 설명형 원문 링크를 둔다. 비교표는 양끝 |를 포함해 2~3열, 한 줄 64자 이내로 제한한다.

정기판 카드 최대 3건은 전문의 분량 기준이 아니다. 실제 악용·피해와 국내 영향을 우선하고 악용 미확인이라도 광범위한 공식 패치와 연구는 별도 평가한다. 점수는 정렬 보조다. 적용 버전·필수 구성·악용 근거·조치와 연구 한계를 구분한다. 기사 수를 강제하지 않는다. 필요하면 지역·유형 H3 아래 **주요 단신 · 패치**를 두고 기존 H4 번호, 날짜 인용, 개요, 유형별 근거와 참고자료를 유지해 짧게 쓴다. 단신도 events에 넣고 fields는 핵심만 쓴다. 예고·발행·국내 재인용은 한 사건으로 묶고 기발송이면 새 버전이나 조치 변경 등 확인된 차이만 후속으로 쓴다. 월금 재요약은 기존 digest 규칙을 따른다.

정기 수집 직후 run.json의 collection.patch_reviews를 읽는다. PHP·Node.js 공식 보안 공지, KISA·ASEC의 보안 업데이트·패치 제목, Project Zero·Xint·티오리 후보와 최근 7일 속보에서 기각한 High·Critical이 대상이다. 속보 기각은 정기판 제외를 뜻하지 않는다. 새 런타임 출처는 처음 최대 7일을 대조하고 과거 공지를 오늘 신규로 표기하지 않는다. 검색 작업과 별도로 초안 최상위 patch_decisions에 같은 키를 모두 넣고 기존 review 8개 필드로 실제 확인을 기록한다. reason은 구체적으로 10자 이상 쓴다. 채택은 사건 summary 또는 changes의 원문 URL과 연결한다. 제외는 원문 확인과 등급이 필요하고 사유를 중복 · / 무관 · 중 하나로 시작해 이전 발송이나 적용 조건을 적는다. 악용 미확인만으로 제외하지 않는다. 원문 미확인은 보류하고 첫 회차부터 7일 미만 재검토한다. 대상이 없으면 빈 객체를 쓴다. 다른 중요 후보도 searches에 개별 판단 근거를 남긴다. 정기판 내부 기록은 카드에 노출하지 않는다.

정기판 전 분야 탐색과 수록 대조

원고 전에 run.json의 discovery_tasks 8개(P1~P4 × 국내·해외)를 모두 실행한다. 고정 피드에 한정하지 않고 기관·공급사 공지와 언론·연구·업계 원문을 별도 검색한다. P1은 실제 악용과 긴급 피해(예: 한국인터넷진흥원, 캐나다 사이버보안센터, 공급사 통지), P2는 주요 SW·보안 패치(공급사 보안 게시판, AWS Security Bulletins 등), P3는 주요 침해·기술 연구(감독기관 공시, 연구소 및 원보도), P4는 정책·업계·주요 IT(정부 보도자료, 제품 변경 기록 등)다. 한 검색어에 전 분야를 묶지 말고 분야 안에서도 패치·연구·정책·출시를 나눠 확인한다. 공개일·적용 조건·영향·현장 대응을 원문으로 확인한다. 현재 창에 더해 지난 7일 미발송도 장부와 원문으로 재검토한다. 지난 회차라는 이유만으로 빼지 않는다. 뒤늦게 발견한 소식은 원래 날짜와 보충임을 밝히고 신규 발생으로 쓰지 않는다.

P1부터 핵심과 상세 분량을 우선 배정한다. P번호는 사건 심각도와 별개다. 실제 악용 유무, 카드 최대 3건, IT 건수는 기사 탈락 기준이 아니다. 검증된 주요 신규·실질 후속은 모두 상세 또는 단신으로 싣고 분량은 줄여도 근거는 남긴다. 유형별 필수 근거, H4 연속 번호·날짜 인용·원문 링크를 지킨다. 한 발표의 동일 조치는 묶고, 개별 피해와 다른 조치는 분리한다. 기존 digest는 적격·수록에서 제외한다. 제외 사유는 중복·미확인·무관만 허용한다. 중복의 prior에는 실제 이전 회차 또는 같은 호의 대표 사건키를 쓴다.

편집 전에 회차 폴더의 inventory.json을 먼저 작성한다. examples/card.json의 edition_plan 값처럼 P1~P4 각각 국내·해외에 state(확인/실패/미수집/제한), 실제 at(시간대 포함), query, note(확인한 원문과 결과 또는 사유)를 적는다. 미수집은 at과 query가 null이다. eligible은 event, title(H4 번호 뒤 제목 그대로), url(해당 사건 review.url과 그 기사의 참고자료에 있는 동일 원문)을 가진 배열이다. excluded는 candidate, why, reason을 가진 배열이다. 초안에 edition_plan을 중복 기입하지 않는다. 검색 채택은 사건 근거에 반드시 연결한다.

전문 수집 현황에는 예제처럼 등급별 한 줄씩 적는다. 예를 들어 - P2 · 적격 1 · 수록 1 · 국내 확인 · 해외 확인 형식이다. 0건이면 양쪽 확인 시에만 끝에 · 적격 없음, 그 외에는 · 판단 제한을 붙인다. raw 후보 수·검토 수와 구분한다. 결합 후 python -B -m src.checkpoints --compare PRIVATE/YYYY-MM-DD-0730/report.md PRIVATE/YYYY-MM-DD-0730/card.json 으로 실제 수록을 대조한다. 누락 시 원래 목록을 줄이지 말고 기사를 보완해 새 경로로 다시 결합하고 예약 dry-run을 확인한다. 스크립트는 검색 지시와 기록 검증을 맡으며 웹 검색 자체는 편집자가 수행한다.

Complete the eight discovery tasks before writing. Store the edition_plan value from the example as a separate inventory.json with actual results. After assembly, run python -B -m src.checkpoints --compare report.md card.json in the project with the appropriate paths. Repair missing stories before the scheduled dry run.

## 정기판 필수 대조
새 회차는 docs/AUDIT.md와 examples/audit.json을 먼저 읽는다. --pages --snapshot 직후 제목을 읽기 전에 독립 표본을 freeze한다. 별도 평가자가 없으면 미측정을 명시한다. python -B -X utf8 -m src.audit titles R 1부터 끝까지 모든 제목을 잘라내지 않고 화면에 출력한다. 검색 결과마다 즉시 search 명령으로 관련·0건·부적격·실패·제한을 분리하고 원문은 source로 잘림 없이 끝까지 표시한다. 적격 목록 전에 decisions.json에서 속보 Info 포함 모든 행에 정기 판단을 남긴다. 결합이 출력한 후보 판단·원문 확인·제목 판단·미열람 줄을 수집 현황에 추가한다. 기존 예약 회차의 카드·첨부 확정 뒤 sample과 evaluate를 수행하고 일반 3회·금요일 오후·월요일 오전의 결과를 five로 대조한다. 예약을 추가하지 않는다.
취약점은 docs/AUDIT.md의 원문 표시·mitigation 계약을 지킨다. 권고 전문을 python -B -X utf8 -m src.audit source R --row 행번호 --file R/source.txt 로 보내 끝까지 표시하고 조건·완화 범위·공식 링크를 사건마다 남긴다. 동일 제품·수정 계열의 표만 공유한다. 보안뉴스 번호 유실이나 상충은 미확정으로 두고 추정하지 않는다.

PowerShell 5.1 기본 파이프를 쓰지 않는다. UTF-8 파일을 source R --row 행번호 --file R/source.txt 및 search R 검색키 결과 --file R/result.txt 로 읽는다. 깨짐·HTTP 오류는 미확인 사유로 남긴다. 원문에 없음도 reason을 적는다.
정기판은 기존 독립 검토 대화에서 편집 전 표본 판정을 받는다. 판정이 없으면 미평가로 보존하고 마감까지 기다리지 않는다. 별도 승인 수동 종합판은 docs/AUDIT.md의 manual-preview 경로만 사용하며 정기 5회에 산입하지 않는다.

## 정기 검증과 복구

세부 계약은 [원문 검증](AUDIT.md)을 따른다. URL 없는 격리, 만료와 미해결을 구분한다. 카드 거절 후 교체는 같은 회차 발송 시도와 근거를 함께 갱신한다. 카드 성공 뒤에는 기존 첨부만 복구하고 불확실한 전송은 영수증 대조를 먼저 한다. 누락된 기록을 임의로 만들지 않는다. 구형 복구에는 새 이월을 소급하지 않는다.

예약 시각, 배정, 출처 확인, 비공개 timing.jsonl의 indexed, editing, source, compiled, 장부의 카드 및 첨부 시각을 비교한다. source와 compiled는 여러 번 기록될 수 있다. 작업이 겹칠 수 있어 구간을 사람의 순수 작성 시간으로 해석하지 않는다. 기간 집계는 초안 파일 대신 최종 전문과 coverage:audit를 대조하고 미관측을 누락으로 세지 않는다.

정기판 편집은 docs/AUDIT.md를 따른다. 악용과 피해 신호, High 이상 재검토, 신규 권고, 일반 갱신 순으로 확인한다. 시간이 부족하면 남은 행을 ["미검증", "시간 부족", ""]으로 기록하고 건수와 이유를 수집 현황에 표시해 다음 회차로 넘긴다. 속보는 기존 claim과 defer 절차를 유지한다.

정기판에서는 이월된 신규 권고는 기존 순위를 유지하고 같은 순위에서는 오래 기다린 건부터 확인한다. 실제 갱신은 전후를 대조한다. 시간 부족 미검증 전체와 그중 악용 또는 피해 신호 수, High 이상 재검토 수를 결합 출력 그대로 전문 하단에 표시한다. 두 분류는 겹칠 수 있다. 중요 행부터 검토하고 남은 행을 우선 이월하며, 일부 미확인 때문에 원문 검증을 마친 기사까지 보류하지 않는다.
