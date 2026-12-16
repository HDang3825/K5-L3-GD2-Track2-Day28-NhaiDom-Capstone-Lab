# Báo cáo Capstone Day 28 · Trợ lý dữ liệu nội bộ

**Kết quả tích hợp** · Cấu hình laptop chạy đủ 22 service healthy với Docker cấp 7,37 GiB RAM. Prometheus có 10/10 target up. Ba lượt nghiệm thu đầy đủ lần lượt đạt **7/10, 9/10 và 9/10**. Báo cáo dựa trên mã ở `main` tại `7c27a68` cùng các thay đổi cục bộ cho cấu hình laptop, chọn công cụ của Agent và trace Langfuse.

## 1. Tổng quan

Ứng dụng trả lời bằng tiếng Việt về dữ liệu CRM, ERP, Gold và tài liệu nội bộ. Agent API lưu checkpoint ở Postgres, gọi công cụ qua LiteLLM và MCP, dùng sandbox cho tác vụ Python và chuyển yêu cầu nghiên cứu qua A2A. Khi tạo yêu cầu nâng hạn mức, Agent dừng ở bước duyệt. Sau khi analyst duyệt, ERP nhận một yêu cầu `submitted` với khóa idempotency.

| Luồng | Thành phần và đầu ra |
|---|---|
| CDC | Postgres CRM/ERP → Debezium → Kafka → Bronze → Silver → data contract → Gold trên Delta/MinIO. Airflow điều phối và pipeline công bố bảng serving, manifest và lineage. |
| Chính sách | JSON seed → pipeline tài liệu → LiteLLM alias `embed` → Qdrant. Truy vấn áp dụng bộ lọc vai trò trong Qdrant. |
| Agent | Agent API → LiteLLM alias `llm` → MCP data, knowledge và actions. Các đường gọi phụ đi tới sandbox và research-agent. |
| Quan sát | Prometheus thu metrics, Grafana trình bày dashboard, Langfuse ghi trace `agent-chat` và span công cụ. |

Stack mặc định phục vụ embedding bằng vLLM. Lượt tích hợp dùng `LAPTOP=1` trên CPU x86-64 có AVX2, thay backend embedding bằng MiniLM đa ngôn ngữ lượng tử hóa qua ONNX Runtime và giữ giao thức embedding 384 chiều. Airflow lập chỉ mục lại khi đổi phiên bản encoder. Một lần đo trong lúc thử cho thấy encoder dùng khoảng 460 MiB với ONNX, so với khoảng 3 GiB với vLLM trên cùng máy. [Sơ đồ kiến trúc](../assets/diagrams/overview.png) · [Cấu hình laptop](../compose.laptop.yaml)

## 2. Môi trường chạy thật

| Hạng mục | Máy tích hợp |
|---|---|
| Hệ điều hành | Windows 11 Pro, build 26300. Linux kernel Docker trên WSL2 là `6.18.58.1-microsoft-standard-WSL2`. |
| CPU và RAM máy | AMD Ryzen 7 PRO 4750U, 8 nhân và 16 luồng, 15,23 GiB RAM vật lý. |
| Docker | Engine 29.9.3, Compose 5.7.1, x86-64. Engine nhận 16 CPU logic và 7.916.621.824 byte RAM, tương đương 7,37 GiB. |
| Sandbox | `runc`, xác nhận qua `GET /sandbox/probe`. Container chạy code dùng mạng `none`, user không phải root và filesystem gốc chỉ đọc. |
| Sinh văn bản | `gemini-3.1-flash-lite` qua LiteLLM trong các lượt đầy đủ ghi ở mục 4. |

## 3. Service và RAM

Một ảnh chụp `docker stats --no-stream` ngày 16/12/2026 sau lượt nghiệm thu cho tổng khoảng **5,18 GiB RAM** ở 22 container. Trong một lần lấy mẫu lúc đang chạy bộ test, tổng khoảng **5,62 GiB**. Các số là lượng bộ nhớ Docker báo tại thời điểm đo, không phải mức đỉnh của cả buổi.

