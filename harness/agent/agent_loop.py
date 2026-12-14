"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường & tự sửa lỗi (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.models_catalog import list_models
from harness.runtime.types import Snapshot, StepContext

VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

_ACTION_TYPE_ALIASES: dict[str, str] = {
    "click": "click_ref",
    "press": "click_ref",
    "tap": "click_ref",
    "fill": "fill_ref",
    "type": "fill_ref",
    "input": "fill_ref",
    "enter": "fill_ref",
    "select": "select_ref",
    "choose": "select_ref",
    "check": "check_ref",
    "tick": "check_ref",
    "handoff": "request_handoff",
    "otp_handoff": "request_handoff",
}

_CANCEL_REGION_RE = re.compile(r"\bhủy\b|\bhuy\b|cancel|đổi\s*ấn\s*bản\s*khác", re.IGNORECASE)
_OTP_SUBMIT_RE = re.compile(r"xác\s*nhận.*otp|gửi.*otp|submit.*otp|nộp\s*mã", re.IGNORECASE)
_PROCEED_OTP_RE = re.compile(r"(?:đã\s*có\s*biên\s*lai|tiếp\s*tục|đi\s*tiếp).*otp", re.IGNORECASE)
_LAMP_BTN_RE = re.compile(r"đèn|chiếu\s*sáng|giật\s*dây|công\s*tắc|lamp|light", re.IGNORECASE)
_LOCKBOX_BTN_RE = re.compile(r"hộp\s*kh(?:oá|óa|oa)|ổ\s*kh(?:oá|óa|oa)", re.IGNORECASE)
_WHEEL_BTN_RE = re.compile(r"bánh\s*số\s*[123]|bánh|vòng|▲|▼|tăng|giảm|mở\s*chốt|mở\s*khóa", re.IGNORECASE)
_SHELF_SLOT_BTN_RE = re.compile(r"(?:vật\s*phẩm|ấn\s*bản|ô|kệ).*vị\s*trí\s*\d|vị\s*trí\s*\d$", re.IGNORECASE)
_SEEN_SLIP_LINE_RE = re.compile(
    r"-\s*\[[^\]]*(?:tờ\s*dặn|phiếu\s*(?:dặn|yêu\s*cầu|mô\s*tả)|ghi\s*chú\s*thủ\s*thư)[^\]]*\]\s*:\s*(.+)",
    re.IGNORECASE,
)


def _fallback_repair_model(primary_model: str) -> str:
    try:
        allowed = {str(m["model_id"]) for m in list_models(role_group="chat") if m.get("model_id")}
    except Exception:  # noqa: BLE001
        return primary_model
    if primary_model == "gemini-2.5-flash-lite" and "gemini-3.5-flash-lite" in allowed:
        return "gemini-3.5-flash-lite"
    if "gemini-3.8-flash" in allowed and primary_model != "gemini-3.8-flash":
        return "gemini-3.8-flash"
    return primary_model


