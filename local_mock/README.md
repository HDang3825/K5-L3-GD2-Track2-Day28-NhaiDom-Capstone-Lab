# Chạy Agent API mock trên máy ít RAM

Chế độ này chạy bằng Python và SQLite. Dữ liệu khách, chính sách và ERP mock nằm riêng trong `local_mock/app.py`. Mô hình kịch bản hỗ trợ các câu hỏi mẫu để thử API, luồng duyệt và bộ nhớ. Phản hồi có header `X-Day28-Mode: mock`. Hai nhóm tích hợp vẫn dùng Agent API thật trong `agent_api/main.py`.

## Chạy từ thư mục repo trên PowerShell

```powershell
uv venv .venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r local_mock/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn local_mock.app:create_app --factory --host 127.0.0.1 --port 28101
```

Mở <http://127.0.0.1:28101/docs>. Các tài khoản sau chỉ dùng trên máy cục bộ.

| Tài khoản | Mật khẩu mock |
|---|---|
| `analyst` | `mock-analyst` |
| `viewer` | `mock-viewer` |

## Thử trên Swagger

1. Gọi `POST /auth/login` với analyst, sao chép `access_token` và dán token vào nút **Authorize**.
2. Gọi `POST /chat` với `{"message":"Hạn mức của C-9001 là bao nhiêu?","thread_id":"demo"}`.
3. Tắt server bằng Ctrl+C, chạy lại lệnh uvicorn rồi hỏi `{"message":"Hạn mức của khách hàng đó?","thread_id":"demo"}`. Checkpoint SQLite trong `.work/day28-mock.sqlite3` lưu hội thoại qua restart.
4. Gọi `POST /chat` với `{"message":"Tạo yêu cầu cho C-9001, 125 triệu, lý do bổ sung tồn kho","thread_id":"demo"}`. API trả `approval_required`.
5. Gọi `POST /chat/resume` với `{"thread_id":"demo","approve":true}`. Gửi lại cùng đề nghị và duyệt trên cùng thread để kiểm tra mã yêu cầu mock được dùng lại. Đăng nhập viewer và gọi resume để thấy HTTP 403.

Chế độ mock dùng dữ liệu minh họa, SQLite và model kịch bản. Việc xác nhận sandbox thật, CDC/Gold, Qdrant, MCP, A2A và 10 case chấp nhận sẽ chạy trên stack tích hợp của nhóm.