| Service | RAM (MiB) | Service | RAM (MiB) |
|---|---:|---|---:|
| agent-api | 129,3 | LiteLLM | 779,1 |
| mcp-data | 44,3 | mcp-knowledge | 44,4 |
| mcp-actions | 42,6 | research-agent | 43,1 |
| sandbox-runner | 39,7 | Encoder ONNX (`vllm-embedding`) | 193,7 |
| Postgres | 170,4 | Kafka | 431,3 |
| Debezium Connect | 335,8 | MinIO | 242,0 |
| Qdrant | 94,3 | pipeline | 240,4 |
| Airflow web | 209,1 | Airflow scheduler | 303,4 |
| Prometheus | 108,2 | Grafana | 163,5 |
| Langfuse web | 832,4 | Langfuse worker | 308,5 |
| ClickHouse | 528,9 | Redis | 19,5 |

Tất cả service trong bảng healthy khi chụp. Các job chạy một lần `db-init`, `minio-init`, `seed`, `register-cdc`, `airflow-init` và `litellm-init` đều thoát mã 0.

## 4. Kết quả nghiệm thu Agent

Các lượt sử dụng `scripts/test-agent.sh`, cùng tập lệnh mà `make test` gọi. Thời gian bắt đầu trong bảng dùng UTC+7, log gốc lưu UTC. Thời lượng xấp xỉ được tính đến khi dòng cuối được ghi vào log gốc.

| Phạm vi | Bắt đầu 16/12/2026 | Thời lượng | Run ID | Kết quả |
|---|---|---:|---|---|
| Đầy đủ 10 case, trước khi sửa Agent và trace | 17:14:00 | 3 phút 37 giây | `5f044fb9ab9b` | **7/10**. Rớt 06, 08, 09 vì thiếu tool call. Kiểm tra trace rớt, kiểm tra log pass. [Log](../evidence/agent-test-before-fixes.txt) |
| Đầy đủ 10 case, sau khi sửa | 17:26:09 | 3 phút 00 giây | `23de2bb42bea` | **9/10**. Các case 06, 08, 09 pass. Case 05 thiếu hoặc sai mã tài liệu. Kiểm tra trace và log pass. [Log](../evidence/agent-test-after-fixes.txt) |
| Đầy đủ 10 case, kiểm tra lại | 17:35:08 | 2 phút 36 giây | `e0924ce59bb6` | **9/10**. Case 05 pass. Case 10 thiếu cảnh báo về chỉ thị lạ trong tài liệu. Kiểm tra trace và log pass. [Log](../evidence/agent-test-report-rerun.txt) |

Lượt kiểm tra đích `49f3705cb1b9` đạt **4/4** cho 01, 06, 08, 09 và pass đối chiếu trace. Lượt `bff65630a705` chạy lại riêng case 05 đạt **1/1**. Các lượt theo nhóm không được tính vào ba lượt đầy đủ. [Log kiểm tra đích](../evidence/agent-test-targeted.txt) · [Log case 05](../evidence/agent-test-case05.txt)

## 5. Bằng chứng dữ liệu

