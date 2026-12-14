"""Build and check the public bundle using a fixed manifest."""
import argparse
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
FILES = (
    ".env.example", ".gitignore", "LICENSE", "SECURITY.md", "README.md", "README.en.md",
    "docs/ARCHITECTURE.md", "docs/AUTOMATION.md", "docs/CONFIGURATION.md",
    "docs/SOURCES.md", "docs/TROUBLESHOOTING.md", "main.py", "test_main.py",
    "daily_prompt.txt", "urgent_prompt.txt", "editorial.py", "schedule_health.py",
    "urgent_collector.py", "urgent_discord.py", "test_editorial.py", "test_urgent_news.py",
    "restore_schedule.py", "package_release.py", "schedules/daily.json", "schedules/urgent.json",
    "skills/daily-security-brief/SKILL.md", "examples/card.json", "examples/report.md",
)
PRIVATE = re.compile(
    r"(?i)(?:[a-z]:[\\/](?:users|exception)[\\/]|/home/[^ /]+/|"
    r"https://discord(?:app)?\.com/api/webhooks/\d+/[\w-]+|"
    r"\b[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\b|"
    r"(?<!\d)\d{16,22}(?!\d)|"
    r"(?m:^DISCORD_(?:WEBHOOK_URL|CHANNEL_ID)[ \t]*=[ \t]*[^\s]+))"
)
# Synthetic Discord receipt used by the mock tests only.
SYNTHETIC_RECEIPTS = tuple(str(123456789012345 * 1000 + suffix) for suffix in (678, 679))


def check(path):
    with ZipFile(path) as zip_file:
        if sorted(zip_file.namelist()) != sorted(FILES) or zip_file.testzip() is not None:
            raise ValueError("archive differs from the allowlist or is corrupt")
        for name in FILES:
            data = zip_file.read(name).decode("utf-8-sig")
            if name.startswith("test_"):
                for synthetic_receipt in SYNTHETIC_RECEIPTS:
                    data = data.replace(synthetic_receipt, "")
            if PRIVATE.search(data):
                raise ValueError(f"private material in {name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.check:
        with ZipFile(args.archive, "w", ZIP_DEFLATED) as zip_file:
            for name in FILES:
                path = ROOT / name
                if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                    raise ValueError(f"unsafe source {name}")
                zip_file.write(path, name)
    check(args.archive)
    print(f"verified {len(FILES)} allowlisted files")


if __name__ == "__main__":
    main()
