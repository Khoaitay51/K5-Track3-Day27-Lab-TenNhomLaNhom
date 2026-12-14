"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_LOCK_CONTROL_RE = re.compile(r"bánh\s*số\s*[123]|mở\s*chốt|ổ\s*kh[oó]a\s*đồng", re.IGNORECASE)
_CASHIER_SURFACE_RE = re.compile(
    r"thu\s*ngân|đặt\s*cọc|tiền\s*cọc|khay\s*ví|sổ\s*giao\s*dịch|biên\s*lai|thanh\s*toán\s*lại",
    re.IGNORECASE,
)
_LOBBY_SURFACE_RE = re.compile(
    r"trạm\s*kiểm\s*thẻ|đăng\s*nhập\s*nhận|xác\s*thực\s*(?:thẻ|vào)|mật\s*khẩu\s*thành\s*viên",
    re.IGNORECASE,
)
_CATALOG_SURFACE_RE = re.compile(
    r"giá\s*trưng\s*bày|tờ\s*dặn|ngăn\s*thẻ|hộp\s*kh[oó]a\s*đồng|ổ\s*kh[oó]a\s*đồng|giật\s*dây|tem\s*lưu\s*chiểu",
    re.IGNORECASE,
)
_CHAMBER_SURFACE_RE = re.compile(
    r"khí\s*áp|quy\s*chế\s*bảo\s*quản|bao\s*gói\s*bảo\s*quản|hồ\s*sơ\s*(?:ấn\s*bản|vật\s*phẩm)|ẩm\s*kế",
    re.IGNORECASE,
)


def _allowed_chat_ids() -> set[str]:
    try:
        return {str(m["model_id"]) for m in list_models(role_group="chat") if m.get("model_id")}
    except Exception:  # noqa: BLE001
        return {cheapest_chat_model()}


def _pick_chat_model(preferred: str, allowed: set[str], fallback: str) -> str:
    return preferred if preferred in allowed else fallback


def _has_duplicate_action_buttons(refs: list[Mapping[str, Any]]) -> bool:
    by_name: dict[str, set[str]] = {}
    for r in refs:
        if str(r.get("role") or "") != "button":
            continue
        name = str(r.get("name") or "").strip()
        region = str(r.get("region") or "").strip()
        if not name or not region or region == "Căn phòng" or name.startswith("Cất lại"):
            continue
        by_name.setdefault(name, set()).add(region)
    return any(len(regions) >= 2 for regions in by_name.values())


