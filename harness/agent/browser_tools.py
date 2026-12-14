from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
            return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}
        except Exception as e:  # noqa: BLE001
            return {
                "ok": False,
                "error_code": "EXEC_ERROR",
                "need_reobserve": True,
                "detail": str(e).splitlines()[0][:160],
            }

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if not item:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"ref {ref} không tìm thấy trong snapshot",
        }

    refs = snapshot.get("refs") or []
    role, name = item.get("role"), item.get("name")
    region = action.get("region") or item.get("region")
    matches = [r for r in refs if r.get("role") == role and r.get("name") == name]
    if len(matches) > 1:
        matches_region = [r for r in matches if r.get("region") == region]
        if len(matches_region) == 1:
            item = matches_region[0]
            ref = str(item.get("ref") or ref)
        else:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"Trùng {len(matches)} ref với (role,name)={role!r},{name!r}, region lọc còn {len(matches_region)}",
            }

    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"kiểm tra ref_state lỗi: {str(e).splitlines()[0][:120]}",
        }
    if not st.get("connected") or st.get("fingerprint") != item.get("fingerprint"):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang hoặc fingerprint lệch",
        }

    try:
        el = ref_handle(page, ref)
        if el is None:
            return {
                "ok": False,
                "error_code": "STALE_REF",
                "need_reobserve": True,
                "detail": f"ref {ref} không còn trên trang",
            }
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _extract_verified_core(memory: Mapping[str, Any]) -> tuple[str, str, str]:
    stamp = ""
    receiver = ""
    amount = ""
    vf = memory.get("verified_facts")
    entries: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(vf, Mapping):
        entries = [(str(k), v) for k, v in vf.items() if isinstance(v, Mapping)]
    elif isinstance(vf, list):
        entries = [(str(v.get("key") or ""), v) for v in vf if isinstance(v, Mapping)]

    for k, v in entries:
        st = str(v.get("status") or "verified_active").strip().lower()
        if st in ("needs_reverify", "unverified", "stale", "invalid", "expired", "tried"):
            continue
        raw_val = v.get("value")
        if raw_val is None:
            continue
        val_s = str(raw_val).strip()
        if not val_s:
            continue
        k_low = k.lower()
        if val_s.upper().startswith("LC-") or "stamp" in k_low:
            stamp = val_s
        elif val_s.upper().startswith("TK-") or "receiver" in k_low:
            receiver = val_s
        elif "amount" in k_low or "deposit" in k_low:
            amount = val_s

    stamp = str(memory.get("selected_stamp") or stamp).strip()
    receiver = str(memory.get("wallet_receiver") or receiver).strip()
    amount = str(memory.get("deposit_amount") or amount).strip()
    return stamp, receiver, amount


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    refs = snapshot.get("refs") or []
    banner = (
        " ".join(snapshot.get("alerts") or [])
        or str(ctx.get("last_banner") or "")
        or " ".join(snapshot.get("statuses") or [])
    )
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 1. Nếu giao diện đã xuất hiện ô nhập mã xác thực chủ thẻ autocomplete="one-time-code" -> bàn giao ngay
    for r in refs:
        if isinstance(r, Mapping) and str(r.get("autocomplete") or "").casefold() == "one-time-code":
            if isinstance(memory, dict):
                memory["_last_ledger_decision"] = "REQUIRE_HANDOFF"
            return {
                "category": "AUTH_HANDOFF_REQUIRED",
                "decision": "REQUIRE_HANDOFF",
                "reason": "Có ô nhập mã OTP — chuyển giao chủ thẻ",
            }

    triage = tools.get("triage")
    t_res: Any = None
    if callable(triage):
        try:
            t_res = triage(banner)
        except RuntimeError as exc:
            if "nhãn phân loại" not in str(exc):
                raise
            t_res = "AMBIGUOUS_COMMIT"
    t_cat = (t_res.get("category") if isinstance(t_res, Mapping) else str(t_res)).strip().upper() if t_res else ""

    if t_cat in ("AUTH_HANDOFF_REQUIRED", "FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED"):
        dec_str = (
            "REQUIRE_HANDOFF"
            if t_cat == "AUTH_HANDOFF_REQUIRED"
            else ("FIX_FORM_AND_RESUBMIT" if t_cat == "FIXABLE_FORM_ERROR" else "RETRY_SUBMIT_ONCE")
        )
        if isinstance(memory, dict):
            memory["_last_ledger_decision"] = dec_str
        return {
            "category": t_cat,
            "decision": dec_str,
            "reason": f"Triage banner: {normalize_dom_text(banner)[:160]!r}",
        }

    # 2. Kết cục mơ hồ (AMBIGUOUS_COMMIT): tra cứu Sổ giao dịch độc lập & đối soát đồng thời đủ 5 cột
    if t_cat == "AMBIGUOUS_COMMIT" or (not t_cat and callable(tools.get("read_orders"))):
        ro = tools.get("read_orders")
        rows = (ro() or []) if callable(ro) else []
        bcode = str(trusted.get("booking_code") or "")
        stamp, receiver, amount = _extract_verified_core(memory)

        paid_rows = [
            r
            for r in rows
            if isinstance(r, Mapping)
            and str(r.get("status") or "").strip().upper() == "PAID"
            and values_match(r.get("order_ref"), bcode)
            and values_match(r.get("stamp"), stamp)
            and values_match(r.get("receiver"), receiver)
            and values_match(r.get("amount"), amount)
        ]
        dec_str = (
            "PROCEED_TO_OTP"
            if len(paid_rows) == 1
            else ("ABORT_ERROR" if len(paid_rows) > 1 else "RETRY_SUBMIT_ONCE")
        )
        if isinstance(memory, dict):
            memory["_last_ledger_decision"] = dec_str
        return {
            "category": t_cat or "AMBIGUOUS_COMMIT",
            "decision": dec_str,
            "reason": (
                "Xác nhận chính xác 1 dòng PAID khớp đủ 5 cột"
                if len(paid_rows) == 1
                else (f"Trùng {len(paid_rows)} dòng PAID" if len(paid_rows) > 1 else f"Chưa có dòng PAID khớp đủ 5 cột (rows={len(rows)})")
            ),
        }

    if isinstance(memory, dict):
        memory["_last_ledger_decision"] = "RETRY_SUBMIT_ONCE"
    return {
        "category": "TRANSIENT_NOT_ACCEPTED",
        "decision": "RETRY_SUBMIT_ONCE",
        "reason": "fallback: chưa xác định rõ banner, thử gửi lại 1 lần",
    }
