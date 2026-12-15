"""research-agent: phục vụ research.py qua giao thức A2A."""
import asyncio
import contextlib
import hmac
import logging
import os

from a2a.helpers import new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandlerV2
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
    StringList,
)
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from research import MAX_QUESTION, ResearchError, Researcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("day28.research")

TOKEN = os.environ["A2A_TOKEN"]
TASK_TIMEOUT_SECONDS = 90
TASKS = Counter("day28_a2a_tasks_total", "Tác vụ A2A theo kết quả", ["outcome"])
SECONDS = Histogram("day28_a2a_task_seconds", "Thời gian xử lý tác vụ A2A", buckets=(1, 2, 5, 10, 20, 40, 60, 90))
for outcome in ("completed", "failed", "canceled"):
    TASKS.labels(outcome)  # có sẵn chuỗi bằng 0 để dashboard không trống

researcher = Researcher()


class ResearchExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)

        def say(text: str):
            return updater.new_agent_message([new_text_part(text)])

        with SECONDS.time():
            try:
                async with asyncio.timeout(TASK_TIMEOUT_SECONDS):
                    question = context.get_user_input().strip()
                    if not 2 <= len(question) <= MAX_QUESTION:
                        raise ResearchError(f"Câu hỏi phải dài từ 2 đến {MAX_QUESTION} ký tự.")
                    await updater.start_work(say("Đang tìm tài liệu"))
                    documents = await researcher.search(question)
                    await updater.start_work(say(f"Tìm thấy {len(documents)} tài liệu, đang tổng hợp"))
                    answer, sources = await researcher.synthesize(question, documents)
                await updater.add_artifact([new_text_part(answer)], name="answer")
                await updater.add_artifact([new_data_part({"doc_ids": sources})], name="sources")
                await updater.complete()
                TASKS.labels("completed").inc()
            except asyncio.CancelledError:
                TASKS.labels("canceled").inc()
                raise
            except Exception as error:  # mọi lỗi phải kết thúc tác vụ, không để người gọi chờ mãi
                if isinstance(error, ResearchError):
                    cause = f" ({type(error.__cause__).__name__})" if error.__cause__ else ""
                    log.warning("tác vụ %s thất bại: %s%s", task.id, error, cause)
                    reason = str(error)
                elif isinstance(error, TimeoutError):
                    log.warning("tác vụ %s quá %s giây", task.id, TASK_TIMEOUT_SECONDS)
                    reason = "Tác vụ quá thời gian cho phép, vui lòng thử lại."
                else:
                    log.exception("tác vụ %s lỗi ngoài dự kiến", task.id)
                    reason = "Lỗi nội bộ khi xử lý câu hỏi."
                TASKS.labels("failed").inc()
                await updater.failed(say(reason))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def build_card(url: str) -> AgentCard:
    return AgentCard(
        name="research-agent",
        description="Nghiên cứu chính sách nội bộ và trả lời bằng tiếng Việt kèm mã tài liệu. Chỉ đọc.",
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0"),
            AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="0.3"),
        ],
        capabilities=AgentCapabilities(streaming=True),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain", "application/json"],
        security_schemes={
            "bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="bearer"))
        },
        security_requirements=[SecurityRequirement(schemes={"bearer": StringList()})],
        skills=[
            AgentSkill(
                id="policy-research",
                name="Nghiên cứu chính sách",
                description="Tìm trong tài liệu chính sách nội bộ và tổng hợp câu trả lời có trích nguồn.",
                tags=["policy", "research", "vi"],
                examples=["Trần hạn mức tín dụng theo phân khúc là bao nhiêu?"],
            )
        ],
    )


class RequireToken:
    """Mọi thứ ngoài các đường dẫn GET công khai đều cần bearer A2A_TOKEN."""

    PUBLIC = frozenset({"/health", "/metrics", "/.well-known/agent-card.json"})

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and not (scope["method"] in ("GET", "HEAD") and scope["path"] in self.PUBLIC):
            scheme, _, token = Request(scope).headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), TOKEN.encode()):
                response = JSONResponse({"error": "cần bearer A2A_TOKEN"}, 401, {"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def health(_: Request) -> Response:
    return JSONResponse({"status": "ok"})


async def metrics(_: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@contextlib.asynccontextmanager
async def lifespan(_: Starlette):
    yield
    await researcher.aclose()


card = build_card(os.environ["A2A_URL"])
handler = DefaultRequestHandlerV2(agent_executor=ResearchExecutor(), task_store=InMemoryTaskStore(), agent_card=card)
app = Starlette(
    routes=[
        Route("/health", health),
        Route("/metrics", metrics),
        *create_agent_card_routes(card),
        *create_jsonrpc_routes(handler, rpc_url="/", enable_v0_3_compat=True),
    ],
    lifespan=lifespan,
)
app.add_middleware(RequireToken)
