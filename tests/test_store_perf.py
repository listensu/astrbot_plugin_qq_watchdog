"""store 性能/裁剪语义回归：紧凑 JSON、缓存一致、延迟刷盘、失效目标桶清理。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.store import (  # noqa: E402
    MAX_TARGET_BUCKETS,
    WatchStore,
    prune_stats,
)


def test_state_json_is_compact_without_indent(tmp_path: Path) -> None:
    """state.json 紧凑序列化：无缩进空白，体积明显小于 indent=2。"""
    store = WatchStore(tmp_path)
    store.set_state({"status": "online"})
    raw = store.path.read_text(encoding="utf-8")
    assert "\n  " not in raw  # indent=2 会产生带两级空格的换行
    assert raw.startswith("{")
    data = json.loads(raw)
    assert data["state"] == {"status": "online"}
    compact_len = len(raw.encode("utf-8"))
    pretty_len = len(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
    assert compact_len < pretty_len


def test_cache_coherence_within_same_instance(tmp_path: Path) -> None:
    """同一实例内：写后立刻可读（走缓存，不依赖落盘时机）。"""
    store = WatchStore(tmp_path)
    store.set_binding("platform", "qq:GroupMessage:x")
    assert store.get_bindings() == {"platform": "qq:GroupMessage:x"}
    store.set_meta({"daily": "2026-12-19"})
    assert store.get_meta() == {"daily": "2026-12-19"}


def test_critical_writes_persist_immediately(tmp_path: Path) -> None:
    """状态/绑定/事件/未送达写入立即落盘，新实例可读。"""
    store = WatchStore(tmp_path)
    store.set_state({"status": "offline"})
    store.set_binding("email", "m:a:b")
    store.append_event({"event": "offline", "target": "t1"})
    store.add_undelivered({"alert": "a1"})
    other = WatchStore(tmp_path)
    assert other.get_state() == {"status": "offline"}
    assert other.get_bindings() == {"email": "m:a:b"}
    assert len(other.load()["events"]) == 1
    assert other.pending_undelivered() == [{"alert": "a1"}]


def test_deferred_meta_and_stats_flush(tmp_path: Path) -> None:
    """set_stats/set_meta 延迟落盘：flush 前新实例看不到，flush 后可见；缓存读始终可见。"""
    store = WatchStore(tmp_path)
    store.set_state({"boot": 1})  # 先建文件，便于断言延迟写未落盘
    store.set_meta({"daily": "2026-12-19"})
    store.set_stats({"targets": {"t1": {"days": {}}}})
    # 延迟写：文件里还没有
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw.get("meta") != {"daily": "2026-12-19"}
    assert raw.get("stats") != {"targets": {"t1": {"days": {}}}}
    before = WatchStore(tmp_path)
    assert before.get_meta() == {}
    assert before.get_stats() == {}
    # 同实例缓存读可见
    assert store.get_meta() == {"daily": "2026-12-19"}
    # flush 后落盘
    store.flush()
    after = WatchStore(tmp_path)
    assert after.get_meta() == {"daily": "2026-12-19"}
    assert after.get_stats() == {"targets": {"t1": {"days": {}}}}
    # flush 幂等：再次 flush 不改内容
    before_size = store.path.stat().st_size
    store.flush()
    assert store.path.stat().st_size == before_size


def test_flush_without_dirty_is_noop(tmp_path: Path) -> None:
    store = WatchStore(tmp_path)
    store.set_state({"a": 1})
    size = store.path.stat().st_size
    mtime = store.path.stat().st_mtime_ns
    store.flush()
    assert store.path.stat().st_size == size
    assert store.path.stat().st_mtime_ns == mtime


def test_prune_stats_drops_stale_inactive_target_buckets() -> None:
    """失效目标桶：无近期天数据且不在活跃集合时整桶丢弃。"""
    now = time.time()
    stats = {
        "targets": {
            "live": {"days": {"2026-12-19": {"offline_count": 1}}},
            "gone-empty": {"days": {}, "last_offline_ts": now - 30 * 86400},
            "gone-old-days": {
                "days": {"2020-01-01": {"offline_count": 3}},
                "last_offline_ts": now - 200 * 86400,
            },
        }
    }
    prune_stats(stats, {"live"}, now=now)
    assert set(stats["targets"]) == {"live"}
    assert stats["targets"]["live"]["days"] == {"2026-12-19": {"offline_count": 1}}


def test_prune_stats_keeps_inactive_bucket_with_recent_days() -> None:
    """临时下线的目标（桶内仍有近 60 天数据）不丢，避免误清历史。"""
    now = time.time()
    recent = time.strftime("%Y-%m-%d", time.localtime(now - 86400))
    stats = {"targets": {"temp-off": {"days": {recent: {"offline_count": 2}}}}}
    prune_stats(stats, {"live"}, now=now)
    assert set(stats["targets"]) == {"temp-off"}


def test_prune_stats_trims_old_days_in_every_bucket() -> None:
    """所有桶（含活跃桶）的过期天都会被裁剪。"""
    now = time.time()
    stats = {
        "targets": {
            "live": {"days": {"2019-01-01": {"offline_count": 9}}},
            "other": {"days": {"2019-01-01": {"offline_count": 9}}},
        }
    }
    prune_stats(stats, {"live", "other"}, now=now)
    assert stats["targets"]["live"]["days"] == {}
    assert stats["targets"]["other"]["days"] == {}


def test_prune_stats_caps_bucket_count() -> None:
    """目标桶总数超过上限时，按最近活动淘汰非活跃的最旧桶。"""
    now = time.time()
    buckets = {}
    for i in range(MAX_TARGET_BUCKETS + 10):
        buckets[f"t{i:03d}"] = {
            "days": {f"2026-12-{(i % 28) + 1:02d}": {"offline_count": 1}},
            "last_offline_ts": now - i * 3600,  # i 越大越旧
        }
    stats = {"targets": buckets}
    prune_stats(stats, set(), now=now)
    assert len(stats["targets"]) == MAX_TARGET_BUCKETS
    # 活动时间最早的 10 个（t064..t073）被淘汰，最近的保留
    assert "t073" not in stats["targets"]
    assert "t064" not in stats["targets"]
    assert "t000" in stats["targets"]
    assert "t063" in stats["targets"]


def test_prune_stats_survives_bad_shapes() -> None:
    """坏数据形状不抛异常。"""
    now = time.time()
    stats = {"targets": {"x": "not-a-dict", "y": {"days": "not-a-dict"}}}
    out = prune_stats(stats, {"y"}, now=now)
    assert "x" not in out["targets"]
    assert set(out["targets"]) == {"y"}
    assert prune_stats({}, {"a"}, now=now) == {}
