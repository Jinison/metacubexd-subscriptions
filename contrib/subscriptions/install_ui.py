#!/usr/bin/env python3
"""Install this fork's UI extension into an already-built static dashboard.

Never reads a Mihomo configuration or subscription file. Existing HTML and JS
are backed up before modification. Re-run after updating upstream static assets.
"""
import argparse
from pathlib import Path
import secrets

SOURCE = Path(__file__).resolve().parents[2] / "packages/ui/public/submgr.js"
TAG = '<script src="./submgr.js" data-local-subscriptions="true"></script>'


def install(directory: Path):
    directory = directory.resolve(strict=True)
    index = directory / "index.html"
    target = directory / "submgr.js"
    if index.is_symlink() or target.is_symlink():
        raise ValueError("Refusing to overwrite symlinked UI files.")
    original = index.read_text(encoding="utf-8")
    if "</body>" not in original:
        raise ValueError("index.html has no closing body tag.")
    javascript = SOURCE.read_text(encoding="utf-8")
    suffix = ".before-subscriptions-" + secrets.token_hex(5)
    if target.exists() and target.read_text(encoding="utf-8") != javascript:
        (directory / ("submgr.js" + suffix)).write_bytes(target.read_bytes())
    target.write_text(javascript, encoding="utf-8")
    if "submgr.js" not in original:
        (directory / ("index.html" + suffix)).write_text(original, encoding="utf-8")
        index.write_text(original.replace("</body>", TAG + "</body>", 1), encoding="utf-8")
    print("Subscription-manager extension installed. Reload the local dashboard.")
    print("Original files, when changed, were backed up beside the UI files.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-dir", type=Path, required=True)
    args = parser.parse_args()
    install(args.ui_dir.expanduser())


if __name__ == "__main__":
    main()
