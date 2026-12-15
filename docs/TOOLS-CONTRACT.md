# Hợp đồng JWT, tool MCP và A2A

Dành cho người viết agent-api (mục 1–4 và 6) và pipeline (mục 5). Mã nguồn: [services/common/day28_auth.py](../services/common/day28_auth.py), [services/mcp/](../services/mcp/), [services/research-agent/](../services/research-agent/).

## 1. JWT

Dùng chung module `day28_auth`, không viết lại:

```python
from day28_auth import issue, verify_header, require_tool, Unauthorized, Forbidden

token = issue(sub="analyst", role="analyst", ttl=3600)
claims = verify_header(request.headers.get("authorization"))  # Unauthorized -> 401
require_tool(claims, "read_erp")                              # Forbidden -> 403
```

Dockerfile đặt build context là `./services` để `COPY common/day28_auth.py .`. Service cần biến `JWT_SECRET`.
`TOOL_ROLES` trong module là ma trận quyền duy nhất, gồm cả `run_python` và `ask_research_agent`.

## 2. Gọi tool qua LiteLLM

Endpoint `http://litellm:4000/mcp` (streamable HTTP). Mỗi request cần hai loại khóa:

| Header | Giá trị |
|---|---|
| `Authorization` | `Bearer <AGENT_LITELLM_KEY>` |
| `x-mcp-mcp_data-authorization` | `Bearer <JWT người dùng>` |
| `x-mcp-mcp_knowledge-authorization` | `Bearer <JWT người dùng>` |
| `x-mcp-mcp_actions-authorization` | `Bearer <JWT người dùng>` |

- Tên tool có tiền tố server: `mcp_data-read_crm`. Bỏ phần tới dấu `-` đầu tiên để có tên ngắn cho `tool_calls`.
- `tools/list` trả đủ 8 tool cho mọi vai trò. agent-api tự thay tool bị cấm bằng bản từ chối theo `TOOL_ROLES`.
- Thiếu JWT người dùng thì MCP server chặn, kể cả khi key LiteLLM đúng.

## 3. Tool

| Tool | Tham số (* bắt buộc) | Kết quả (`structuredContent`) |
|---|---|---|
| `mcp_data-describe_dataset` | `name` | `{datasets: [{name, tool, description, columns}]}` |
| `mcp_data-read_crm` | `account_id`, `region`, `segment`, `limit` 1–100 (mặc định 20) | `{rows, returned, total_matching}` |
| `mcp_data-read_erp` | `kind` = `orders` (mặc định) hoặc `credit_requests`, `account_id`, `status`, `limit` | `{kind, rows, returned, total_matching}` |
| `mcp_data-query_gold` | `view` = `account_facts` (mặc định, cần `account_id`) hoặc `region_summary` | `{view, gold_version, ...}` |
| `mcp_data-get_lineage` | `limit` 1–100 (mặc định 10) | `{publication, events}` |
| `mcp_knowledge-search_documents` | `query`*, `top_k` 1–10 (mặc định 4), `category` | `{notice, documents: [{doc_id, title, category, min_role, content, score}]}` |
| `mcp_knowledge-get_document` | `doc_id`* | `{notice, document}` |
| `mcp_actions-create_credit_request` | `account_id`*, `requested_vnd`* (1 đến 5.000.000.000), `reason`* (3–500 ký tự), `idempotency_key`* (8–80 ký tự) | `{request_id, status, created, idempotent_replay}` |

Mẫu tạo yêu cầu, lần đầu rồi gửi lại cùng khóa:

```json
{"request_id": "R-219611015496399", "status": "submitted", "created": true,  "idempotent_replay": false}
{"request_id": "R-219611015496399", "status": "submitted", "created": false, "idempotent_replay": true}
```

`idempotency_key` phải suy ra từ ý định (thread, khách, số tiền, lý do), không tạo mới mỗi lần gọi. Cùng khóa nhưng khác nội dung sẽ bị `CONFLICT`.

## 4. Lỗi

Lỗi nghiệp vụ là kết quả bình thường có `isError: true`, HTTP vẫn 200. Văn bản có tiền tố do SDK thêm:

```
Error executing tool read_erp: FORBIDDEN: vai trò viewer không được dùng read_erp
```

| Mã | Nghĩa |
|---|---|
| `FORBIDDEN` | thiếu quyền; `/tools/call` đổi thành HTTP 403 |
| `NOT_FOUND` | không có khách, tài liệu hoặc số liệu; tài liệu bị cấm cũng trả mã này |
| `INVALID_ARGUMENT` | giá trị không hợp lệ |
| `CONFLICT` | `idempotency_key` đã dùng cho nội dung khác |
| `UNAVAILABLE` | hệ thống phía sau lỗi; báo thật cho người dùng, không đoán số liệu |
| `... validation error ...` | sai kiểu, khoảng hoặc định dạng tham số |

