import asyncio
import os
from contextlib import asynccontextmanager, contextmanager
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from services.common.day28_auth import Forbidden, Unauthorized
from langchain_core.messages import AIMessage, HumanMessage
from langfuse import Langfuse, propagate_attributes
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from opentelemetry.context import Context, attach, detach
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from .auth import AuthSettings
from .integrations import IntegrationError, ToolForbidden, ToolServices
from .policy import ALL_TOOLS, TOOL_ACCESS, ApprovalPrompt
from .workflow import TOOL_DENIED, TurnContext, build_workflow

CHAT_COUNT = Counter("day28_agent_chats_total", "Chat turns by outcome.", ["outcome"])
CHAT_SECONDS = Histogram(
    "day28_agent_chat_seconds", "Agent turn duration.", buckets=(1, 2.5, 5, 10, 15, 20, 30, 60, 120)
)
ThreadId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^:\s/]+$")]


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str
    role: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    thread_id: ThreadId | None = None


class ResumeRequest(BaseModel):
    thread_id: ThreadId
    approve: bool


class ChatResponse(BaseModel):
    thread_id: str
    status: Literal["done", "approval_required"]
    answer: str
    tool_calls: list[str]
    denied_tools: list[str]
    interrupt: ApprovalPrompt | None = None


class ToolRequest(BaseModel):
    tool: str
    args: dict


@asynccontextmanager
async def production_checkpoints():
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        yield None
        return

    async with AsyncPostgresSaver.from_conn_string(dsn) as checkpointer:
        await checkpointer.setup()
        yield checkpointer


def production_telemetry() -> Langfuse | None:
    trace_names = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST")
    public_key, secret_key, base_url = (os.environ.get(name) for name in trace_names)
    if not any((public_key, secret_key, base_url)):
        return None
    if not all((public_key, secret_key, base_url)):
        raise RuntimeError("Set LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_HOST together")
    return Langfuse(public_key=public_key, secret_key=secret_key, base_url=base_url)


@contextmanager
def agent_trace(telemetry: Langfuse | None, session_id: str, user_id: str):
    if telemetry is None:
        yield
        return
    # FastAPI can already have an HTTP span. Start a separate trace for the turn.
    token = attach(Context())
    try:
        with telemetry.start_as_current_observation(name="agent-chat", as_type="span"):
            with propagate_attributes(session_id=session_id, user_id=user_id, trace_name="agent-chat"):
                yield
    finally:
        detach(token)


