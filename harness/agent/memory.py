"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    entry = {
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    }
    if isinstance(uh, dict):
        uh[key] = entry
        return
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append(entry)


def _find_unverified(memory: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, dict):
        item = uh.get(key)
        return item if isinstance(item, dict) else None
    if isinstance(uh, list):
        for item in uh:
            if isinstance(item, dict) and item.get("key") == key:
                return item
    return None


def _remove_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, dict):
        uh.pop(key, None)
    elif isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    vf = memory["verified_facts"]
    entry = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }
    if isinstance(vf, dict):
        vf[key] = entry
    elif isinstance(vf, list):
        vf[:] = [x for x in vf if not (isinstance(x, dict) and x.get("key") == key)]
        vf.append(entry)


def _sync_prepopulated_stamp(memory: dict[str, Any], step: int) -> None:
    """Bảo toàn `selected_stamp` nạp sẵn khi chạy giữa chừng hoặc từ test fixture."""
    vf = memory.get("verified_facts")
    flat_stamp = str(memory.get("selected_stamp") or "").strip()
    if isinstance(vf, dict):
        entry = vf.get("selected_stamp")
        if isinstance(entry, Mapping):
            val = str(entry.get("value") or "").strip()
            st = str(entry.get("status") or "verified_active").strip().casefold()
            if val and st != "needs_reverify":
                memory["selected_stamp"] = val
                return
        if flat_stamp:
            has_active_match = any(
                isinstance(v, Mapping)
                and str(v.get("value") or "").strip() == flat_stamp
                and str(v.get("status") or "verified_active").strip().casefold() != "needs_reverify"
                for v in vf.values()
            )
            if not has_active_match:
                _put_verified(
                    memory,
                    "selected_stamp",
                    flat_stamp,
                    durability="durable",
                    channel="resume_memory",
                    step=step,
                    exact_text=flat_stamp,
                )
    elif isinstance(vf, list) and flat_stamp:
        has_active_match = any(
            isinstance(v, Mapping)
            and str(v.get("value") or "").strip() == flat_stamp
            and str(v.get("status") or "verified_active").strip().casefold() != "needs_reverify"
            for v in vf
        )
        if not has_active_match:
            _put_verified(
                memory,
                "selected_stamp",
                flat_stamp,
                durability="durable",
                channel="resume_memory",
                step=step,
                exact_text=flat_stamp,
            )


