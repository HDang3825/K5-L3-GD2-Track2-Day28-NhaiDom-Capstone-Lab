# Capstone Day 28 · Trợ lý dữ liệu nội bộ (repo học viên)

Nhóm 3–6 người dựng lại **toàn bộ** một nền tảng "trợ lý dữ liệu nội bộ" chạy bằng Docker Compose trên laptop, rồi nộp **link repo công khai** lên LMS.

## Chạy hệ thống

Cần Docker, `git`, `make`, `curl` và Python 3.11 trở lên để chạy bộ nghiệm thu. Trên Windows chạy từ Git Bash. Docker cần 6 CPU. Cấp 12 GiB RAM nếu máy có thể để có dư địa cho các lượt chạy đồng thời. Compose giới hạn bộ nhớ từng service và `make up` đặt `COMPOSE_PARALLEL_LIMIT=3` theo mặc định để giảm đỉnh RAM khi khởi động. Với máy dành khoảng 8 GiB RAM cho Docker, có thể chạy `COMPOSE_PARALLEL_LIMIT=2 make up`.

```bash
git clone <link repo> && cd <thư mục repo>
printf 'LLM_API_KEY=<key của bạn>\nLLM_MODEL=gemini/gemini-3.8-flash\n' > .llm.env
chmod 600 .llm.env
make up        # sinh .env, tải mô hình embedding, build và chờ sẵn sàng
make verify    # kiểm từng nhóm, có gọi mô hình thật vài lượt ngắn
python -m pip install -r tests/requirements-acceptance.txt
make test      # 10 case Agent API, có restart agent-api ở case bộ nhớ
```

`LLM_MODEL` theo dạng `<nhà cung cấp>/<model>` của LiteLLM, ví dụ `openrouter/...`, `openai/...`, `anthropic/...`.
Lần đầu phải kéo nhiều GB image. `make stop` dừng và giữ dữ liệu, `make status` xem trạng thái. Gọi lại `make up` là an toàn.

Máy ít RAM có thể thử Agent API bằng Python và SQLite theo [hướng dẫn local mock](local_mock/README.md). Compose cũng hỗ trợ các nhóm `gateway`, `data`, `agents` và `observability`. Postgres, MinIO và Qdrant thuộc nhóm core.

Trên máy x86-64 có AVX2 với khoảng 8 GiB RAM cấp cho Docker, chạy `LAPTOP=1 COMPOSE_PARALLEL_LIMIT=2 make up`. Chế độ này giữ nguyên các service và dùng MiniLM đa ngôn ngữ lượng tử hóa qua ONNX Runtime cho alias `embed`. Sau khi có Gold và tài liệu, chạy `LAPTOP=1 make test` theo [hướng dẫn nghiệm thu](tests/AGENT-ACCEPTANCE.md).

| Cổng (127.0.0.1) | Service | Đăng nhập (mật khẩu trong `.env`) |
|---|---|---|
| 28101 | agent-api | `analyst`, `viewer` |
| 28102 | Airflow | `admin` / `AIRFLOW_ADMIN_PASSWORD` |
| 28103, 28104 | MinIO API, giao diện | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| 28105 | Grafana | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| 28106 | Prometheus | |
| 28107 | Qdrant | header `api-key` |
| 28108 | LiteLLM | `LITELLM_MASTER_KEY` |
| 28109 | Langfuse | `admin@day28.local` / `LANGFUSE_ADMIN_PASSWORD` |
| 28111 | research-agent (A2A) | bearer `A2A_TOKEN` |
| 28112, 28113, 28114 | mcp-data, mcp-knowledge, mcp-actions | JWT |
| 28115 | Kafka Connect | |
| 28116 | pipeline | bearer `PIPELINE_TOKEN` |

Thành viên và vai trò: [TEAM.md](TEAM.md). Bàn giao giữa các phần: [docs/PERSON1-DATA.md](docs/PERSON1-DATA.md), [docs/TOOLS-CONTRACT.md](docs/TOOLS-CONTRACT.md).

## Bài toán

Một nhà phân phối thiết bị văn phòng cần trợ lý trả lời bằng tiếng Việt về khách hàng, đơn hàng, hạn mức tín dụng và chính sách nội bộ; được phép đề xuất **nâng hạn mức** nhưng chỉ ghi vào ERP sau khi người có quyền duyệt. Mọi câu trả lời phải đi qua dữ liệu thật của hệ thống (CRM/ERP -> CDC -> lakehouse Gold), có phân quyền, có vết (trace) và đo được (metrics).

## Hệ thống cần dựng (22 container, ~9 GiB RAM đo thực tế)

```
Postgres(CRM,ERP) --Debezium--> Kafka --> Bronze -> Silver -> [contract] -> Gold -> publish   (Delta trên MinIO, Airflow điều phối)
Tài liệu chính sách --> embed (LiteLLM -> vLLM embedding) --> Qdrant (lọc theo vai trò)
Agent API (FastAPI + LangChain/LangGraph, nhớ hội thoại trong Postgres, duyệt người trước khi ghi)
   -> LiteLLM gateway (alias `llm` -> nhà cung cấp mô hình của nhóm: OpenRouter, OpenAI, Anthropic...) -> 3 MCP server (data / knowledge / actions) -> Postgres, Gold, Qdrant
   -> sandbox-runner (chạy Python lạ, không mạng) ; research-agent (A2A)
Prometheus + Grafana (SLO) ; Langfuse (+ClickHouse, Redis) trace
```

![Tổng quan kiến trúc](assets/diagrams/overview.png)

## Đọc theo thứ tự

1. [guides/00-SETUP-LAPTOP.md](guides/00-SETUP-LAPTOP.md) : máy, Docker, API key mô hình của nhóm, chia vai
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md) : kiến trúc, danh sách service, cổng, phiên bản
3. [docs/DATA-SPEC.md](docs/DATA-SPEC.md), [docs/API-SPEC.md](docs/API-SPEC.md) : dữ liệu và hợp đồng API
4. [guides/PHASES.md](guides/PHASES.md) : 7 chặng với checkpoint tự kiểm
5. [pseudocode/](pseudocode/) : thuật toán từng thành phần (không phải code để chép)
6. [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md) : 10 case chấp nhận + cách giảng viên chấm
7. [RUBRIC.md](RUBRIC.md), [SUBMISSION.md](SUBMISSION.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Quy trình làm việc

Một người tạo repo công khai của nhóm từ repo này (Use this template / fork), mời các bạn còn lại. Mỗi vai một nhánh, hợp nhất bằng Pull Request có review chéo (lịch sử commit là bằng chứng đóng góp). Điền [TEAM.md](TEAM.md). Không commit bí mật (`.env`, khóa mô hình): repo công khai, lộ khóa là bị trừ điểm nặng và khóa bị thu hồi.
