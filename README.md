# 보안 뉴스 클리핑

각 기사 제목 앞의 색상 원 하나가 중요도를 나타냅니다. 지역·유형·등급·상태는 글자로 표시합니다. 영향과 대응은 짧은 글머리로 나누고 전문은 핵심부터 시작해 기사별 근거와 마지막 수집 현황까지 확인할 수 있습니다.

매회 국내외 P1 긴급 피해·악용, P2 주요 패치, P3 침해·연구, P4 정책·업계·IT를 별도 검색합니다. 원고 전 적격 목록과 실제 기사 제목·원문을 대조하며 미수집과 적격 없음도 구분합니다. 중요도는 순서와 분량에 반영합니다. 카드는 최대 3건입니다. 전문에는 주요 패치와 연구 단신도 담습니다. PHP·Node.js 공지의 적용 조건과 실제 악용 여부를 구분하고 보류는 7일 미만 다시 검토합니다.

정기판은 기본 44곳과 공식 사이트 검색을 대조합니다. 카드에 확인된 제품·CVE·별칭을 남기고 고객사별 피해를 분리합니다. 중요 속보의 새 방어 분석은 1회만 허용합니다. [검색 기록과 속보 검토 파일](docs/EDITORIAL-GUIDE.md), [공식 출처와 한계](docs/SOURCES.md)


[English](README.en.md)

공개 보안 권고와 뉴스를 모아 터미널에서 검토할 제목을 보여 줍니다. 첫 실행에는 API 키나 계정이 필요 없습니다. 임시 SQLite를 사용하며 Discord로 보내지 않습니다.

## 설치와 첫 실행

- Git, Python 3.10 이상, 인터넷 연결이 필요합니다. Python 표준 라이브러리만 사용합니다.
- Windows에서는 Python 설치 시 실행기(`py`)를 포함하세요. Linux에서 가상 환경을 만들 수 없다면 배포판의 `venv` 패키지를 설치하세요.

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

## 실행 결과 확인

- `Live scan | Sources OK: 11/11`이 나오고 종료 코드가 0이면 모든 출처를 조회한 것입니다.
- `Candidates`는 후보 건수입니다. 0건일 수도 있으며 미리보기에는 검토 전 제목이 최대 3개 나옵니다.
- 일부라도 수집에 실패하면 종료 코드는 2입니다. `Source issues`에서 해당 출처를 확인하고 [문제 해결](docs/TROUBLESHOOTING.md)을 참고하세요.

정기판은 Oracle의 2016년 4월 공지 한 건만 공식 보관소 주소로 정정합니다. CERT-EU는 수집 마감까지 3초 이상 남으면 지정된 일시 오류에 한해 한 번 더 요청하고 각 단계를 기록합니다. 두 피드의 실패·부분 응답은 정기판 공식 사이트 검색으로 보완하고 다음 회차에서 최대 7일 범위로 다시 확인합니다. [재시도 조건과 한계](docs/SOURCES.md#부분-응답과-일시-장애)

## Discord 자동 발송 (선택)

매일 07:30과 13:00 KST에 한국어 정기판을 보내고, 긴급한 소식은 속보로 보낼 수 있습니다. [카드 예시](examples/card.json)와 [전문 예시](examples/report.md)를 확인하세요.

> **1. 예시 기관 고객정보 노출**<br>
> 국내, 사고, Medium, 신규<br>
> 고객 320명의 배송지와 연락처가 노출됐습니다.

카드 다음 메시지에는 `Markdown 전문`과 파일만 표시합니다. 발송 식별자는 내부 장부에 보관합니다.

- [Discord 설정](docs/CONFIGURATION.md)에서 웹훅 URL과 채널 ID를 준비하세요.
- [예약 설정](docs/AUTOMATION.md)에 따라 Orca CLI를 연결하고 Codex 로그인, 편집 스킬 설치, 전용 대화 지정을 마치세요.

[정기판 검토 절차](docs/AUTOMATION.md#정기판-검토-절차), [수집원](docs/SOURCES.md), [편집 가이드](docs/EDITORIAL-GUIDE.md), [구조](docs/ARCHITECTURE.md), [보안 신고](SECURITY.md)

코드는 [MIT 라이선스](LICENSE)를 따릅니다. 기사와 피드에는 발행자의 이용 조건이 적용됩니다.

[후보 검토 및 5회 평가](docs/AUDIT.md)에서 전체 제목·완화책 표시, 속보 기각 재검토와 독립 표본 대조 절차를 확인하세요. 응답·범위·결정·수록은 별도 지표입니다.

PowerShell 5.1은 한글 손상을 막기 위해 원문과 검색 결과를 UTF-8 파일로 저장해 `--file`로 읽습니다. 수동 종합판은 별도 장부와 `manual-preview`로 검증하며 미판정 회차는 미평가로 남깁니다.


정기판은 GitHub 권고를 커서로 최대 5쪽 조회합니다. GeekNews의 짧은 목록은 편집자가 최신글과 검색으로 보완합니다. 최신글 직접 요청은 HTTP 403으로 차단된 적이 있습니다. Trending 순위는 공식 출시일과 구분합니다. [범위 확인 절차](docs/AUDIT.md)

KISA 본문 오류는 개별 검토로 넘깁니다. [원문 기록과 정기판 검증](docs/AUDIT.md)은 기발송 속보 요약, 중요 패치 판정, 10건 이상 목차와 취약점별 권고 열람을 확인합니다.