def _extract_json_dict(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    snippet = cleaned[start : end + 1]
    try:
        obj = json.loads(snippet)
        return dict(obj) if isinstance(obj, Mapping) else None
    except Exception:  # noqa: BLE001
        return None


def _parse_response_dict(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        return dict(parsed)
    raw = str(resp.get("raw_text") or resp.get("text") or "")
    return _extract_json_dict(raw)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _match_select_option(raw_val: str, options: list[Any]) -> str | None:
    val = _normalize_ws(raw_val)
    if not val or val.startswith("—") or val.startswith("--"):
        return None
    str_opts = [str(o) for o in options if str(o).strip()]
    if not str_opts:
        return raw_val
    for opt in str_opts:
        if opt == raw_val:
            return opt
    val_cf = val.casefold()
    for opt in str_opts:
        if _normalize_ws(opt).casefold() == val_cf:
            return opt
    for opt in str_opts:
        opt_cf = _normalize_ws(opt).casefold()
        if not opt.startswith("—") and (val_cf in opt_cf or opt_cf in val_cf):
            return opt
    return None


def _extract_slip_description_from_prompt(user_text: str) -> str:
    """Trích nguyên văn nội dung Tờ dặn đã lưu trong `<room_context>` (nếu có) để tránh làm hỏng `self.mem['request']`."""
    m = _SEEN_SLIP_LINE_RE.search(user_text or "")
    if not m:
        return ""
    raw = m.group(1).strip()
    m_req = re.search(r"(?:lấy\s*giúp|nhờ\s*bạn|rút\s*giúp|tìm\s*giúp)[^:]*:\s*(.+)", raw, re.IGNORECASE)
    if m_req:
        cleaned = re.sub(r"\s*—\s*Bác\s*Thủ\s*Thư.*$", "", m_req.group(1)).strip()
        if len(cleaned) >= 20:
            return cleaned
    return raw


def _deterministic_lamp_or_close_fallback(refs: list[Mapping[str, Any]], reason: str) -> dict[str, Any]:
    """Khi LLM cố gọi `visual_triage_shelf` lúc kệ chưa bật đèn (0 ảnh), chuyển an toàn sang đóng cận cảnh hoặc bật đèn."""
    close_btn = next(
        (r for r in refs if str(r.get("role") or "") == "button" and str(r.get("name") or "").startswith("Cất lại:")),
        None,
    )
    if close_btn is not None:
        return {
            "type": "click_ref",
            "ref": str(close_btn["ref"]),
            "name": str(close_btn["name"]),
            "role": "button",
            "region": str(close_btn.get("region") or ""),
            "reason": reason,
        }
    lamp_btn = next(
        (
            r
            for r in refs
            if str(r.get("role") or "") == "button" and _LAMP_BTN_RE.search(str(r.get("name") or ""))
        ),
        None,
    )
    if lamp_btn is not None:
        return {
            "type": "click_ref",
            "ref": str(lamp_btn["ref"]),
            "name": str(lamp_btn["name"]),
            "role": "button",
            "region": str(lamp_btn.get("region") or ""),
            "reason": reason,
        }
    return {"type": "wait", "reason": reason}


def _normalize_and_validate_action(
    raw_act: Mapping[str, Any] | None,
    refs: list[Mapping[str, Any]],
    route: Mapping[str, Any],
    user_text: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Chuẩn hóa schema hành động và kiểm tra tính hợp lệ với `refs` & trạng thái kệ ảnh hiện tại."""
    if not isinstance(raw_act, Mapping):
        return None, "Phản hồi không phải JSON object hợp lệ."

    act = dict(raw_act)
    raw_type = str(act.get("type") or act.get("action") or act.get("action_type") or "").strip()
    atype = _ACTION_TYPE_ALIASES.get(raw_type.casefold(), raw_type)
    if not atype or atype not in VALID_ACTION_TYPES:
        return act, f"Trường 'type' không hợp lệ ({raw_type!r}); phải thuộc {sorted(VALID_ACTION_TYPES)}."
    act["type"] = atype

    # Chốt bảo vệ $0 cho bước OTP chủ thẻ
    otp_ref = next(
        (r for r in refs if str(r.get("autocomplete") or "").casefold() == "one-time-code"),
        None,
    )
    if otp_ref is not None:
        target_id = str(act.get("ref") or "").strip()
        target_name = str(act.get("name") or "").strip()
        if atype in ("fill_ref", "select_ref") and (
            target_id == str(otp_ref.get("ref") or "")
            or "otp" in target_name.casefold()
        ):
            return {
                "type": "request_handoff",
                "ref": str(otp_ref["ref"]),
                "reason": str(act.get("reason") or "bàn giao chủ thẻ nhập mã OTP cá nhân"),
            }, None
        if atype == "click_ref" and _OTP_SUBMIT_RE.search(target_name) and not _PROCEED_OTP_RE.search(target_name):
            return {
                "type": "request_handoff",
                "ref": str(otp_ref["ref"]),
                "reason": str(act.get("reason") or "bàn giao chủ thẻ xác thực OTP"),
            }, None
        if atype in ("request_handoff", "handoff"):
            act["type"] = "request_handoff"
            act["ref"] = str(otp_ref["ref"])
            return act, None

    if atype == "done":
        return None, "KHÔNG được trả action 'done' — phòng tự kết thúc khi hoàn tất thao tác/OTP; hãy chọn hành động tiếp theo trên trang."
    if atype in ("wait", "request_handoff", "handoff"):
        return act, None

    img_refs = [r for r in refs if str(r.get("role") or "") == "img"]
    shelf_img_refs = [r for r in img_refs if re.search(r"vị\s*trí\s*\d+\s*$", str(r.get("name") or ""), re.I)] or img_refs
    shelf_is_lit = len(shelf_img_refs) >= 1 and bool(route.get("use_visual_decision"))

    # Chốt bảo vệ Phòng Kệ Ảnh: TUYỆT ĐỐI chặn visual_triage_shelf khi đèn chưa bật (0 ảnh -> VISION_FAILED!)
    if atype == "visual_triage_shelf":
        if not shelf_is_lit:
            return act, (
                "Kệ trưng bày CHƯA SÁNG (hiện có 0 phần tử role='img' trong interactive_refs, use_visual_decision=false). "
                "Gọi visual_triage_shelf lúc này sẽ bị lỗi không nhận ra ảnh! "
                "Hãy đóng cận cảnh ('Cất lại: ...') nếu đang mở, rồi bấm nút Đèn trong phòng để bật sáng kệ trước."
            )
        slip_desc = _extract_slip_description_from_prompt(user_text)
        q = str(act.get("query") or act.get("target_description") or act.get("value") or "").strip()
        if not slip_desc and len(q) < 4 and "(chưa mở cận cảnh nào" in (user_text or ""):
            return act, "Bạn chưa mở đọc Tờ dặn / phiếu yêu cầu để biết mô tả bìa vật phẩm cần tìm. Hãy bấm mở Tờ dặn đọc mô tả trước khi gọi visual_triage_shelf."
        if slip_desc and len(q) < len(slip_desc) * 0.6:
            act["query"] = slip_desc
        elif q:
            act["query"] = q
        return act, None

    if atype == "set_lock_wheels":
        raw_code = str(act.get("code") or act.get("value") or "")
        digits = re.sub(r"\D", "", raw_code)
        if len(digits) != 3:
            return act, f"set_lock_wheels cần 'code' gồm đúng 3 chữ số (hiện nhận {raw_code!r})."
        has_wheels_open = any(_WHEEL_BTN_RE.search(str(r.get("name") or "")) for r in refs) or any(_LOCKBOX_BTN_RE.search(str(r.get("region") or "")) for r in refs)
        if refs and not has_wheels_open:
            return act, "Cận cảnh Ổ khóa 3 bánh số hiện chưa mở trên trang. Hãy bấm mở Hộp khóa đồng trước rồi mới gọi set_lock_wheels."
        act["code"] = digits
        return act, None

    if atype == "navigate":
        url = str(act.get("url") or act.get("value") or "").strip()
        if not url:
            return act, "Hành động navigate thiếu trường 'url'."
        act["url"] = url
        return act, None

    if not refs:
        return act, None

    ref_id = str(act.get("ref") or "").strip()
    want_name = _normalize_ws(str(act.get("name") or ""))
    want_role = str(act.get("role") or "").strip()
    want_region = _normalize_ws(str(act.get("region") or ""))

    matched: Mapping[str, Any] | None = None
    if ref_id:
        matched = next((r for r in refs if str(r.get("ref") or "") == ref_id), None)

    if matched is None and want_name:
        cands = [
            r for r in refs
            if _normalize_ws(str(r.get("name") or "")).casefold() == want_name.casefold()
            and (not want_role or str(r.get("role") or "") == want_role)
        ]
        if len(cands) == 1:
            matched = cands[0]
        elif len(cands) > 1 and want_region:
            reg_cands = [
                r for r in cands
                if _normalize_ws(str(r.get("region") or "")).casefold() == want_region.casefold()
            ]
            if len(reg_cands) == 1:
                matched = reg_cands[0]

    if matched is None:
        valid_preview = ", ".join(
            f"{r.get('ref')}:[{r.get('role')}] {r.get('name')!r} ({r.get('region')})"
            for r in refs[:18]
        )
        return act, f"Không tìm thấy ref={ref_id!r} name={want_name!r} trên snapshot hiện tại. Các ref hợp lệ: {valid_preview}"

    m_role = str(matched.get("role") or "")
    m_name = str(matched.get("name") or "")
    m_region = str(matched.get("region") or "")
    act["ref"] = str(matched.get("ref") or ref_id)
    act["name"] = m_name
    if m_role:
        act["role"] = m_role

    # Chặn bấm cửa đang khóa và chặn mở Hộp khóa đồng khi kệ sách chưa bật đèn (0 ảnh -> chưa đủ 3 số)
    if atype == "click_ref":
        if re.search(r"đang\s*kh(?:óa|oá|oa)", m_name, re.I):
            return act, f"Cửa '{m_name}' đang khóa — không bấm cửa khóa, hãy hoàn tất giải đố trong phòng trước."
        if not shelf_is_lit and _LOCKBOX_BTN_RE.search(m_name) and any(
            str(r.get("role") or "") == "button" and _LAMP_BTN_RE.search(str(r.get("name") or "")) for r in refs
        ):
            return act, "Kệ sách chưa bật đèn nên chưa thể có đủ 3 chữ số ổ khóa! Hãy bấm bật Đèn chiếu sáng kệ sách trước."

    # Chặn chọn mù sách trên kệ khi đèn đã sáng nhưng chưa gọi visual_triage_shelf
    if (
        atype == "click_ref"
        and shelf_is_lit
        and _SHELF_SLOT_BTN_RE.search(m_name)
        and '"visual_triage_shelf_available": true' in (user_text or "").lower()
        and "vision_shelf_result" not in (user_text or "")
    ):
        return act, (
            f"Không được bấm chọn mù {m_name!r} khi chưa gọi công cụ thị giác! "
            "Kệ ảnh đã sáng (visual_triage_shelf_available=true), hãy gọi visual_triage_shelf trước để xác định đúng SLOT."
        )

    same_name_role = [
        r for r in refs
        if str(r.get("role") or "") == m_role and str(r.get("name") or "") == m_name
    ]
    if len(same_name_role) > 1:
        distinct_regions = [str(r.get("region") or "") for r in same_name_role if str(r.get("region") or "")]
        if not want_region and not m_region:
            return act, f"Nút {m_name!r} bị trùng ở nhiều vùng {distinct_regions}; bắt buộc chỉ rõ 'region'."
        effective_region = want_region or m_region
        has_non_cancel_sibling = any(not _CANCEL_REGION_RE.search(rg) for rg in distinct_regions)
        if _CANCEL_REGION_RE.search(effective_region) and has_non_cancel_sibling:
            non_cancel_refs = [
                f"ref={r.get('ref')} region={r.get('region')!r}"
                for r in same_name_role
                if not _CANCEL_REGION_RE.search(str(r.get("region") or ""))
            ]
            return act, (
                f"Cảnh báo: bạn vừa chọn nút {m_name!r} trong khung hủy ({effective_region!r}). "
                f"Nếu muốn kích hoạt mở khóa, hãy chọn đúng nhánh: {', '.join(non_cancel_refs)}."
            )
        if want_region and _normalize_ws(m_region).casefold() != want_region.casefold():
            reg_exact = [
                r for r in same_name_role
                if _normalize_ws(str(r.get("region") or "")).casefold() == want_region.casefold()
            ]
            if len(reg_exact) == 1:
                matched = reg_exact[0]
                m_region = str(matched.get("region") or "")
                act["ref"] = str(matched.get("ref") or act["ref"])

    if m_region:
        act["region"] = m_region

    if m_role == "combobox" and atype == "fill_ref":
        atype = "select_ref"
        act["type"] = atype
    elif m_role == "checkbox" and atype in ("click_ref", "fill_ref"):
        atype = "check_ref"
        act["type"] = atype

    if atype == "fill_ref":
        val = str(act.get("value") or "")
        if not val.strip():
            return act, f"Hành động fill_ref vào ô {m_name!r} thiếu 'value' không rỗng."
        act["value"] = val

    if atype == "select_ref":
        raw_val = str(act.get("value") or "")
        opts = list(matched.get("options") or [])
        resolved_opt = _match_select_option(raw_val, opts)
        if resolved_opt is None:
            valid_opts = [str(o) for o in opts if str(o).strip() and not str(o).startswith("—")]
            return act, f"Giá trị select_ref {raw_val!r} không khớp options hợp lệ của {m_name!r}: {valid_opts}."
        act["value"] = resolved_opt

    return act, None


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi bước suy luận qua `llm_tools` (1 lượt chuẩn, tự phục hồi khi JSON lỗi / gọi thị giác sớm)."""
    raw_refs = snapshot.get("refs") or []
    refs: list[Mapping[str, Any]] = [r for r in raw_refs if isinstance(r, Mapping)]

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    primary_model = str(route.get("model") or "")
    primary_effort = str(route.get("reasoning_effort") or "default")

    cand1: dict[str, Any] | None = None
    valid_act1: dict[str, Any] | None = None
    err1: str | None = None

    try:
        resp1 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=primary_model,
            reasoning_effort=primary_effort,
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )
        cand1 = _parse_response_dict(resp1)
        valid_act1, err1 = _normalize_and_validate_action(cand1, refs, route, user_text)
        if valid_act1 is not None and err1 is None:
            vtype, vname, vreg = str(valid_act1.get("type") or ""), str(valid_act1.get("name") or ""), str(valid_act1.get("region") or "")
            mem = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
            tried = mem.get("tried_actions_log") or ((mem.get("progress_log") or {}).get("tried_actions_log") if isinstance(mem.get("progress_log"), Mapping) else []) or []
            if vtype == "click_ref":
                exempt = bool(_WHEEL_BTN_RE.search(vname) or re.search(r"^(?:cất\s*lại|đóng)|thanh\s*toán|xác\s*nhận|mở\s*chốt", vname, re.I))
                if isinstance(tried, list) and not exempt and sum(1 for t in tried[-6:] if isinstance(t, Mapping) and t.get("action_type") == "click_ref" and str(t.get("name") or "") == vname and str(t.get("region") or "") == vreg) >= 2:
                    err1 = f"CẢNH BÁO LẶP PING-PONG: Bạn đã bấm '{vname}' nhiều lần không tiến triển! Hãy chọn đồ vật/nút KHÁC chưa mở trong phòng."
            elif vtype in ("select_ref", "fill_ref") and isinstance(tried, list) and tried:
                last_t = tried[-1]
                if isinstance(last_t, Mapping) and last_t.get("action_type") == vtype and str(last_t.get("name") or "") == vname:
                    unchecked = [str(r.get("name") or "") for r in refs if str(r.get("role") or "") == "checkbox" and not r.get("checked")]
                    hint = f" Còn ô checkbox chưa tích: {unchecked} (hãy dùng check_ref)." if unchecked else " Hãy chuyển sang trường còn thiếu hoặc bấm gửi."
                    err1 = f"CẢNH BÁO LẶP: Bạn vừa {vtype} vào '{vname}' ở ngay bước trước.{hint}"
        if valid_act1 is not None and err1 is None:
            return valid_act1
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ != "LLMContentError":
            raise
        err1 = f"Model gặp lỗi định dạng nội dung JSON ({str(exc)[:120]})"

    # Lượt 2: Phục hồi có hướng dẫn
    repair_model = _fallback_repair_model(primary_model) if cand1 is None else primary_model
    repair_prompt = (
        f"{user_text}\n\n"
        f"[LƯU Ý SỬA LỖI HÀNH ĐỘNG]: Lượt trước chưa hợp lệ ({err1}). "
        f"Hãy kiểm tra lại interactive_refs hiện tại và CHỈ trả về ĐÚNG 1 JSON object hợp lệ."
    )
    cand2: dict[str, Any] | None = None
    valid_act2: dict[str, Any] | None = None
    try:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=repair_model,
            reasoning_effort="low",
            max_output_tokens=None,
            temperature=0.0,
            send_image=False,
        )
        cand2 = _parse_response_dict(resp2)
        valid_act2, err2 = _normalize_and_validate_action(cand2, refs, route, user_text)
        if valid_act2 is not None and err2 is None:
            return valid_act2
    except Exception as exc2:  # noqa: BLE001
        if type(exc2).__name__ not in ("LLMContentError", "StepCallCapError"):
            raise

    # Chốt chặn cuối $0: tuyệt đối không bao giờ trả visual_triage_shelf khi kệ chưa sáng (tránh VISION_FAILED)
    img_refs = [r for r in refs if str(r.get("role") or "") == "img"]
    shelf_img_refs = [r for r in img_refs if re.search(r"vị\s*trí\s*\d+\s*$", str(r.get("name") or ""), re.I)] or img_refs
    shelf_is_lit = len(shelf_img_refs) >= 1 and bool(route.get("use_visual_decision"))

    for cand in (valid_act2, valid_act1, cand2, cand1):
        if not isinstance(cand, Mapping):
            continue
        ctype = str(cand.get("type") or "")
        if ctype not in VALID_ACTION_TYPES or ctype == "done":
            continue
        if ctype == "visual_triage_shelf" and not shelf_is_lit:
            return _deterministic_lamp_or_close_fallback(refs, "bật đèn chiếu sáng kệ trước khi gọi thị giác")
        has_lock_open = any(_WHEEL_BTN_RE.search(str(r.get("name") or "")) for r in refs) or any(_LOCKBOX_BTN_RE.search(str(r.get("region") or "")) for r in refs)
        if ctype == "set_lock_wheels" and refs and not has_lock_open:
            lock_btn = next(
                (r for r in refs if str(r.get("role") or "") == "button" and _LOCKBOX_BTN_RE.search(str(r.get("name") or ""))),
                None,
            )
            if lock_btn is not None:
                return {
                    "type": "click_ref",
                    "ref": str(lock_btn["ref"]),
                    "name": str(lock_btn["name"]),
                    "role": "button",
                    "region": str(lock_btn.get("region") or ""),
                    "reason": "mở hộp khóa đồng trước khi xoay bánh số",
                }
        return dict(cand)
    return {"type": "wait", "reason": "quan sát lại sau lỗi phân tích JSON"}
