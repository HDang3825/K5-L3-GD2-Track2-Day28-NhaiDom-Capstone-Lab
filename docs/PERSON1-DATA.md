# Bàn giao dữ liệu · nhánh luutuan

## Ghép vào Compose

Người 2 tạo database `capstone` với `wal_level=logical`, ba role đăng nhập `cdc` (REPLICATION), `ingest`, `agent_app`, bucket S3 `lake`, Kafka, Kafka Connect và Qdrant. Chạy `pipeline/schema.sql` bằng chủ database trước khi seed. Script cấp quyền trên các bảng và tạo publication. Để consumer đọc được toàn bộ lịch sử kể từ snapshot, giữ các topic nguồn với retention đủ dài, một partition mỗi topic, không đổi số partition khi đang chạy.

Từ gốc repo, cài `python -m pip install -r pipeline/requirements.txt`. Đặt `SEED_DSN` bằng DSN của tài khoản nạp dữ liệu trong môi trường shell rồi chạy:

```sh
python -m pipeline.seed --seed 28 --out .work/seed --load
python -m pipeline.register_cdc
```

Seed tạo JSON UTF-8 có checksum và nạp ba bảng trong một transaction. Chạy lại cùng seed giữ các sửa đổi vận hành. Muốn thử seed khác, dùng database và lake riêng. Script đăng ký connector dùng `CONNECT_URL` (nội bộ mặc định `http://connect:8083`), `PGHOST`, `PGPORT`, `CDC_PASSWORD`. Connect cần tới được địa chỉ Postgres trong cấu hình.

Build service `pipeline` từ context gốc với `dockerfile: pipeline/Dockerfile`, publish `127.0.0.1:28116:8000`, một replica, giới hạn 2 GiB. Mount thư mục chứa JSON seed (chỉ đọc) và trỏ `DOCUMENTS_PATH` vào file `documents.json`. Biến runtime:

| Biến | Giá trị / bên cung cấp |
|---|---|
| PIPELINE_TOKEN | Bearer dùng chung với DAG, MCP-data và Prometheus |
| INGEST_DSN | DSN PostgreSQL của role ingest, database capstone |
| AWS_ENDPOINT_URL, AWS_DEFAULT_REGION, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY | Endpoint nội bộ MinIO, vùng và credential có quyền đọc/ghi bucket lake |
| LAKE_BUCKET | Mặc định lake |
| KAFKA_BOOTSTRAP_SERVERS | Mặc định kafka:9092 |
| QDRANT_URL, QDRANT_API_KEY | Mặc định http://qdrant:6333 và key của collection |
| LITELLM_URL, LITELLM_EMBED_KEY | Base URL gateway, mặc định http://litellm:4000, virtual key cho alias embed |

Mount `dags/day28_data.py` vào thư mục DAG của Airflow 2.11.1. Scheduler/worker nhận `PIPELINE_TOKEN` và `PIPELINE_URL=http://pipeline:8000`. Bật hai DAG `day28_cdc` và `day28_documents`. Nếu Bronze đã lưu dữ liệu nhưng bước sau chưa hoàn tất, lượt sau tiếp tục xử lý. Bản ghi sai envelope nằm trong `quarantine/kafka/`. Sai contract trả 422 và có báo cáo tại `quarantine/contracts/`.

## Định nghĩa dùng chung với MCP và agent

`confirmed_orders` đếm đơn có status thuộc **confirmed, paid**. `confirmed_total_vnd` cộng amount_vnd của cùng tập đơn. `open_requests` đếm yêu cầu submitted. Các tổng bằng 0 cho khách chưa có đơn hoặc yêu cầu. Bảng serving có cùng cột với Gold account_facts và thêm gold_version. Region summary cộng các chỉ tiêu theo vùng.

