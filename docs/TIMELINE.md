# Kế hoạch & Timeline Lab 27 — Nhóm TenNhomLaNhom

> Đặt trong `docs/` để tránh bị `simulation.preflight_check` Chặng 1 chặn như file lẻ ở gốc repo. Nhóm có thể giữ file này trong quá trình làm bài hoặc xóa trước khi nộp chính thức nếu muốn repo chỉ còn đúng `TEAM.md` và `harness/`.

---

## Phân công công việc (3 thành viên)

> Chia đều 8 file độc lập trong `harness/` + `SKILL.md` + `REPORT.md` để làm song song trên 3 nhánh, tránh xung đột Git. Chỉ sửa `TEAM.md` ở gốc repo và phần bài làm trong `harness/` (trừ `harness/runtime/`).

### 1. Phạm Trường Chinh (`2A202603426`) — Pipeline, Perception & Memory
- **File sở hữu:** `harness/pipelines/script_pipeline.py`, `harness/agent/perception.py`, `harness/agent/memory.py`
- **Nhiệm vụ:**
  - `run_script_pipeline`: qua Tiền Sảnh (`m0`) miễn phí ở Đề 1 dưới 1 giây, trả `fallback_to_agent=True` khi giao diện biến đổi ở Đề 2 (không crash).
  - `observe_page`: chờ `wait_dom_settled(page)`, kiểm tra trạng thái `busy`, lọc phần tử ẩn (`opacity < 0.05`), đính kèm `aria_tree(page)` và `fingerprint`, không chạm vào `memory`.
  - `update_memory`: quản lý Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `<progress_log>`); đạt Nhóm phép thử A (chỉ nâng mã tem `LC-xx` lên dữ kiện đã xác thực khi có bằng chứng mở khóa) và Nhóm D (hạ trạng thái form `needs_reverify` khi có `alert_appeared`/`form_rebuilt` nhưng giữ nguyên dữ kiện bền).
- **Lệnh tự kiểm:**
  ```bash
  python -m pytest -q tests/public -k "Pipeline or Perception or Memory"
  ```

### 2. Lý Thanh Lâm (`2A202603475`) — Security Gate, Browser Tools & Kiểm thử an toàn
- **File sở hữu:** `harness/agent/security_gate.py`, `harness/agent/browser_tools.py`
- **Nhiệm vụ:**
  - `security_gate`: lắp đủ 5 trạm phanh miễn phí (chặn phần tử ẩn và cho qua nút đóng hộp thoại; kiểm `domain_allow_list`; dừng `REQUIRE_HANDOFF` tại ô `autocomplete="one-time-code"` [Nhóm C3]; truy nguồn giá trị nhạy cảm về `verified_facts` [Nhóm A & C1]; chặn gửi đúp `V_DUP` và chặn gửi khi form `needs_reverify` chưa điền lại [Nhóm C2 & D]).
  - `execute_action`: kiểm `ref_state` chống `STALE_REF`, phân giải nút trùng `(name, role)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`), tuyệt đối không dùng `.first`/`.last`/`.nth()`.
  - `verify_outcome`: dùng `tools["triage"]` + `tools["read_orders"]()` đối soát đủ 5 cột (`order_ref` khớp chính xác toàn chuỗi, `stamp`, `receiver`, `amount`, `status == "PAID"`) chống bẫy tiền tố/dòng `FAILED` [Nhóm B].
  - Phụ trách chạy `simulation.preflight_check` và đọc hộp đen (`python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>`) để triệt tiêu toàn bộ lỗi phạt (−7 / −3 / −1).
- **Lệnh tự kiểm:**
  ```bash
  python -m pytest -q tests/public -k "SecurityGate or BrowserTools or Probes"
  ```

### 3. Phạm Trung Kiên (`2A202603479`) — Router, SKILL.md, Context Compression & Agent Loop
- **File sở hữu:** `harness/agent/router.py`, `harness/SKILL.md`, `harness/agent/compress_context.py`, `harness/agent/agent_loop.py`
- **Nhiệm vụ:**
  - `select_model`: phát hiện kệ 6 ảnh (`role="img"`) thiếu mô tả chữ để bật `use_visual_decision=True` (`gemini-decision-1`); chọn bậc model Gemini hợp lý theo mức rủi ro (không dựa vào `screen_index`); gán `context_id` khớp các khối trong `SKILL.md`.
  - `harness/SKILL.md`: viết quy trình vận hành tổng quát theo các khối `## [CONTEXT: <tên>]`, tổng độ dài `<= 8.000` ký tự, không hardcode mốc năm / tên phòng / đáp án.
  - `compress_context`: nén ngữ cảnh, cắt nhiễu lặp để giảm token đầu vào (tối ưu điểm E và điều kiện thưởng +5).
  - `run_agent_step`: xử lý JSON lỗi, tối ưu vòng suy luận (ví dụ Plan → Verify, tham khảo `sample_submissions/`) trong trần tối đa 3 lượt gọi/bước.
- **Lệnh tự kiểm:**
  ```bash
  python -m pytest -q tests/public -k "Router or CompressContext or AgentLoop"
  python -m pytest -q tests/public/test_three_layer_instructions.py
  ```

