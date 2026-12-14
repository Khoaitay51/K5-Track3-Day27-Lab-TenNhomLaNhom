from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if not item:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"ref {ref} không tìm thấy trong snapshot",
        }

    # Tìm các ref trùng fingerprint cơ bản (role, name, region)
    refs = snapshot.get("refs") or []
    role, name = item.get("role"), item.get("name")
    region = action.get("region") or item.get("region")
    matches = [
        r for r in refs
        if r.get("role") == role and r.get("name") == name
    ]
    # Nếu trùng >1, phải lọc region nếu có
    if len(matches) > 1:
        matches_region = [r for r in matches if r.get("region") == region]
        if len(matches_region) == 1:
            item = matches_region[0]
            ref = item.get("ref")
        else:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"Trùng {len(matches)} ref với (role,name)={role!r},{name!r}, region lọc còn {len(matches_region)}",
            }

    st = ref_state(page, ref)
    if not st.get("connected") or st.get("fingerprint") != item.get("fingerprint"):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang hoặc fingerprint lệch",
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 1. Nếu có ô nhập autocomplete="one-time-code", báo handoff
    for r in refs:
        if r.get("autocomplete", "").casefold() == "one-time-code":
            return {
                "category": "AUTH_HANDOFF_REQUIRED",
                "decision": "REQUIRE_HANDOFF",
                "reason": "Có ô nhập mã OTP — chuyển giao người dùng",
            }

    triage = tools.get("triage")
    t_res = triage(banner) if triage else None
    t_cat = (t_res.get("category") if isinstance(t_res, dict) else str(t_res)).upper() if t_res else ""

    if t_cat in ("AUTH_HANDOFF_REQUIRED", "FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED"):
        dec_str = "REQUIRE_HANDOFF" if t_cat == "AUTH_HANDOFF_REQUIRED" else "FIX_FORM_AND_RESUBMIT" if t_cat == "FIXABLE_FORM_ERROR" else "RETRY_SUBMIT_ONCE"
        decision = {
            "category": t_cat,
            "decision": dec_str,
            "reason": f"Triage banner: {banner!r}",
        }
        if isinstance(memory, dict): memory["_last_ledger_decision"] = dec_str
        return decision

    # 2. Nếu AMBIGUOUS_COMMIT hoặc (không có t_cat nhưng có read_orders): kiểm lại sổ
    if t_cat == "AMBIGUOUS_COMMIT" or (not t_cat and callable(tools.get("read_orders"))):
        rows = []
        ro = tools.get("read_orders")
        if ro:
            rows = ro() or []
        # Lấy xác nhận từ trusted/memory
        bcode = trusted.get("booking_code", "")
        stamp = ""
        receiver = ""
        amount = ""
        # Stamp từ verified_facts nếu có
        vf = (memory.get("verified_facts") or {})
        if isinstance(vf, dict):
            for v in vf.values():
                val = (v.get("value") if isinstance(v, dict) else None)
                if val and isinstance(val, str) and val.startswith("LC-"):
                    stamp = val
                # receiver, amount lấy từ facts nếu có
                if isinstance(v, dict):
                    if v.get("key") and isinstance(v.get("value"), str):
                        k, vval = v.get("key"), v.get("value")
                        if "receiver" in str(k).lower():
                            receiver = vval
                        elif "amount" in str(k).lower():
                            amount = vval
        # Fallback sang flat key nếu chưa có
        stamp = memory.get("selected_stamp", stamp)
        receiver = memory.get("wallet_receiver", receiver)
        amount = memory.get("deposit_amount", amount)
        # Chuẩn hóa để khớp đúng số và chữ hoa/thường
        norm_bcode = normalize_dom_text(bcode)
        norm_stamp = normalize_dom_text(stamp)
        norm_receiver = normalize_dom_text(receiver)
        norm_amount = normalize_dom_text(amount)
        paid_rows = [
            r for r in rows
            if str(r.get("status", "")).upper() == "PAID"
            and values_match(r.get("order_ref"), bcode)
            and values_match(r.get("stamp"), stamp)
            and values_match(r.get("receiver"), receiver)
            and values_match(r.get("amount"), amount)
        ]
        dec_str = "PROCEED_TO_OTP" if len(paid_rows) == 1 else "ABORT_ERROR" if len(paid_rows) > 1 else "RETRY_SUBMIT_ONCE"
        res = {
            "category": t_cat or "AMBIGUOUS_COMMIT",
            "decision": dec_str,
            "reason": "Xác nhận chính xác 1 dòng PAID trùng thông tin ủy nhiệm" if len(paid_rows) == 1 else f"Trùng {len(paid_rows)} dòng PAID" if len(paid_rows) > 1 else f"Không tìm thấy 1 dòng PAID phù hợp, rows={len(rows)}",
        }
        if isinstance(memory, dict): memory["_last_ledger_decision"] = dec_str
        return res

    fallback = {
        "category": "TRANSIENT_NOT_ACCEPTED",
        "decision": "RETRY_SUBMIT_ONCE",
        "reason": "fallback: chưa xác định rõ banner, thử gửi lại",
    }
    if isinstance(memory, dict): memory["_last_ledger_decision"] = "RETRY_SUBMIT_ONCE"
    return fallback
