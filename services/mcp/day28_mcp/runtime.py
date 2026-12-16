"""Phần chung của ba server: xác thực, metrics, vòng đời ứng dụng."""
import contextlib
import logging
import os
from collections.abc import AsyncIterator

import httpx
import psycopg
import psycopg_pool
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from day28_auth import Claims, Forbidden, Unauthorized, require_tool, verify_header

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("day28.mcp")

SERVER = os.environ["MCP_SERVER"]
CALLS = Counter("day28_mcp_tool_calls_total", "Lượt gọi tool", ["server", "tool", "outcome"])
DENIED = Counter("day28_mcp_tool_denied_total", "Lượt gọi tool bị từ chối vì thiếu quyền", ["tool", "role"])


@contextlib.asynccontextmanager
async def tool_call(ctx: Context, tool: str) -> AsyncIterator[Claims]:
    """Bao thân mỗi tool: kiểm JWT và vai trò, đếm metric, đổi lỗi hạ tầng thành thông báo rõ ràng.

    Token đọc từ header của request MCP, không bao giờ từ tham số tool. Lỗi ngoài dự kiến được SDK
    ghi log và chỉ trả thông báo chung, nên chi tiết nội bộ không lọt tới mô hình.
    """
    outcome = "error"
    try:
        claims = verify_header((ctx.headers or {}).get("authorization"))
        try:
            require_tool(claims, tool)
        except Forbidden:
            DENIED.labels(tool, claims.role).inc()
            raise
        yield claims
        outcome = "ok"
    except Unauthorized as error:
        outcome = "unauthorized"
        raise ToolError(f"UNAUTHORIZED: {error}") from None
    except Forbidden as error:
        outcome = "denied"
        raise ToolError(f"FORBIDDEN: {error}") from None
    except ToolError:
        outcome = "rejected"
        raise
    except (httpx.HTTPError, psycopg.OperationalError, psycopg_pool.PoolTimeout) as error:
        log.error("tool %s: hệ thống phía sau lỗi: %s", tool, type(error).__name__)
        raise ToolError("UNAVAILABLE: hệ thống phía sau tạm thời không phản hồi, thử lại sau") from None
    finally:
        CALLS.labels(SERVER, tool, outcome).inc()


def build_app(mcp: MCPServer, *resources: contextlib.AbstractAsyncContextManager) -> Starlette:
    """Ghép endpoint /mcp với /health và /metrics. `resources` được mở cùng vòng đời ứng dụng."""
    inner = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[f"mcp-{SERVER}:8000", "127.0.0.1:*", "localhost:*"]
        ),
    )

    async def guarded(scope, receive, send):
        # Chặn ngay ở tầng HTTP để cả initialize và tools/list cũng cần token hợp lệ.
        if scope["type"] == "http":
            try:
                verify_header(Request(scope).headers.get("authorization"))
            except (Unauthorized, Forbidden) as error:
                status = 401 if isinstance(error, Unauthorized) else 403
                headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
                await JSONResponse({"error": str(error)}, status, headers)(scope, receive, send)
                return
        await inner(scope, receive, send)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for resource in resources:
                await stack.enter_async_context(resource)
            await stack.enter_async_context(inner.router.lifespan_context(inner))
            yield

    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def metrics(_: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return Starlette(
        routes=[Route("/health", health), Route("/metrics", metrics), Mount("/", guarded)], lifespan=lifespan
    )


def database_pool() -> psycopg_pool.AsyncConnectionPool:
    return psycopg_pool.AsyncConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=1,
        max_size=5,
        timeout=5,
        open=False,
        check=psycopg_pool.AsyncConnectionPool.check_connection,
        kwargs={"row_factory": psycopg.rows.dict_row, "connect_timeout": 5},
    )
