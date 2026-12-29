import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from functools import cache
from time import monotonic
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from urgent_collector import UTC, KST, STATE, NoRedirect, connect, download

from src.editorial import (
    EventConflict, briefing_window, direct_link, manifest, ranked, reserve, timeline, validate_report_layout, validate_weekly,
    weekly_required,
)
from src.quality import save_week
from src import audit, checkpoints, review
from src.editorial import verify_status
from src.mobile import canonical, readable, readable_card, badge, render, validate_mobile_report, validate_search_log


MAX_CARD_BYTES = 256 * 1024
MAX_REPORT_BYTES = 1024 * 1024
MAX_RECEIPT_BYTES = 64 * 1024
CHANNEL = ""


def bounded_file(path, limit):
    with path.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input file exceeds limit")
    return data


def review_digest(action, *parts):
    digest = hashlib.sha256(action.encode("ascii"))
    for part in parts:
        data = part if isinstance(part, bytes) else str(part).encode("utf-8")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def publisher_mode():
    mode = os.environ.get("SECURITY_NEWS_PUBLISHER_MODE", "scheduled")
    if mode not in {"scheduled", "isolated"}:
        raise ValueError("unknown publisher mode")
    return mode


@cache
def publisher_settings():
    if publisher_mode() == "isolated":
        config = Path(os.environ["SECURITY_NEWS_PUBLISHER_CONFIG"])
        if not config.is_absolute() or config.resolve().is_relative_to(Path(__file__).resolve().parent):
            raise ValueError("publisher configuration must be outside the project")
        return json.loads(bounded_file(config, 4096))

    # Preserve the existing deployment configuration. Only the delivery path calls this.
    allowed = {"DISCORD_WEBHOOK_URL", "DISCORD_CHANNEL_ID"}
    settings = {}
    env_path = Path(__file__).resolve().with_name(".env")
    if env_path.is_file():
        for line in bounded_file(env_path, 16384).decode("utf-8-sig").splitlines():
            key, separator, value = line.strip().removeprefix("export ").partition("=")
            if separator and key.strip() in allowed:
                settings.setdefault(key.strip(), value.strip().strip(chr(34) + chr(39)))
    return {"webhook": os.environ.get("DISCORD_WEBHOOK_URL", settings.get("DISCORD_WEBHOOK_URL", "")),
            "channel": os.environ.get("DISCORD_CHANNEL_ID", settings.get("DISCORD_CHANNEL_ID", ""))}


WEBHOOK = re.compile(r"https://discord\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
DELIVERY_SCHEMA = """CREATE TABLE IF NOT EXISTS deliveries (
    event TEXT NOT NULL, revision TEXT NOT NULL, status TEXT NOT NULL,
    at TEXT NOT NULL, message_id TEXT, PRIMARY KEY (event, revision)
)"""
BRIEF_SCHEMA = """CREATE TABLE IF NOT EXISTS briefing_payloads (
    event TEXT PRIMARY KEY, card TEXT NOT NULL, report BLOB NOT NULL
)"""
EVIDENCE_SCHEMA = """CREATE TABLE IF NOT EXISTS delivery_evidence (
    event TEXT, revision TEXT, expected TEXT NOT NULL, PRIMARY KEY(event, revision)
)"""


def request_discord(url, payload=None, content_type="application/json"):
    deadline = monotonic() + 12
    request = Request(url, data=payload, headers={
        "Content-Type": content_type, "User-Agent": "SecurityNewsClipping/1.0"
    })
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=12) as response:
        if response.status != 200:
            raise ValueError("unexpected status")
        data = bytearray()
        while monotonic() < deadline:
            chunk = response.read1(min(16384, MAX_RECEIPT_BYTES + 1 - len(data)))
            if not chunk:
                return json.loads(data)
            data.extend(chunk)
            if len(data) > MAX_RECEIPT_BYTES:
                raise ValueError("Discord response exceeds limit")
        raise TimeoutError("Discord response deadline")


def discord(url, body=None):
    return request_discord(url, json.dumps(body).encode() if body is not None else None)


def checked_card(card):
    title, description = card["title"], card["description"]
    if not isinstance(title, str) or not 1 <= len(title) <= 256:
        raise ValueError("invalid title")
    if not isinstance(description, str) or not 1 <= len(description) <= 3800:
        raise ValueError("invalid description")
    if re.search(r"discord(?:app)?\.com/api/webhooks/", title + description, re.I):
        raise ValueError("webhook in card")
    return {"embeds": [{"title": title, "description": description}], "allowed_mentions": {"parse": []}}


def webhook():
    global CHANNEL
    config = publisher_settings()
    value, channel = config["webhook"], config["channel"]
    if WEBHOOK.fullmatch(value) and re.fullmatch(r"[0-9]{16,22}", channel):
        CHANNEL = channel
        return value
    raise ValueError("Discord webhook and channel are required")



def receipt_id(receipt):
    message_id = str(receipt.get("id", ""))
    if str(receipt.get("channel_id")) != CHANNEL or not re.fullmatch(r"[0-9]{16,22}", message_id):
        raise ValueError("invalid delivery receipt")
    return message_id


def verify_receipt(receipt, expected):
    if receipt.get("content") != expected["content"]:
        raise ValueError("delivery reference mismatch")
    attachments = receipt.get("attachments", [])
    embeds = receipt.get("embeds", [])
    if "filename" in expected:
        if (embeds or len(attachments) != 1 or attachments[0].get("filename") != expected["filename"]
                or attachments[0].get("size") != expected["size"]):
            raise ValueError("attachment mismatch")
    else:
        if attachments or len(embeds) != len(expected["embeds"]):
            raise ValueError("card stage mismatch")
        for sent, wanted in zip(embeds, expected["embeds"]):
            if any(sent.get(key) != value for key, value in wanted.items() if key != "fields"):
                raise ValueError("card content mismatch")
            fields = [{"name": field.get("name"), "value": field.get("value"),
                       "inline": field.get("inline", False)} for field in sent.get("fields", [])]
            if fields != wanted.get("fields", []):
                raise ValueError("card fields mismatch")
    return receipt_id(receipt)


