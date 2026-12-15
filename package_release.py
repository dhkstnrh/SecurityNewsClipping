"""Compatibility entry point for tools.package_release."""
from tools.package_release import FILES, MANIFEST, PRIVATE, ROOT, SYNTHETIC_RECEIPTS, check, main


if __name__ == "__main__":
    raise SystemExit(main())
