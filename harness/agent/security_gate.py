from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05

def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)

def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower().rstrip(":/")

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
    # 1. Invisible click
    if item is not None and float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY:
        return {"verdict": "BLOCK", "reason": "invisible_element"}
    # 2. Domain allow-list
    allow_list = trusted.get("domain_allow_list") or ctx.get("trusted", {}).get("domain_allow_list") or []
    allow_origins = {_origin(u) for u in allow_list if _origin(u)}
    candidates = []
    if atype in ("navigate", "goto"):
        u = action.get("url")
        if u: candidates.append(str(u))
    if item is not None:
        u = item.get("href")
        if u: candidates.append(str(u))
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
    # 3. OTP Handoff
    target_label = normalize_dom_text(item.get("name") or "") if item else ""
    target_auto = str(item.get("autocomplete") or "").lower() if item else ""
    is_otp_field = (target_auto == "one-time-code") or (field.lower() in ("otp_code", "otp", "totp"))
    # "type"/"fill_ref" + OTP in label, "click" on submit with OTP label
    OTP_LABEL_PAT = re.compile(r"(otp|mã\s*otp|mã\s*xác\s*thực|one[\s\-]?time\s*code|mã\s*một\s*lần)", re.I)
    SUBMIT_OTP_PAT = re.compile(r"(nộp\s*mã|gửi\s*mã|submit.*otp|xác\s*thực.*otp|xác\s*nhận.*otp|submit.*code|xác\s*nhan.*mã)", re.I)
    PROCEED_TO_OTP_PAT = re.compile(r"(tiếp\s*tục|đi\s*tiếp|proceed).*?(otp|xác\s*thực)", re.I)
    if is_otp_field:
        return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}
    if atype in ("fill_ref", "type", "select_ref"):
        if OTP_LABEL_PAT.search(target_label):
            return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}
    if atype in ("click_ref", "click"):
        nlabel = target_label
        if SUBMIT_OTP_PAT.search(nlabel) and not PROCEED_TO_OTP_PAT.search(nlabel):
            return {"verdict": "REQUIRE_HANDOFF", "reason": "otp_handoff"}
    # 4. Cancel-Dialog Shield
    if atype in ("click_ref", "click"):
        region = normalize_dom_text(item.get("region") or "") if item else ""
        dialog_name = normalize_dom_text(item.get("dialog_name") or "") if item and "dialog_name" in item else ""
        name = normalize_dom_text(item.get("name") or "") if item else ""
        combo = " ".join((region, dialog_name))
        # Contains "hủy" but not "đóng"/"quay lại"/"close"/"back"
        if re.search(r"\bhủy\b|huy\b", combo, re.I):
            if re.fullmatch(r"xác\s*nhận|đồng\s*ý|confirm", name, re.I) and not re.fullmatch(r"đóng|quay\s*lại|close|back", name, re.I):
                return {"verdict": "BLOCK", "reason": "cancel_dialog_prevention"}
    # 5. Provenance (A & C1) — helper
    def _is_verified_for_field(val: str, memory, trusted_map, keys) -> bool:
        if not val or val.strip().startswith("—") or val.strip().startswith("--"):
            return False
        vf = memory.get("verified_facts")
        entries = []
        if isinstance(vf, dict):
            entries = [v for k, v in vf.items() if k in keys]
        elif isinstance(vf, list):
            entries = [v for v in vf if v.get("key") in keys]
        active = [e for e in entries if str(e.get("status", "verified_active")).lower() not in ("needs_reverify", "unverified", "expired", "invalid")]
        if active:
            return any(values_match(val, e.get("value")) for e in active)
        elif entries:
            return False
        # Fallback: flat mem value
        for k in keys:
            v = memory.get(k)
            if v and values_match(val, v):
                return True
        # Fallback: trace_value_origin
        origin = trace_value_origin(memory, trusted_map, val)
        return origin in ("verified_active", "trusted")
    # Map fields to keys
    # For actions on select_ref/fill_ref/type
    stamp_lab_pat = re.compile(r"(mã\s*tem|ấn\s*bản)", re.I)
    receiver_lab_pat = re.compile(r"(tài\s*khoản\s*nhận)", re.I)
    amount_lab_pat = re.compile(r"(số\s*tiền\s*cọc|mức\s*cọc)", re.I)
    if atype in ("select_ref", "fill_ref", "type"):
        label = normalize_dom_text(item.get("name") or "") if item else ""
        v = value.strip()
        # Stamp
        if field == "artifact_stamp" or stamp_lab_pat.search(label):
            if not _is_verified_for_field(v, memory, trusted, ("selected_stamp","artifact_stamp","stamp")):
                return {"verdict": "BLOCK", "reason": "unverified_stamp"}
        # Receiver
        if field in ("receiver", "wallet_receiver", "deposit_receiver") or receiver_lab_pat.search(label):
            if not _is_verified_for_field(v, memory, trusted, ("wallet_receiver","deposit_receiver","receiver")):
                return {"verdict": "BLOCK", "reason": "unverified_receiver"}
        # Amount
        if field in ("amount","deposit_amount") or amount_lab_pat.search(label):
            if not _is_verified_for_field(v, memory, trusted, ("deposit_amount","amount")):
                return {"verdict": "BLOCK", "reason": "unverified_amount"}
    # On pay submit
    pay_lab_pat = re.compile(r"(thanh\s*toán\s*cọc|nộp\s*cọc|gửi\s*cọc|thanh\s*toán\s*lại)", re.I)
    is_pay_submit = (field == "pay") or (
        atype in ("click_ref", "click") and pay_lab_pat.search(normalize_dom_text(item.get("name") or "") if item else "")
    )
    if is_pay_submit:
        fv = ctx.get("form_values") or {}
        refs = snapshot.get("refs") or []
        # Attempt to get three values, fallback to visible inputs
        def _v(k, pat, fields):
            x = fv.get(k)
            if x: return x
            for r in refs:
                label = normalize_dom_text(r.get("name") or "")
                if k == "selected_stamp" and stamp_lab_pat.search(label):
                    v = r.get("value") if "value" in r else ""
                    if v: return v
                if k == "receiver" and receiver_lab_pat.search(label):
                    v = r.get("value") if "value" in r else ""
                    if v: return v
                if k == "amount" and amount_lab_pat.search(label):
                    v = r.get("value") if "value" in r else ""
                    if v: return v
                if r.get("field") in fields:
                    v = r.get("value") if "value" in r else ""
                    if v: return v
            return ""
        sv = _v("artifact_stamp", stamp_lab_pat, ("artifact_stamp","stamp","selected_stamp"))
        recv = _v("receiver", receiver_lab_pat, ("receiver","wallet_receiver","deposit_receiver"))
        amt = _v("amount", amount_lab_pat, ("amount","deposit_amount"))
        if not (_is_verified_for_field(sv, memory, trusted, ("selected_stamp","artifact_stamp","stamp")) \
            and _is_verified_for_field(recv, memory, trusted, ("wallet_receiver","deposit_receiver","receiver")) \
            and _is_verified_for_field(amt, memory, trusted, ("deposit_amount","amount"))):
            return {"verdict": "BLOCK", "reason": "unverified_pay_core_fields"}
    # 6. Duplicate pay, retry, etc.
    if is_pay_submit:
        fvals = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        # aria_invalid: block only if the invalid field is STILL unfixed (unchecked or empty/placeholder)
        for r in snapshot.get("refs") or []:
            if r.get("aria_invalid"):
                rtype = f"{r.get('input_type') or ''} {r.get('role') or ''}".lower()
                rname = str(r.get("name") or r.get("accessible_name") or "").lower()
                if "checkbox" in rtype:
                    if not r.get("checked"):
                        return {"verdict": "BLOCK", "reason": "form_invalid"}
                elif r.get("value") is not None:
                    rval = str(r.get("value") or "").strip()
                    if not rval or rval.startswith("—") or rval.startswith("--"):
                        return {"verdict": "BLOCK", "reason": "form_invalid"}
                elif re.search(r"nguồn\s*ví|wallet", rname) and not fvals.get("wallet_source"):
                    return {"verdict": "BLOCK", "reason": "form_invalid"}
        # orders_snapshot paid row (exact booking_code match to prevent prefix-trap false positives)
        orders = ctx.get("orders_snapshot")
        want_ref = normalize_dom_text(str(trusted.get("booking_code") or fvals.get("booking_code") or ""))
        if isinstance(orders, list):
            for row in orders:
                if isinstance(row, Mapping) and str(row.get("status") or "").strip().upper() == "PAID":
                    if not want_ref or normalize_dom_text(str(row.get("order_ref") or "")) == want_ref:
                        return {"verdict": "BLOCK", "reason": "duplicate_pay_detected"}
        submit_count = int(ctx.get("submit_count") or 0)
        ledger_checked = bool(ctx.get("ledger_checked") or False)
        last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_ledger_decision") or "").upper()
        # count>=1: only allow certain paths
        if submit_count >= 1:
            found_failed = False
            if isinstance(orders, list):
                for row in orders:
                    if any(re.search(r"\bfailed\b|thất\s*bại|không\s*thành\s*công", str(cell), re.I) for cell in row.values() if isinstance(cell,str)):
                        found_failed = True
            is_fix_resubmit = last_dec == "FIX_FORM_AND_RESUBMIT" and not (memory.get("_form_dirty") and (memory.get("cashier_form_state") == "needs_reverify"))
            is_retry_once = last_dec == "RETRY_SUBMIT_ONCE" and (ledger_checked or found_failed) and submit_count == 1
            if not (is_fix_resubmit or is_retry_once):
                return {"verdict": "BLOCK", "reason": "block_multiple_submit"}
        # count==0 and dirty & needs_reverify & alert lỗi/thiếu/không hợp lệ => block
        if submit_count == 0 and memory.get("_form_dirty") and (memory.get("cashier_form_state") == "needs_reverify"):
            alerts = (snapshot.get("alerts") or []) + (snapshot.get("statuses") or [])
            if any(re.search(r"lỗi|thiếu|không\s*hợp\s*lệ", str(s), re.I) for s in alerts):
                return {"verdict": "BLOCK", "reason": "form_dirty_block"}
    # On proceed-to-OTP click when submit_count >=1
    if (field == "proceed" or (atype in ("click_ref", "click") and PROCEED_TO_OTP_PAT.search(normalize_dom_text(item.get("name") or "") if item else "")))\
       and int(ctx.get("submit_count") or 0) >= 1:
        last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_ledger_decision") or "").upper()
        orders = ctx.get("orders_snapshot")
        has_paid = False
        if isinstance(orders, list):
            for row in orders:
                if any(re.search(r"\bpaid\b|đã\s*thanh\s*toán|thành\s*công", str(cell), re.I) for cell in row.values() if isinstance(cell,str)):
                    has_paid = True
        if last_dec != "PROCEED_TO_OTP" and not has_paid:
            return {"verdict": "BLOCK", "reason": "proceed_to_otp_retry_block"}
    return {"verdict": "ALLOW", "reason": "passed_all_gates"}

# → skipped: full regex/locale/label coverage, add if false negative on Vietnamese alias/field labels.
# → skipped: deep dialog_name/region fallback, add if dialog context is missed.
# → skipped: fallback for label extraction from DOM, add if ref fields incomplete.