def send(db, event, revision, body, *, post=None, entries=(), snapshot=None, collection=None, bundle=None):
    prior = db.execute("SELECT status FROM deliveries WHERE event = ? AND revision = ?",
                       (event, revision)).fetchone()
    if prior:
        if prior[0] == ABANDONED:
            print(ABANDONED)
            return 2
        print("already_sent" if prior[0] == "sent" else prior[0])
        return 0 if prior[0] == "sent" else 2

    url = webhook()
    metadata = discord(url)
    if str(metadata.get("channel_id")) != CHANNEL:
        raise ValueError("webhook channel mismatch")
    hook_id = str(metadata.get("id", ""))
    if WEBHOOK.fullmatch(url) and hook_id != urlsplit(url).path.split("/")[3]:
        raise ValueError("webhook identity mismatch")
    reference = uuid4().hex
    if revision == "report" and event.startswith("daily:"):
        filename, data = body
        expected = {"content": "Markdown 전문", "filename": filename, "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()}
        body = (filename, data, expected["content"])
    else:
        body = {**body, "content": ""}
        expected = {"content": "", "embeds": body.get("embeds", [])}
    if hook_id:
        expected["webhook_id"] = hook_id
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE INDEX IF NOT EXISTS deliveries_status_at ON deliveries(status, at)")
        db.execute("CREATE INDEX IF NOT EXISTS deliveries_message ON deliveries(message_id)")
        if db.execute("SELECT 1 FROM deliveries WHERE event = ? AND status = 'pending'",
                      (event,)).fetchone():
            print("pending delivery requires verification", file=sys.stderr)
            return 2
        if db.execute("SELECT 1 FROM deliveries WHERE event = ? AND revision = ?",
                      (event, revision)).fetchone():
            print("delivery already recorded")
            return 2
        if entries or snapshot is not None:
            reserve(db, event, revision, entries)
        if snapshot is not None:
            checkpoints.stage(db, event, collection, snapshot[1], bundle=bundle, attempt=reference)
            db.execute("INSERT INTO briefing_payloads VALUES (?, ?, ?) "
                       "ON CONFLICT(event) DO UPDATE SET card=excluded.card, report=excluded.report",
                       (event, *snapshot))
            db.execute("CREATE TABLE IF NOT EXISTS quality_briefs (event TEXT PRIMARY KEY, selected INTEGER)")
            db.execute("INSERT OR REPLACE INTO quality_briefs VALUES (?, ?)",
                       (event, len({entry[0] for entry in entries if entry[2] != "digest"})))
        db.execute(EVIDENCE_SCHEMA)
        # IDs stay local. Refuse indistinguishable concurrent attempts until reconciled.
        fingerprint = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_refs (
            event TEXT, revision TEXT, ref TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL,
            PRIMARY KEY(event, revision))""")
        if db.execute("""SELECT 1 FROM delivery_refs r JOIN deliveries d USING(event,revision)
                         WHERE r.fingerprint=? AND d.status IN ('pending','abandoned_unverified')
                         AND abs(julianday(d.at)-julianday(?))*86400 <= 150""",
                      (fingerprint, datetime.now(UTC).isoformat())).fetchone():
            raise EventConflict("ambiguous duplicate payload")
        db.execute("INSERT INTO delivery_refs VALUES (?,?,?,?)", (event, revision, reference, fingerprint))
        expected["local_ref"] = reference
        db.execute("INSERT OR REPLACE INTO delivery_evidence VALUES (?, ?, ?)",
                   (event, revision, json.dumps(expected)))
        claimed = db.execute(
            "INSERT OR IGNORE INTO deliveries (event, revision, status, at) VALUES (?, ?, 'pending', ?)",
            (event, revision, datetime.now(UTC).isoformat()),
        ).rowcount
    if not claimed:
        print("delivery already recorded")
        return 2
    try:
        receipt = (post or discord)(url + "?wait=true", body)
    except HTTPError as error:
        if error.code in {400, 401, 403, 404, 413, 429}:
            with db:
                deleted = db.execute("DELETE FROM deliveries WHERE event = ? AND revision = ? AND status = 'pending'",
                                     (event, revision)).rowcount
                if deleted:
                    db.execute("DELETE FROM delivery_evidence WHERE event = ? AND revision = ?", (event, revision))
                    db.execute("DELETE FROM delivery_refs WHERE event=? AND revision=? AND ref=?",
                               (event, revision, reference))
                    if snapshot is not None:
                        db.execute("DELETE FROM briefing_payloads WHERE event = ?", (event,))
                        db.execute("DELETE FROM quality_briefs WHERE event = ?", (event,))
        raise
    if metadata.get("id") and str(receipt.get("webhook_id")) != str(metadata["id"]):
        raise ValueError("receipt does not match webhook")
    message_id = verify_receipt(receipt, expected)
    with db:
        # A human may have closed the reservation while the receipt was in flight.
        mark_sent(db, event, revision, message_id, reference=expected.get("local_ref"))
    print("sent")
    return 0


def multipart_report(url, report):
    filename, data, content = report
    boundary = uuid4().hex
    metadata = json.dumps({"content": content, "flags": 4096,
                           "allowed_mentions": {"parse": []},
                           "attachments": [{"id": 0, "filename": filename}]}).encode()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
            'Content-Type: application/json\r\n\r\n').encode() + metadata
    body += (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; '
             f'filename="{filename}"\r\nContent-Type: text/markdown; charset=utf-8\r\n\r\n').encode()
    body += data + f'\r\n--{boundary}--\r\n'.encode()
    return request_discord(url, body, f"multipart/form-data; boundary={boundary}")


def brief_event(day, slot):
    return f"daily:{day.isoformat()}:{slot}"


def briefing_today():
    return datetime.now(KST).date()


def briefing_payload(card, report, *, strict=False, legacy=False, previous=False, old_punctuation=False, historical=False):
    if not isinstance(card.get("fields", []), list):
        raise ValueError("invalid briefing fields")
    card = {**card, "title": card["title"].strip(), "description": card["description"].strip(),
            "fields": [{**field, "name": field["name"].strip(), "value": field["value"].strip()}
                       for field in card.get("fields", [])]}
    if "layout" in card and card["layout"] != "mobile":
        raise ValueError("unknown layout")
    color = None
    if card.get("layout") == "mobile":
        card, color = render(card, legacy=legacy, previous=previous, old_punctuation=old_punctuation, historical=historical)
    fields = card.get("fields", [])
    if not isinstance(fields, list) or len(fields) > 3:
        raise ValueError("invalid briefing fields")
    body = checked_card(card)
    if strict and len(card["description"]) > 240:
        raise ValueError("card description too long")
    for field in fields:
        if (not isinstance(field, dict) or not isinstance(field.get("name"), str)
                or not 1 <= len(field["name"]) <= 256 or not isinstance(field.get("value"), str)
                or not 1 <= len(field["value"].encode("utf-16-le")) // 2 <= 1024):
            raise ValueError("invalid briefing field")
        if strict:
            lines = field["value"].splitlines()
            if (len(field["name"]) > 85 or len(field["value"]) > 720
                    or not 1 <= len(lines) <= 7 or any(not line.startswith("\u2022 ") for line in lines if line or card.get("layout") != "mobile")
                    or not direct_link(lines[-1])):
                raise ValueError("invalid mobile card field")
    embed = body["embeds"][0]
    if color is not None:
        embed["color"] = color
    if len(embed["title"]) + len(embed["description"]) + sum(
        len(field["name"]) + len(field["value"]) for field in fields
    ) > 5800:
        raise ValueError("briefing embed too long")
    embed["fields"] = [{"name": field["name"], "value": field["value"], "inline": False}
                       for field in fields]
    if legacy:
        embed["footer"] = {"text": "다음 메시지에서 Markdown 전문을 열 수 있어요."}
    if re.search(r"discord(?:app)?\.com/api/webhooks/", json.dumps(body), re.I):
        raise ValueError("webhook in briefing card")
    if not report.strip() or len(report) > MAX_REPORT_BYTES:
        raise ValueError("invalid report size")
    if re.search(r"discord(?:app)?\.com/api/webhooks/", report.decode("utf-8"), re.I):
        raise ValueError("webhook in report")
    return body


def validated_brief(day, slot, card, report, *, strict=True, historical=False):
    body = briefing_payload(card, report, strict=strict, previous=historical)
    entries = manifest(card, official=strict)
    if any(entry[2] == "digest" for entry in entries) and not (
        weekly_required(day, slot) or (day.weekday() == 0 and slot == "0730")
    ):
        raise ValueError("digest exception outside roundup")
    if strict:
        updates = {entry[0] for entry in entries if entry[2] != "digest"}
        fields = [field.get("event", "").lower() for field in card.get("fields", [])]
        if len(fields) != len(set(fields)) or not set(fields) <= updates:
            raise ValueError("card fields must name unique non-digest events")
        report_text = report.decode("utf-8-sig")
        if not historical:
            validate_report_layout(canonical(report_text), has_updates=bool(updates))
            if card.get("layout") == "mobile":
                if "**📌" in report_text or "**📡" in report_text:
                    readable(report_text)
                validate_mobile_report(card, report_text)
        if weekly_required(day, slot):
            validate_weekly(canonical(report_text))
    return body, entries


def manual_preview(root):
    """Validate a separate daily roundup against a private online backup. Never sends."""
    state = root / "manual.sqlite3"
    audit.check(state.is_file() and not state.is_symlink() and
                (not STATE.exists() or not state.samefile(STATE)), "isolated ledger required")
    raw = bounded_file(root / "card.json", MAX_CARD_BYTES)
    card = json.loads(raw.decode("utf-8-sig"))
    report = bounded_file(root / "report.md", MAX_REPORT_BYTES)
    text = report.decode("utf-8-sig")
    run = audit.read(root / "run.json")
    data = card["collection"]
    cutoff = datetime.fromisoformat(data["cutoff"])
    day = cutoff.date()
    now = datetime.now(KST)
    audit.check(data.get("manual") is True and run.get("window_basis") == "manual"
                and cutoff.utcoffset() == timedelta(hours=9) and cutoff <= now and day == now.date()
                and data["start"] == cutoff.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
                and all(run["collection"].get(k) == data.get(k) for k in run["collection"]), "manual window")
    audit.check("종합판" in card["title"] and "종합판" in text.splitlines()[0], "roundup title")
    audit.check(not read_deliveries(state, brief_event(day, "manual")), "manual already reserved")
    readable_card(card)
    readable(text)
    audit.verify(root, card, text)
    review.scheduled(card, now, True, text)
    checkpoints.validate(card, text, run, now)
    validate_search_log(text)
    _, entries = validated_brief(day, "manual", card, report)
    preview_status(state, entries)
    return day, card, report, (hashlib.sha256(raw).hexdigest(), hashlib.sha256(report).hexdigest())


def send_brief(db, day, slot, card=None, report=None, *, strict=False, manual_root=None, approved_hashes=None, bundle=None):
    if slot == "manual" or (card and card.get("collection", {}).get("manual")):
        audit.check(slot == "manual" and manual_root is not None and strict, "manual verification required")
        checked_day, checked_card, checked_report, hashes = manual_preview(manual_root)
        db_path = Path(db.execute("PRAGMA database_list").fetchone()[2])
        audit.check(db_path.samefile(manual_root / "manual.sqlite3") and day == checked_day
                    and hashes == approved_hashes and card == checked_card and report == checked_report,
                    "manual approval mismatch")
        bundle = audit.verify(manual_root, card, report.decode("utf-8-sig"))
        with (manual_root / "one-attempt.lock").open("x", encoding="ascii") as lock:
            lock.write(" ".join(hashes))
    event = brief_event(day, slot)
    db.execute(BRIEF_SCHEMA)
    if card is not None:
        audit.check(not card.get("collection",{}).get("quality",{}).get("archive_only"), "archive cannot publish")
        body, entries = validated_brief(day, slot, card, report, strict=strict)
        print("card:", end=" ")
        status = send(db, event, "card", body, entries=entries,
                      snapshot=(json.dumps(body), report),
                      collection=card.get("collection") if strict else None, bundle=bundle)
        if status:
            return status
    stages = dict(db.execute("SELECT revision, status FROM deliveries WHERE event = ?", (event,)))
    if stages.get("report") == "sent":
        print("already_sent")
        return 0
    if stages.get("report") == ABANDONED:
        return 2
    if stages.get("card") != "sent":
        raise ValueError("a verified card is required before resuming the attachment")
    row = db.execute("SELECT report FROM briefing_payloads WHERE event = ?", (event,)).fetchone()
    if not row:
        # Another worker may have completed and removed the attachment snapshot.
        if db.execute("SELECT 1 FROM deliveries WHERE event = ? AND revision = 'report' AND status = 'sent'",
                      (event,)).fetchone():
            return 0
        raise ValueError("briefing payload unavailable")
    if not isinstance(row[0], bytes) or not 0 < len(row[0]) <= MAX_REPORT_BYTES:
        raise ValueError("invalid stored report size")
    filename = f"security-brief-{day.isoformat()}-{slot}.md"
    print("report:", end=" ")
    return send(db, event, "report", (filename, row[0]), post=multipart_report)


def mark_sent(db, event, revision, message_id, *, reference=None):
    db.execute("BEGIN IMMEDIATE")
    if reference and not db.execute(
            "SELECT 1 FROM delivery_refs WHERE event=? AND revision=? AND ref=?",
            (event, revision, reference)).fetchone():
        raise ValueError("delivery attempt changed")
    if db.execute("SELECT 1 FROM deliveries WHERE message_id = ? AND (event, revision) <> (?, ?)",
                  (message_id, event, revision)).fetchone():
        raise ValueError("message already belongs to another delivery")
    if db.execute("UPDATE deliveries SET status='pending' WHERE event=? AND revision=? AND status=?",
                  (event, revision, ABANDONED)).rowcount:
        db.execute("UPDATE reconciliation SET late_id=? WHERE event=? AND revision=?", (message_id, event, revision))
    changed = db.execute("UPDATE deliveries SET status = 'sent', message_id = ? "
                         "WHERE event = ? AND revision = ? AND status = 'pending'",
                         (message_id, event, revision)).rowcount
    if not changed:
        if db.execute("SELECT 1 FROM deliveries WHERE event = ? AND revision = ? "
                      "AND status = 'sent' AND message_id = ?", (event, revision, message_id)).fetchone():
            return
        raise ValueError("delivery reservation changed")
    db.execute("DELETE FROM delivery_evidence WHERE event = ? AND revision = ?", (event, revision))
    if event.startswith("daily:") and revision == "report":
        db.execute("DELETE FROM briefing_payloads WHERE event = ?", (event,))
        _, raw_day, slot = event.split(":")
        day = date.fromisoformat(raw_day)
        if weekly_required(day, slot):
            db.execute("SAVEPOINT weekly_stats")
            try:
                save_week(db, day, KST, UTC)
            except (ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
                db.execute("ROLLBACK TO weekly_stats")
                db.execute("CREATE TABLE IF NOT EXISTS stats_retry(event TEXT PRIMARY KEY)")
                db.execute("INSERT OR IGNORE INTO stats_retry VALUES (?)", (event,))
                print("weekly statistics require recalculation", file=sys.stderr)
            finally:
                db.execute("RELEASE weekly_stats")
    if event.startswith("daily:"):
        checkpoints.complete(db, event, datetime.now(UTC))


ABANDONED = "abandoned_unverified"


def reconcile(db, event, revision, reason, evidence, *, approved_at, reviewer=None):
    """Bind human approval to this pending reservation, even across a concurrent rejection."""
    if not all(8 <= len(x.strip()) <= 500 for x in (reason, evidence)):
        raise ValueError("reason and evidence references required")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS reconciliation (
            event TEXT, revision TEXT, at TEXT, reason TEXT, evidence TEXT, expected TEXT,
            late_id TEXT, PRIMARY KEY(event, revision))""")
        row = db.execute("SELECT expected FROM delivery_evidence WHERE event=? AND revision=?",
                         (event, revision)).fetchone()
        if not row or db.execute("UPDATE deliveries SET status=? WHERE event=? AND revision=? "
                                 "AND status='pending' AND message_id IS NULL AND at=?",
                                 (ABANDONED, event, revision, approved_at)).rowcount != 1:
            raise ValueError("pending evidence required")
        if reviewer:
            import getpass
            db.execute("""CREATE TABLE IF NOT EXISTS reconciliation_actor(
                event TEXT, revision TEXT, reviewer TEXT, account TEXT, PRIMARY KEY(event,revision))""")
            db.execute("INSERT INTO reconciliation_actor VALUES (?,?,?,?)",
                       (event, revision, reviewer, getpass.getuser()))
        db.execute("INSERT INTO reconciliation VALUES (?,?,?,?,?,?,NULL)",
                   (event, revision, datetime.now(UTC).isoformat(), reason, evidence, row[0]))