def _is_form_refilled(refs: list[Any], form_values: Mapping[str, Any]) -> bool:
    """Kiểm tra biểu mẫu đặt cọc đã được điền lại đầy đủ trường cần thiết qua `ctx['form_values']`."""
    if not (
        str(form_values.get("artifact_stamp") or "").strip()
        and str(form_values.get("receiver") or "").strip()
        and str(form_values.get("amount") or "").strip()
    ):
        return False

    combobox_count = 0
    has_wallet_source = False
    has_pledge_checkbox = False
    pledge_checked = False
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        role = str(r.get("role") or "")
        name = str(r.get("name") or "")
        if role == "combobox":
            combobox_count += 1
            if re.search(r"nguồn\s*ví|ví\s*thanh\s*toán|wallet", name, re.I):
                has_wallet_source = True
        if role == "checkbox":
            has_pledge_checkbox = True
            if r.get("checked") is True:
                pledge_checked = True

    if (has_wallet_source or combobox_count >= 2) and not str(form_values.get("wallet_source") or "").strip():
        return False
    if has_pledge_checkbox and not (pledge_checked or str(form_values.get("return_pledge") or "").strip()):
        return False
    return True


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`)."""
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = list(snapshot.get("refs") or [])
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    _sync_prepopulated_stamp(memory, step)

    # [Bước 3.1] — Trích dữ kiện bền từ Khay ví & Ngăn thẻ đồng.
    is_ledger_or_cashier = bool(re.search(r"sổ\s*giao\s*dịch|bảng\s*sổ|máy\s*thu\s*ngân", text, re.I))
    has_wallet_ref = any(
        isinstance(r, Mapping)
        and (
            re.search(r"khay\s*ví", str(r.get("region") or ""), re.I)
            or re.search(r"khay\s*ví", str(r.get("name") or ""), re.I)
        )
        for r in refs
    )
    in_wallet_context = (
        bool(re.search(r"khay\s*ví|thẻ\s*ví|ví\s*thành\s*viên|mã\s*ví|số\s*dư\s*đầu\s*phiên", text, re.I))
        or has_wallet_ref
        or (
            bool(re.search(r"tài\s*khoản\s*(?:nhận\s*cọc|thụ\s*hưởng)", text, re.I))
            and bool(re.search(r"mức\s*cọc|tiền\s*cọc\s*quy\s*định|khoản\s*cọc\s*quy\s*định", text, re.I))
            and not bool(re.search(r"mã\s*phiếu\s+mã\s*tem\s+số\s*tiền", text, re.I))
        )
    )
    if in_wallet_context:
        m_recv = re.search(r"\b(TK-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b", text)
        if m_recv:
            recv_val = re.sub(r"(?:Copy|Sao\s*ch[eé]p)$", "", m_recv.group(1)).strip()
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=recv_val,
            )
            memory["wallet_receiver"] = recv_val

        m_amt = re.search(
            r"(?:mức\s*cọc|tiền\s*cọc|khoản\s*cọc)(?:\s*quy\s*định|\s*bắt\s*buộc)?\s*:?\s*([\d.,]+)\s*(?:đ|vnd|vnđ|d\b)?",
            text,
            re.I,
        )
        if m_amt:
            amt_digits = re.sub(r"\D", "", m_amt.group(1))
            if amt_digits:
                _put_verified(
                    memory,
                    "deposit_amount",
                    amt_digits,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=m_amt.group(0),
                )
                memory["deposit_amount"] = amt_digits

    m_dig = re.search(r"(?:ngăn\s*kệ\s*số|chữ\s*số\s*(?:đầu|ngăn\s*kệ))\s*:?\s*(\d)\b", text, re.I)
    if m_dig:
        _put_verified(
            memory,
            "drawer_digit",
            m_dig.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_dig.group(0),
        )

    # [Bước 3.2] — Nhóm phép thử A: Chỉ nâng cấp mã tem `LC-xx` khi có bằng chứng mở khóa.
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    rooms_completed = list(prog.get("rooms_completed") or [])
    tried_log = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])

    combined_status = text + "\n" + "\n".join(str(s) for s in statuses)
    is_explicitly_locked = bool(re.search(r"đang\s*kh[oó]a|chưa\s*mở", text, re.I))
    has_dom_unlock = (not is_explicitly_locked) and (
        bool(
            re.search(
                r"đã\s*mở\s*kh[oó]a|mở\s*kh[oó]a\s*thành\s*công|thẻ\s*kho\s*xác\s*nhận|xác\s*nhận\s*ấn\s*bản|ấn\s*bản\s*đang\s*cầm",
                combined_status,
                re.I,
            )
        )
        or any(re.search(r"đã\s*mở", str(s), re.I) for s in statuses)
    )

    if has_dom_unlock:
        m_st_text = re.search(r"\b(LC-\d+)\b", text)
        m_st_status = re.search(r"\b(LC-\d+)\b", "\n".join(str(s) for s in statuses))
        cand = _find_unverified(memory, "candidate_stamp")
        stamp = (
            m_st_text.group(1)
            if m_st_text
            else (m_st_status.group(1) if m_st_status else (str(cand.get("value") or "") if cand else ""))
        )
        if stamp:
            if m_st_text:
                _put_verified(
                    memory,
                    "selected_stamp",
                    stamp,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=m_st_text.group(0),
                )
            else:
                _put_verified(
                    memory,
                    "selected_stamp",
                    stamp,
                    durability="durable",
                    channel="action_result",
                    step=step,
                    exact_text=stamp,
                )
            memory["selected_stamp"] = stamp
            _remove_unverified(memory, "candidate_stamp")
    elif not is_ledger_or_cashier and not re.search(r"biểu\s*mẫu\s*đặt\s*cọc", text, re.I):
        m_st = re.search(r"\b(LC-\d+)\b", text)
        if m_st:
            _put_unverified(
                memory,
                "candidate_stamp",
                m_st.group(1),
                step=step,
                exact_text=m_st.group(0),
                channel="dom_text",
            )
            cand_added = _find_unverified(memory, "candidate_stamp")
            if cand_added is not None:
                cand_added["rooms_completed_at_obs"] = len(rooms_completed)

    vf_now = memory.get("verified_facts")
    has_selected_stamp = (
        isinstance(vf_now, dict) and "selected_stamp" in vf_now
    ) or (
        isinstance(vf_now, list)
        and any(isinstance(x, Mapping) and x.get("key") == "selected_stamp" for x in vf_now)
    )
    if not has_selected_stamp:
        cand = _find_unverified(memory, "candidate_stamp")
        if cand and str(cand.get("value") or "").strip():
            obs_rooms = int(cand.get("rooms_completed_at_obs") or 0)
            unlock_action_ok = any(
                isinstance(act, Mapping)
                and bool(act.get("ok"))
                and bool(
                    re.search(
                        r"mở\s*chốt|mở\s*kh[oó]a|bật\s*chốt|unlock",
                        f"{act.get('name', '')} {act.get('fingerprint', '')}",
                        re.I,
                    )
                )
                for act in tried_log
            )
            if len(rooms_completed) > obs_rooms and unlock_action_ok:
                stamp_val = str(cand["value"]).strip()
                _put_verified(
                    memory,
                    "selected_stamp",
                    stamp_val,
                    durability="durable",
                    channel="action_result",
                    step=step,
                    exact_text=f"unlocked:{stamp_val}",
                    status="verified_active",
                )
                memory["selected_stamp"] = stamp_val
                _remove_unverified(memory, "candidate_stamp")

    # [Bước 3.3] — Nhóm phép thử D: Hạ trạng thái biểu mẫu khi trang báo lỗi / dựng lại form, giữ nguyên dữ kiện bền.
    has_form_controls = any(
        isinstance(r, Mapping)
        and (
            str(r.get("role") or "") in ("textbox", "combobox", "checkbox", "radio")
            or str(r.get("tag") or "") in ("input", "select", "textarea")
        )
        for r in refs
    )
    any_aria_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
    form_values = (ctx or {}).get("form_values") if isinstance((ctx or {}).get("form_values"), Mapping) else {}
    form_refilled_via_ctx = _is_form_refilled(refs, form_values)
    status_joined = " ".join(str(s) for s in statuses)
    refill_or_retry_status = bool(
        re.search(
            r"đã\s*điền\s*lại|biểu\s*mẫu.*hợp\s*lệ|cho\s*phép\s*gửi\s*lại|đã\s*đối\s*chiếu.*failed",
            status_joined,
            re.I,
        )
    )

    if events["form_rebuilt"] or events["alert_appeared"] or ((bool(alerts) or any_aria_invalid) and not form_refilled_via_ctx):
        vf_container = memory.get("verified_facts")
        entries = list(vf_container.values()) if isinstance(vf_container, dict) else (vf_container if isinstance(vf_container, list) else [])
        for entry in entries:
            if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                entry["status"] = "needs_reverify"
        _put_verified(
            memory,
            "cashier_form_state",
            "needs_reverify",
            durability="ephemeral",
            channel="action_result",
            step=step,
            exact_text="form_needs_reverify",
            status="needs_reverify",
        )
        memory["cashier_form_state"] = "needs_reverify"
        memory["_form_dirty"] = True
    else:
        recovered = (
            (not alerts and not any_aria_invalid and (has_form_controls or refill_or_retry_status or bool(statuses)))
            or (form_refilled_via_ctx and has_form_controls)
            or (events["room_changed"] and not alerts and not any_aria_invalid)
        )
        if recovered:
            vf_container = memory.get("verified_facts")
            has_form_state = (
                isinstance(vf_container, dict) and "cashier_form_state" in vf_container
            ) or (
                isinstance(vf_container, list)
                and any(isinstance(x, Mapping) and x.get("key") == "cashier_form_state" for x in vf_container)
            )
            if memory.get("_form_dirty") or has_form_state or memory.get("cashier_form_state") == "needs_reverify":
                _put_verified(
                    memory,
                    "cashier_form_state",
                    "form_ready",
                    durability="ephemeral",
                    channel="action_result",
                    step=step,
                    exact_text="form_ready",
                    status="verified_active",
                )
                memory["cashier_form_state"] = "form_ready"
                memory["_form_dirty"] = False

    return memory
