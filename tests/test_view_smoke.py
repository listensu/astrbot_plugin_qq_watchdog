"""看板前端静态冒烟：元素 ID、操作名、英文词典覆盖与脚本语法检查。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "views" / "status"


def _assets() -> tuple[str, str, str]:
    return (
        (VIEW / "index.html").read_text(encoding="utf-8"),
        (VIEW / "app.css").read_text(encoding="utf-8"),
        (VIEW / "app.js").read_text(encoding="utf-8"),
    )


def _en_text(js: str) -> dict[str, str]:
    start = js.index("const EN_TEXT = {") + len("const EN_TEXT = ")
    end = js.index("\n};", start) + len("\n}")
    data = json.loads(js[start:end])
    assert isinstance(data, dict)
    return data


def _js_t_literals(js: str) -> list[str]:
    values: list[str] = []
    for match in re.finditer(r'T\("((?:[^"\\]|\\.)*)"\)', js):
        values.append(json.loads('"' + match.group(1) + '"'))
    for match in re.finditer(r"T\('((?:[^'\\]|\\.)*)'\)", js):
        values.append(match.group(1).replace("\\'", "'").replace("\\\\", "\\"))
    return values


def test_html_ids_unique_and_match_js_references() -> None:
    html, _css, js = _assets()
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "duplicated element ids in index.html"
    referenced = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert referenced, "app.js should look up elements by id"
    assert referenced <= set(ids), sorted(referenced - set(ids))


def test_data_act_values_are_supported_and_backup_controls_present() -> None:
    html, _css, js = _assets()
    web_py = (ROOT / "web_mixin.py").read_text(encoding="utf-8")
    backend_actions = set(re.findall(r'if action == "([a-z_]+)"', web_py))
    frontend_only = {"refresh", "reload_settings", "save_settings"}
    html_acts = set(re.findall(r'data-act="([a-z_]+)"', html))
    js_acts = set(re.findall(r'data-act="([a-z_]+)"', js))
    assert html_acts | js_acts
    unknown = (html_acts | js_acts) - backend_actions - frontend_only
    assert not unknown, f"unsupported data-act values: {sorted(unknown)}"
    assert {"export_settings", "import_settings"} <= html_acts
    assert 'id="importSettingsFile"' in html
    assert 'type="file"' in html and 'accept=".json,application/json"' in html
    # 设置页按钮与文件选择器处理函数存在
    for token in (
        "async function exportSettings",
        "async function importSettingsFile",
        "importSettingsFile",
    ):
        assert token in js


def test_en_text_covers_all_t_literals_and_contains_no_cjk() -> None:
    _html, _css, js = _assets()
    en_text = _en_text(js)
    literals = _js_t_literals(js)
    assert literals, "expected T() string literals in app.js"
    missing = sorted({value for value in literals if value not in en_text})
    assert not missing, f"missing EN_TEXT entries: {missing[:10]}"
    cjk = re.compile(r"[\u4e00-\u9fff]")
    bad_values = [
        key for key, value in en_text.items() if not value or cjk.search(value)
    ]
    assert not bad_values, f"untranslated EN_TEXT values: {bad_values[:10]}"
    assert en_text["导出设置"] == "Export settings"
    assert en_text["导入设置"] == "Import settings"


def test_export_import_calls_dashboard_endpoints() -> None:
    _html, _css, js = _assets()
    assert 'action: "export_settings"' in js
    assert 'action: "import_settings"' in js
    assert '"dashboard"' in js


def test_app_js_syntax_with_node() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not available in this environment")
    proc = subprocess.run(
        [node, "--check", str(VIEW / "app.js")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
