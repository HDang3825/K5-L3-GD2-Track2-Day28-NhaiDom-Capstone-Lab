"""mcp-data: đọc CRM, ERP, Gold và lineage. Chỉ đọc."""
import os
from typing import Annotated, Any, Literal

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from psycopg import sql
from pydantic import Field

from day28_mcp.runtime import build_app, database_pool, tool_call

AccountId = Annotated[str, Field(pattern=r"^C-\d+$", description="Mã khách hàng, dạng C-<số>")]
Limit = Annotated[int, Field(ge=1, le=100, description="Số dòng tối đa trả về")]

DATASETS: dict[str, dict[str, Any]] = {
    "crm.accounts": {
        "tool": "read_crm",
        "description": "Hồ sơ khách hàng hiện tại trong CRM.",
        "columns": {
            "id": "mã khách C-<số>",
            "display_name": "tên công ty",
            "region": "vùng",
            "segment": "phân khúc: sme, mid, enterprise",
            "status": "active, paused, pending",
            "credit_vnd": "hạn mức tín dụng hiện tại (VND)",
            "updated_at": "thời điểm cập nhật",
        },
    },
    "erp.orders": {
        "tool": "read_erp",
        "description": "Đơn hàng trong ERP.",
        "columns": {
            "id": "mã đơn O-<số>",
            "account_id": "mã khách",
            "amount_vnd": "giá trị đơn (VND)",
            "status": "draft, confirmed, paid",
            "updated_at": "thời điểm cập nhật",
        },
    },
    "erp.credit_requests": {
        "tool": "read_erp",
        "description": "Yêu cầu nâng hạn mức trong ERP.",
        "columns": {
            "id": "mã yêu cầu R-<số>",
            "account_id": "mã khách",
            "requested_vnd": "số tiền đề nghị (VND)",
            "reason": "lý do",
            "status": "submitted, approved, rejected",
            "updated_at": "thời điểm cập nhật",
        },
    },
    "gold.account_facts": {
        "tool": "query_gold",
        "description": "Số liệu tổng hợp theo khách từ lakehouse, có gold_version. Nguồn chuẩn cho doanh thu xác nhận.",
        "columns": {
            "id": "mã khách",
            "display_name, region, segment, status": "như crm.accounts, tại phiên bản Gold",
            "credit_vnd": "hạn mức tại phiên bản Gold",
            "confirmed_orders": "số đơn có trạng thái confirmed hoặc paid",
            "confirmed_total_vnd": "doanh thu xác nhận: tổng giá trị đơn confirmed và paid (VND)",
            "open_requests": "số yêu cầu hạn mức đang ở trạng thái submitted",
        },
    },
    "gold.region_summary": {
        "tool": "query_gold",
        "description": "Số liệu tổng hợp theo vùng từ lakehouse, có gold_version.",
        "columns": {"region": "vùng"},
    },
    "docs": {
        "tool": "search_documents",
        "description": "Tài liệu chính sách nội bộ, lọc theo vai trò người gọi.",
        "columns": {"doc_id": "mã tài liệu DOC-<NHÓM>-<số>", "title": "tiêu đề", "content": "nội dung"},
    },
}
ERP_STATUSES = {
    "orders": ("draft", "confirmed", "paid"),
    "credit_requests": ("submitted", "approved", "rejected"),
}

pool = database_pool()
pipeline = httpx.AsyncClient(
    base_url=os.environ["PIPELINE_URL"],
    headers={"Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"},
    timeout=10,
)
mcp = MCPServer("mcp-data")


async def select(table: tuple[str, str], columns: list[str], filters: dict[str, Any], limit: int) -> dict[str, Any]:
    """Đọc bảng với các điều kiện bằng. Giá trị luôn đi qua tham số, tên cột lấy từ mã nguồn."""
    active = {name: value for name, value in filters.items() if value is not None}
    where = sql.SQL("")
    if active:
        where = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(
            sql.SQL("{} = {}").format(sql.Identifier(name), sql.Placeholder()) for name in active
        )
    query = sql.SQL("SELECT {}, count(*) OVER () AS _total FROM {}{} ORDER BY updated_at DESC, id LIMIT {}").format(
        sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(*table), where, sql.Placeholder()
    )
    async with pool.connection() as connection:
        rows = await (await connection.execute(query, [*active.values(), limit])).fetchall()
    total = rows[0]["_total"] if rows else 0
    for row in rows:
        del row["_total"]
        row["updated_at"] = row["updated_at"].isoformat()
    return {"rows": rows, "returned": len(rows), "total_matching": total}


async def read_pipeline(path: str, **params: Any) -> Any:
    response = await pipeline.get(path, params=params)
    if response.status_code == 404:
        raise ToolError("NOT_FOUND: không có dữ liệu này trong phiên bản Gold đã công bố")
    response.raise_for_status()
    return response.json()


