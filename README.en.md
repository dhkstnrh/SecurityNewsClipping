# Security News Clipping

Daily editions check 42 sources plus official site searches. Cards retain verified products, CVEs and aliases. Track customers separately and allow one evidence-backed defensive analysis per major alert. Claimed ack and defer commands require `--evidence PRIVATE/review.json`, keyed by candidate ID. See the [review contract](docs/EDITORIAL-GUIDE.md) and [source limits](docs/SOURCES.md).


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