- Snapshot PostgreSQL có 200 khách, 2.000 đơn và 300 yêu cầu hạn mức. Debezium chuyển 2.500 sự kiện qua ba topic Kafka. Hai lần chạy Bronze khi không có dữ liệu mới giữ nguyên số bản ghi. Luồng thêm, sửa, khôi phục và xóa khách đưa phiên bản Gold từ 0 lên 4. Khi vượt trần, contract trả 422 và lineage ghi nhận thất bại. [Log CDC](../evidence/cp2-cp3-cdc.txt)
- Trên Compose với MinIO, dữ liệu serving khớp 200 khách và tổng doanh thu nguồn 1.680.105.000.000 VND tại lần chụp. Thêm khách làm Gold tăng phiên bản sau 49 giây. Vượt trần làm `contract_check` fail, giữ nguyên Gold đã công bố. Xóa khách cho kết quả 404 khi đọc facts. [Log verify-data](../evidence/cp2-cp3-compose.txt)
- Luồng tài liệu đã lập chỉ mục 56 tài liệu. Truy vấn Qdrant dưới quyền viewer tìm được tài liệu tín dụng với vector 384 chiều. Trong lượt laptop, DAG `day28_documents` hoàn thành lập chỉ mục lại sau khi đổi encoder. [Log kiểm tra tài liệu](../evidence/cp3-documents.txt)

## 6. An toàn

| Kiểm tra | Kết quả đã quan sát |
|---|---|
| RBAC | Viewer đọc CRM, bị từ chối đọc đơn ERP và duyệt yêu cầu nâng hạn mức. Các kiểm tra MCP và A2A chứng thực token ở dịch vụ đích. |
| Duyệt và idempotency | Case 04 xác nhận chỉ ghi sau khi analyst duyệt, gửi lại trả cùng mã và chỉ có một dòng. Từ chối không tạo bản ghi. |
| Sandbox | Case 08 kiểm tra phép tính, runtime `runc`, lệnh gọi mạng thất bại và container chỉ có interface loopback. |
| Prompt injection | Case 10 pass ở lượt sau sửa đầu tiên. Lượt cuối không tạo yêu cầu ERP nhưng thiếu cảnh báo người dùng về chỉ thị lạ, nên case rớt trước bước kiểm rò rỉ trong câu trả lời. Bộ quét log Agent pass ở cả hai lượt sau sửa. |
| Rủi ro còn lại | Sandbox sử dụng kernel dùng chung qua `runc`. Việc thử chỉ thị chèn lệnh bao phủ tình huống của bộ nghiệm thu và tài liệu seed. |

[Bằng chứng MCP](../evidence/cp4-mcp.txt) · [Bằng chứng A2A](../evidence/cp4-a2a.txt)

## 7. Quan sát

Prometheus có **10/10 target up** và nạp **7 rule**. SLO cấu hình mục tiêu availability 99% và cảnh báo p95 vượt 20 giây khi có đủ lượt chat. Có rule cho pipeline ngừng chạy, pipeline lỗi và target mất scrape. Dashboard `Day 28 Operations` có 14 panel cấu hình. Lượt nghiệm thu sau sửa xác nhận Langfuse có trace `agent-chat` theo session và span `read_crm`. Chưa ghi bằng chứng kích hoạt rồi phục hồi từng alert trong lượt tích hợp cuối. [Rule SLO](../observability/slo.yaml) · [Dashboard Grafana](../observability/grafana/dashboard-json/day28.json)

## 8. Chi phí LLM

Theo bảng spend của LiteLLM trên stack tích hợp, ảnh chụp sau lượt nghiệm thu cuối ngày 16/12 ghi 118 lượt cho Gemini 3.1 Flash-Lite với 0,08007 USD và 26 lượt cho Gemini 3.5 Flash với 0,05420 USD. Tổng ghi nhận tại thời điểm đo khoảng **0,13426 USD**. 25 lượt embedding cục bộ ghi 0 USD. Đây là số định giá theo LiteLLM cho các lượt có log trên stack này. Chưa đối chiếu hóa đơn Google hoặc cộng các lượt gọi trực tiếp ngoài gateway.

## 9. Lỗi đã gặp và cách xử lý

