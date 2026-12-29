# Security News Clipping

Each headline starts with one severity dot. Text labels identify region, category, severity and status. Short bullets highlight impact and action. The report opens with key points, cites sources per story and closes with collection gaps.

Every edition checks domestic and international sources for P1 emergencies, P2 major patches, P3 incidents and research, and P4 policy, industry and IT. All eligible stories must match report headlines and primary links. Failed checks differ from zero eligible results. The card highlights up to three stories. The report can also cover patches and research. PHP and Node.js reviews distinguish affected configurations from observed exploitation. Held notices return for review for up to seven days.

Daily editions check 44 sources plus official site searches. Cards retain verified products, CVEs and aliases. Track customers separately and allow one evidence-backed defensive analysis per major alert. Claimed ack and defer commands require `--evidence PRIVATE/review.json`, keyed by candidate ID. See the [review contract](docs/EDITORIAL-GUIDE.md) and [source limits](docs/SOURCES.md).


[한국어](README.md)

Preview public security advisories and news in your terminal. The first run needs no API keys or accounts. It uses a temporary SQLite database and sends nothing to Discord.

## Run your first scan

- Install Git and Python 3.10 or later. The scan needs internet access and uses only the Python standard library.
- On Windows, include the Python launcher (`py`). On Linux, install your distribution’s `venv` package if needed.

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

## Check the result

- A full scan shows `Live scan | Sources OK: 11/11` and exits with code 0.
- `Candidates` can be zero. The preview lists up to three unreviewed titles.
- If a source fails even partially, the scan exits with code 2. Check `Source issues` and the [troubleshooting guide](docs/TROUBLESHOOTING.md).

Daily collection corrects one obsolete Oracle link from April 2016. CERT-EU logs each attempt and retries once on selected transient errors with at least three seconds left. Failed or partial results from either feed trigger official-site search tasks and a daily recheck covering up to seven days. See [retry limits and coverage](docs/AUTOMATION.md#feed-recovery).

## Optional Discord delivery

Publish Korean briefings at 07:30 and 13:00 KST and urgent alerts as needed. See a [sample card](examples/card.json) and [full report](examples/report.md).

> **1. Example organization exposes customer data**<br>
> Korea · Incident · Medium · New<br>
> The incident exposed addresses and phone numbers for 320 customers.

The next message shows only `Markdown 전문` and the file. Delivery references stay in the local ledger.

- [Configure Discord](docs/CONFIGURATION.md) with a webhook URL and channel ID.
- [Set up scheduling](docs/AUTOMATION.md) with the Orca CLI, a signed-in Codex bot, the editorial skill and dedicated chats.

[Operations in English](docs/AUTOMATION.md#operations) · [Sources](docs/SOURCES.md) · [Editorial guide](docs/EDITORIAL-GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Report a security issue](SECURITY.md)

Code is [MIT licensed](LICENSE). Publishers’ terms apply to articles and feeds.

[Editorial checks and five-edition review](docs/AUDIT.md) cover full titles, advisory mitigations, rejected alerts and a blind sample. Feed response, window coverage, decisions and inclusion are measured separately.

Use UTF-8 files with `--file` for sources and search results in Windows PowerShell 5.1. Run `manual-preview` against a separate ledger for a manual roundup. Missing independent assessments remain unevaluated.


Daily scans follow GitHub advisory cursors for up to five pages. Editors cross-check short GeekNews feeds against new posts and search results; a direct request to the new-post page returned HTTP 403. Editors verify release dates separately from Trending observations. [Coverage checks](docs/AUDIT.md)

KISA detail failures enter individual review. [Editorial checks](docs/AUDIT.md) cover prior alert recaps, important patch decisions, contents for ten or more stories and per-advisory source records.


Follow [coverage-3](docs/AUDIT.md). Review exploitation and harm signals, High or Critical rechecks, new advisories and routine updates in order. Count time-limited, unverified rows separately in the footer and carry them forward. Never select unread sources. Distinguish failed access, reprints, same-edition references, first publication and technical changes. Warn on damaged queues and replay intact confirmed pairs only. Preserve legacy recovery and require independent review and approval before deployment. Carry forward a new advisory at its original priority and review the oldest items first within each tier. Compare actual revisions. When time runs out, report the overall unverified count and separate counts for exploitation or harm signals and High or Critical rechecks. The groups can overlap. Carry these rows forward without blocking verified stories. Record access failures separately. For GitHub advisories only, a gap of up to five minutes at registration is inconclusive. Prior version changes take precedence. Quote the publication date from the source in initial before excluding an initial release. Defer unresolved cases. Record PowerShell timeouts, name resolution failures and closed connections as timeout, dns and reset. Carryover alone does not establish a revision. Keep source text, display logs, decisions and receipts private after evaluation.
