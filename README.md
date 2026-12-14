# 보안 뉴스 클리핑

공개 보안 권고와 뉴스를 수집해 검토할 후보를 보여 줍니다. Orca와 Codex를 연결하면 한국어 정기판과 속보를 편집하고 Discord에 발송할 수 있습니다. [English](README.en.md)

- RSS, 공개 API, 공식 공지 목록에서 날짜와 원문 링크를 수집합니다.
- SQLite에 후보, 출처 상태, 검토 상태와 발송 이력을 기록할 수 있습니다.
- 정기판은 모바일 카드와 Markdown 전문을 제공하며 금요일 오후에는 7일 종합을 추가합니다.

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

## 선택적 Discord 발송

검토를 마친 카드와 전문, 전용 웹훅과 채널 ID를 준비하세요. `--discord DATE SLOT CARD REPORT --reviewed`는 입력을 검증하고 발송 장부에서 중복을 확인합니다. 구조 검사만 할 때는 설정 문서의 dry-run을 사용하세요. [Discord 설정과 DB 이전](docs/CONFIGURATION.md)

## 예약 운영

오전·오후 정기판은 한 전용 Orca 대화를 재사용하고 속보는 별도 전용 대화를 사용합니다. 실제 검토 60회 또는 명시적 컨텍스트 한도 오류 2회가 관측되면 로컬 점검에서 교체를 권고합니다. 휴지, 후보 없음, 이미 완료, 첨부만 재개, 로그인 실패는 실제 검토에서 제외합니다. 운영자가 장부와 실행 상태를 확인한 뒤 기존 예약의 대화 대상을 수동으로 교체합니다. [예약·교체·복원 절차](docs/AUTOMATION.md)

## 상세 문서

- [아키텍처](docs/ARCHITECTURE.md)
- [Orca 인증과 예약](docs/AUTOMATION.md)
- [문제 해결과 운영 점검](docs/TROUBLESHOOTING.md)
- [수집원과 출처 표기](docs/SOURCES.md)
- [보안 신고](SECURITY.md)

## 라이선스

코드는 [MIT 라이선스](LICENSE)를 따릅니다. 외부 기사와 피드는 발행자의 이용조건을 따릅니다.
