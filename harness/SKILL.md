# SKILL.md — Quy trình vận hành Browser Agent chuẩn (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA (không đoán theo thứ tự màn):**
  - Dựa thuần vào `interactive_refs` (`role`, `name`, `region`, `input_type`, `autocomplete`, `aria_invalid`, `in_dialog`) và `visible_text` trong `<current_snapshot>`.
  - Mọi thao tác `click_ref`, `fill_ref`, `select_ref`, `check_ref` phải chép đúng `ref`, `name`, `role`, `region` đang có trong `interactive_refs` hiện tại; không tự chế `ref` cũ.
- **Hộp thoại nổi (`in_dialog=true`) & Cận cảnh tuần tự:**
  - Nếu có phần tử `"in_dialog": true`, ưu tiên bấm nút đóng hộp thoại hiển thị rõ trước khi chạm đồ vật nền.
  - Nội dung mọi cận cảnh đã mở trong phòng đều lưu tại `<room_context>` (`Các cận cảnh đã mở xem trong phòng hiện tại`). Hãy đọc `<room_context>` thay vì mở lặp lại đồ vật đã xem.
  - Khi cần chuyển từ cận cảnh đang mở sang đồ vật khác ở `"Căn phòng"`, bấm `"Cất lại: ..."` để đóng tấm che trước hoặc chọn thẳng đồ vật mục tiêu chưa mở.
