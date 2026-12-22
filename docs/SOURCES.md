# 수집원 검증과 채택

정기판의 `daily_feeds.py`는 기존 11곳과 정기 전용 33개 출처를 회차 창에 맞춰 조회한다. 속보 필터를 통과하지 않는 기사와 권고도 포함하며 GitHub는 공개 검토 권고를 커서로 최대 5쪽·250건 요청한다. 정기판은 KISA 목록을 참고해 편집 단계에서 개별 원문을 확인한다. 최신 항목의 날짜와 출처 성공 여부를 구분하고, 피드에서 발견되지 않은 중요 항목은 별도 검색으로 보완한다.

아래 표는 2026-12-14의 속보 채택 검토 기록이다. 정기판 추가 출처는 아래 별도 목록을 따른다. 자동 채택은 후보 수집을 뜻한다. 발송 전에 직접 출처로 영향을 재검증한다.

| 검토 대상 | 공개 확인 | 적용 및 판단 |
| --- | --- | --- |
| 금융보안원 | [공식 유출 공지](https://www.fsec.or.kr/bbs/detail?bbsNo=12146&menuNo=66) HTTP 200. 목록 후보 URL은 문서 셸을 반환하며 기사·날짜 행을 확보하지 못했다. | 수동 직접 출처. 안정된 날짜 목록 또는 피드 확인 후 자동화 재검토. |
| MSRC | [Security Update Guide RSS](https://api.msrc.microsoft.com/update-guide/rss) HTTP 200, 5,944건 | 자동. 공식 CVE 변경과 패치 검토에 사용. 약 3.4 MB 응답으로 크기 한계 감시. |
| Google Security Blog | [공식 Atom](https://security.googleblog.com/feeds/posts/default) HTTP 200, 25건. 수집 시 첫 글 2026-04-23 | 수동 연구·정책 출처. 발행 간격이 길어 4시간 속보 수집의 효용이 낮다. |
| GitHub Advisories | [공식 공개 API](https://api.github.com/advisories?type=reviewed&severity=critical&per_page=50) HTTP 200, 50건 | 자동. 검토된 치명적 권고 위주이며 속보 전용 조회는 인증 없이 첫 페이지만 사용한다. 정기판은 별도로 커서로 최대 5쪽을 조회한다. 철회 항목은 후보에서 제외한다. |
| The Hacker News | [발행사 RSS](https://feeds.feedburner.com/TheHackersNews) HTTP 200, 50건 | 수동 탐색. 외부 피드 호스팅, 보도 중복과 2차 출처 비중을 고려했다. |
| BleepingComputer | [발행사 RSS](https://www.bleepingcomputer.com/feed/) HTTP 200, 15건 | 자동 탐색 보조. 대규모 침해·악용 신호 검토에 사용하며 기사 단독으로 속보를 승인하지 않는다. |
| SecurityWeek | [발행사 RSS](https://www.securityweek.com/feed/) HTTP 200, 10건 | 수동 탐색. 일반 뉴스 혼입과 영어 속보원 중복을 고려했다. |
| 티오리 | [공식 뉴스](https://theori.io/news) HTTP 200. 날짜가 포함된 공식 목록 및 [연구 블로그](https://theori.io/blog/) 확인 | 수동 최초 연구·발표 출처. 연구·기업 뉴스가 혼재하며 안정된 공식 RSS를 확인하지 못했다. 방어에 필요한 확인 사실만 인용한다. |
| Project Zero | [기존 공식 Atom 주소](https://googleprojectzero.blogspot.com/feeds/posts/default) HTTP 200, 10건. 새 도메인 글로 연결됨 | 수동 최초 연구 출처. 새 도메인에서 시도한 /rss.xml은 404였다. 연구의 속보 관련성을 사람이 검토한다. |
| CERT-EU | [공식 보안 권고 RSS](https://cert.europa.eu/publications/security-advisories-rss) HTTP 200, 10건 | 자동. 날짜의 CET/CEST를 UTC로 정규화한다. |

기존 보안뉴스, 데일리시큐, Cisco PSIRT, Fortinet PSIRT, CISA KEV, KISA 보호나라, 개인정보위는 유지한다. KISA와 개인정보위는 첫 페이지 및 KST 게시 날짜 기준이다. 공개 목록 개편, 비공개 공지, 피드에 반영되지 않은 상세 본문 변경 등은 대기열에서 누락될 수 있다.

## 수집 범위와 한도

공유 수집의 시작 주소는 고정 HTTPS이며 리디렉션을 허용하지 않습니다. 주소가 이동하면 새 공식 URL을 검증한 뒤 갱신합니다. 운영 DNS·프록시와 내부 주소 접근에는 별도 송신 정책을 적용합니다. 기사 링크에는 출처별 식별 파라미터만 남깁니다.

수집 대기는 30초를 기준으로 합니다. 기본 4 MiB·6,000행(MSRC 8 MiB·12,000행), KISA 상세 최대 12건·응답당 512 KiB·두 시도, 정기판 --pages 파일당 150건·파일당 2 MiB(기본 인라인 전체 2 MiB)을 적용합니다. 속보는 일반 소스별 150건, KEV는 기존 항목 갱신을 보존하기 위해 6,000행을 적용합니다. 파싱·후보 제한으로 결과가 잘리면 부분 성공으로 표시하고 응답 바이트 초과는 소스 실패로 표시합니다. 블로킹 소켓과 단일 파서 호출은 즉시 취소되지 않을 수 있어 운영 사전 검사의 프로세스 제한도 유지합니다.

## 정기판 전용 후보

[GeekNews 공식 피드](https://news.hada.io/rss/news)는 현재 [고정 Atom 피드](https://feeds.feedburner.com/geeknews-feed)로 안내한다. 이 목적지와 정확히 일치할 때만 별도로 요청한다. [GitHub Trending 일간](https://github.com/trending)은 보안 권고 API와 별개다. `--weekly` 사용 시 [주간](https://github.com/trending?since=weekly)도 확인하며 일간과 겹치는 저장소는 한 번만 표시한다. 목록은 탐색용이다. 원문 확인·재인용과 분류 기준은 [편집 가이드](EDITORIAL-GUIDE.md)를 따른다.


## 정기판 추가 고정 출처

기존 [보호나라 보안공지](https://www.boho.or.kr/kr/bbs/list.do?bbsId=B0000133&menuNo=205020)는 한 번만 수집한다. 별도 보고서/가이드 피드는 [보호나라 RSS 안내](https://www.boho.or.kr/kr/subPage.do?menuNo=205121)에서 확인했다. [전자신문 분야별 RSS](https://www.etnews.com/rss/)는 HTTPS 주소로 요청한다.

| 출처 | 기본 탐색 분야 |
| --- | --- |
| [kisa-reports](https://www.boho.or.kr/kr/rss.do?bbsId=B0000127) | 보안 |
| [asec](https://asec.ahnlab.com/ko/feed/) | 보안 |
| [et-security](https://rss.etnews.com/04045.xml) | 보안 |
| [jpcert](https://www.jpcert.or.jp/rss/jpcert.rdf) | 보안 |
| [google-security](https://blog.google/security/rss/) | 보안 |
| [securityweek](https://www.securityweek.com/feed/) | 보안 |
| [hacker-news](https://feeds.feedburner.com/TheHackersNews) | 보안 |
| [ms-security](https://www.microsoft.com/en-us/security/blog/feed/) | 보안 |
| [et-it](https://rss.etnews.com/03.xml) | IT |
| [et-ai](https://rss.etnews.com/04046.xml) | IT |
| [kakao-tech](https://tech.kakao.com/feed) | IT |
| [naver-d2](https://d2.naver.com/d2.atom) | IT |
| [woowa](https://techblog.woowahan.com/feed/) | IT |
| [ars](https://feeds.arstechnica.com/arstechnica/index) | IT |
| [github-blog](https://blog.github.com/feed/) | IT |
| [github-changelog](https://blog.github.com/changelog/feed/) | IT |
| [openai](https://openai.com/news/rss.xml) | IT |
| [google-ai](https://blog.google/innovation-and-ai/technology/ai/rss/) | IT |
| [dotnet](https://devblogs.microsoft.com/dotnet/feed/) | IT |
| [aws](https://aws.amazon.com/about-aws/whats-new/recent/feed/) | IT |
| [gcp](https://docs.cloud.google.com/feeds/gcp-release-notes.xml) | IT |

기본 탐색 분야는 검토 순서에만 사용한다. 보안 사안은 어느 출처에서 발견해도 보안으로 다룬다. 출처별 응답 상태와 최신 날짜를 분리한다. 보고서/가이드는 한국 날짜로 판단하고 JPCERT 주간 항목과 Google Cloud 변경 공지는 개별 앵커를 유지한다. 전자신문 분야 간 같은 URL은 한 번만 검토한다. 각 출처의 elapsed_ms는 요청과 파싱 시간이며 전체 수집 대기는 30초, 동시 작업 수는 최대 12다. 속보는 11개 기존 출처와 45초 사전 검사만 사용한다.

## 매체별 확인과 제한

- [Google 보안 공식 블로그](https://blog.google/security/)에서 연결한 [RSS](https://blog.google/security/rss/)를 사용한다. 종전 FeedBurner는 4월에 정체됐다. 최신 날짜가 관측일보다 30일 넘게 오래되면 StaleGoogleFeed로 표시하고 공식 사이트 검색을 추가한다. [카카오 기술 블로그](https://tech.kakao.com/)의 고정 [RSS](https://tech.kakao.com/feed)는 끝 슬래시 없이 요청한다.
- [디지털데일리](https://www.ddaily.co.kr/)는 상시 사용할 공식 피드와 재사용 허가를 확인하지 못했다. [지디넷코리아](https://zdnet.co.kr/)의 공개 피드는 작동하지만 [약관 제9조](https://zdnet.co.kr/member/teamservice.php)의 배포와 인용 제한을 적용한다. [연합뉴스 RSS](https://www.yna.co.kr/rss/index)의 이용 범위와 발행사의 콘텐츠 이용 고지를 따른다. 매체별 공개 검색으로 기관 발표의 존재를 확인하고 독립 원문만 근거로 사용한다.
- [CISA 추가 권고](https://www.cisa.gov/cybersecurity-advisories)는 XML이 403을 반환해 공개 검색으로 보완한다. KEV는 기존대로 수집한다. 실제 확인·제한·실패 기록은 [편집 가이드](EDITORIAL-GUIDE.md)를 따른다.

## 범위와 지연

출처별 확인 시각과 양쪽 영수증 완료 시각은 source_checks로 관리한다. 파싱 정상인 출처는 이전 마감에서 2시간 겹쳐 확인하고 실패·부분 출처는 직전 성공까지 추가로 최대 7일을 재검토한다. github·geeknews의 정상 응답이나 범위 불명은 피드 하한을 늘리지 않고 coverage_gaps에 이전 공백을 별도 보존한다. 피드·검색 확인 또는 7일 경과로 닫은 이유를 남긴다. 7일이 지난 부분만 닫고 최근 실패 구간은 이어서 표시한다. 장부가 없는 첫 실행은 기본 24시간이며 월요일 주말 범위를 유지한다. RSS 최저 시각은 완전성 증명이 아니다. GitHub 권고 정기 조회는 갱신 내림차순 50건씩 최대 5페이지이며 반복·역순·오류·마감은 부분 결과다. MSRC는 행 또는 바이트 예산 80%부터 경고한다. 제한 초과는 limited로 표시하며 속보의 연속 장애와 구분한다. 출처의 권한 제한을 우회하지 않는다.

카카오 기술 블로그와 Google Cloud는 자정에 집중되는 발행 시각을 고려해 24시간을 겹쳐 재검토한다. 실제 발행일·업데이트 근거를 대조한다. Oracle과 CERT-EU를 제외하고 전체를 읽고 일부 행만 사용할 수 없는 경우 row_warning을 남기고 양 단계가 확정되면 다음 확인점으로 전진한다. 실패·페이지 오류·행 제한·마감은 이전 확인점부터 재검토한다. 바이트 한도를 넘어 전체를 받지 못하면 연속 실패를 센다. review_limits는 네 회차 표시 완료와 7일 경과를 각각 누적 집계한다. 두 값은 중복될 수 있다. 날짜 없는 Trending은 날짜 범위 확인과 분리한다.

## 연구 및 제조사 원문

정기 추가 피드 8곳은 [xint](https://xint.io/blog/rss), [theori](https://theori.io/blog/rss), [project-zero](https://projectzero.google/feed.xml), [talos](https://blog.talosintelligence.com/rss/), [unit42](https://unit42.paloaltonetworks.com/feed/), [wiz](https://www.wiz.io/feed/rss.xml), [oracle](https://www.oracle.com/ocom/groups/public/@otn/documents/webcontent/rss-otn-sec.xml), [apple-security](https://security.apple.com/blog/feed.rss)이다. 기존 ASEC, MSRC, Microsoft Security, Cisco 권고와 함께 원문·사건 키를 대조한다. 추가 8곳의 부분 응답·실패는 공식 도메인 검색으로 보완한다. 발행 간격이 긴 티오리와 Apple 연구 블로그는 마지막 날짜를 점검한다. Xint는 티오리와 별도 피드다. 속보는 기존 보안 11곳과 기준을 유지한다.

[S2W](https://www.s2w.inc/en/resources/blog), [Mandiant](https://cloud.google.com/blog/topics/threat-intelligence), [NHN Cloud](https://www.nhncloud.com/kr/support/notice), [Apple 제품 업데이트](https://support.apple.com/en-us/100100)는 고정 최신 피드로 확인되지 않아 매회 공식 사이트 검색 후 개별 공지를 대조한다. 검색 색인·로그인·게시 지연으로 전수 확인할 수 없다. 핵티브는 주체와 공식 주소가 확인되지 않아 고정 등록하지 않는다.

## 부분 응답과 일시 장애

- **Oracle** — 정기 RSS의 출처·GUID·제목·발행 시각·옛 URL이 모두 일치하는 2016년 4월 한 건만 [공식 보관소](https://www.oracle.com/security-alerts/cpuarchive.html)의 [현재 권고 주소](https://www.oracle.com/security-alerts/cpuapr2016v3.html)로 바꾼다. 구형 호스트에는 접속하지 않는다. `archive_rewrites`는 주소 정정 수다. 새 발행이나 이번 회차 채택을 뜻하지 않는다.
- **CERT-EU** — 정기·속보 모두 공통 30초 수집 마감 안에서 첫 요청에 최대 14초, 재요청에 최대 8초의 소켓 대기 한도를 둔다. 첫 시도에서 시간 초과·연결 초기화 또는 HTTP 502·503·504가 발생하고 공통 마감까지 3초 이상 남았을 때 같은 주소로 한 번만 더 요청한다. Retry-After가 있는 HTTP 오류, 리디렉션, 403·429, 크기 초과나 잘못된 XML에는 재시도하지 않는다. 마감까지 결과가 없으면 ScanDeadline으로 남을 수 있다. 속보 사전 검사 45초는 그대로다.
- **진단** — 정기 스냅샷에서 `sources.cert-eu.attempts`를 확인한다. open은 연결부터 응답 헤더까지, read는 본문 수신 중, complete는 수신 완료다. 단계는 실패 지점을 좁히는 단서이며 open만으로 DNS·TLS·서버 지연을 가릴 수 없다. complete라도 XML 검증과 날짜·범위 확인이 남는다. 두 번째 요청이 성공해도 첫 오류는 시도 목록에 남는다. 속보는 오류·재시도 시 표준 오류에 진단을 출력한다.
- **정기판 복구** — 두 출처가 failed 또는 partial이면 사용 가능한 행을 유지하고 `search_tasks`의 [Oracle](https://www.oracle.com/security-alerts/) 또는 [CERT-EU](https://cert.europa.eu/publications/security-advisories/2026) 공식 사이트 질의를 실행한다. 검색 과제 생성과 실제 검색을 구분한다. `searches`에 같은 출처 키로 시각·질의·원문 확인·결정을 기록하고 전문 하단에 상태와 확인 한계를 남긴다. 검색 성공으로 피드 상태를 바꾸지 않는다.
- **다음 회차** — 카드와 전문 영수증이 모두 확정된 정기 이력만 사용한다. 두 피드는 일부 행만 빠져도 정상 확인 시점을 전진시키지 않는다. 직전 정상 마감 또는 최초 실패 회차 시작을 기준으로 2시간을 겹쳐 읽고 회복을 위한 추가 조회는 이번 마감에서 최대 7일 전까지다. `review_from`과 `backfill_limited`를 확인한다. 검색 날짜 조건은 기본 회차 기준이므로 앞선 공백은 별도로 대조한다. 피드 보존 범위와 검색 색인 한계 때문에 전수 복구를 보장할 수 없다. 같은 URL과 이미 발송한 사건·변경은 중복 확인한다. 격리 수동판은 운영 확인 시점을 바꾸지 않는다.

정기 전용 [PHP Atom](https://www.php.net/feed.atom)과 [Node.js RSS](https://nodejs.org/en/feed/blog.xml)는 보안 공지만 선별한다. PHP는 공지별 보관소 앵커를 보존한다. 실패·부분 응답은 공식 도메인 검색으로 보완한다. 일반 릴리스까지 전수 확인하지 않는다.

정기판은 44곳과 별도로 매회 국내외 P1~P4를 검색한다. [캐나다 사이버보안센터](https://www.cyber.gc.ca/en/alerts-advisories), [AWS 보안 공지](https://aws.amazon.com/security/security-bulletins/), [국내 정책브리핑](https://www.korea.kr/) 등은 추가 검색 예시다. 고정 피드 성공 수에 넣지 않는다.
