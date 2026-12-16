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

`python -B daily_feeds.py YYYY-MM-DD 0730 --pages`으로 해당 회차 자료를 JSON으로 확인합니다. 오후판은 `1300`을 사용합니다. 기존 보안 11곳과 정기 전용 23개 피드의 후보, 출처별 성공·신선도와 회차 경계를 확인할 수 있습니다. 정기판 AI는 이 자료와 추가 검색으로 원문을 확인하고 실제 악용·국내 영향·피해 규모·연구 가치의 근거를 설명합니다. `urgent_discord.py rank`는 점수와 미확인 항목을 출력하고 `timeline --scope event --event 사건키`는 장기 이력을 보여 줍니다. [편집 가이드](docs/EDITORIAL-GUIDE.md)

정기판은 기존 보안 출처 11곳과 정기 전용 23개 피드를 확인한다. GeekNews와 GitHub Trending 일간을 포함하고, 필요한 회차에만 --weekly로 주간 목록도 조회한다. 보안 뉴스는 기존 선정 범위를 유지하고 중대 사건과 취약점은 카드에 다 담지 못해도 전문에 포함한다. 카드 최대 3행은 보안 우선이다. 주요 IT 동향은 AI·개발 도구·인프라·오픈소스의 실질 변화와 사용자 영향을 원 발표에서 확인한 경우에만 보안 본문 뒤에 1~2건 덧붙인다. 없으면 생략한다. 보안 관련 동향은 security로 분류한다. 최근 7일 고유 이슈 비율은 관찰에만 사용하며 편집 목표나 할당량으로 쓰지 않는다.

정기 편집은 한 번 수집한 JSON을 150건씩 나눕니다. pages의 파일을 모두 읽고 count 합계를 eligible_count와 대조한 뒤 임시 파일을 정리합니다. 기본 출력은 2 MiB 초과 시 누락을 표시합니다. Google 보안 공식 RSS와 카카오 기술 블로그를 수집하고 매체별 검색 결과와 제한을 기록합니다. [수집 범위](docs/SOURCES.md)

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
