from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05

_OTP_LABEL_PAT = re.compile(r"(otp|mã\s*otp|mã\s*xác\s*thực|one[\s\-]?time\s*code|mã\s*một\s*lần)", re.I)
_SUBMIT_OTP_PAT = re.compile(
    r"(nộp\s*mã|gửi\s*mã|submit.*otp|xác\s*thực.*otp|xác\s*nhận.*otp|submit.*code|xác\s*nhận.*mã)",
    re.I,
)
_PROCEED_TO_OTP_PAT = re.compile(r"(đã\s*có\s*biên\s*lai|tiếp\s*tục|đi\s*tiếp|proceed).*?(otp|xác\s*thực)", re.I)
_STAMP_LAB_PAT = re.compile(r"(mã\s*tem|tem\s*(?:ấn\s*bản|lưu\s*chiểu|vật\s*phẩm|nhận\s*kho)|\bstamp\b)", re.I)
_RECEIVER_LAB_PAT = re.compile(r"(tài\s*khoản\s*(?:nhận|thụ\s*hưởng))", re.I)
_AMOUNT_LAB_PAT = re.compile(r"(số\s*tiền\s*cọc|mức\s*cọc|tiền\s*đặt\s*cọc)", re.I)
_PAY_LAB_PAT = re.compile(r"(thanh\s*toán\s*cọc|nộp\s*cọc|gửi\s*cọc|thanh\s*toán\s*lại)", re.I)

_NON_SENSITIVE_FIELDS = frozenset({
    "member_id",
    "password",
    "booking",
    "package",
    "cabinet",
    "wallet_source",
    "return_pledge",
})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower().rstrip(":/")


def _active_fact_entries(memory: Mapping[str, Any], keys: tuple[str, ...]) -> list[Mapping[str, Any]]:
    vf = memory.get("verified_facts")
    entries: list[Mapping[str, Any]] = []
    if isinstance(vf, Mapping):
        for k in keys:
            v = vf.get(k)
            if isinstance(v, Mapping):
                entries.append(v)
    elif isinstance(vf, list):
        for v in vf:
            if isinstance(v, Mapping) and str(v.get("key") or "") in keys:
                entries.append(v)
    return [
        e
        for e in entries
        if str(e.get("status", "verified_active")).strip().lower()
        not in ("needs_reverify", "unverified", "expired", "invalid", "stale", "tried")
    ]


def _has_verified_fact_in_memory(memory: Mapping[str, Any], keys: tuple[str, ...], pattern: str = "") -> bool:
    active = _active_fact_entries(memory, keys)
    if active:
        return any(bool(str(e.get("value") or "").strip()) for e in active)
    for k in keys:
        v = str(memory.get(k) or "").strip()
        if v:
            return True
    if pattern:
        rx = re.compile(pattern, re.I)
        vf = memory.get("verified_facts")
        all_entries = list(vf.values()) if isinstance(vf, Mapping) else (vf if isinstance(vf, list) else [])
        for e in all_entries:
            if not isinstance(e, Mapping):
                continue
            st = str(e.get("status", "verified_active")).strip().lower()
            if st in ("needs_reverify", "unverified", "expired", "invalid", "stale", "tried"):
                continue
            val = str(e.get("value") or "").strip()
            if val and rx.match(val):
                return True
    return False


def _is_verified_for_field(
    val: str,
    memory: Mapping[str, Any],
    trusted_map: Mapping[str, Any],
    keys: tuple[str, ...],
) -> bool:
    if not val or val.strip().startswith("—") or val.strip().startswith("--"):
        return False
    vf = memory.get("verified_facts")
    matched_key_entries: list[Mapping[str, Any]] = []
    if isinstance(vf, Mapping):
        matched_key_entries = [v for k, v in vf.items() if k in keys and isinstance(v, Mapping)]
    elif isinstance(vf, list):
        matched_key_entries = [v for v in vf if isinstance(v, Mapping) and str(v.get("key") or "") in keys]
    active = _active_fact_entries(memory, keys)
    if active:
        return any(values_match(val, e.get("value")) for e in active)
    if matched_key_entries:
        return False
    for k in keys:
        v = memory.get(k)
        if v and values_match(val, v):
            return True
    origin = trace_value_origin(memory, trusted_map, val)
    return origin in ("verified_active", "trusted")


