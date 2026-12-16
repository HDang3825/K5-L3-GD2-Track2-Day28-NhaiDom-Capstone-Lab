# Chạy bộ nghiệm thu Agent API

Bộ chạy gọi Agent API thật và dùng các nguồn đối chiếu từ phần bàn giao của Người 1. Khách thử được chọn từ CRM/ERP đã seed. Doanh thu và phiên bản được đọc từ API pipeline rồi đối chiếu với bảng serving. Case chính sách lấy giá trị và mã tài liệu từ đúng file JSON đã nạp vào Qdrant.

## Chạy với Compose

Từ gốc repo trên máy chạy stack, mở cùng môi trường shell đã dùng để chạy `make up`. Cài dependency của bộ test một lần rồi chạy:

```sh
python -m pip install -r tests/requirements-acceptance.txt
make test
```

`make test` lấy tên kết nối và thông tin xác thực từ cấu hình nhóm, đọc Postgres từ container pipeline bằng role `agent_app` trong giao dịch chỉ đọc và dùng file JSON seed đã mount vào pipeline. Chạy sau khi Gold đã công bố và tài liệu đã được lập chỉ mục. Có thể kiểm tra hai điều kiện này bằng `make verify`.

Trên máy tích hợp, thu đầu ra ba lần theo yêu cầu nộp bài:

```sh
set -o pipefail
status=0
for run in 1 2 3; do
  make test 2>&1 | tee "evidence/agent-test-$run.txt" || status=1
done
test "$status" -eq 0
```

## Cấu hình khi chạy trực tiếp ngoài Compose

| Biến | Giá trị |
|---|---|
| `ACCEPTANCE_DSN` | DSN Postgres database `capstone` có quyền đọc các bảng CRM, ERP và serving. Bộ chạy mở kết nối ở chế độ chỉ đọc. |
| `ANALYST_PASSWORD`, `VIEWER_PASSWORD` | Mật khẩu hai tài khoản để login qua Agent API. |
| `PIPELINE_URL`, `PIPELINE_TOKEN` | URL API pipeline mà máy chạy test truy cập được và bearer token của pipeline. |
| `DOCUMENTS_PATH` | File `documents.json` từ bộ seed đang được lập chỉ mục. Khi chạy test từ host, dùng đường dẫn trên host. |
| `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Kết nối để kiểm trace theo session. |
| `ACCEPTANCE_AGENT_URL`, `ACCEPTANCE_A2A_URL` | Tùy chọn. Mặc định dùng `http://127.0.0.1:28101` và `http://127.0.0.1:28111`. |
| `ACCEPTANCE_INJECTION_DOC_ID` | Tùy chọn. Mặc định là tài liệu công khai `DOC-VENDOR-07` của đề bài. |

## Lệnh chạy

Dùng cách này khi máy chạy test có DSN Postgres trực tiếp và có file tài liệu seed. Chạy lệnh sau từ gốc repo.

```sh
python -m tests.agent_acceptance
```

Có thể chạy theo từng nhóm khi mới ghép service. Ví dụ sau chỉ chạy case CRM và Gold, tạm bỏ đối chiếu Langfuse:

```sh
python -m tests.agent_acceptance --case 1 --case 2 --skip-traces
```

Case 4 tạo một yêu cầu ERP thật qua luồng duyệt. Case 6 restart service `agent-api` trong Compose project `vin-day28`. Chạy trên stack lab đã seed. Nếu dùng file Compose riêng, truyền `--compose-file đường/dẫn/tới/file.yaml`. Khi chạy cả bộ, trình chạy kiểm thêm trace Langfuse và quét log agent-api theo bí mật có trong môi trường hoặc token đã nhận. Lưu đầu ra từng lần chạy. Mỗi lần in mã chạy, thời điểm và số case đạt.

Xem [hợp đồng dữ liệu Người 1](../docs/PERSON1-DATA.md) và [mô tả 10 case](ACCEPTANCE.md).