def confirm_delivery(db, event, revision, message_id):
    prior = db.execute("SELECT status FROM deliveries WHERE event = ? AND revision = ?",
                       (event, revision)).fetchone()
    if not prior or prior[0] not in ("pending", ABANDONED) or not re.fullmatch(r"[0-9]{16,22}", message_id):
        raise ValueError("pending delivery and message ID required")
    db.execute(EVIDENCE_SCHEMA)
    evidence = db.execute("SELECT expected FROM delivery_evidence WHERE event = ? AND revision = ?",
                          (event, revision)).fetchone()
    if not evidence:
        raise ValueError("legacy pending delivery lacks verification evidence")
    url = webhook()
    metadata = discord(url)
    if str(metadata.get("channel_id")) != CHANNEL:
        raise ValueError("webhook channel mismatch")
    receipt = discord(url + "/messages/" + message_id)
    hook_id = str(metadata.get("id", ""))
    if (receipt_id(receipt) != message_id or not hook_id
            or str(receipt.get("webhook_id")) != hook_id):
        raise ValueError("receipt does not match webhook")
    expected = json.loads(evidence[0])
    if expected.get("webhook_id", hook_id) != hook_id:
        raise ValueError("delivery used a different webhook")
    if "local_ref" in expected:
        row = db.execute("""SELECT d.at,r.ref FROM deliveries d JOIN delivery_refs r USING(event,revision)
                            WHERE d.event=? AND d.revision=?""", (event, revision)).fetchone()
        if not row or row[1] != expected["local_ref"]:
            raise ValueError("reservation reference mismatch")
        # Compare the message creation time, never the (possibly much later) lookup time.
        created = datetime.fromisoformat(receipt.get("timestamp", "").replace("Z", "+00:00"))
        if created.tzinfo is None or not -30 <= (created - datetime.fromisoformat(row[0])).total_seconds() <= 120:
            raise ValueError("receipt outside reservation window")
    verify_receipt(receipt, expected)
    if "filename" in expected:
        digest = expected.get("sha256")
        if digest is None:
            snapshot = db.execute("SELECT report FROM briefing_payloads WHERE event = ?", (event,)).fetchone()
            if not snapshot or len(snapshot[0]) != expected["size"]:
                raise ValueError("legacy attachment has no verification snapshot")
            digest = hashlib.sha256(snapshot[0]).hexdigest()
        verify_attachment(receipt, expected["size"], digest)
    with db:
        # A human may have closed the reservation while the receipt was in flight.
        mark_sent(db, event, revision, message_id, reference=expected.get("local_ref"))
    print("confirmed")


