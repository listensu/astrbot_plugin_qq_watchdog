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
    "utils.py",
    "config_mixin.py",
    "watch_mixin.py",
    "alert_mixin.py",
    "web_mixin.py",
    "balance_mixin.py",
    "balance.py",
    "usage_mixin.py",
    "usage.py",
    "sysinfo.py",
    "state_machine.py",
    "platform_health.py",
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
    "notifiers/channels.py",
    "views/status/index.html",
    "views/status/app.css",
    "views/status/app.js",
]

# 二进制原样写入；其余按文本强制 LF，保证 Windows 本地打包与 CI（Linux）产物字节一致。
BINARY_FILES = {"logo.png"}


def _to_lf(data: bytes) -> bytes:
    """统一行尾为 LF（先归一 CRLF/CR，避免混用时重复转换）。"""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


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
            payload = (ROOT / rel).read_bytes()
            if rel not in BINARY_FILES:
                payload = _to_lf(payload)
            # 固定时间戳，避免本机打包与 CI 因 mtime 不同导致 zip 字节差异。
            info = zipfile.ZipInfo(
                f"{PLUGIN_NAME}/{rel}", date_time=(1980, 1, 1, 0, 0, 0)
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            # 固定 create_system=3（Unix），与 CI（Linux）默认值一致，
            # 否则 Windows 打包（默认 0）与 CI 产物字节不同、SHA 不一致。
            info.create_system = 3
            zf.writestr(info, payload)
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
