#!/usr/bin/env python3
"""构建 AstrBot 插件发布 zip（按白名单打包，根目录为 astrbot_plugin_qq_watchdog/）。"""

from __future__ import annotations

import argparse
import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN_NAME = "astrbot_plugin_qq_watchdog"

WHITELIST = [
    "__init__.py",
    "main.py",
    "state_machine.py",
    "probe.py",
    "dispatcher.py",
    "store.py",
    "i18n.py",
    "group_watch.py",
    "metadata.yaml",
    "_conf_schema.json",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "logo.png",
    ".astrbot-plugin/i18n/zh-CN.json",
    ".astrbot-plugin/i18n/en-US.json",
    "notifiers/__init__.py",
    "notifiers/base.py",
    "notifiers/platform.py",
    "notifiers/email.py",
    "notifiers/webhook.py",
    "views/status/index.html",
]


def build(out_path: pathlib.Path) -> pathlib.Path:
    if len(set(WHITELIST)) != len(WHITELIST):
        raise SystemExit("duplicate entries in WHITELIST")
    missing = [rel for rel in WHITELIST if not (ROOT / rel).is_file()]
    if missing:
        raise SystemExit(f"missing files: {missing}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in WHITELIST:
            zf.write(ROOT / rel, f"{PLUGIN_NAME}/{rel}")
    tmp.replace(out_path)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build plugin release zip")
    parser.add_argument(
        "output", nargs="?", default="dist/astrbot_plugin_qq_watchdog.zip"
    )
    args = parser.parse_args()
    out = build(pathlib.Path(args.output).resolve())
    print(f"built {out} ({out.stat().st_size} bytes, {len(WHITELIST)} files)")


if __name__ == "__main__":
    main()