def _detect_visual_shelf(refs: list[Mapping[str, Any]]) -> bool:
    img_refs = [r for r in refs if str(r.get("role") or "") == "img"]
    if len(img_refs) < 3:
        return False
    # Kệ trưng bày nhiều ảnh có nhãn ngắn/chỉ vị trí, thiếu mô tả chi tiết bìa vật phẩm
    undescribed = [r for r in img_refs if len(str(r.get("name") or "").split()) < 16]
    return len(undescribed) >= 3


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model chat Gemini, khối `context_id` của `SKILL.md` và cờ `use_visual_decision` thuần theo WAI-ARIA."""
    raw_refs = snapshot.get("refs") or []
    refs: list[Mapping[str, Any]] = [r for r in raw_refs if isinstance(r, Mapping)]
    alerts = list(snapshot.get("alerts") or [])
    text = str(snapshot.get("text") or "")

    use_visual = _detect_visual_shelf(refs)
    has_alert = bool(alerts)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    has_otp_input = any(str(r.get("autocomplete") or "").casefold() == "one-time-code" for r in refs)
    has_password_input = any(str(r.get("input_type") or "").casefold() == "password" for r in refs)
    has_aria_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_dup_buttons = _has_duplicate_action_buttons(refs)

    textbox_count = sum(1 for r in refs if str(r.get("role") or "") == "textbox")
    combobox_count = sum(1 for r in refs if str(r.get("role") or "") == "combobox")
    checkbox_count = sum(1 for r in refs if str(r.get("role") or "") == "checkbox")
    link_count = sum(1 for r in refs if str(r.get("role") or "") == "link")

    ref_labels = " \n ".join(f"{r.get('name', '')} | {r.get('region', '')}" for r in refs)
    surface = f"{ref_labels}\n{text}"
    has_lock_controls = bool(_LOCK_CONTROL_RE.search(ref_labels))

    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)
    page_events = ctx.get("page_events") if isinstance(ctx.get("page_events"), Mapping) else {}
    has_event_alert = bool(page_events.get("alert_appeared") or page_events.get("form_rebuilt"))

    # 1. Nhận diện khối context_id thuần cấu trúc WAI-ARIA + tín hiệu bề mặt (không dựa vào thứ tự phòng)
    context_id: str | None
    if (
        has_otp_input
        or submit_count >= 1
        or (combobox_count >= 1 and textbox_count >= 2)
        or link_count >= 1
        or _CASHIER_SURFACE_RE.search(surface)
    ):
        context_id = "thu_ngan"
    elif (
        has_password_input
        or (textbox_count >= 2 and combobox_count == 0 and not has_otp_input)
        or _LOBBY_SURFACE_RE.search(surface)
    ):
        context_id = "tien_sanh"
    elif use_visual or has_lock_controls or _CATALOG_SURFACE_RE.search(surface):
        context_id = "muc_luc"
    elif (combobox_count >= 1 and textbox_count == 0) or has_dup_buttons or _CHAMBER_SURFACE_RE.search(surface):
        context_id = "khi_ap"
    else:
        context_id = None

    # 2. Phân tầng model chat Gemini theo độ khó & mức rủi ro của bước hiện tại
    allowed_chat = _allowed_chat_ids()
    base_model = cheapest_chat_model()
    balanced_model = _pick_chat_model("gemini-3.5-flash-lite", allowed_chat, base_model)
    strong_model = _pick_chat_model("gemini-3.8-flash", allowed_chat, balanced_model)
    top_model = _pick_chat_model("gemini-4-hydrogen", allowed_chat, strong_model)

    is_complex_form_or_decision = (
        has_otp_input
        or has_password_input
        or has_lock_controls
        or has_dup_buttons
        or combobox_count >= 1
        or textbox_count >= 2
        or checkbox_count >= 1
    )

    if failures >= 4:
        model = top_model
        effort = "medium"
        max_out = 1600
        subgoal = "gỡ bế tắc sau nhiều lần thực thi lỗi liên tiếp"
        reason = f"consecutive_failures={failures} >= 4 -> nâng lên model mạnh nhất"
    elif failures >= 2 or upgrade_requested:
        model = strong_model
        effort = "medium"
        max_out = 1400
        subgoal = "phục hồi trạng thái sau lỗi lặp hoặc yêu cầu nâng bậc"
        reason = f"failures={failures}, upgrade={upgrade_requested} -> nâng lên gemini-3.8-flash"
    elif (has_alert or has_aria_invalid or has_event_alert or submit_count >= 1 or failures == 1) and not has_dialog:
        model = balanced_model
        effort = "medium" if (has_alert or has_aria_invalid or failures == 1) else "low"
        max_out = 1200
        subgoal = "xử lý cảnh báo biểu mẫu, hậu kiểm sổ giao dịch hoặc bàn giao xác thực"
        reason = "bước nhạy cảm có alert/aria-invalid/post-submit -> gemini-3.5-flash-lite"
    elif is_complex_form_or_decision and not has_dialog:
        model = balanced_model
        effort = "low"
        max_out = 900
        subgoal = "đối chiếu dữ kiện đã xác thực, điền biểu mẫu hoặc phân giải vùng điều khiển"
        reason = "biểu mẫu nhiều trường / khóa số / nút trùng tên -> gemini-3.5-flash-lite (low)"
    else:
        model = base_model
        effort = "none" if has_dialog else "low"
        max_out = 600
        subgoal = (
            "đối chiếu kệ trưng bày bằng công cụ thị giác"
            if use_visual
            else "mở xem cận cảnh và thu thập thông tin cơ bản"
        )
        reason = (
            "kệ nhiều ảnh thiếu mô tả chữ -> bật gemini-decision-1 kèm model chat nhẹ"
            if use_visual
            else "bước điều hướng / đọc cận cảnh đơn giản -> model chat rẻ nhất"
        )

    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": max_out,
        "temperature": 0.0,
        "send_image": bool(use_visual),
        "use_visual_decision": bool(use_visual),
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": reason,
    }
