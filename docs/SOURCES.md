# 수집원 검증과 채택

정기판의 `daily_feeds.py`는 아래 11개 출처를 회차 창에 맞춰 조회한다. 속보 필터를 통과하지 않는 기사와 권고도 포함하며 GitHub는 공개 검토 권고 최신 50건을 요청한다. 정기판은 KISA 목록을 참고해 편집 단계에서 개별 원문을 확인한다. 최신 항목의 날짜와 출처 성공 여부를 구분하고, 피드에서 발견되지 않은 중요 항목은 별도 검색으로 보완한다.

2026-12-14에 공개 HTTP 주소를 확인했다. 자동 채택은 후보 수집을 뜻한다. 발송 전에 직접 출처로 영향을 재검증한다.

| 검토 대상 | 공개 확인 | 적용 및 판단 |
| --- | --- | --- |
| 금융보안원 | [공식 유출 공지](https://www.fsec.or.kr/bbs/detail?bbsNo=12146&menuNo=66) HTTP 200. 목록 후보 URL은 문서 셸을 반환하며 기사·날짜 행을 확보하지 못했다. | 수동 직접 출처. 안정된 날짜 목록 또는 피드 확인 후 자동화 재검토. |
| MSRC | [Security Update Guide RSS](https://api.msrc.microsoft.com/update-guide/rss) HTTP 200, 5,944건 | 자동. 공식 CVE 변경과 패치 검토에 사용. 약 3.4 MB 응답으로 크기 한계 감시. |
| Google Security Blog | [공식 Atom](https://security.googleblog.com/feeds/posts/default) HTTP 200, 25건. 수집 시 첫 글 2026-04-23 | 수동 연구·정책 출처. 발행 간격이 길어 4시간 속보 수집의 효용이 낮다. |
| GitHub Advisories | [공식 공개 API](https://api.github.com/advisories?type=reviewed&severity=critical&per_page=50) HTTP 200, 50건 | 자동. 검토된 치명적 권고 위주이며 인증 없이 첫 페이지를 사용한다. 철회 항목은 후보에서 제외한다. |
| The Hacker News | [발행사 RSS](https://feeds.feedburner.com/TheHackersNews) HTTP 200, 50건 | 수동 탐색. 외부 피드 호스팅, 보도 중복과 2차 출처 비중을 고려했다. |
| BleepingComputer | [발행사 RSS](https://www.bleepingcomputer.com/feed/) HTTP 200, 15건 | 자동 탐색 보조. 대규모 침해·악용 신호 검토에 사용하며 기사 단독으로 속보를 승인하지 않는다. |
| SecurityWeek | [발행사 RSS](https://www.securityweek.com/feed/) HTTP 200, 10건 | 수동 탐색. 일반 뉴스 혼입과 영어 속보원 중복을 고려했다. |
| 티오리 | [공식 뉴스](https://theori.io/news) HTTP 200. 날짜가 포함된 공식 목록 및 [연구 블로그](https://theori.io/blog/) 확인 | 수동 최초 연구·발표 출처. 연구·기업 뉴스가 혼재하며 안정된 공식 RSS를 확인하지 못했다. 방어에 필요한 확인 사실만 인용한다. |
| Project Zero | [기존 공식 Atom 주소](https://googleprojectzero.blogspot.com/feeds/posts/default) HTTP 200, 10건. 새 도메인 글로 연결됨 | 수동 최초 연구 출처. 새 도메인에서 시도한 /rss.xml은 404였다. 연구의 속보 관련성을 사람이 검토한다. |
| CERT-EU | [공식 보안 권고 RSS](https://cert.europa.eu/publications/security-advisories-rss) HTTP 200, 10건 | 자동. 날짜의 CET/CEST를 UTC로 정규화한다. |

기존 보안뉴스, 데일리시큐, Cisco PSIRT, Fortinet PSIRT, CISA KEV, KISA 보호나라, 개인정보위는 유지한다. KISA와 개인정보위는 첫 페이지 및 KST 게시 날짜 기준이다. 공개 목록 개편, 비공개 공지, 피드에 반영되지 않은 상세 본문 변경 등은 대기열에서 누락될 수 있다.

## 수집 범위와 한도

공유 수집의 시작 주소는 고정 HTTPS이며 리디렉션을 허용하지 않습니다. 주소가 이동하면 새 공식 URL을 검증한 뒤 갱신합니다. 운영 DNS·프록시와 내부 주소 접근에는 별도 송신 정책을 적용합니다. 기사 링크에는 출처별 식별 파라미터만 남깁니다.

수집 대기는 30초를 기준으로 합니다. 소스별 4 MiB·6,000행, KISA 상세 최대 12건·응답당 512 KiB·두 시도, 정기판 소스별 150건·전체 2 MiB JSON을 적용합니다. 속보는 일반 소스별 150건, KEV는 기존 항목 갱신을 보존하기 위해 6,000행을 적용합니다. 파싱·후보 제한으로 결과가 잘리면 부분 성공으로 표시하고 응답 바이트 초과는 소스 실패로 표시합니다. 블로킹 소켓과 단일 파서 호출은 즉시 취소되지 않을 수 있어 운영 사전 검사의 프로세스 제한도 유지합니다.
