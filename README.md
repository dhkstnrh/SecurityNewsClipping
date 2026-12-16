# 보안 뉴스 클리핑

공개 보안 권고와 뉴스를 수집해 검토할 후보를 보여 줍니다. Orca와 Codex를 연결하면 한국어 정기판과 속보를 편집하고 Discord에 발송할 수 있습니다. [English](README.en.md)

- RSS, 공개 API, 공식 공지 목록에서 날짜와 원문 링크를 수집합니다.
- SQLite에 후보, 출처 상태, 검토 상태와 발송 이력을 기록할 수 있습니다.
- 정기판은 모바일 카드와 Markdown 전문을 제공하며 금요일 오후에는 7일 종합을 추가합니다.
- 전문 첫 화면에 이번 회차에서 달라진 사실을 모읍니다. 사고는 피해 확인 범위와 후속 조치, 연구는 평가 조건과 실무 함의를 사건별로 설명합니다.

모바일 카드에는 지역·유형·중요도와 발송 이력에 따른 상태가 표시됩니다. 정기판은 최대 세 행, 속보는 한 행이며 가장 높은 등급이 카드 색을 정합니다. 전문은 KST 기간과 국내외 건수, 📌 핵심으로 시작하고 피드 상태로 끝납니다. [등급과 유형별 작성법](docs/EDITORIAL-GUIDE.md)

## 가상 출력 미리보기

```text
Live scan | Sources OK: 11/11 | Candidates: 1
Preview | Unreviewed feed metadata
- 2026-12-11T02:00:00+00:00 [example] 예시 기관 고객정보 노출
```

위 출력은 가상입니다. [카드 JSON](examples/card.json)과 [Markdown 전문](examples/report.md)에서도 가상 사례를 확인할 수 있습니다.

## 키 없이 첫 실행

Git, Python 3.10 이상과 인터넷 연결이 필요합니다. Python 표준 라이브러리만 사용합니다. Linux에서 가상 환경 생성이 실패하면 배포판의 Python venv 패키지를 설치하세요.

**Windows PowerShell**

```powershell
git clone https://github.com/dhkstnrh/SecurityNewsClipping.git
Set-Location SecurityNewsClipping
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -B main.py
```

**Linux**

```bash
git clone https://github.com/dhkstnrh/SecurityNewsClipping.git
cd SecurityNewsClipping
python3 -m venv .venv
./.venv/bin/python -B main.py
```

기본 실행은 실제 공개 피드를 조회해 성공한 출처 수, 후보 건수와 최대 3건의 미검토 제목을 보여 줍니다. 후보 수는 시점에 따라 0일 수 있습니다. 임시 SQLite는 실행 후 제거되며 기본 실행에서 Discord 요청은 발생하지 않습니다.

같은 실행 줄 끝에 `--scan`을 붙이면 집계만, `--preview`를 붙이면 제목까지 표시합니다. 출처 오류와 부분 실패는 화면에 표시되며 종료 코드는 2입니다. `--help`에 전체 옵션이 있습니다.

## 정기판 자료와 편집

`python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json`으로 해당 회차 자료를 JSON으로 확인합니다. 오후판은 `1300`을 사용합니다. 기존 보안 11곳과 정기 전용 23개 피드의 후보, 출처별 성공·신선도와 회차 경계를 확인할 수 있습니다. 정기판 AI는 이 자료와 추가 검색으로 원문을 확인하고 실제 악용·국내 영향·피해 규모·연구 가치의 근거를 설명합니다. `urgent_discord.py rank`는 점수와 미확인 항목을 출력하고 `timeline --scope event --event 사건키`는 장기 이력을 보여 줍니다. [편집 가이드](docs/EDITORIAL-GUIDE.md)

정기판은 기존 보안 출처 11곳과 정기 전용 23개 피드를 확인한다. GeekNews와 GitHub Trending 일간을 포함하고, 필요한 회차에만 --weekly로 주간 목록도 조회한다. 보안 뉴스는 기존 선정 범위를 유지하고 중대 사건과 취약점은 카드에 다 담지 못해도 전문에 포함한다. 카드 최대 3행은 보안 우선이다. 주요 IT 동향은 AI·개발 도구·인프라·오픈소스의 실질 변화와 사용자 영향을 원 발표에서 확인한 경우에만 보안 본문 뒤에 1~2건 덧붙인다. 없으면 생략한다. 보안 관련 동향은 security로 분류한다. 최근 7일 고유 이슈 비율은 관찰에만 사용하며 편집 목표나 할당량으로 쓰지 않는다.

