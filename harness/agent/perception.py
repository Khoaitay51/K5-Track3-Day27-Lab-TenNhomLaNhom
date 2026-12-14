"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05
MAX_SETTLE_RETRIES = 3


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Perception   # $0, kiểm lọc opacity & cấu trúc Snapshot
    """
    snap_id = f"s{seq}"

    wait_dom_settled(page, quiet_ms=150, timeout_ms=4000)
    raw = collect_raw(page, snap_id)

    for _ in range(MAX_SETTLE_RETRIES):
        if not bool(raw.get("busy")) and int(raw.get("pending_fetch") or 0) <= 0:
            break
        wait_dom_settled(page, quiet_ms=150, timeout_ms=2500)
        raw = collect_raw(page, snap_id)

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        try:
            opacity = float(it.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            continue

        bbox = it.get("bbox")
        if isinstance(bbox, dict):
            try:
                if float(bbox.get("width", 1.0)) < 1.0 or float(bbox.get("height", 1.0)) < 1.0:
                    continue
            except (TypeError, ValueError):
                pass

        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or it.get("name") or "")
        region = str(it.get("region") or "Căn phòng")
        fingerprint = str(it.get("fingerprint") or f"{role}|{name}|{region}")

        refs.append({
            "ref": it["ref"],
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": it.get("in_dialog", False),
            "tag": it.get("tag", ""),
            "input_type": it.get("input_type", ""),
            "native_id": it.get("native_id", ""),
            "autocomplete": it.get("autocomplete", ""),
            "aria_invalid": it.get("aria_invalid", False),
            "described_by": it.get("described_by", ""),
            "options": it.get("options", []),
            "checked": it.get("checked"),
            "href": it.get("href", ""),
            "src": it.get("src", ""),
            "opacity": opacity,
            "bbox": bbox,
            "fingerprint": fingerprint,
        })

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