JWT sai hoặc thiếu khi gọi thẳng MCP server trả HTTP 401; vai trò lạ trả 403.

## 5. mcp-data và mcp-knowledge cần gì từ pipeline

Đã ghép với `pipeline/api.py`. Nếu sửa pipeline thì giữ nguyên các điểm sau:

- `GET /facts/{account_id}` trả object phẳng có `id`, `credit_vnd`, `confirmed_orders`, `confirmed_total_vnd`, `open_requests` và `gold_version`; 404 nếu không có khách.
- `GET /gold/region_summary` trả `{gold_version, rows}`; `GET /lineage/events?limit=` trả `{events}`, mới nhất trước.
- `gold_version` nằm cùng phản hồi với số liệu, nếu thiếu `query_gold` sẽ báo `UNAVAILABLE`.
- Collection Qdrant `docs`: 384 chiều, cosine, mỗi tài liệu đúng một point, payload có `doc_id`, `title`, `category`, `min_role`, `content`.

Máy không đủ RAM chạy nhóm `data` thì dùng bản giả lập: `PROFILES=gateway,agents,stub make up`. Số liệu của nó là giả.

## 6. research-agent (A2A)

Dùng cho tool `ask_research_agent`. Địa chỉ `http://research-agent:8000/`, giao thức A2A 1.0 (cũng nhận 0.3).
Agent card ở `GET /.well-known/agent-card.json` không cần token; mọi POST cần `A2A_TOKEN`.

```http
POST / HTTP/1.1
Authorization: Bearer <A2A_TOKEN>
A2A-Version: 1.0
Content-Type: application/json

{"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {
  "messageId": "<uuid>", "role": "ROLE_USER",
  "parts": [{"text": "Trần hạn mức tín dụng theo từng phân khúc là bao nhiêu?"}]}}}
```

Thiếu header `A2A-Version` thì request được hiểu là bản 0.3. Phản hồi, rút gọn (nội dung tài liệu là dữ liệu kiểm thử):

```json
{"result": {"task": {
  "status": {"state": "TASK_STATE_COMPLETED"},
  "artifacts": [
    {"name": "answer",  "parts": [{"text": "Khách sme tối đa 410 triệu đồng... [DOC-KIEMTHU-01]"}]},
    {"name": "sources", "parts": [{"data": {"doc_ids": ["DOC-KIEMTHU-01"]}}]}]}}}
```

- Khi lỗi, `state` là `TASK_STATE_FAILED` và lý do nằm ở `status.message.parts[0].text`. HTTP vẫn 200, nên phải đọc `state`.
- Đã đo 19 giây cho một câu hỏi trên laptop yếu; tác vụ tự kết thúc sau 90 giây. Đặt timeout phía gọi ít nhất 100 giây.
- `sources` chỉ gồm mã vừa được trích trong câu trả lời vừa có trong kết quả tìm. Danh sách rỗng nghĩa là không có nguồn.
- Agent đọc tài liệu ở mức analyst và không thấy tài liệu `min_role=admin`, kể cả khi admin hỏi.
- Agent chỉ đọc. Nó không có quyền gọi `create_credit_request`.

## 7. Chỗ ghép agent-api, sandbox-runner và dashboard

Compose đã khai báo sẵn hai service; `make up` bỏ qua kèm cảnh báo cho tới khi có Dockerfile:

| Service | Dockerfile (build context `./services`) | Ràng buộc |
|---|---|---|
| agent-api | `services/agent-api/Dockerfile` | nghe cổng 8000, có `/health` và `/metrics` |
| sandbox-runner | `services/sandbox-runner/Dockerfile` | như trên; được mount `docker.sock` nên phải chạy bằng root |

- Image cần có `python` cho healthcheck. Hệ thống file gốc chỉ đọc, chỉ ghi được vào `/tmp`, mọi capability bị bỏ.
- Biến môi trường của từng service xem trong [compose.yaml](../compose.yaml). Thêm biến mới thì sửa ở đó và thêm tên vào `.env.example`.
- Prometheus đã scrape đủ 10 target, `/metrics` của hai service này không cần token.
- SLO và alert đặt trong `infra/prometheus/rules/*.yaml`, dashboard JSON đặt trong `infra/grafana/dashboards/`. Datasource có uid `prometheus`.
- LiteLLM đã gửi trace sang Langfuse. agent-api dùng `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`.