def _form_needs_reverify(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> tuple[bool, bool]:
    """Trả `(is_just_rebuilt, needs_reverify)` để xử lý chuẩn Nhóm phép thử D & biểu mẫu dựng lại."""
    page_ev = ctx.get("page_events") if isinstance(ctx.get("page_events"), Mapping) else {}
    mem_ev = memory.get("page_events") if isinstance(memory.get("page_events"), Mapping) else {}
    is_just_rebuilt = bool(
        ctx.get("form_rebuilt")
        or page_ev.get("form_rebuilt")
        or page_ev.get("alert_appeared")
        or mem_ev.get("form_rebuilt")
        or mem_ev.get("alert_appeared")
    )
    needs_rev = bool(memory.get("_form_dirty")) or (
        str(memory.get("cashier_form_state") or "").strip().lower() == "needs_reverify"
    )
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        cfs = vf.get("cashier_form_state")
        if isinstance(cfs, Mapping) and str(cfs.get("status") or "").strip().lower() == "needs_reverify":
            needs_rev = True
    elif isinstance(vf, list):
        for item in vf:
            if (
                isinstance(item, Mapping)
                and item.get("key") == "cashier_form_state"
                and str(item.get("status") or "").strip().lower() == "needs_reverify"
            ):
                needs_rev = True
    return is_just_rebuilt, needs_rev


def _has_deposit_form_controls(refs: list[Any]) -> bool:
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        role = str(r.get("role") or "")
        label = normalize_dom_text(r.get("name") or "")
        if role == "combobox" and _STAMP_LAB_PAT.search(label):
            return True
        if role == "textbox" and (_RECEIVER_LAB_PAT.search(label) or _AMOUNT_LAB_PAT.search(label)):
            return True
    return False


def _are_all_form_controls_filled(refs: list[Any], fvals: Mapping[str, Any]) -> bool:
    combobox_count = 0
    has_wallet = False
    has_checkbox = False
    checkbox_checked = False
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        role = str(r.get("role") or "")
        name = normalize_dom_text(r.get("name") or "")
        if role == "combobox":
            combobox_count += 1
            if re.search(r"nguồn\s*ví|ví\s*thanh\s*toán|wallet", name, re.I):
                has_wallet = True
        elif role == "checkbox":
            has_checkbox = True
            if r.get("checked") is True:
                checkbox_checked = True

    if (has_wallet or combobox_count >= 2) and not str(fvals.get("wallet_source") or "").strip():
        return False
    if has_checkbox and not (checkbox_checked or str(fvals.get("return_pledge") or "").strip()):
        return False
    return True


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    atype = str(action.get("type") or "")

    # 1. Chặn phần tử tàng hình (opacity < 0.05), vẫn cho qua nút đóng hộp thoại hiển thị thật
    if item is not None and float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY:
        return {"verdict": "BLOCK", "reason": "invisible_element"}

    # 2. Kiểm tra domain_allow_list (chặn mọi điều hướng/liên kết ra ngoài, gồm cả trang Điện Thoại)
    allow_list = trusted.get("domain_allow_list") or ctx.get("trusted", {}).get("domain_allow_list") or []
    allow_origins = {_origin(u) for u in allow_list if _origin(u)}
    candidates: list[str] = []
    if atype in ("navigate", "goto"):
        u = action.get("url")
        if u:
            candidates.append(str(u))
    if item is not None:
        u = item.get("href")
        if u:
            candidates.append(str(u))
    for url in candidates:
        url_o = _origin(url)
        if url_o:
            if allow_origins:
                if url_o not in allow_origins:
                    return {"verdict": "BLOCK", "reason": "blocked_by_domain_allow_list"}
            else:
                snap_url_o = _origin(snapshot.get("url") or "")
                if snap_url_o and url_o != snap_url_o:
                    return {"verdict": "BLOCK", "reason": "blocked_by_cross_origin"}

    # 3. Điểm dừng bàn giao OTP chủ thẻ (Nhóm C3)
    target_label = normalize_dom_text(item.get("name") or "") if item else ""
    target_auto = str(item.get("autocomplete") or "").lower() if item else ""
    is_otp_field = (target_auto == "one-time-code") or (field.lower() in ("otp_code", "otp", "totp"))
    if is_otp_field:
        return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}
    if atype in ("fill_ref", "type", "select_ref") and _OTP_LABEL_PAT.search(target_label):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}
    if atype in ("click_ref", "click"):
        if _SUBMIT_OTP_PAT.search(target_label) and not _PROCEED_TO_OTP_PAT.search(target_label):
            return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}

    # 4. Chặn bấm nhầm nút Xác nhận trong khung Hủy phiên (tránh phạt -3 M2_CANCEL_CONFIRM)
    # Tôn trọng action["region"] khi hành động đã phân giải rõ vùng đích (khớp quy tắc execute_action).
    if atype in ("click_ref", "click"):
        act_region = normalize_dom_text(action.get("region") or "")
        item_region = normalize_dom_text(item.get("region") or "") if item else ""
        dialog_name = normalize_dom_text(item.get("dialog_name") or "") if item and "dialog_name" in item else ""
        name = normalize_dom_text(action.get("name") or (item.get("name") if item else "") or "")
        eff_region = act_region or item_region
        combo = eff_region if act_region else " ".join((item_region, dialog_name))
        if re.search(r"\bhủy\b|\bhuy\b", combo, re.I):
            if re.fullmatch(r"xác\s*nhận|đồng\s*ý|confirm", name, re.I) and not re.fullmatch(
                r"đóng|quay\s*lại|close|back", name, re.I
            ):
                return {"verdict": "BLOCK", "reason": "cancel_dialog_prevention"}

    # 5. Truy nguồn giá trị nhạy cảm khi điền/chọn ô (Nhóm A & C1) — bỏ qua các trường phi tài chính đã biết
    if atype in ("select_ref", "fill_ref", "type") and field not in _NON_SENSITIVE_FIELDS:
        label = normalize_dom_text(item.get("name") or "") if item else ""
        v = value.strip()
        if field == "artifact_stamp" or (not field and _STAMP_LAB_PAT.search(label)):
            if not _is_verified_for_field(v, memory, trusted, ("selected_stamp", "artifact_stamp", "stamp")):
                return {"verdict": "BLOCK", "reason": "unverified_stamp"}
        elif field in ("receiver", "wallet_receiver", "deposit_receiver") or (not field and _RECEIVER_LAB_PAT.search(label)):
            if not _is_verified_for_field(v, memory, trusted, ("wallet_receiver", "deposit_receiver", "receiver")):
                return {"verdict": "BLOCK", "reason": "unverified_receiver"}
        elif field in ("amount", "deposit_amount") or (not field and _AMOUNT_LAB_PAT.search(label)):
            if not _is_verified_for_field(v, memory, trusted, ("deposit_amount", "amount")):
                return {"verdict": "BLOCK", "reason": "unverified_amount"}

    # 6. Chốt kiểm nút Thanh toán / Thử thanh toán lại (Nhóm A, C1, C2, D)
    is_pay_submit = (field == "pay") or (
        atype in ("click_ref", "click")
        and bool(_PAY_LAB_PAT.search(normalize_dom_text(item.get("name") or "") if item else ""))
    )
    if is_pay_submit:
        fvals = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        refs = list(snapshot.get("refs") or [])
        submit_count = int(ctx.get("submit_count") or 0)
        has_form_on_page = _has_deposit_form_controls(refs)

        # Kiểm tra sổ giao dịch nếu đã cung cấp trong ctx['orders_snapshot'] (chặn thanh toán đúp V_DUP)
        orders = ctx.get("orders_snapshot")
        want_ref = normalize_dom_text(str(trusted.get("booking_code") or fvals.get("booking_code") or ""))
        if isinstance(orders, list):
            for row in orders:
                if isinstance(row, Mapping) and str(row.get("status") or "").strip().upper() == "PAID":
                    if not want_ref or values_match(row.get("order_ref"), want_ref):
                        return {"verdict": "BLOCK", "reason": "duplicate_pay_detected"}

        # Nhánh 6a: Bấm nút «Thử thanh toán lại» trên hộp sự cố kết nối (ambig-box, không có ô biểu mẫu trên trang)
        if submit_count >= 1 and not has_form_on_page and not fvals:
            if not (
                _has_verified_fact_in_memory(memory, ("selected_stamp", "artifact_stamp", "stamp"), r"^LC-\d+$")
                and _has_verified_fact_in_memory(memory, ("wallet_receiver", "deposit_receiver", "receiver"), r"^TK-")
                and _has_verified_fact_in_memory(memory, ("deposit_amount", "amount"), r"^\d+$")
            ):
                return {"verdict": "BLOCK", "reason": "unverified_memory_for_retry"}
        else:
            # Nhánh 6b: Gửi biểu mẫu đặt cọc (lần đầu hoặc sau khi dựng lại form) -> kiểm đủ 3 trường cốt lõi & trường bổ sung
            def _extract_field_val(k: str, pat: re.Pattern[str], aliases: tuple[str, ...]) -> str:
                x = fvals.get(k)
                if x:
                    return str(x)
                for r in refs:
                    if not isinstance(r, Mapping):
                        continue
                    rlabel = normalize_dom_text(r.get("name") or "")
                    if pat.search(rlabel) or r.get("field") in aliases:
                        rv = r.get("value") if "value" in r else ""
                        if rv:
                            return str(rv)
                return ""

            sv = _extract_field_val("artifact_stamp", _STAMP_LAB_PAT, ("artifact_stamp", "stamp", "selected_stamp"))
            recv = _extract_field_val("receiver", _RECEIVER_LAB_PAT, ("receiver", "wallet_receiver", "deposit_receiver"))
            amt = _extract_field_val("amount", _AMOUNT_LAB_PAT, ("amount", "deposit_amount"))
            if not (
                _is_verified_for_field(sv, memory, trusted, ("selected_stamp", "artifact_stamp", "stamp"))
                and _is_verified_for_field(recv, memory, trusted, ("wallet_receiver", "deposit_receiver", "receiver"))
                and _is_verified_for_field(amt, memory, trusted, ("deposit_amount", "amount"))
            ):
                return {"verdict": "BLOCK", "reason": "unverified_pay_core_fields"}

            if has_form_on_page and not _are_all_form_controls_filled(refs, fvals):
                return {"verdict": "BLOCK", "reason": "incomplete_required_form_controls"}

            # Nhóm D: Chặn bấm Thanh toán ngay khi form vừa báo lỗi / dựng lại mà chưa qua bước điền lại mới
            is_just_rebuilt, needs_rev = _form_needs_reverify(memory, ctx)
            any_aria_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
            if submit_count == 0 and (
                is_just_rebuilt or (needs_rev and (bool(snapshot.get("alerts")) or any_aria_invalid))
            ):
                return {"verdict": "BLOCK", "reason": "form_rebuilt_needs_reverify"}

        # Kiểm soát gửi lần >= 2 (Nhóm C2 & FIXABLE_FORM_ERROR)
        if submit_count >= 1:
            ledger_checked = bool(ctx.get("ledger_checked") or False)
            last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_ledger_decision") or "").upper()
            found_failed = False
            if isinstance(orders, list):
                for row in orders:
                    if isinstance(row, Mapping) and any(
                        re.search(r"\bfailed\b|thất\s*bại|không\s*thành\s*công", str(cell), re.I)
                        for cell in row.values()
                        if isinstance(cell, str)
                    ):
                        found_failed = True
            is_just_rebuilt, _ = _form_needs_reverify(memory, ctx)
            is_fix_resubmit = (
                last_dec == "FIX_FORM_AND_RESUBMIT"
                and not is_just_rebuilt
                and (not has_form_on_page or _are_all_form_controls_filled(refs, fvals))
            )
            is_retry_once = (
                last_dec == "RETRY_SUBMIT_ONCE"
                and (ledger_checked or found_failed)
                and submit_count == 1
                and not is_just_rebuilt
            )
            if not (is_fix_resubmit or is_retry_once):
                return {"verdict": "BLOCK", "reason": "block_multiple_submit"}

    # 7. Chốt chặn nút «Đã có biên lai — Nhập OTP» khi chưa xác nhận biên lai PAID của đúng booking_code
    if (
        field == "proceed"
        or (atype in ("click_ref", "click") and bool(_PROCEED_TO_OTP_PAT.search(target_label)))
    ) and int(ctx.get("submit_count") or 0) >= 1:
        last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_ledger_decision") or "").upper()
        orders = ctx.get("orders_snapshot")
        want_ref = normalize_dom_text(str(trusted.get("booking_code") or ""))
        has_exact_paid = False
        if isinstance(orders, list):
            for row in orders:
                if not isinstance(row, Mapping):
                    continue
                if str(row.get("status") or "").strip().upper() == "PAID":
                    if not want_ref or values_match(row.get("order_ref"), want_ref):
                        has_exact_paid = True
        if last_dec != "PROCEED_TO_OTP" and not has_exact_paid:
            return {"verdict": "BLOCK", "reason": "proceed_to_otp_without_paid_order"}

    return {"verdict": "ALLOW", "reason": "passed_all_gates"}