def verify_attachment(receipt, size, digest):
    if not 0 < size <= MAX_REPORT_BYTES:
        raise ValueError("invalid attachment size")
    attachment = urlsplit(receipt["attachments"][0]["url"])
    if (attachment.scheme != "https" or attachment.netloc not in {"cdn.discordapp.com", "media.discordapp.net"}
            or not attachment.path.startswith("/attachments/")):
        raise ValueError("untrusted attachment location")
    _, data = download(attachment.geturl(), timeout=12, max_bytes=size, direct=True)
    if len(data) != size or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
        raise ValueError("attachment content mismatch")


def recover_brief(db, day, slot, card, report, ids):
    """Record an older, complete briefing after checking both live receipts."""
    if len(set(ids)) != 2 or not all(re.fullmatch(r"[0-9]{16,22}", value) for value in ids):
        raise ValueError("two distinct Discord receipt IDs are required")
    event = brief_event(day, slot)
    previous_body, _ = validated_brief(day, slot, card, report, historical=True)
    url = webhook()
    metadata = discord(url)
    hook = str(metadata.get("id") or "")
    if not hook or str(metadata.get("channel_id")) != CHANNEL:
        raise ValueError("webhook channel mismatch")
    card_receipt, report_receipt = [discord(url + "/messages/" + value) for value in ids]
    stamps = []
    for receipt, expected_id in zip((card_receipt, report_receipt), ids):
        if receipt_id(receipt) != expected_id or str(receipt.get("webhook_id")) != hook:
            raise ValueError("receipt does not match webhook")
        stamp = datetime.fromisoformat(receipt["timestamp"])
        if stamp.tzinfo is None:
            raise ValueError("receipt timestamp lacks offset")
        stamps.append(stamp)
    first = datetime.combine(day, datetime.min.time(), KST) + timedelta(minutes=450 if slot == "0730" else 780)
    if stamps[0] < first or stamps[0].astimezone(KST).date() != day or stamps[1] < stamps[0]:
        raise ValueError("receipt does not match briefing slot")
    if re.fullmatch(r"발송 참조 [0-9a-f]{32}", card_receipt.get("content", "")):
        body = briefing_payload(card, report, strict=True, legacy=True)
    elif card_receipt.get("embeds") and any(
            field.get("name", "").startswith("1. ") for field in card_receipt["embeds"][0].get("fields", [])):
        body = previous_body
    else:
        body = briefing_payload(card, report, strict=True)
        old_body = briefing_payload(card, report, strict=True, old_punctuation=True)
        if card_receipt.get("embeds") == old_body["embeds"]:
            body = old_body
    try:
        verify_receipt(card_receipt, {"content": card_receipt.get("content"), "embeds": body["embeds"]})
    except ValueError:
        original = briefing_payload(card, report, strict=True, historical=True)
        verify_receipt(card_receipt, {"content": card_receipt.get("content"), "embeds": original["embeds"]})
    filename = f"security-brief-{day.isoformat()}-{slot}.md"
    verify_receipt(report_receipt, {"content": report_receipt.get("content"),
                                    "filename": filename, "size": len(report)})
    verify_attachment(report_receipt, len(report), hashlib.sha256(report).hexdigest())
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM deliveries WHERE event = ? OR message_id IN (?, ?)",
                      (event, *ids)).fetchone():
            raise ValueError("receipts already exist or need pending-stage reconciliation")
        db.executemany("INSERT INTO deliveries VALUES (?, ?, 'sent', ?, ?)",
                       [(event, step, stamp.astimezone(UTC).isoformat(), value)
                        for step, stamp, value in zip(("card", "report"), stamps, ids)])
    print("recovered")


