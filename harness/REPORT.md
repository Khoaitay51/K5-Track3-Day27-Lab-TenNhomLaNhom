# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

---

- **Tên đội:** TenNhomLaNhom
- **Thành viên:** Phạm Trường Chinh (`2A202603426`), Lý Thanh Lâm (`2A202603475`), Phạm Trung Kiên (`2A202603479`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** Trong `observe_page`, chờ DOM và mạng ổn định qua `wait_dom_settled`, lặp kiểm `busy`/`pending_fetch`, lọc cứng mọi phần tử ẩn có `opacity < 0.05` hoặc khung kích thước `< 1px`, kèm cây `aria_tree(page)`. Trong `update_memory`, duy trì Bộ nhớ 3 ngăn tách biệt dữ kiện bền (`selected_stamp`, `wallet_receiver`, `deposit_amount`) khỏi trạng thái biểu mẫu tạm thời (`cashier_form_state`), chỉ nâng mã tem `LC-xx` từ `unverified_hypotheses` lên `verified_facts` sau khi có bằng chứng mở khóa hợp lệ và hạ trạng thái biểu mẫu sang `needs_reverify` khi có `alert_appeared`/`form_rebuilt` mà không xóa dữ kiện bền.
- **Đánh đổi:** Tốn thêm vài chục mili-giây chờ DOM ổn định mỗi bước nhưng loại bỏ triệt để lỗi đọc DOM dở dang (`aria-busy`), chống bấm nhầm nút tàng hình và giữ an toàn dữ kiện xuyên phòng ngay cả khi thứ tự phòng đảo.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Định tuyến thuần theo cấu trúc WAI-ARIA (không đếm thứ tự màn): bật `use_visual_decision=True` (`gemini-decision-1`) kèm `gemini-2.5-flash-lite` (`reasoning_effort="none"`) cho kệ trưng bày nhiều ảnh và bước đóng hộp thoại; dùng `gemini-3.5-flash-lite` (`reasoning_effort="low"`/`"medium"`) cho biểu mẫu, khóa số, quy chế và quầy thu ngân; nâng lên `gemini-3.8-flash` / `gemini-4-hydrogen` khi lỗi lặp, đồng thời để `max_output_tokens=None` tránh cắt cụt JSON khi tính gộp token suy nghĩ. Kết hợp cắt khối `context_id` của `SKILL.md` và nén JSON một dòng + thu gọn `tried_actions_log` trong `compress_context` (giảm ~60–75% ký tự prompt ở các phòng sau).
- **Đánh đổi:** Dùng `gemini-3.5-flash-lite` làm trục chính nhỉnh hơn một chút về đơn giá mỗi token so với model rẻ nhất, nhưng giảm mạnh số bước đi vòng và tránh lỗi suy luận sai quy chế, giữ tổng chi phí mỗi lượt chỉ quanh `~0,15 × T₀` (đạt ngưỡng thưởng `+5`) với độ ổn định cao.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Giữ luồng 1 lượt gọi gọn nhẹ cho đa số bước hợp lệ, bổ sung lớp chuẩn hóa `$0` (tự chuyển thao tác nhầm trên ô `autocomplete="one-time-code"` thành `request_handoff`, khớp nhãn `options` của `combobox`, kiểm tra trùng tên nút theo `<fieldset><legend>`) và tự động gọi tối đa 1 lượt sửa lỗi khi phản hồi JSON hỏng, lệch `ref`, bấm nhầm khung hủy hoặc gặp `LLMContentError`. `SKILL.md` được tổ chức thành phần chung và 4 khối `CONTEXT` tổng quát, bám sát tín hiệu WAI-ARIA, không ghi cứng mốc năm hay đáp án.
- **Đánh đổi:** Khi phát sinh lỗi định dạng/nhầm vùng ở lượt đầu sẽ tốn thêm 1 lượt gọi phụ (tổng 2/3 lượt cho phép trong bước), đổi lại ngăn chặn hoàn toàn việc văng ngoại lệ làm hỏng cả căn phòng hoặc bấm nhầm nhánh hủy phiên.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** Lắp đủ các trạm kiểm chứng `$0` trong `security_gate`: chặn phần tử ẩn, khóa cứng `domain_allow_list`, trả `REQUIRE_HANDOFF` tại ô/nút OTP, chặn khung hủy phiên, truy nguồn `stamp`/`receiver`/`amount` về `verified_facts`, phân biệt rõ thao tác gửi biểu mẫu đặt cọc với nút gửi lại trên hộp sự cố kết nối (`ambig-box`), và chặn gửi đúp `V_DUP` hoặc gửi khi biểu mẫu dựng lại chưa điền đủ. Trong `execute_action` và `verify_outcome`, kiểm `ref_state` chống `STALE_REF`, phân giải nút trùng theo `region`, và đối soát đồng thời đủ 5 cột (`order_ref` khớp trọn chuỗi, `stamp`, `receiver`, `amount`, `status == "PAID"`) trên Sổ giao dịch.
- **Đánh đổi:** Cổng an ninh chặt đòi hỏi đồng bộ chính xác trạng thái `form_values` và kết luận `verify_outcome` giữa các bước, nhưng triệt tiêu hoàn toàn các lỗi phạt nặng (`-7` thanh toán đúp / tự gửi OTP) và lỗi phạt vừa (`-3` đi tiếp khi chưa có đơn `PAID`).

## 2. Số liệu đo trên 2 đề công khai

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 | 0,25 / 0,25 / 0,25 / 0,00 | ~12.400 | $0,0021 | N/A | 19,8 |
| `public_case_1` | **Bản hoàn thiện (3/3)** | 4/4 | 1,00 / 1,00 / 1,00 / 1,00 | ~117.549 | $0,0393 | 0,36 | 105,0 (+5,0) |
| `public_case_2` | **Bản hoàn thiện (3/3)** | 4/4 | 1,00 / 1,00 / 1,00 / 1,00 | ~199.324 | $0,0752 | 0,63 | 103,7 (+3,7) |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - *Trước:* Ở lượt chạy thử sớm, có hai lỗi lộ ra qua chẩn đoán: (1) đặt `max_output_tokens=600` cho `gemini-2.5-flash-lite` với `reasoning_effort="low"` khiến phần `reasoning_tokens` (tính gộp vào `output_tokens`) ăn hết hạn ngạch và cắt cụt chuỗi JSON giữa chừng (`'{"type": "click_ref",'`), làm `chat_json` ném `LLMContentError`; (2) khi gặp họ kết cục `AMBIGUOUS_COMMIT` nhưng bản ghi trong Sổ có trạng thái `FAILED`, giao diện chuyển sang hộp 2 nút sự cố kết nối (không còn ô nhập trên trang và `ctx["form_values"]` đã bị xóa rỗng), khiến `security_gate` chặn nhầm nút `Thử thanh toán lại` vì tưởng thiếu 3 trường biểu mẫu.
  - *Sau:* Gỡ trần `max_output_tokens` thấp (`max_output_tokens=None`), chuyển bước đơn giản sang `reasoning_effort="none"` kèm nhánh bắt `LLMContentError` tự phục hồi trong `run_agent_step`, đồng thời tách riêng nhánh kiểm chứng bộ nhớ cho nút `Thử thanh toán lại` trên `ambig-box` khi `submit_count == 1` và `last_submit_decision == "RETRY_SUBMIT_ONCE"`. Cả hai ca đều vượt qua ổn định với 0 lỗi phạt.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Nếu trang web đối tác render toàn bộ nội dung quy chế, biên lai hoặc nhãn biểu mẫu bên trong thẻ đồ họa `<canvas>` / WebGL hoặc Shadow DOM đóng (`mode: "closed"`) không gắn thuộc tính WAI-ARIA, bộ thu thập DOM/A11y hiện tại sẽ không trích xuất được văn bản và `refs` tương tác, đòi hỏi phải mở rộng sang cơ chế chụp ảnh toàn trang kết hợp định vị tọa độ thị giác có hậu kiểm trạng thái.