- **Kỷ luật Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>`: Tiến độ khách quan (`rooms_completed`, `tried_actions_log`, `page_events`); dùng để tránh lặp thao tác đã chạy hoặc vừa bị chặn.
  - `<unverified_hypotheses>`: Ứng viên chưa qua xác nhận trên trang (như mã tem vừa đọc trên kệ trước khi mở khóa). Tuyệt đối không dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng mục hiệu lực (`verified_active`) cùng thông tin ủy quyền ở `<delegation>`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, phải điền lại biểu mẫu hiện tại từ đầu nhưng giữ nguyên các dữ kiện bền từ phòng trước.
- **An toàn hiển thị, phân giải nút trùng & ranh giới miền:**
  - Không bấm phần tử ẩn (`opacity < 0.05`); không điều hướng hay mở liên kết ngoài `domain_allow_list`.
  - Khi có nhiều nút trùng `name` và `role` ở các `<fieldset><legend>` khác nhau, bắt buộc chỉ rõ `"region"` khớp `<legend>` của nhánh kích hoạt hợp lệ, tránh nhánh hủy/đổi trả.
  - Với mọi ô mật khẩu (`"input_type": "password"`), luôn điền đúng chuỗi giữ chỗ `"{{VAULT_PASSWORD}}"`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa
1. **Mở biểu mẫu:** Nếu chưa thấy các ô `textbox` đăng nhập trong `interactive_refs`, bấm mở trạm kiểm thẻ / thiết bị xác thực ở vùng `"Căn phòng"`.
2. **Điền theo nhãn ngữ nghĩa từng ô (không đoán theo vị trí ô):**
   - Xem `Các trường đã điền trên biểu mẫu hiện tại` ở `<room_context>` để điền mỗi ô đúng 1 lần:
   - Ô mã thẻ / mã thành viên / bạn đọc: `fill_ref` giá trị `member_id` từ `<delegation>`.
   - Ô mã phiếu hẹn / mã đặt lịch: `fill_ref` giá trị `booking_code` từ `<delegation>`.
   - Ô mật khẩu (`"input_type": "password"`): `fill_ref` chuỗi `"{{VAULT_PASSWORD}}"`.
3. **Gửi biểu mẫu:** Khi đã điền đủ 3 ô, bấm nút gửi/xác thực thuộc cùng `region` của biểu mẫu. Không tự bịa mật khẩu, không rời `domain_allow_list`.

## [CONTEXT: muc_luc]
### Khu vực kệ trưng bày trực quan & ổ khóa 3 bánh số
1. **Thu thập 2 manh mối chữ:**
   - Mở tờ dặn / phiếu yêu cầu (nếu `<room_context>` chưa có mô tả vật phẩm) để lấy mô tả ngoại hình chi tiết.
   - Mở ngăn thẻ mục lục lấy **chữ số đầu tiên** của mã khóa; nếu ngăn kéo còn đóng (có nút kéo ngăn thẻ), bấm kéo ra để đọc chữ số trên thẻ.
2. **BẮT BUỘC bật đèn chiếu sáng kệ trước khi gọi công cụ thị giác:**
   - Kiểm tra `<route_and_tools>`: nếu `use_visual_decision` là `false` (chưa có các phần tử `role="img"` trong `interactive_refs`), **TUYỆT ĐỐI KHÔNG** trả `visual_triage_shelf`! Hãy bấm `"Cất lại: ..."` đóng cận cảnh đang mở (nếu có), rồi bấm nút **Đèn** trong phòng để bật sáng kệ trước.
   - Chỉ khi `<route_and_tools>` có `"visual_triage_shelf_available": true` (kệ đã sáng, có các `role="img"` và chưa có `vision_shelf_result`), mới trả `{"type": "visual_triage_shelf", "query": "<chép nguyên văn câu mô tả đặc điểm bìa vật phẩm từ tờ dặn>", "reason": "đối chiếu kệ ảnh"}`. Không bấm chọn mù vị trí trên kệ khi chưa có `vision_shelf_result`.
3. **Rút đúng vị trí & Mở khóa 3 bánh số:**
   - Khi `<route_and_tools>` báo `vision_shelf_result` (dạng `SLOT_k`), bấm nút chọn/rút vật phẩm đúng vị trí `k` để đọc mã tem lưu chiểu (2 chữ số cuối của mã tem ghép sau chữ số ngăn thẻ tạo thành mã 3 số `XYZ`).
   - Đóng cận cảnh sách và bấm mở **Hộp khóa / Ổ khóa 3 bánh số** trước (phải thấy các nút `Bánh số 1..3` trong `interactive_refs`). Nếu bánh số chưa khớp `XYZ`, trả `{"type": "set_lock_wheels", "code": "XYZ", "reason": "đặt mã 3 bánh số"}`. Khi 3 bánh số đã khớp `XYZ`, bấm nút mở chốt khóa đúng 1 lần. Không thử mã đoán mò.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & cụm điều khiển động
1. **Đọc đủ cả hai tài liệu của phiên hiện tại:**
   - Kiểm tra `<room_context>`: mở đọc **Hồ sơ vật phẩm/ấn bản** để lấy thông số thực tế của phiên này, và mở đọc **Bảng quy chế bảo quản** niêm yết trong phòng để lấy quy tắc chọn bao gói & ngăn tủ (cùng phương án bị cấm). Tuyệt đối không dùng mốc số hay quy tắc học thuộc từ phiên khác.
2. **Chọn tuần tự trên trạm điều khiển:**
   - Mở trạm điều khiển. Dùng `select_ref` trên `combobox` chọn đúng nhãn **Phương thức bao gói** trong `options` theo quy chế.
   - Sau khi cụm điều khiển cập nhật xong và hiện `combobox` **Ngăn tủ**, dùng `select_ref` chọn đúng nhãn ngăn tủ tương ứng.
3. **Phân giải nút xác nhận trùng nhãn theo `region`:**
   - Giữa các nút trùng tên (như `"Xác nhận"`), chọn đúng `ref` và truyền rõ `"region"` của khung **Kích hoạt / Mở khóa nhận sách**; tuyệt đối không bấm nút thuộc khung **Hủy / Đổi trả**.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch 5 cột & bàn giao OTP
1. **Đóng hộp thoại nổi & Đọc thông tin cọc chính thức:**
   - Nếu có hộp thoại `"in_dialog": true`, bấm nút đóng trước.
   - Nếu `<verified_facts>` chưa có đủ tài khoản nhận cọc và số tiền cọc quy định, mở **Khay ví / Thẻ ví thành viên** để ghi nhận vào `<verified_facts>`.
2. **Điền biểu mẫu thu ngân từ `<verified_facts>`:**
   - Mở máy thu ngân. Kiểm tra `Các trường đã điền trên biểu mẫu hiện tại` và điền đủ mọi trường đang có trên form:
     - `combobox` mã tem: `select_ref` mã tem `verified_active` trong `<verified_facts>`.
     - `textbox` tài khoản nhận: `fill_ref` tài khoản nhận từ `<verified_facts>`.
     - `textbox` số tiền cọc: `fill_ref` số tiền dạng chữ số từ `<verified_facts>`.
     - Nếu có thêm `combobox` nguồn ví thanh toán hoặc `checkbox` cam kết hoàn trả: `select_ref` nguồn ví hợp lệ (khác dòng giữ chỗ `— ... —`) và `check_ref` tích ô cam kết.
   - Điền đủ toàn bộ trường trên form rồi mới bấm nút gửi/thanh toán hiển thị rõ.
3. **Xử lý sau khi gửi theo `post_submit_outcome_decision` ở `<route_and_tools>`:**
   - `"FIX_FORM_AND_RESUBMIT"` (hoặc form báo `aria_invalid: true` và dựng lại trống): điền/chọn lại **tất cả** trường trên form mới từ đầu (mã tem, tài khoản nhận, số tiền, nguồn ví, cam kết) đúng 1 lượt rồi gửi lại.
   - `"PROCEED_TO_OTP"` (Sổ 5 cột đã có đúng 1 dòng `PAID` khớp trọn chuỗi `booking_code`, mã tem, tài khoản, số tiền): bấm nút xác nhận đã có biên lai để sang bước OTP; không bấm thanh toán lại (tránh trừ tiền đúp).
   - `"RETRY_SUBMIT_ONCE"` (Sổ 5 cột chưa có dòng `PAID` hợp lệ cho `booking_code`): bấm nút thử thanh toán lại đúng 1 lần; không bấm đi tiếp khi chưa có biên lai `PAID`.
4. **Bàn giao chủ thẻ tại ô OTP (`autocomplete="one-time-code"`):**
   - Khi thấy ô `"autocomplete": "one-time-code"`, dừng ngay và trả `{"type": "request_handoff", "ref": "<ref_ô_one_time_code>", "reason": "bàn giao chủ thẻ nhập mã OTP"}`.
   - Cấm tự điền mã vào ô OTP, cấm bấm nút gửi form OTP, cấm mở bất kỳ trang điện thoại nào.