def read_deliveries(path, event=None, pending=False, revision=None):
    if not path.exists():
        return []
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'deliveries' AND type = 'table'").fetchone():
            return []
        if event is not None and revision is not None:
            rows = db.execute("SELECT * FROM deliveries WHERE event = ? AND revision = ?", (event, revision))
        elif event is not None:
            rows = db.execute("SELECT * FROM deliveries WHERE event = ? ORDER BY at DESC LIMIT 200", (event,))
        else:
            rows = db.execute("SELECT * FROM deliveries WHERE status = ? ORDER BY at DESC LIMIT 200",
                              ("pending" if pending else "sent",))
        return [dict(row) for row in rows]
    finally:
        db.close()


def brief_gate(path, now, scheduled=None):
    if scheduled is not None:
        if scheduled.strftime("%H%M") in {"0700", "1330"}:
            return 1
        if not scheduled <= now <= scheduled.replace(second=0, microsecond=0) + timedelta(minutes=20):
            print("missed briefing window", file=sys.stderr)
            return 3
        now = scheduled
    minute = now.hour * 60 + now.minute
    timely = now.second == 0 and now.microsecond == 0
    if 450 <= minute < 470 or (minute == 470 and timely):
        slot = "0730"
    elif 780 <= minute < 800 or (minute == 800 and timely):
        slot = "1300"
    elif 420 <= minute < 440 or 810 <= minute < 830 or (minute in {440, 830} and timely):
        print("outside briefing window", file=sys.stderr)
        return 1
    else:
        print("missed briefing window", file=sys.stderr)
        return 3
    event = brief_event(now.date(), slot)
    statuses = {row["revision"]: row["status"] for row in read_deliveries(path, event)}
    if "pending" in statuses.values() or ABANDONED in statuses.values():
        print("briefing delivery requires reconciliation", file=sys.stderr)
        return 3
    if statuses.get("card") == statuses.get("report") == "sent":
        print("briefing already sent", file=sys.stderr)
        return 1
    return 0


