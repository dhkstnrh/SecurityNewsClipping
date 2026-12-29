"""Build and check the public bundle using a fixed manifest."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "src/audit.py", "tests/test_audit.py", "docs/AUDIT.md", "examples/audit.json",
    "src/review.py", "tests/test_review.py",
    "src/checkpoints.py", "tests/test_candidate.py",
    "tests/test_daily_pages.py", "src/trends.py", "tests/test_trends.py",
    "src/mobile.py", "tests/test_mobile.py", "src/__init__.py", "tests/__init__.py", "tools/__init__.py",
    "tools/package_release.py", "tools/rotation_check.py", "tools/restore_schedule.py",
    ".env.example", ".gitignore", "LICENSE", "SECURITY.md", "README.md", "README.en.md",
    "docs/ARCHITECTURE.md", "docs/AUTOMATION.md", "docs/CONFIGURATION.md",
    "docs/SOURCES.md", "docs/TROUBLESHOOTING.md", "docs/EDITORIAL-GUIDE.md", "main.py", "tests/test_main.py",
    "daily_prompt.txt", "urgent_prompt.txt", "src/editorial.py", "schedule_health.py", "src/quality.py",
    "daily_feeds.py", "urgent_collector.py", "urgent_discord.py", "tests/test_editorial.py", "tests/test_urgent_news.py",
    "tests/test_briefing_pipeline.py",
    "restore_schedule.py", "rotation_check.py", "src/session_review.py", "tests/test_schedule_operations.py",
    "package_release.py", "schedules/daily.json", "schedules/urgent.json",
    "skills/daily-security-brief/SKILL.md", "examples/card.json", "examples/report.md", "examples/editorial-context.md",
)
MANIFEST = "SHA256SUMS.json"
PRIVATE = re.compile(
    r"(?i)(?:[a-z]:[\\/](?:users|exception)[\\/]|/home/[^ /]+/|"
    r"https://discord(?:app)?\.com/api/webhooks/\d+/[\w-]+|"
    r"\b[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\b|"
    r"(?<!\d)\d{16,22}(?!\d)|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|/mnt/[a-z]/(?:users|exception)/|/Users/[^ /]+/|"
    r"github_pat_[\w]{20,}|gh[pousr]_[\w]{25,}|sk-(?:proj-)?[\w-]{30,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?m:^DISCORD_(?:WEBHOOK_URL|CHANNEL_ID)[ \t]*=[ \t]*[^\s]+))"
)
# Synthetic Discord receipt used by the mock tests only.
SYNTHETIC_RECEIPTS = tuple(str(123456789012345 * 1000 + suffix) for suffix in (678, 679))


def check(path, *, compare_sources=False):
    with ZipFile(path) as zip_file:
        if sorted(zip_file.namelist()) != sorted((*FILES, MANIFEST)) or zip_file.testzip() is not None:
            raise ValueError("archive differs from the allowlist or is corrupt")
        hashes = json.loads(zip_file.read(MANIFEST))
        if set(hashes) != set(FILES):
            raise ValueError("hash manifest differs from the allowlist")
        for name in FILES:
            raw = zip_file.read(name)
            if hashlib.sha256(raw).hexdigest() != hashes[name]:
                raise ValueError(f"hash mismatch in {name}")
            if compare_sources and raw != (ROOT / name).read_bytes():
                raise ValueError(f"archive differs from working source {name}")
            data = raw.decode("utf-8-sig")
            if name.startswith("tests/test_"):
                for synthetic_receipt in SYNTHETIC_RECEIPTS:
                    data = data.replace(synthetic_receipt, "")
            if PRIVATE.search(data):
                raise ValueError(f"private material in {name}")


def check_index():
    """Refuse extra tracked paths or differences between the index and checked sources."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)

    names = git("ls-files", "-z").decode().split("\0")[:-1]
    if sorted(names) != sorted(FILES):
        raise ValueError("Git index differs from the public allowlist")
    for name in FILES:
        staged = git("show", ":" + name)
        source = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        if staged != source:
            raise ValueError(f"staged content differs from checked source: {name}")
    email = git("var", "GIT_AUTHOR_IDENT").decode()
    committer = git("var", "GIT_COMMITTER_IDENT").decode()
    if any("@users.noreply.github.com>" not in value for value in (email, committer)):
        raise ValueError("configure GitHub no-reply author and committer addresses")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--compare-sources", action="store_true", help="Require byte equality with current sources")
    parser.add_argument("--check-git", action="store_true",
                        help="Check staged public files and GitHub no-reply identity")
    args = parser.parse_args()
    if args.check_git:
        check_index()
    if not args.check:
        with NamedTemporaryFile(dir=args.archive.parent, suffix=".zip", delete=False) as temp:
            candidate = Path(temp.name)
        try:
            with ZipFile(candidate, "w", ZIP_DEFLATED) as zip_file:
                hashes = {}
                for name in FILES:
                    path = ROOT / name
                    if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                        raise ValueError(f"unsafe source {name}")
                    raw = path.read_bytes()
                    hashes[name] = hashlib.sha256(raw).hexdigest()
                    zip_file.writestr(name, raw)
                zip_file.writestr(MANIFEST, json.dumps(hashes, sort_keys=True, indent=2) + "\n")
            check(candidate, compare_sources=True)
            candidate.replace(args.archive)
        finally:
            candidate.unlink(missing_ok=True)
    else:
        check(args.archive, compare_sources=args.compare_sources or args.check_git)
    print(f"verified {len(FILES)} allowlisted files and SHA-256 manifest")
    print(hashlib.sha256(args.archive.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