def create_app(
    *,
    checkpoints=production_checkpoints,
    services=ToolServices,
    model=None,
    auth_settings: AuthSettings | None = None,
    telemetry_factory=production_telemetry,
) -> FastAPI:
    auth = auth_settings or AuthSettings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.workflow = None
        app.state.locks = [asyncio.Lock() for _ in range(64)]
        app.state.telemetry = telemetry_factory()
        try:
            async with checkpoints() as checkpointer:
                if checkpointer is not None:
                    app.state.workflow = build_workflow(checkpointer)
                yield
        finally:
            if app.state.telemetry is not None:
                app.state.telemetry.flush()

    app = FastAPI(title="Day 28 Agent API", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def authentication_required() -> HTTPException:
        return HTTPException(
            status_code=401, detail="Thông tin xác thực không hợp lệ",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def authenticated_user(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> tuple[dict, str]:
        if credentials is None:
            raise authentication_required()
        try:
            return auth.verify(credentials.credentials), credentials.credentials
        except Unauthorized:
            raise authentication_required() from None
        except Forbidden:
            raise HTTPException(status_code=403, detail="Vai trò không hợp lệ") from None

    User = Annotated[tuple[dict, str], Depends(authenticated_user)]

    def workflow():
        if app.state.workflow is None:
            raise HTTPException(status_code=503, detail="Thiếu cấu hình DATABASE_URL")
        return app.state.workflow

    def thread_config(claims: dict, thread_id: str) -> tuple[str, dict]:
        key = f"{claims['sub']}:{thread_id}"
        return key, {"configurable": {"thread_id": key}, "recursion_limit": 60}

    async def run_turn(
        thread_id: str, user: tuple[dict, str], body: ChatRequest | ResumeRequest
    ) -> ChatResponse:
        claims, token = user
        thread_key, config = thread_config(claims, thread_id)
        graph = workflow()
        lock = app.state.locks[hash(thread_key) % len(app.state.locks)]
        started = monotonic()
        outcome = "error"
        try:
            async with lock:
                snapshot = await graph.aget_state(config)
                pending_interrupts = [item for task in snapshot.tasks for item in task.interrupts]
                if isinstance(body, ResumeRequest):
                    if not snapshot.values:
                        raise HTTPException(status_code=404, detail="Không tìm thấy hội thoại")
                    if not pending_interrupts:
                        raise HTTPException(status_code=409, detail="Hội thoại chưa có yêu cầu chờ duyệt")
                    payload = Command(resume={"approved": body.approve})
                else:
                    if pending_interrupts:
                        raise HTTPException(status_code=409, detail="Hội thoại đang chờ duyệt")
                    payload = {
                        "messages": [HumanMessage(content=body.message)], "pending": [],
                        "tool_calls": [], "denied_tools": [], "retried_answer": False,
                    }

                telemetry = app.state.telemetry
                with agent_trace(telemetry, thread_key, claims["sub"]):
                    await graph.ainvoke(
                        payload, config=config,
                        context=TurnContext(services(token), claims["role"], thread_key, telemetry, model),
                    )
                snapshot = await graph.aget_state(config)

            pending_interrupts = [item for task in snapshot.tasks for item in task.interrupts]
            state = snapshot.values
            latest = state["messages"][-1]
            pending = ApprovalPrompt.model_validate(pending_interrupts[0].value) if pending_interrupts else None
            answer = pending.message if pending else latest.text if isinstance(latest, AIMessage) else ""
            if not answer.strip():
                answer = "Mô hình chưa trả được câu trả lời."
            else:
                outcome = "ok"
            return ChatResponse(
                thread_id=thread_id, status="approval_required" if pending else "done", answer=answer,
                tool_calls=state.get("tool_calls", []), denied_tools=state.get("denied_tools", []),
                interrupt=pending,
            )
        except IntegrationError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None
        except GraphRecursionError:
            raise HTTPException(status_code=502, detail="Agent đã đạt giới hạn số bước") from None
        finally:
            CHAT_COUNT.labels(outcome=outcome).inc()
            CHAT_SECONDS.observe(monotonic() - started)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/auth/login", response_model=LoginResponse)
    def login(body: LoginRequest, response: Response) -> LoginResponse:
        token = auth.login(body.username, body.password)
        if token is None:
            raise authentication_required()
        response.headers["Cache-Control"] = "no-store"
        return LoginResponse(access_token=token, token_type="bearer", role=body.username)

    @app.post("/chat", response_model=ChatResponse, response_model_exclude_none=True)
    async def chat(body: ChatRequest, user: User) -> ChatResponse:
        return await run_turn(body.thread_id or uuid4().hex, user, body)

    @app.post("/chat/resume", response_model=ChatResponse, response_model_exclude_none=True)
    async def resume(body: ResumeRequest, user: User) -> ChatResponse:
        if user[0]["role"] not in {"analyst", "admin"}:
            raise HTTPException(status_code=403, detail="Vai trò này không được duyệt")
        return await run_turn(body.thread_id, user, body)

    @app.get("/threads/{thread_id}")
    async def thread(thread_id: ThreadId, user: User) -> dict:
        _, config = thread_config(user[0], thread_id)
        snapshot = await workflow().aget_state(config)
        if not snapshot.values:
            raise HTTPException(status_code=404, detail="Không tìm thấy hội thoại")
        messages = snapshot.values["messages"]
        last = [{"type": message.type, "content": message.text} for message in messages
                if isinstance(message, (HumanMessage, AIMessage))]
        return {
            "thread_id": thread_id, "messages": len(messages),
            "checkpoint_id": snapshot.config["configurable"]["checkpoint_id"], "last": last[-10:],
        }

    @app.post("/tools/call")
    async def call_tool(body: ToolRequest, user: User) -> dict:
        role = user[0]["role"]
        if body.tool not in ALL_TOOLS:
            raise HTTPException(status_code=404, detail="Không tìm thấy công cụ")
        if body.tool not in TOOL_ACCESS[role] or body.tool == "create_credit_request":
            TOOL_DENIED.labels(tool=body.tool, role=role).inc()
            raise HTTPException(status_code=403, detail="Công cụ bị từ chối hoặc cần duyệt qua chat")
        try:
            result = await services(user[1]).call(body.tool, body.args)
        except ToolForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except IntegrationError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None
        return {"tool": body.tool, "result": result}

    @app.get("/sandbox/probe")
    async def sandbox_probe(user: User) -> dict:
        if "run_python" not in TOOL_ACCESS[user[0]["role"]]:
            raise HTTPException(status_code=403, detail="Vai trò này không được dùng sandbox")
        try:
            return await services(user[1]).sandbox("GET", "/probe")
        except IntegrationError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