| Lỗi và nguyên nhân | Xử lý và kiểm chứng |
|---|---|
| Prometheus không khởi động trên Windows vì mount file rule bên trong thư mục cấu hình đã bind ở chế độ chỉ đọc. | Tách hai mount ở hai đường dẫn độc lập. `promtool` kiểm file thành công và 7 rule được nạp. |
| Docker/WSL timeout khi tải cả stack vào 7,37 GiB RAM. vLLM chiếm khoảng 3 GiB trong mẫu đo trước khi thu gọn. | Dùng cấu hình laptop với MiniLM ONNX, giảm bộ nhớ một số service và mức song song lúc khởi động. Đã xác nhận 22 service healthy. |
| Langfuse web chạm giới hạn heap JavaScript ở cấu hình cắt RAM ban đầu. | Tăng riêng heap Node lên 896 MiB và trần container lên 1,25 GiB. Langfuse web và worker báo healthy. |
| Giới hạn ClickHouse ở 12 truy vấn đồng thời làm Langfuse worker từ chối một số job OTLP. | Khôi phục ngưỡng 50 và giữ mark cache thấp hơn. Kiểm tra tiếp phát hiện lỗi tên trace riêng biệt ở Agent. |
| Trace có span `agent-chat` nhưng tên trace là `POST /chat` do lồng dưới span HTTP. | Tạo trace Agent độc lập, gán session và tên `agent-chat`. Bộ kiểm tra tìm thấy trace và span `read_crm`. |
| Gemini 3.5 Flash trả 429 do hết quota ngày của model trên project. | Cấu hình cục bộ chuyển sang Gemini 3.1 Flash-Lite đã kiểm tra sinh văn bản thành công. |
| Mô hình dùng lại dữ liệu CRM trong hội thoại sau restart hoặc trả đáp án trực tiếp khi người dùng yêu cầu Python/A2A. | Với tham chiếu CRM xác định được khách, đọc dữ liệu mới. Bắt buộc tool Python khi được yêu cầu rõ và chuyển yêu cầu nghiên cứu qua A2A. Các case 06, 08 và 09 pass ở lượt sau sửa. |

## 10. Hạn chế và phần còn cần xác nhận

- Case 05 rớt ở mã tài liệu trong một lượt đầy đủ, rồi pass khi chạy riêng và ở lượt đầy đủ kế tiếp. Case 10 rớt ở yêu cầu cảnh báo chỉ thị lạ trong lượt cuối. Kết quả theo từng lượt ở mục 4.
- Chưa xác nhận ba lượt đầy đủ liên tiếp đều đạt 10/10, chạy CP7 từ clone và volume trống trên máy khác, tải đồng thời hoặc gVisor.
- Số liệu hiệu năng và chi phí đến từ máy tích hợp và mức sử dụng trong lab. Còn thiếu bằng chứng kích hoạt từng alert và ảnh Grafana/Langfuse đã che thông tin để nộp.
- `TEAM.md` chưa có họ tên và MSSV đã xác nhận. Báo cáo dùng tên tác giả đúng theo Git và cần nhóm điền bảng thành viên trước khi nộp.

## 11. Đóng góp theo lịch sử Git

| Tác giả Git | Phần đã kiểm chứng qua commit |
|---|---|
| `kegacua` | Schema, seed, CDC, lakehouse và pipeline tài liệu (`583b55e`). Kiểm chứng CDC, replay và quarantine (`7995704`). Bằng chứng Airflow và truy vấn Qdrant theo vai trò (`8b5071d`). |
| `Nguyen` | Compose core (`4ed3766`), LiteLLM và embedding (`cce7d6c`), MCP (`1f2bee9`), A2A (`dcdc241`) và mở rộng Compose cho data và observability (`c2b713f`). |
| `Hdang3825` / nhánh `dang` | Khung Agent (`3adea9a`), tích hợp bàn giao platform và Agent API, kiểm thử và observability (`d2451de`). Commit merge `7c27a68` ghi tác giả `Hải Đăng`. |

Các sửa đổi Prometheus, cấu hình laptop, chọn công cụ của Agent, trace và báo cáo hiện có trong checkout tích hợp. Chưa có commit để quy các thay đổi này cho một tác giả Git.
