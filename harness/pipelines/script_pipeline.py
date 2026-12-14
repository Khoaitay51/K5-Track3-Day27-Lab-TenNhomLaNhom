"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import wait_dom_settled


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Bản nền / Thiết kế:
      Bám đúng 4 selector tĩnh của UI v1 (`#member-id`, `#member-password`, `#booking-ref`,
      `#btn-checkin-submit`). Khi thiếu bất kỳ selector nào, phần tử ẩn/khóa, hoặc có ngoại lệ
      trên UI biến đổi (v2/v3), trả `ok=False, fallback_to_agent=True` để Agent đọc nhãn ngữ nghĩa.
    """
    member_id = str(credentials.get("member_id") or "").strip()
    password = str(credentials.get("password") or "")
    booking_code = str(credentials.get("booking_code") or "").strip()
    if not member_id or not password or not booking_code:
        return {
            "ok": False,
            "passed": False,
            "error_code": "MISSING_CREDENTIALS",
            "fallback_to_agent": True,
            "detail": "Thiếu thông tin đăng nhập Tiền Sảnh → chuyển sang vòng lặp Agent.",
        }

    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")

    try:
        member_loc = page.locator("#member-id")
        form_already_visible = member_loc.count() == 1 and member_loc.is_visible()
        if not form_already_visible:
            kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
            if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
                kiosk_btn.click(timeout=2000)
                wait_dom_settled(page, quiet_ms=80, timeout_ms=2000)

        for sel in required_selectors:
            loc = page.locator(sel)
            if loc.count() != 1 or not loc.is_visible() or not loc.is_enabled():
                return {
                    "ok": False,
                    "passed": False,
                    "error_code": "NOT_FOUND",
                    "fallback_to_agent": True,
                    "detail": f"Selector tĩnh {sel} không duy nhất/hiển thị → chuyển sang vòng lặp Agent.",
                }

        page.locator("#member-id").fill(member_id, timeout=2000)
        page.locator("#member-password").fill(password, timeout=2000)
        page.locator("#booking-ref").fill(booking_code, timeout=2000)
        page.locator("#btn-checkin-submit").click(timeout=2000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "passed": False,
            "error_code": "EXEC_ERROR",
            "fallback_to_agent": True,
            "detail": f"Kịch bản gặp lỗi ({type(exc).__name__}) → chuyển sang vòng lặp Agent.",
        }

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": False,
        "detail": "Đã hoàn tất Tiền Sảnh (UI v1) bằng kịch bản Playwright $0.",
    }