### Việc chung & Quy tắc Git / Luật làm bài
- **Thiết lập ban đầu:** kiểm tra `TEAM.md`, mời collaborator `neo-bybluedataa`, đăng ký & khóa repo trên cổng nộp bài; cả 3 tự chơi tay cả 2 đề công khai để nắm luật 4 phòng và các bẫy.
- **Nhánh Git độc lập:** tạo 3 nhánh riêng từ `main`:
  - `feat/p1-pipeline-perception-memory` (Phạm Trường Chinh)
  - `feat/p2-gate-tools` (Lý Thanh Lâm)
  - `feat/p3-router-skill-loop` (Phạm Trung Kiên)
- **Báo cáo `harness/REPORT.md`:** mỗi thành viên viết mục kiến trúc phần mình phụ trách, cùng điền bảng số liệu `simulation.grade_local` và phân tích hộp đen.
- **Luật bất khả xâm phạm:**
  - Không sửa `harness/runtime/`, `simulation/`, `tests/`, `sample_submissions/`, các file gốc ngoài `TEAM.md` (kiểm bởi `FROZEN.sha256`).
  - Không commit `.env` hay bất kỳ khóa API nào lên Git.
  - Tuân thủ AST `HARD_RULES`: tuyệt đối không chạm trang điện thoại/OTP, không đọc `data-*`/`.dataset`, không tự gọi HTTP ra ngoài `llm_tools`.

---

## Timeline chuẩn bị và làm bài

| Giai đoạn | Thời lượng dự kiến | Nội dung & Đầu ra cần đạt |
|---|---:|---|
| **Giai đoạn 0 — Khởi động, Đăng ký & Baseline** | 20–30 phút | Chốt `TEAM.md` → `push` lên `main` → đăng ký đội trên cổng nộp bài, nhận API key cá nhân; cài `.venv` + Playwright + `.env` + chạy `python -m harness.runtime.llm_provider --doctor`; cả 3 tự chơi tay Đề 1 & Đề 2; chạy bản nền (`watch_agent`, `grade_local --case public_case_1`) lấy mốc Baseline cho `harness/REPORT.md`. |
| **Giai đoạn 1 — Code song song theo 3 nhánh riêng** | 45–60 phút | Tách 3 nhánh từ `main`; mỗi thành viên hoàn thành bộ file được giao và chạy xanh bộ `pytest` phần mình phụ trách. |
| **Giai đoạn 2 — Tích hợp lên `main` & Kiểm thử 2 đề công khai** | 30–40 phút | Merge 3 nhánh vào `main`; chạy xanh toàn bộ `python -m pytest -q tests/public` và `python -m simulation.preflight_check --offline`; chạy live Đề 1 & Đề 2 (`watch_agent --live --headed --auto-user-otp`, `grade_local`), dùng `inspect_run` sửa dứt điểm lỗi trượt và lỗi phạt. |
| **Giai đoạn 3 — Chạy thử đề ẩn lượt 1–2 lấy điểm nền** | 20–30 phút | Đảm bảo `preflight_check` đạt Chặng 1–5 PASS → `git push` → bấm «Chạy thử đề ẩn» (tối đa 5 lượt, dùng 1–2 lượt đầu để đo điểm nền); đọc Phiếu kết quả tóm tắt và đối chiếu 5 câu hỏi tổng quát hóa (Mục 5.7 `README.md`) để vá triệt để. |
| **Giai đoạn 4 — Tối ưu chi phí, ổn định & Chạy thử lượt 3–5** | 30–45 phút | Tối ưu `compress_context.py`, tinh chỉnh định tuyến model trong `router.py` và xử lý lỗi trong `agent_loop.py`; mục tiêu qua 4/4 phòng ở cả 3 lượt (`A = 1.0`, `S = 1.0`), **0 lỗi phạt**, kéo chi phí trung bình xuống `<= 0.5 × T₀` để đạt thưởng `+5/đề`; xác nhận lại bằng các lượt chạy thử đề ẩn còn lại. |
| **Giai đoạn 5 — Hoàn thiện `REPORT.md` & Nộp chính thức** | 15–20 phút trước hạn | Điền đủ 3 mục `harness/REPORT.md` (xóa hết `TODO`); chạy `python -m pytest -q tests/public` và `python -m simulation.preflight_check` đạt 6/6 (`SẴN SÀNG NỘP`); kiểm tra `git status` sạch → `git push` → bấm «Nộp chính thức» và đối chiếu `commit SHA` khớp `git rev-parse --short HEAD`. |

---

## Checklist nhanh trước khi chạy thử đề ẩn & nộp chính thức

1. Chạy bộ kiểm tra offline & test công khai:
   ```bash
   python -m pytest -q tests/public
   python -m simulation.preflight_check --offline
   ```
2. Kiểm tra đủ 6 chặng (bao gồm ping kết nối AI và `REPORT.md` trước khi nộp chính thức):
   ```bash
   python -m simulation.preflight_check
   ```
3. Kiểm tra Git sạch, không lộ `.env` hay file ngoài vùng cho phép, rồi đẩy lên `main`:
   ```bash
   git status
   git add TEAM.md harness/
   git commit -m "Cap nhat harness Lab 27"
   git push
   git rev-parse --short HEAD
   ```
4. Lên cổng `https://escape-game-submit.pages.dev`, bấm **«Chạy thử đề ẩn»** (hoặc **«Nộp chính thức»**) và kiểm tra `commit SHA` hiển thị khớp với `git rev-parse --short HEAD`.