@mcp.tool()
async def describe_dataset(
    ctx: Context,
    name: Annotated[str | None, Field(description="Tên bộ dữ liệu, ví dụ crm.accounts. Bỏ trống để liệt kê tất cả")] = None,
) -> dict[str, Any]:
    """Mô tả các bộ dữ liệu hiện có: ý nghĩa, cột, và tool dùng để đọc.

    Dùng khi chưa chắc thông tin nằm ở đâu. Không trả dữ liệu khách hàng.
    Quyền: mọi vai trò.
    """
    async with tool_call(ctx, "describe_dataset"):
        if name is None:
            return {"datasets": [{"name": key, **value} for key, value in DATASETS.items()]}
        if name not in DATASETS:
            raise ToolError(f"NOT_FOUND: không có bộ dữ liệu này. Các tên hợp lệ: {', '.join(DATASETS)}")
        return {"datasets": [{"name": name, **DATASETS[name]}]}


@mcp.tool()
async def read_crm(
    ctx: Context,
    account_id: AccountId | None = None,
    region: Annotated[str | None, Field(description="Vùng, khớp chính xác")] = None,
    segment: Annotated[Literal["sme", "mid", "enterprise"] | None, Field(description="Phân khúc")] = None,
    limit: Limit = 20,
) -> dict[str, Any]:
    """Đọc hồ sơ khách hàng trong CRM: tên, vùng, phân khúc, trạng thái, hạn mức tín dụng hiện tại.

    Dùng khi hỏi thông tin hoặc hạn mức của một khách (truyền account_id), hoặc liệt kê khách theo
    vùng hay phân khúc. Doanh thu xác nhận thì dùng query_gold. rows rỗng nghĩa là không có khách khớp.
    total_matching là tổng số dòng khớp, có thể lớn hơn số dòng trả về.
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, "read_crm"):
        return await select(
            ("crm", "accounts"),
            list(DATASETS["crm.accounts"]["columns"]),
            {"id": account_id, "region": region, "segment": segment},
            limit,
        )


@mcp.tool()
async def read_erp(
    ctx: Context,
    kind: Annotated[
        Literal["orders", "credit_requests"], Field(description="orders: đơn hàng; credit_requests: yêu cầu hạn mức")
    ] = "orders",
    account_id: AccountId | None = None,
    status: Annotated[
        str | None,
        Field(description="orders: draft|confirmed|paid; credit_requests: submitted|approved|rejected"),
    ] = None,
    limit: Limit = 20,
) -> dict[str, Any]:
    """Đọc đơn hàng hoặc yêu cầu nâng hạn mức trong ERP.

    Dùng khi cần danh sách đơn hay yêu cầu cụ thể. Tổng doanh thu xác nhận thì dùng query_gold.
    Không dùng tool này để đoán một yêu cầu hạn mức đã được tạo chưa trước khi gửi lại: cứ gọi lại
    create_credit_request, tool đó an toàn khi lặp.
    Quyền: analyst, admin.
    """
    async with tool_call(ctx, "read_erp"):
        if status is not None and status not in ERP_STATUSES[kind]:
            raise ToolError(f"INVALID_ARGUMENT: status của {kind} phải là một trong {', '.join(ERP_STATUSES[kind])}")
        result = await select(
            ("erp", kind),
            list(DATASETS[f"erp.{kind}"]["columns"]),
            {"account_id": account_id, "status": status},
            limit,
        )
        return {"kind": kind, **result}


@mcp.tool()
async def query_gold(
    ctx: Context,
    view: Annotated[
        Literal["account_facts", "region_summary"],
        Field(description="account_facts: theo một khách (cần account_id); region_summary: theo vùng"),
    ] = "account_facts",
    account_id: AccountId | None = None,
) -> dict[str, Any]:
    """Đọc số liệu tổng hợp đã công bố trong lakehouse Gold, kèm gold_version.

    Nguồn chuẩn cho doanh thu xác nhận (confirmed_total_vnd), số đơn xác nhận và số yêu cầu đang mở
    của khách. Khi trả lời phải nêu gold_version. Hỏi dữ liệu lấy từ đâu thì gọi thêm get_lineage.
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, "query_gold"):
        if view == "account_facts":
            if account_id is None:
                raise ToolError("INVALID_ARGUMENT: view account_facts cần account_id")
            data = await read_pipeline(f"/facts/{account_id}")
        else:
            data = await read_pipeline("/gold/region_summary")
        # Phiên bản phải đi cùng số liệu trong một phản hồi. Đọc riêng /publication có thể lệch
        # nếu đúng lúc đó có bản mới được công bố.
        if not isinstance(data, dict) or data.get("gold_version") is None:
            raise ToolError("UNAVAILABLE: pipeline trả số liệu không kèm gold_version")
        return {"view": view, **data}


@mcp.tool()
async def get_lineage(ctx: Context, limit: Limit = 10) -> dict[str, Any]:
    """Đọc các sự kiện lineage gần nhất: bước pipeline nào đã chạy, kết quả, số dòng đầu ra.

    Dùng khi hỏi nguồn gốc, phiên bản hoặc độ mới của số liệu Gold.
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, "get_lineage"):
        publication = await read_pipeline("/publication")
        events = await read_pipeline("/lineage/events", limit=limit)
        return {"publication": publication, "events": events["events"] if isinstance(events, dict) else events}


app = build_app(mcp, pool, pipeline)