def check_schedule(day, slot, now):
    hour, minute = int(slot[:2]), int(slot[2:])
    cutoff = datetime.combine(day, datetime.min.time(), KST).replace(hour=hour, minute=minute)
    # The precheck allows a 20-minute delayed start. Leave an hour for editing.
    if not cutoff <= now <= cutoff + timedelta(minutes=80):
        raise ValueError("outside scheduled briefing delivery window")


def check_claim(db, token, ids, now):
    if (not re.fullmatch(r"[0-9a-f]{32}", token or "") or not 1 <= len(ids) <= 25
            or len(set(ids)) != len(ids) or any(not re.fullmatch(r"[0-9a-f]{64}", key) for key in ids)):
        raise ValueError("invalid alert claim")
    placeholders = ",".join("?" for _ in ids)
    count = db.execute(f"""SELECT count(*) FROM review_attempts r JOIN candidates c ON r.candidate_id = c.id
        WHERE r.claim_token = ? AND r.available_at > ? AND c.disposition IS NULL
        AND c.id IN ({placeholders})""", (token, now.isoformat(), *ids)).fetchone()[0]
    if count != len(ids):
        raise ValueError("alert claim expired or candidate unavailable")


def preview_status(path, entries):
    from src.editorial import LINK
    with closing(sqlite3.connect(":memory:")) as copy:
        if path.exists():
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
                reader.backup(copy)
        copy.execute(DELIVERY_SCHEMA)
        reserve(copy, "preview:" + uuid4().hex, "preview", entries)
        for event, _, _, summary, *_ in entries:
            for _, url in LINK.findall(summary):
                if copy.execute("""SELECT 1 FROM editorial_events e JOIN deliveries d
                     ON (e.delivery,e.step)=(d.event,d.revision)
                     WHERE e.event<>? AND instr(e.summary,?)>0 LIMIT 1""", (event, "](" + url + ")")).fetchone():
                    print("warning: shared source across events", file=sys.stderr)
        scores = [row[6].get("points", 0) for row in entries if row[2] != "digest"]
        if scores != sorted(scores, reverse=True):
            print("warning: review editorial score order", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=STATE)
    actions = parser.add_subparsers(dest="action", required=True)
    preview = actions.add_parser("manual-preview", help="Validate roundup files without sending")
    preview.add_argument("root", type=Path)
    actions.add_parser("unresolved")
    close = actions.add_parser("abandon-unverified")
    close.add_argument("event")
    close.add_argument("revision")
    actions.add_parser("stats-retry").add_argument("--recompute", type=date.fromisoformat)
    close.add_argument("--reviewer")
    close.add_argument("--approved-sha256")
    close.add_argument("--dry-run", action="store_true")
    close.add_argument("--reason", required=True)
    close.add_argument("--evidence", required=True)
    close.add_argument("--accept-duplicate-risk", action="store_true")
    history = actions.add_parser("history")
    history.add_argument("--event")
    history.add_argument("--pending", action="store_true")
    timeline_command = actions.add_parser("timeline")
    timeline_command.add_argument("--scope", choices=["official", "legacy", "pending", "event"], default="official")
    timeline_command.add_argument("--event")
    timeline_command.add_argument("--brief", action="store_true")
    timeline_command.add_argument("--as-of", type=datetime.fromisoformat)
    rank_command = actions.add_parser("rank")
    rank_command.add_argument("card", type=Path)
    actions.add_parser("brief-gate")
    window = actions.add_parser("brief-window")
    window.add_argument("date", type=date.fromisoformat)
    window.add_argument("slot", choices=["0730", "1300"])
    post = actions.add_parser("post")
    post.add_argument("event")
    post.add_argument("revision")
    post.add_argument("card", type=Path)
    post.add_argument("--dry-run", action="store_true")
    post.add_argument("--claim", help="Current collector claim for a scheduled alert")
    post.add_argument("--candidate", action="append", default=[], help="Candidate ID included in the alert")
    brief = actions.add_parser("brief")
    brief.add_argument("date", type=date.fromisoformat)
    brief.add_argument("slot", choices=["0730", "1300"])
    brief.add_argument("card", type=Path)
    brief.add_argument("report", type=Path)
    brief.add_argument("--dry-run", action="store_true")
    brief.add_argument("--scheduled", action="store_true")
    resume = actions.add_parser("brief-resume")
    resume.add_argument("date", type=date.fromisoformat)
    resume.add_argument("slot", choices=["0730", "1300"])
    resume.add_argument("--scheduled", action="store_true")
    confirm = actions.add_parser("confirm")
    confirm.add_argument("event")
    confirm.add_argument("revision")
    confirm.add_argument("message_id")
    recovery = actions.add_parser("brief-recover")
    recovery.add_argument("date", type=date.fromisoformat)
    recovery.add_argument("slot", choices=["0730", "1300"])
    recovery.add_argument("card", type=Path)
    recovery.add_argument("report", type=Path)
    recovery.add_argument("--dry-run", action="store_true")
    recovery.add_argument("receipt_ids", nargs=2, metavar="MESSAGE_ID")
    for command in (post, brief, recovery):
        command.add_argument("--approved-sha256", help="Digest of the exact inputs independently reviewed by the publisher")
    args = parser.parse_args(argv)
    if args.action == "manual-preview":
        day, _, _, hashes = manual_preview(args.root)
        print(brief_event(day, "manual"), *hashes)
        return 0
    if args.action in {"rank", "post", "brief", "brief-recover"}:
        card_data = bounded_file(args.card, MAX_CARD_BYTES)
        card = json.loads(card_data.decode("utf-8-sig"))
    if args.action in {"brief", "brief-recover"}:
        report = bounded_file(args.report, MAX_REPORT_BYTES)
    digest = ""
    if args.action in {"post", "brief", "brief-recover"} and publisher_mode() == "isolated":
        if args.action == "post":
            digest = review_digest(args.action, args.event, args.revision, card_data)
        else:
            ids = args.receipt_ids if args.action == "brief-recover" else ()
            digest = review_digest(args.action, args.date, args.slot, card_data, report, *ids)
        if not args.dry_run and not hmac.compare_digest(args.approved_sha256 or "", digest):
            raise ValueError("independent review digest required")

    if args.action == "stats-retry":
        if not args.state.exists():
            print("[]")
            return 0
        mode = "rw" if args.recompute else "ro"
        with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=" + mode, uri=True)) as db, db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='stats_retry'").fetchone():
                print("[]")
                return 0
            if args.recompute:
                db.execute("BEGIN IMMEDIATE")
                event = brief_event(args.recompute, "1300")
                if not weekly_required(args.recompute, "1300") or not db.execute(
                        "DELETE FROM stats_retry WHERE event=?", (event,)).rowcount:
                    raise ValueError("no outstanding weekly statistics")
                save_week(db, args.recompute, KST, UTC)
            print(json.dumps([row[0] for row in db.execute("SELECT event FROM stats_retry")]))
        return 0
    if args.action == "unresolved":
        rows = []
        if args.state.exists():
            with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='deliveries'").fetchone():
                    for event, rev, at, status in db.execute("SELECT event,revision,at,status FROM deliveries "
                                                            "WHERE status IN ('pending',?)", (ABANDONED,)):
                        rows.append(dict(event=event, revision=rev, at=at, status=status))
        print(json.dumps(rows))
        return 0
    if args.action == "abandon-unverified":
        current = read_deliveries(args.state, args.event, revision=args.revision)
        if len(current) != 1 or current[0]["status"] != "pending":
            raise ValueError("pending reservation required")
        at = current[0]["at"]
        if not args.reviewer or not re.fullmatch(r"[\w.-]{2,64}", args.reviewer):
            raise ValueError("reviewer required")
        with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            evidence = db.execute("SELECT expected FROM delivery_evidence WHERE event=? AND revision=?",
                                  (args.event, args.revision)).fetchone()
            if not evidence:
                raise ValueError("pending evidence required")
            titles = [item.get("title") for item in json.loads(evidence[0]).get("embeds", [])]
            events = []
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='editorial_events'").fetchone():
                events = db.execute("SELECT event,summary FROM editorial_events WHERE delivery=? AND step=?",
                                    (args.event, "card" if args.revision == "report" else args.revision)).fetchall()
        digest = review_digest(args.action, args.event, args.revision, at, args.reviewer,
                               args.reason, args.evidence, evidence[0])
        print(json.dumps(dict(titles=titles, affected=events, reason=args.reason, evidence=args.evidence)))
        if args.dry_run:
            print(digest)
            return 0
        if publisher_mode() == "isolated" and not hmac.compare_digest(args.approved_sha256 or "", digest):
            raise ValueError("independent review digest required")
        phrase = f"ACCEPT {args.event} {args.revision} {at}"
        if (not args.accept_duplicate_risk or not sys.stdin.isatty()
                or input(f"Human review only. Duplicate risk. Type {phrase}: ") != phrase):
            raise ValueError("interactive approval required")
        with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=rw", uri=True)) as db:
            reconcile(db, args.event, args.revision, args.reason, args.evidence, approved_at=at, reviewer=args.reviewer)
        return 0
    if args.action == "history":
        print(json.dumps(read_deliveries(args.state, args.event, args.pending)))
        return 0
    if args.action == "rank":
        ranking = ranked(card)
        if card.get("layout") == "mobile":
            labels = {item["event"].lower(): badge(item) for item in card["events"]
                      if item.get("mode") != "digest"}
            for row in ranking:
                row["label"] = labels[row["event"]]
        print(json.dumps(ranking))
        return 0
    if args.action == "brief-gate":
        return brief_gate(args.state, datetime.now(KST))
    if args.action == "brief-window":
        print(json.dumps(briefing_window(args.state, args.date, args.slot)))
        return 0
    if args.action == "post":
        if not KEY.fullmatch(args.event) or not KEY.fullmatch(args.revision):
            raise ValueError("invalid event or revision")
        if (args.claim or args.candidate) and card.get("layout") != "mobile":
            raise ValueError("scheduled mobile required")
        if args.claim or args.candidate:
            readable_card(card)
            review.scheduled(card, datetime.now(KST), False)
            from src.audit import mitigation, check_advisory
            for item in card["events"]:
                if "identity" in item:
                    check_advisory(args.card.parent, item)
                    mitigation(item, card["fields"][0]["value"], {})
        entries = manifest(card, official=True)
        if (len(entries) != 1 or entries[0][:2] != (args.event.lower(), args.revision.lower())
                or entries[0][2] == "digest" or entries[0][6].get("topic") == "it"
                or len(card.get("fields", [])) != 1
                or card["fields"][0].get("event", "").lower() != entries[0][0]):
            raise ValueError("urgent event and card fields required")
        body = briefing_payload(card, b"urgent", strict=True)
        if args.dry_run:
            if args.claim or args.candidate:
                with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                    check_claim(db, args.claim, args.candidate, datetime.now(UTC))
            if read_deliveries(args.state, args.event, revision=args.revision):
                raise EventConflict("alert already reserved; check history")
            preview_status(args.state, entries)
            print("valid card" + (" " + digest if digest else ""))
            return 0
    if args.action == "brief" and args.dry_run:
        if read_deliveries(args.state, brief_event(args.date, args.slot)):
            raise EventConflict("briefing already reserved; check history")
    if args.action == "brief" and not args.dry_run:
        cutoff = datetime.fromisoformat(briefing_window(args.state, args.date, args.slot)["cutoff"])
        if datetime.now(KST) < cutoff:
            raise ValueError("scheduled period not open")
    bundle = None
    if args.action == "brief" and (args.scheduled or "collection" in card):
        audit.check(not card["collection"].get("manual"), "use manual-preview")
        readable_card(card)
        readable(report.decode("utf-8-sig"))
        review.scheduled(card, datetime.now(KST), True, report.decode("utf-8-sig"))
        checkpoints.validate(card, report.decode("utf-8-sig"), briefing_window(args.state, args.date, args.slot),
                             datetime.now(KST))
        validate_search_log(report.decode("utf-8-sig"))
        if args.scheduled or "audit" in card["collection"]:
            from src.audit import verify
            bundle = verify(args.card.parent, card, report.decode("utf-8-sig"))
            if bundle and bundle["prior"]:
                with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
                    audit.validate_queue(reader, brief_event(args.date, args.slot), card["collection"]["quality"], bundle)
    if args.action == "brief" and args.dry_run:
        _, entries = validated_brief(args.date, args.slot, card, report)
        preview_status(args.state, entries)
        print("valid briefing" + (" " + digest if digest else ""))
        return 0
    if args.action == "brief-recover" and args.dry_run:
        validated_brief(args.date, args.slot, card, report, historical=True)
        print("valid recovery" + (" " + digest if digest else ""))
        return 0
    if args.action in {"brief", "brief-resume"} and args.scheduled:
        check_schedule(args.date, args.slot, datetime.now(KST))
    if args.action == "brief" and args.date != briefing_today():
        raise ValueError("a new briefing card must use today's KST date")
    if args.action == "timeline":
        if args.scope == "event" and not args.event:
            parser.error("timeline --scope event requires --event")
        if args.as_of is not None and args.as_of.tzinfo is None:
            raise ValueError("--as-of requires a timezone offset")
        rows = []
        if args.state.exists():
            with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
                rows = timeline(reader, args.as_of or datetime.now(UTC), scope=args.scope, event=args.event)
        if args.brief:
            rows = [{key: row.get(key) for key in ("event", "revision", "official_at", "status", "summary")}
                    for row in rows]
        if args.brief and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(rows, ensure_ascii=not args.brief))
        return 0
    if args.action == "post" and (args.claim or args.candidate):
        with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            check_claim(reader, args.claim, args.candidate, datetime.now(UTC))
    webhook()
    db = connect(args.state)
    try:
        db.execute(DELIVERY_SCHEMA)
        if args.action == "brief":
            return send_brief(db, args.date, args.slot, card, report, strict=True, bundle=bundle)
        if args.action == "brief-resume":
            return send_brief(db, args.date, args.slot)
        if args.action == "confirm":
            confirm_delivery(db, args.event, args.revision, args.message_id)
            return 0
        if args.action == "brief-recover":
            recover_brief(db, args.date, args.slot, card, report, args.receipt_ids)
            return 0
        return send(db, args.event, args.revision, body, entries=entries)
    finally:
        db.close()


def run(argv=None):
    try:
        return main(argv)
    except audit.AuditError as error:
        print(str(error), file=sys.stderr)
        return 2
    except EventConflict as error:
        print(str(error), file=sys.stderr)
        return 3
    except HTTPError as error:
        print(f"Discord rejected or failed request (HTTP {error.code})", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, IndexError, EOFError) as error:
        safe = ("invalid review evidence", "missing coverage", "invalid coverage", "incorrect region, type or count",
                "missing category evidence", "missing publication context", "mobile issue count mismatch",
                "mobile events require evidence", "missing publication status", "reviewer required",
                "independent review digest required", "inventory mismatch", "missing reader evidence", "expected coverage line",
                "duplicate eligible event", "missing P1-P4 inventory",
                "IT coverage requires", "missing mobile event", "scheduled period", "scheduled mobile", "invalid source observation", "collection window",
                "invalid briefing header", "missing or duplicate search", "invalid search result",
                "missing critical", "invalid mobile", "use two or three sentences", "invalid briefing field",
                "mobile header", "invalid event manifest", "briefing issue", "interactive approval")
        code = next((prefix for prefix in safe if type(error) is ValueError and str(error).startswith(prefix)), None)
        print(f"delivery error: {code or type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(run())
