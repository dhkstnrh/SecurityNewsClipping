# Security News Clipping

Collect public security advisories and news and preview candidates for review. Connect Orca and Codex to edit Korean briefings and alerts and deliver them to Discord. [한국어](README.md)

- Collect dates and original links from RSS, public APIs, and official bulletin boards.
- Track candidates, source health, review status, and delivery history in SQLite.
- Publish a mobile card and Markdown report, including a seven-day roundup on Friday afternoons.

Mobile cards show the region, category, evidence-based priority and publication status. The highest visible priority sets the embed color. Daily cards show up to three issues and urgent alerts show one. The report opens with the KST window, regional counts and highlights, then closes with feed coverage. [Format and scoring (Korean)](docs/EDITORIAL-GUIDE.md)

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

## Briefing inputs and editorial decisions

Run `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json` (or `1300`) for the briefing's feed candidates, collection window, and freshness across the security and IT feeds. The assistant supplements the feed with web research and verifies original sources. Cards record evidence for exploitation, Korean impact, damage, and research value, plus material changes to an event. Use `urgent_discord.py rank` to inspect scores and unknowns, or `timeline --scope event --event EVENT` for the full event record. [Editorial guide](docs/EDITORIAL-GUIDE.md)

Daily briefings use 34 feeds including GeekNews and daily GitHub Trending. Add `--weekly` for the weekly list. Keep the full security selection and prioritize security in the three card slots. Append one or two major IT changes only when the original announcement establishes a material change and user impact. Omit that section otherwise. Seven-day topic shares are observational. Urgent alerts remain security-only.

Read every JSONL index listed in pages (up to 150 rows each), reconcile the counts against eligible_count and remove the temporary files after review. The default inline output flags truncation at 2 MiB. Daily sources include Google Security and Kakao Tech. Editors record individual search outcomes and access restrictions. [Source policy](docs/SOURCES.md)

## Chat management

Use four chats by default. Handle simple questions directly in Home. Reuse one chat for both daily briefings at 07:30 and 13:00 KST, a separate chat for urgent alerts, and a fourth for development and maintenance.

Prefer the same worker for development, testing, and deployment. If a lock is held, check progress and avoid duplicate runs. Use another worker only when reuse is unavailable, independent review is required, or the existing task cannot be recovered. Record the reason, completed work, verification results, and remaining steps in a local handoff. An operator manually reviews any recommendation to rotate a scheduled chat. [Rotation criteria (Korean)](docs/AUTOMATION.md#전용-대화-관리)

## Optional Discord delivery

Scheduled editors hand structured drafts to the project publisher, which validates the slot or claim, ledger, and payload before sending to the configured channel. Deployments with a separate publisher account may opt into independent approval. [Discord configuration and DB migration](docs/CONFIGURATION.md)

## Repository layout

- [Architecture](docs/ARCHITECTURE.md) · [Shared logic](src/) · [Operations tools](tools/)
- [Tests](tests/) · [Examples](examples/) · [Schedule templates](schedules/) · [Editorial skill](skills/daily-security-brief/SKILL.md)

Run existing commands from the repository root. Use `python -B -m unittest discover` for regression tests and `python -B package_release.py release.zip` to build and verify the public archive.

Before publishing, stage the changes and run `python -B package_release.py release.zip --check-git` to check the allowlist, staged content, and GitHub no-reply addresses.

## Detailed documentation

- [Editorial guide and preflight checks (Korean)](docs/EDITORIAL-GUIDE.md)

- [Architecture](docs/ARCHITECTURE.md)
- [Orca authentication and scheduling](docs/AUTOMATION.md)
- [Troubleshooting and operations](docs/TROUBLESHOOTING.md)
- [Sources and attribution](docs/SOURCES.md)
- [Security reporting](SECURITY.md)

## License

The code is released under the [MIT license](LICENSE). External articles and feeds are subject to their publishers' terms.

## Collection and delivery review

After cutoff, use a fresh private path for `python -B daily_feeds.py YYYY-MM-DD 0730 --pages --snapshot PRIVATE/YYYY-MM-DD-0730/run.json` (or 1300). Read every JSONL index and use its zero-based row number in the corresponding full JSON file. Check page totals, including review_pages separately. Use `timeline --brief` for triage and full event history for decisions. An ok feed can still have unknown coverage. Check late arrivals and failed sources against primary publications. Daily overlap is two hours with up to seven days of additional catch-up. Only two verified receipts advance collection checkpoints.

Use `python -B -m src.checkpoints PRIVATE/YYYY-MM-DD-0730/draft.json PRIVATE/YYYY-MM-DD-0730/run.json PRIVATE/YYYY-MM-DD-0730/card.json` before scheduled validation. Both headers must match the KST date, slot and interval. Include failed and partial source keys in the footer. Test with `python -B urgent_discord.py brief YYYY-MM-DD 0730 PRIVATE/YYYY-MM-DD-0730/card.json PRIVATE/YYYY-MM-DD-0730/report.md --scheduled --dry-run`. After review, remove only this run's page files with `python -B -m src.checkpoints --cleanup PRIVATE/YYYY-MM-DD-0730/run.json`.

Inspect `urgent_discord.py unresolved` and verify receipts with confirm. Only a human operator may close an unverified reservation with `abandon-unverified`, evidence, a reason, explicit acceptance of duplicate risk and interactive approval. Restrict terminal access separately. Never retry the original. A new material follow-up may proceed and a verified late receipt can still be linked. Preserve the four reusable chats, existing alert rules and manual review thresholds.

Use a new private directory for each date and slot. Replace PRIVATE and the date, quote paths and use 1300 throughout for afternoon runs. An existing snapshot is refused before collection. Reuse a completed snapshot only for its own slot. The Korean report footer must explain each unknown coverage interval and distinguish undated Trending lists. See the [example](examples/report.md). Review candidates appear in at most four completed editions. Interactive approval records a reviewer and local account but cannot authenticate a human. Isolated mode also requires the digest from an independent dry run. See [operations](docs/AUTOMATION.md) before rollback.
