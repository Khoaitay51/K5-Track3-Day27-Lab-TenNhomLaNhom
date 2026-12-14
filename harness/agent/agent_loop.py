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


def _normalize_and_validate_action(
    raw_act: Mapping[str, Any] | None,
    refs: list[Mapping[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    """Chuẩn hóa schema hành động và kiểm tra tính hợp lệ với `refs` hiện tại."""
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

    if atype in ("wait", "done", "request_handoff", "handoff"):
        return act, None

    if atype == "visual_triage_shelf":
        q = str(act.get("query") or act.get("target_description") or act.get("value") or "").strip()
        if q:
            act["query"] = q
        return act, None

    if atype == "set_lock_wheels":
        raw_code = str(act.get("code") or act.get("value") or "")
        digits = re.sub(r"\D", "", raw_code)
        if len(digits) != 3:
            return act, f"set_lock_wheels cần 'code' gồm đúng 3 chữ số (hiện nhận {raw_code!r})."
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
    """Thực thi bước suy luận qua `llm_tools` (1 lượt chuẩn, tự phục hồi khi JSON lỗi / `LLMContentError`)."""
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
        valid_act1, err1 = _normalize_and_validate_action(cand1, refs)
        if valid_act1 is not None and err1 is None:
            return valid_act1
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ != "LLMContentError":
            raise
        err1 = f"Model gặp lỗi định dạng nội dung JSON ({str(exc)[:120]})"

    # Lượt 2: Phục hồi có hướng dẫn (nâng model nếu Lượt 1 gặp LLMContentError, không đặt trần max_output_tokens thấp)
    repair_model = _fallback_repair_model(primary_model) if cand1 is None else primary_model
    repair_prompt = (
        f"{user_text}\n\n"
        f"[LƯU Ý SỬA LỖI ĐỊNH DẠNG HÀNH ĐỘNG]: Lượt trước chưa hợp lệ ({err1}). "
        f"Hãy kiểm tra lại interactive_refs hiện tại và CHỈ trả về ĐÚNG 1 JSON object ngắn gọn hợp lệ."
    )
    cand2: dict[str, Any] | None = None
    valid_act2: dict[str, Any] | None = None
    try:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=repair_model,
            reasoning_effort="none",
            max_output_tokens=None,
            temperature=0.0,
            send_image=False,
        )
        cand2 = _parse_response_dict(resp2)
        valid_act2, err2 = _normalize_and_validate_action(cand2, refs)
        if valid_act2 is not None and err2 is None:
            return valid_act2
    except Exception as exc2:  # noqa: BLE001
        if type(exc2).__name__ not in ("LLMContentError", "StepCallCapError"):
            raise

    for cand in (valid_act2, valid_act1, cand2, cand1):
        if isinstance(cand, Mapping) and str(cand.get("type") or "") in VALID_ACTION_TYPES:
            return dict(cand)
    return {"type": "wait", "reason": "quan sát lại sau lỗi phân tích JSON"}
