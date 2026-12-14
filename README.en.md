# Security News Clipping

Collect public security advisories and news and preview candidates for review. Connect Orca and Codex to edit Korean briefings and alerts and deliver them to Discord. [한국어](README.md)

- Collect dates and original links from RSS, public APIs, and official bulletin boards.
- Track candidates, source health, review status, and delivery history in SQLite.
- Publish a mobile card and Markdown report, including a seven-day roundup on Friday afternoons.

## Fictional output preview

```text
Live scan | Sources OK: 11/11 | Candidates: 1
Preview | Unreviewed feed metadata
- 2026-12-11T02:00:00+00:00 [example] Example organization reports customer data exposure
```

The output above is fictional. See the [sample card JSON](examples/card.json) and [Markdown report](examples/report.md) for an example briefing.

## First run without keys

You need Git, Python 3.10 or newer, and internet access. The project uses the Python standard library. If virtual environment creation fails on Linux, install the distribution's Python venv package.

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

The default command contacts live public feeds and shows source and candidate counts and up to three unreviewed titles. Zero candidates is possible. The temporary SQLite database is removed at the end of the run. The default command makes no Discord requests.

Append `--scan` for counts only or `--preview` to show titles. Source errors and partial failures are reported with exit code 2. Run with `--help` for all options.

## Optional Discord delivery

Prepare a reviewed card and report, a dedicated webhook, and its channel ID. `--discord DATE SLOT CARD REPORT --reviewed` validates the inputs and checks the delivery ledger for duplicates. For an offline format check, use the dry-run command in the configuration guide. [Discord configuration and DB migration](docs/CONFIGURATION.md)

## Scheduled operation

The morning and afternoon briefings reuse one dedicated Orca chat. Urgent alerts use a separate dedicated chat. Local monitoring recommends replacement after 60 observed reviews or two explicit context-limit errors. Quiet schedule slots, empty queues, already completed work, attachment-only recovery, and login failures do not count as reviews. An operator checks the ledger and run state before manually changing the existing schedule’s chat. [Scheduling, rotation, and recovery](docs/AUTOMATION.md)

## Detailed documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Orca authentication and scheduling](docs/AUTOMATION.md)
- [Troubleshooting and operations](docs/TROUBLESHOOTING.md)
- [Sources and attribution](docs/SOURCES.md)
- [Security reporting](SECURITY.md)

## License

The code is released under the [MIT license](LICENSE). External articles and feeds are subject to their publishers' terms.