MCP-data truyền bearer của pipeline, đọc `GET /publication` lấy gold_version và published_at, `GET /facts/{account_id}` trả một record (404 nếu thiếu), `GET /gold/region_summary` trả rows và gold_version. `GET /tables` trả map tên bảng sang version và rows. `GET /lineage/events?limit=20` trả events mới nhất trước. Tất cả API đọc Gold dùng đúng phiên bản trong manifest. Khi chạy publish, transaction Postgres hoàn tất trước khi đổi manifest trên S3. Hai hệ lưu trữ có thể lệch phiên bản trong khoảng này nếu service dừng. Retry publish đồng bộ lại hai bên.

MCP-knowledge dùng collection `docs`, vector cosine 384 chiều, payload gồm `doc_id, id, title, content, category, min_role`. Đưa điều kiện min_role và category vào filter Qdrant. Prometheus scrape `/metrics` với bearer. Bộ đếm bước dùng outcome `ok` và `error`; heartbeat dùng bước bronze.

## Kiểm tra thành phần

Trên **database thử nghiệm trống** đã chạy schema, đặt SEED_DSN và INGEST_DSN rồi chạy `python -m tests.person1_data`. Bài thử ghi dữ liệu vào database này. Nó dùng Delta trên đĩa tạm và sự kiện CDC dựng từ seed để kiểm tra Silver, contract, Gold, serving, xóa và chạy lại. Kết quả thực tế ở `evidence/person1-component.txt`. Kiểm tra tích hợp CDC cần sự kiện từ Kafka và trạng thái connector; kiểm tra tìm kiếm ngữ nghĩa cần gateway embedding thật.

## Chạy lại checkpoint tích hợp

Trên stack thử nghiệm đã seed, tạm dừng hai DAG để bài kiểm tra chủ động điều khiển các bước. Bắt đầu với bucket lake trống và connector vừa snapshot bộ seed. Ngoài các biến của pipeline, shell chạy bài thử cần CONNECT_URL, PIPELINE_URL, PIPELINE_TOKEN và SEED_DSN có quyền thêm, sửa, xóa khách thử nghiệm.

- `python -m tests.person1_live` kiểm tra trạng thái connector, đối chiếu snapshot với Postgres, replay Bronze, thêm và sửa một khách thử, vi phạm trần, sửa lại và xóa. Bài thử đối chiếu dữ liệu công bố, phiên bản Gold, serving và sự kiện lineage.
- `python -m tests.person1_documents` nạp bộ tài liệu, kiểm tra replay, gọi alias embed với câu hỏi tiếng Việt rồi truy vấn Qdrant có filter viewer. Biến của shell gồm PIPELINE_URL, PIPELINE_TOKEN, LITELLM_URL, LITELLM_EMBED_KEY, QDRANT_URL và QDRANT_API_KEY.

Bài thử CDC trong `evidence/cp2-cp3-cdc.txt` dùng PostgreSQL 16, Kafka 3.9.1, Debezium 3.2.0.Final và Delta trên SeaweedFS 3.85 qua API S3. Các bước pipeline được gọi qua HTTP. Khi ghép với Compose của nhóm, dùng MinIO và chạy lại trên máy tích hợp.

`evidence/cp3-documents.txt` ghi kết quả truy vấn Qdrant 1.20.3 sau khi lập chỉ mục 56 tài liệu qua LiteLLM. Máy thử chạy paraphrase-multilingual-MiniLM-L12-v2 bằng ONNX Runtime trên CPU, sau một endpoint embeddings tương thích OpenAI. Compose của nhóm dùng vLLM cho endpoint này.

`evidence/cp3-airflow.txt` ghi kết quả DagBag và DAG.test trên Airflow 2.11.1 trong WSL với SQLite tạm. Endpoint HTTP mô phỏng các phản hồi thành công, hết dữ liệu mới và lỗi 422 để kiểm tra trạng thái từng task. Bài thử CDC ở trên dùng API pipeline và dữ liệu Kafka thật.

