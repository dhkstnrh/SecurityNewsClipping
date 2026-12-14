# 설정과 SQLite 이전

저장소 루트에서 [빠른 시작](../README.md)의 가상 환경을 만든 뒤 해당 플랫폼의 명령을 사용합니다.

## Discord 설정

전용 테스트 텍스트 채널에서 웹훅을 설정하세요. PowerShell에서는 `Copy-Item .env.example .env`, Linux에서는 `cp .env.example .env && chmod 600 .env`를 실행하고 로컬 편집기로 두 값을 채웁니다. 환경 변수 값이 같은 이름의 파일 설정보다 우선합니다. Windows에서도 실행 계정만 파일을 읽을 수 있도록 접근 권한을 제한하세요. 웹훅이 노출되면 폐기하고 교체하세요. [Discord 웹훅 문서](https://docs.discord.com/developers/resources/webhook)

검토를 마친 카드와 Markdown 전문으로 명시적으로 발송합니다. 운영 장부는 `SECURITY_NEWS_STATE`로 지정합니다. 기본 운영 장부는 `.urgent-news/queue.sqlite3`입니다. 예제 파일에는 가상 데이터가 들어 있으며 아래 구조 검사에 사용합니다.

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
& .\.venv\Scripts\python.exe -B main.py --discord YYYY-MM-DD 1300 reviewed-card.json reviewed-report.md --reviewed
```

**Linux**

```bash
./.venv/bin/python -B urgent_discord.py brief 2026-12-11 1300 examples/card.json examples/report.md --dry-run
./.venv/bin/python -B main.py --discord YYYY-MM-DD 1300 reviewed-card.json reviewed-report.md --reviewed
```

## SQLite 이전과 롤백

- 초기 상태는 프로젝트에 상대적인 `.urgent-news/queue.sqlite3`이다. 두 helper와 모니터는 `SECURITY_NEWS_STATE`를 공통으로 사용한다. 실습은 각 CLI의 `--state`로 임시 파일을 지정한다.
- 무중복 전환은 먼저 기존 예약 두 개를 비활성화하고 실행 중인 에이전트가 없는 것을 확인한다. `history --pending`의 각 단계는 Discord에서 해당 메시지 ID를 찾아 `confirm 사건키 버전키 메시지ID`로 대조한다. 정기판의 버전키는 `card` 또는 `report`이다. 확인에는 채널·웹훅·메시지 ID·시도별 참조와 카드 제목·설명·행 또는 첨부 이름·크기가 필요하다. 영수증 근거가 없는 구형 pending은 운영 검토 대상으로 보존한다.
- SQLite는 Python의 `Connection.backup()`을 써 잠금·WAL을 포함한 일관된 사본을 만든다. 다음 명령에서 파일 경로는 프로젝트 외부의 보호된 절대 경로로 바꾸고 목적지가 비어 있는지 확인한다.

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -c "import sqlite3,sys; from pathlib import Path; src=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro', uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); print(dst.execute('PRAGMA integrity_check').fetchone()[0]); dst.close(); src.close()" OLD.sqlite3 NEW.sqlite3
```

**Linux**

```bash
./.venv/bin/python -c "import sqlite3,sys; from pathlib import Path; src=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro', uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); print(dst.execute('PRAGMA integrity_check').fetchone()[0]); dst.close(); src.close()" OLD.sqlite3 NEW.sqlite3
```

- 새 호스트의 장부에서 이전·이후 `history`, `pending`, `timeline`을 비교한 뒤 한 호스트의 두 예약만 활성화한다. DB 이전을 생략하면 이전 발송은 자동으로 대조할 수 없다. 기존 Discord 및 Orca 이력을 확인해 마지막 전달 구간 이후부터 새 환경을 한 번만 재개한다. 과거 회차를 수동 실행하지 않는다. 장부 확인이 불가능할 때는 발송 재개를 유예한다.
- 롤백할 때도 두 쪽을 일단 중지한다. 전환 중 성공·pending 데이터를 포함한 **최신 DB**를 이전 런타임으로 돌려 두고 이전 프롬프트·precheck를 복원한다. 이전 시점의 사본을 덮어쓰면 전환 중 전송한 메시지를 다시 보낼 수 있다. 새 호스트가 비활성인지 확인한 뒤 이전 예약을 켠다.
