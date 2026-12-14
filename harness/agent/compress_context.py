"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_PROMPT_CHARS = 60_000
MAX_VISIBLE_TEXT_CHARS = 2_400
RECENT_TRIED_LIMIT = 4
RECENT_ROOM_HISTORY_LIMIT = 5

_TAG_BLOCK_RE_CACHE: dict[str, re.Pattern[str]] = {}
_INTERACTIVE_REFS_RE = re.compile(r"(interactive_refs:\s*\n)(\[.*\])(\s*</current_snapshot>)", re.DOTALL)
_VISIBLE_TEXT_RE = re.compile(r"(visible_text:\s*\n)(.*?)(\n\s*interactive_refs:)", re.DOTALL)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_WHEEL_HIST_RE = re.compile(r"Bánh số\s*[123]:\s*(?:tăng|giảm)", re.IGNORECASE)


def _tag_re(tag: str) -> re.Pattern[str]:
    pat = _TAG_BLOCK_RE_CACHE.get(tag)
    if pat is None:
        pat = re.compile(rf"(<{tag}>\s*\n?)(.*?)(\n?\s*</{tag}>)", re.DOTALL)
        _TAG_BLOCK_RE_CACHE[tag] = pat
    return pat


def _compact_json_str(raw: str) -> str | None:
    try:
        parsed = json.loads(raw)
    except Exception:  # noqa: BLE001
        return None
    return json.dumps(parsed, ensure_ascii=False, separators=(", ", ": "))


def _compress_simple_json_tag(prompt: str, tag: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        body = m.group(2).strip()
        # Giữ dòng ghi chú đầu khối (nếu có, ví dụ UNVERIFIED_HEADER trước mảng/dict JSON)
        prefix = ""
        json_part = body
        if body and body[0] not in "{[":
            nl = body.find("\n")
            if nl != -1 and body[nl + 1 :].lstrip()[:1] in ("{", "["):
                prefix = body[:nl].strip() + "\n"
                json_part = body[nl + 1 :].strip()
        compacted = _compact_json_str(json_part)
        if compacted is None:
            return m.group(0)
        return f"<{tag}>\n{prefix}{compacted}\n</{tag}>"

    return _tag_re(tag).sub(_repl, prompt, count=1)


def _compress_progress_log(prompt: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        body = m.group(2).strip()
        try:
            data = json.loads(body)
        except Exception:  # noqa: BLE001
            return m.group(0)
        if not isinstance(data, dict):
            return m.group(0)

        tried = data.get("tried_actions_log")
        if isinstance(tried, list):
            total = len(tried)
            recent = tried[-RECENT_TRIED_LIMIT:]
            slim_tried: list[Any] = []
            for item in recent:
                if not isinstance(item, Mapping):
                    slim_tried.append(item)
                    continue
                entry: dict[str, Any] = {
                    "step": item.get("step"),
                    "action_type": item.get("action_type"),
                    "name": item.get("name"),
                    "gate_verdict": item.get("gate_verdict"),
                    "ok": item.get("ok"),
                }
                if item.get("region") and item.get("region") != "Căn phòng":
                    entry["region"] = item.get("region")
                if item.get("error_code") and item.get("error_code") != "OK":
                    entry["error_code"] = item.get("error_code")
                if item.get("detail"):
                    entry["detail"] = str(item.get("detail"))[:120]
                slim_tried.append(entry)
            data = dict(data)
            if total > RECENT_TRIED_LIMIT:
                data["tried_actions_total"] = total
            data["tried_actions_log"] = slim_tried

        compacted = json.dumps(data, ensure_ascii=False, separators=(", ", ": "))
        return f"<progress_log>\n{compacted}\n</progress_log>"

    return _tag_re("progress_log").sub(_repl, prompt, count=1)


def _compress_room_context(prompt: str) -> str:
    marker = "Lịch sử hành động gần nhất trong phòng:\n"

    def _repl(m: re.Match[str]) -> str:
        body = m.group(2)
        idx = body.find(marker)
        if idx == -1:
            return m.group(0)
        head = body[: idx + len(marker)]
        hist_raw = [ln.rstrip() for ln in body[idx + len(marker) :].strip().splitlines() if ln.strip()]
        if not hist_raw:
            return m.group(0)

        # Gộp các dòng xoay bánh số liên tiếp để tránh tốn token lặp lại
        deduped: list[str] = []
        wheel_count = 0
        for ln in hist_raw:
            if _WHEEL_HIST_RE.search(ln):
                wheel_count += 1
                continue
            if wheel_count > 0:
                deduped.append(f"✓ ĐÃ CHẠY: xoay bánh số khóa ({wheel_count} bước)")
                wheel_count = 0
            deduped.append(ln)
        if wheel_count > 0:
            deduped.append(f"✓ ĐÃ CHẠY: xoay bánh số khóa ({wheel_count} bước)")

        trimmed = deduped[-RECENT_ROOM_HISTORY_LIMIT:]
        new_body = (head + "\n".join(trimmed)).strip()
        return f"<room_context>\n{new_body}\n</room_context>"

    return _tag_re("room_context").sub(_repl, prompt, count=1)


def _compress_snapshot_block(prompt: str) -> str:
    def _repl_text(m: re.Match[str]) -> str:
        lines = [ln.strip() for ln in m.group(2).splitlines()]
        cleaned_lines: list[str] = []
        prev_blank = False
        for ln in lines:
            if not ln:
                if not prev_blank and cleaned_lines:
                    cleaned_lines.append("")
                prev_blank = True
                continue
            prev_blank = False
            if not cleaned_lines or cleaned_lines[-1] != ln:
                cleaned_lines.append(ln)
        txt = "\n".join(cleaned_lines).strip()
        if len(txt) > MAX_VISIBLE_TEXT_CHARS:
            txt = txt[:MAX_VISIBLE_TEXT_CHARS] + " …"
        return f"{m.group(1)}{txt}\n{m.group(3)}"

    out = _VISIBLE_TEXT_RE.sub(_repl_text, prompt, count=1)

    def _repl_refs(m: re.Match[str]) -> str:
        try:
            refs_list = json.loads(m.group(2))
        except Exception:  # noqa: BLE001
            return m.group(0)
        if not isinstance(refs_list, list):
            return m.group(0)
        one_line_items = [json.dumps(item, ensure_ascii=False, separators=(", ", ": ")) for item in refs_list]
        joined = "[\n" + ",\n".join(one_line_items) + "\n]" if one_line_items else "[]"
        return f"{m.group(1)}{joined}\n</current_snapshot>"

    return _INTERACTIVE_REFS_RE.sub(_repl_refs, out, count=1)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt`: nén JSON 1 dòng, cắt lịch sử hành động cũ trong `<progress_log>`, giữ nguyên 100% dữ kiện và `refs`."""
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt

    out = default_prompt
    for tag in ("delegation", "verified_facts", "unverified_hypotheses", "route_and_tools"):
        out = _compress_simple_json_tag(out, tag)
    out = _compress_progress_log(out)
    out = _compress_room_context(out)
    out = _compress_snapshot_block(out)
    out = _MULTI_BLANK_RE.sub("\n\n", out).strip()

    if not out:
        return default_prompt[:MAX_PROMPT_CHARS]
    if len(out) > MAX_PROMPT_CHARS:
        out = out[:MAX_PROMPT_CHARS]
    return out