정기 편집은 한 번 수집한 JSON을 150건씩 나눕니다. pages의 index를 모두 읽고 count 합계를 eligible_count와 대조한 뒤 임시 파일을 정리합니다. 기본 출력은 2 MiB 초과 시 누락을 표시합니다. Google 보안 공식 RSS와 카카오 기술 블로그를 수집하고 매체별 검색 결과와 제한을 기록합니다. [수집 범위](docs/SOURCES.md)

## 대화 운영

기본 대화는 홈, 정기판, 속보, 개발·유지보수 네 개다. 간단한 문의는 홈에서 바로 처리한다. 정기판은 07:30과 13:00 KST에 같은 대화를 쓰고, 속보는 별도 대화를 재사용한다.

개발·테스트·배포는 같은 워커가 이어서 맡는 것을 우선한다. 잠금이 걸리면 진행 상태를 확인하고 중복 실행을 보류한다. 워커 재사용이 불가능하거나 독립 검토가 필수이거나 기존 작업을 복구할 수 없을 때만 별도 워커를 사용한다. 이때 사유, 완료한 작업, 검증 결과와 남은 작업을 로컬 인계 기록에 남긴다. 예약 대화 교체 기준에 도달하면 운영자가 교체 여부를 직접 검토한다. [교체 기준](docs/AUTOMATION.md#전용-대화-관리)

## 선택적 Discord 발송

Orca 예약은 원고를 작성하고 기존 지정 채널로 자동 발송합니다. 게시 helper가 회차·청구·장부·원고를 확인합니다. 별도 계정과 자격 증명을 준비한 환경에서는 독립 게시를 선택할 수 있습니다. [Discord 설정과 DB 이전](docs/CONFIGURATION.md)

## 저장소 구성

- [수집과 편집 구조](docs/ARCHITECTURE.md) · [공통 로직](src/) · [운영 도구](tools/)
- [회귀 테스트](tests/) · [카드와 전문 예제](examples/) · [예약 템플릿](schedules/) · [편집 스킬](skills/daily-security-brief/SKILL.md)

저장소 루트에서 기존 명령을 실행합니다. 회귀 검사는 `python -B -m unittest discover`, 공개 ZIP 생성과 검증은 `python -B package_release.py release.zip`을 사용합니다.

공개 커밋 전에는 변경을 스테이징한 뒤 `python -B package_release.py release.zip --check-git`으로 허용 파일, 스테이징 내용과 GitHub 비공개 이메일 설정을 확인합니다.

## 상세 문서

- [아키텍처](docs/ARCHITECTURE.md)
- [Orca 인증과 예약](docs/AUTOMATION.md)
- [문제 해결과 운영 점검](docs/TROUBLESHOOTING.md)
- [수집원과 출처 표기](docs/SOURCES.md)
- [편집 가이드와 발송 전 검증](docs/EDITORIAL-GUIDE.md)
- [보안 신고](SECURITY.md)

## 라이선스

코드는 [MIT 라이선스](LICENSE)를 따릅니다. 외부 기사와 피드는 발행자의 이용조건을 따릅니다.

## 정기판 검토 절차

마감 후 회차마다 새 비공개 경로에서 `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json`을 실행합니다. 오후에는 1300을 사용합니다. 출처 일부가 실패하면 종료 코드 2와 함께 생성된 스냅샷에서 실패 내역을 확인합니다. 수집 시작 전 오류로 파일이 없다면 이전 파일을 재사용하지 않습니다.

1. 모든 pages의 index(JSONL)를 읽습니다. 각 줄은 0부터 시작하는 행 번호, 출처, 제목, URL, 대상 시각, 시간창 구분입니다. 같은 페이지의 file(JSON 배열)에서 해당 번호로 전체 후보를 확인합니다. 페이지별 count와 총 eligible_count를 대조하고 review_pages는 review_count와 별도 대조합니다. 부분 열람은 표시합니다. `timeline --brief`로 먼저 살피고 선택한 사건은 `timeline --scope event --event 사건키`로 전체 변경 근거를 확인합니다.
2. ok는 파싱 성공입니다. coverage_unknown과 backfill_limited는 조사 범위가 불명확하다는 뜻입니다. false도 완전성을 보증하지 않습니다. review_from부터 oldest 사이를 우선 보완 검색합니다. late_overlap_verify와 daily_review는 원문·사건·사실 변경을 재검증합니다. 중복은 제외하고 구간 밖의 지연 발견은 별도로 표시합니다. 실패·부분 출처 키를 모두 전문 수집 상태에 남깁니다.
3. 카드 제목과 전문 첫 줄에 YYYY-MM-DD와 HH:MM KST를 씁니다. 카드 설명 첫머리와 전문 셋째 줄에 같은 기간을 씁니다. 당일은 `07:30~13:00 KST`, 날짜를 넘으면 양쪽 모두 날짜를 붙입니다. 날짜 인용은 official_at의 KST 날짜와 일치시킵니다. Critical은 3건까지 모두 카드에 넣고 초과분은 편집자가 우선순위를 검토해 전문에 남깁니다. 보안 우선과 주요 IT 별도 0~2건을 유지합니다.
4. `python -B -m src.checkpoints PRIVATE/YYYY-MM-DD-0730/draft.json PRIVATE/YYYY-MM-DD-0730/run.json PRIVATE/YYYY-MM-DD-0730/card.json`으로 수집 기록을 결합합니다. 생성된 PRIVATE/YYYY-MM-DD-0730/card.json으로 예약 예행 검사와 승인 절차를 진행합니다. `python -B urgent_discord.py brief YYYY-MM-DD 0730 PRIVATE/YYYY-MM-DD-0730/card.json PRIVATE/YYYY-MM-DD-0730/report.md --scheduled --dry-run`은 장부 사본에서 충돌을 검사합니다. 실전 예약은 동일 파일을 사용하며 실제 발송 직전에도 장부를 재검사합니다. collection은 Discord로 보내지 않습니다. 검토가 끝난 임시 페이지만 같은 환경에서 `python -B -m src.checkpoints --cleanup PRIVATE/YYYY-MM-DD-0730/run.json`으로 정리합니다. 원본 장부나 다른 실행의 파일은 지우지 않습니다.

## 불확실한 전달

`python -B urgent_discord.py unresolved`로 pending과 abandoned_unverified를 확인합니다. 영수증이 있다면 기존 confirm을 먼저 사용합니다. 예약 에이전트는 미확정 종결 명령을 실행하지 않습니다. 담당자가 사건과 버전, 증거를 독립 검토하고 중복 가능성을 명시적으로 수용할 때만 별도 터미널에서 `abandon-unverified EVENT REVISION --reviewer 검토자 --reason 사유 --evidence 증거참조 --accept-duplicate-risk`를 사용하고 화면의 승인 문구를 직접 입력합니다. 비밀이나 개인정보를 인수에 넣지 않습니다. 터미널 확인은 독립 인증을 대신하지 않으므로 실행 권한은 운영자가 분리합니다.

기존 예상 영수증과 조정 기록은 남습니다. 미도착을 확정한 것이 아니므로 원본을 다시 보내지 않습니다. 새 버전과 실질 변화가 있는 후속만 update로 검토하고 이전 발송의 확인 여부를 명시합니다. 뒤늦게 찾은 영수증도 confirm으로 원본에 연결합니다. 금요일 통계 오류는 stats_retry에 재계산 필요로 기록합니다. 통계 오류를 이유로 발송을 반복하지 않습니다.

회차 파일은 예시의 PRIVATE/YYYY-MM-DD-0730 부분을 새 비공개 절대 경로로 바꾸고 경로를 인용한다. 오후는 폴더 이름과 슬롯 모두 1300으로 바꾼다. 충돌하면 이전 결과를 덮어쓰지 말고 이력부터 확인한다. 같은 수집의 카드 초안만 수정하는 경우 기존 run.json을 재사용하고 새 출력 이름을 쓴다. 수집과 발송을 자동 반복하지 않는다.

예약 카드 설명과 전문 셋째 줄의 기간 첫머리는 같은 날이면 `07:30~13:00 KST`, 날짜가 다르면 `YYYY-MM-DD 13:00~YYYY-MM-DD 07:30 KST` 형식으로 실제 start·cutoff를 쓴다. 전문 마지막 ## 수집 상태에 모든 coverage_unknown 출처별로 한 줄씩 `- 범위 미확인 · 출처키 · 미확인 · 구체적 사유`를 쓴다. github-trending과 github-trending-weekly는 `- 날짜 없음 · 출처키 · 미확인 · 출시일 대조 결과`로 구분한다. 결과는 검색 확인, 미확인, 제한, 실패 중 실제 수행에 맞춰 쓴다. 확인하지 못한 범위를 실제 기사 누락으로 단정하지 않는다. review_pages는 완료 회차 최대 네 번까지만 표시한다. 보류 건수와 확인 결과를 검토한다.
