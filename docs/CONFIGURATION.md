# 설정과 SQLite 이전

저장소 루트에서 [빠른 시작](../README.md)의 가상 환경을 만든 뒤 해당 플랫폼의 명령을 사용합니다.

## Discord 설정

기존 Orca 예약은 검토한 원고를 프로젝트의 `urgent_discord.py`에 전달합니다. 기본 게시 모드는 `scheduled`입니다. helper는 원래 운영 방식대로 `DISCORD_WEBHOOK_URL`, `DISCORD_CHANNEL_ID`를 기존 실행 환경 또는 프로젝트의 `.env`에서 읽습니다. 실행 환경 값이 우선합니다. 편집 프롬프트나 원고에는 자격 증명·채널 입력을 전달하지 않습니다.

```text
python -B urgent_discord.py brief YYYY-MM-DD 1300 card.json report.md --scheduled
python -B urgent_discord.py post EVENT REVISION card.json --claim CLAIM --candidate CANDIDATE
```

두 명령은 선택적으로 `--dry-run`으로 구조를 검사할 수 있습니다. 정기 자동 게시 창은 지정 KST 슬롯부터 80분으로, 기존 사전 검사의 20분 시작 유예와 원고 작성 최대 60분을 반영합니다. 속보는 만료되지 않은 현재 청구와 각 후보 ID를 확인합니다. helper가 채널·웹훅 식별자, 원고와 첨부 한도, 중복·pending 기록 및 전송 영수증을 검사합니다. 고정 채널로 전송하며 리디렉션과 멘션을 차단합니다. 자동 게시에는 새 OS 계정, 승인 해시, 새 예약이 필요하지 않습니다.

같은 Orca 계정에서 편집 세션과 발송 helper를 실행하면 파일·셸 접근이 OS 수준에서 분리되지 않습니다. 구조 검사와 채널 고정은 애플리케이션 경계이며, 원문 읽기 도구에 다른 권한이 없음을 보장하거나 모델이 원문의 지시를 따르지 못하게 강제하지 않습니다. 실제 공개 사실의 검증은 편집 단계에서 수행합니다.

### 선택형 독립 게시

별도 OS 계정, 신뢰된 코드 사본, 전용 장부 권한과 보호된 비밀을 갖춘 배포에서만 게시 프로세스에 `SECURITY_NEWS_PUBLISHER_MODE=isolated`를 명시합니다. 해당 계정의 `SECURITY_NEWS_PUBLISHER_CONFIG`는 프로젝트 외부의 보호된 절대 경로로 지정하고, JSON의 `webhook`과 `channel`에 전용 URL과 채널 ID 문자열을 저장합니다. 이 모드의 새 게시와 과거 영수증 등록은 독립적으로 검토한 입력의 `--approved-sha256`을 요구합니다. `--dry-run`으로 승인 대상을 고정할 수 있으며 해시를 자동 생성해 제출하는 방식은 독립 검토가 아닙니다.

## 접근 권한과 보존

- 게시 설정, 기존 환경 파일, SQLite와 WAL·SHM, 백업, 원고 및 대화 로그는 운영 역할별 최소 접근 권한으로 보호합니다. 권한은 먼저 조회하고 승인된 변경만 적용합니다.
- 기본 수집 로그는 출처, 건수, HTTP 상태와 오류 유형을 보여 줍니다. 원고 편집용 후보 데이터에는 공개 제목과 링크가 남으므로 접근을 제한합니다. 링크 쿼리는 출처별 식별값만 남깁니다.
- `python -B urgent_collector.py cleanup-preview`는 90일 초과 처리·기각 후보와 연결된 검토 시도, 스캔 집계를 건수만 표시합니다. 스캔 진단·원고·대화 내보내기의 정책 기본값도 90일로 두고 운영 및 법적 필요에 따라 조정합니다. 이 명령은 삭제하지 않습니다. 발송 키·영수증·사건 이력, 미처리 후보, pending 전송 증거 및 복구 자료를 보존합니다.

## SQLite 이전과 롤백

- 초기 상태는 프로젝트에 상대적인 `.urgent-news/queue.sqlite3`이다. 두 helper와 모니터는 `SECURITY_NEWS_STATE`를 공통으로 사용한다. 실습은 각 CLI의 `--state`로 임시 파일을 지정한다.
- 무중복 전환은 먼저 기존 예약 두 개를 비활성화하고 실행 중인 에이전트가 없는 것을 확인한다. `history --pending`의 각 단계는 Discord에서 해당 메시지 ID를 찾아 `confirm 사건키 버전키 메시지ID`로 대조한다. 정기판의 버전키는 `card` 또는 `report`이다. 확인에는 채널·웹훅·메시지 ID·장부의 시도별 참조·메시지 생성 시각(구버전은 발송 참조 문구)과 카드 제목·설명·행 또는 첨부 이름·크기·원본 SHA-256이 필요하다. 구형 pending은 원문 스냅샷이 남아 해시를 대조할 수 있을 때만 확정한다. 영수증 근거가 없는 구형 pending은 운영 검토 대상으로 보존한다.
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

## 조정과 롤백

배포 전 두 예약과 작성자의 유휴 상태 및 다음 실행 여유를 확인하고 SQLite 온라인 백업과 코드·지침·스킬 백업을 남긴다. 동일 버전 전체를 반영한 뒤 격리 장부로 예약 예행 검사를 한다. `python -B urgent_discord.py unresolved`에서 미확정과 미검증 종결을 구분한다. ledger_unverified는 전달 성공이 아니다. 첨부 종결만으로 교체 점검을 막지는 않으며 사람이 경고를 검토한다. 구버전은 abandoned_unverified를 모를 수 있으므로 롤백 전 사건·버전·영수증과 이후 후속을 수동 대조한다. 새 발송이 있는 장부를 옛 백업으로 덮어쓰지 않는다.

예약은 abandon-unverified를 실행하지 않는다. 수동 조정은 --reviewer와 --reason, --evidence를 지정하고 --dry-run으로 대상을 검토한다. isolated 모드에서 동일한 검토 입력의 --approved-sha256도 필요하다. 종결에는 --accept-duplicate-risk와 화면 확인이 필요하다. 계정과 검토자 기록, 터미널 및 해시는 사람 신원이나 독립성을 증명하지 못한다. OS 권한을 분리한다. 실제 비밀을 사유에 쓰지 않는다. 원본 재전송은 금지한다.

`python -B urgent_discord.py stats-retry`로 통계 실패만 조회한다. 원인 수정 후 담당자가 --recompute YYYY-MM-DD로 대기 중인 금요일 통계만 복구한다. 전달을 반복하지 않는다.
