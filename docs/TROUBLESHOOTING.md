# 문제 해결과 운영 확인

저장소 루트에서 [빠른 시작](../README.md)의 가상 환경을 만든 뒤 해당 플랫폼의 명령을 사용합니다.

- 피드 실패 또는 지연은 `scan --probe`로 확인하세요. 일부 출처가 실패해도 다른 출처에서 후보가 있으면 수집 코드는 0일 수 있습니다.
- 예약이 실행되지 않으면 대상 호스트의 Orca 연결, Codex 로그인, KST 예약과 대화 잠금을 확인하세요. `schedule_health.py --probe`에는 Orca 런타임이 필요합니다.
- 발송에 실패하면 웹훅과 채널 ID가 동일한 채널을 가리키는지 확인하세요. 처리 여부가 불확실할 때는 `history --pending`으로 영수증을 대조한 뒤 재개 여부를 판단하세요.

## 점검 명령

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -B -m unittest -v
& .\.venv\Scripts\python.exe -B urgent_collector.py scan --probe --details
& .\.venv\Scripts\python.exe -B urgent_collector.py --state isolated.sqlite3 scan --details
& .\.venv\Scripts\python.exe -B urgent_collector.py --state isolated.sqlite3 health
& .\.venv\Scripts\python.exe -B urgent_collector.py --state isolated.sqlite3 pending
& .\.venv\Scripts\python.exe -B schedule_health.py --probe
& .\.venv\Scripts\python.exe -B schedule_health.py --recorded
& .\.venv\Scripts\python.exe -B schedule_health.py --sessions
& .\.venv\Scripts\python.exe -B schedule_health.py --weekly
& .\.venv\Scripts\python.exe -B urgent_discord.py history
& .\.venv\Scripts\python.exe -B urgent_discord.py history --pending
& .\.venv\Scripts\python.exe -B urgent_discord.py timeline
& .\.venv\Scripts\python.exe -B urgent_discord.py timeline --scope legacy
& .\.venv\Scripts\python.exe -B urgent_discord.py timeline --scope pending
& .\.venv\Scripts\python.exe -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
& .\.venv\Scripts\python.exe -B package_release.py release.zip
& .\.venv\Scripts\python.exe -B package_release.py release.zip --check --compare-sources
```

**Linux**

```bash
./.venv/bin/python -B -m unittest -v
./.venv/bin/python -B urgent_collector.py scan --probe --details
./.venv/bin/python -B urgent_collector.py --state isolated.sqlite3 scan --details
./.venv/bin/python -B urgent_collector.py --state isolated.sqlite3 health
./.venv/bin/python -B urgent_collector.py --state isolated.sqlite3 pending
./.venv/bin/python -B schedule_health.py --probe
./.venv/bin/python -B schedule_health.py --recorded
./.venv/bin/python -B schedule_health.py --sessions
./.venv/bin/python -B schedule_health.py --weekly
./.venv/bin/python -B urgent_discord.py history
./.venv/bin/python -B urgent_discord.py history --pending
./.venv/bin/python -B urgent_discord.py timeline
./.venv/bin/python -B urgent_discord.py timeline --scope legacy
./.venv/bin/python -B urgent_discord.py timeline --scope pending
./.venv/bin/python -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
./.venv/bin/python -B package_release.py release.zip
./.venv/bin/python -B package_release.py release.zip --check --compare-sources
```

처음 보는 피드 사례의 기본 수집 범위는 36시간이다. KISA 권고는 목록에 표시된 최근 7일의 상세를 다시 확인한다. 상세 원문이 HTTP 403이면 그 회차에서 즉시 재요청을 중단한다. 공식 목록에서 같은 사건 식별자와 날짜·시각이 있는 별도 공지, 감독기관 발표 또는 벤더 공지를 찾고 독립 원보도 본문과 대조한다. 공식 근거가 불충분하면 보류한다. 일시적 오류만 제한적으로 한 번 더 요청하고 실패가 남으면 partial로 기록한다. GHSA 후보 지문에는 영향 패키지와 버전 범위, 최초 수정 버전, 공식 철회 및 등급 정보를 포함한다. 수집 단계 마감은 30초, 응답 상한은 8 MiB다. CERT-EU의 소켓 대기는 최대 14초다. 수집 상태는 마지막 완전 성공, 최신 발행 시각과 연속 실패를 보관한다. 실패 또는 부분 실패가 6회 연속이면 장기 장애로 기록한다. 자료 발행이 뜸한 정상 출처는 quiet로 표시한다.

속보는 `claim` → `ack processed/rejected ... --claim ...` 또는 `defer ... --claim ...` 흐름이다. claim은 최대 25건을 시도 횟수가 적은 순서와 오래된 관측 순서로 돌려준다. 4·8·16·24시간 뒤 보류 검토를 재개하며, 만료된 30분 임대의 토큰은 이후 처리에 사용할 수 없다. pending·history·timeline 조회는 최대 200건을 반환한다. 특정 사건·회차는 `history --event`로 찾는다. collector 사전 검사 반환값은 검토 대상 있음 0, 정상·대상 없음 1, 전체 실패 2, 부분 실패 3이다. 코드 0일 때도 health와 stderr에서 부분 실패를 확인할 수 있다.

정기판은 `brief YYYY-MM-DD 0730 카드.json 전문.md` 또는 회차 `1300`을 사용한다. 카드가 명확히 거절된 경우 같은 회차에 수정 카드와 전문을 전달한다. 카드가 성공했고 첨부가 미시도 또는 명확히 거절된 경우 `brief-resume`으로 저장된 첨부를 이어 보낸다. 불확실한 단계는 재전송 전에 영수증을 대조한다. 카드의 각 행은 events의 사건 키로 연결한다. events는 공식 발표 시각 `official_at`, 확인된 `aliases` 및 필요한 경우 구체적인 `canonical_title`을 담는다. 같은 사건과 변경 조합의 발송을 차단한다. 금요일 오후와 월요일 오전의 digest는 전문에 인용한다. `timeline --as-of`는 오프셋이 포함된 기준 시각에서 최근 7일 공식 변경을 조회한다. 날짜만 공개된 항목은 KST 달력 날짜 기준으로 포함한다.

ZIP은 허용목록의 소스·예제·스킬·설정과 예약 템플릿만 담는다. 실사용 DB, .env, 로그, Orca 관리 파일, 운영 ID와 개인 경로를 제외한다. [카드 예제](../examples/card.json) · [Markdown 예제](../examples/report.md)
