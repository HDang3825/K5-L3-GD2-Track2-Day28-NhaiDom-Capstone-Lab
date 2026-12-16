import hashlib
import json
import re
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, TypedDict
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from openai import OpenAIError
from prometheus_client import Counter
from pydantic import ValidationError

from .integrations import IntegrationError, ToolServices
from .policy import ApprovalPrompt, CreditRequest, SYSTEM_PROMPT, TOOL_ACCESS

TOOL_DENIED = Counter("day28_agent_tool_denied_total", "Denied tool calls.", ["tool", "role"])
TOOL_CALLS = Counter("day28_agent_tool_calls_total", "Tool calls.", ["tool", "outcome"])

ACCOUNT_ID = re.compile(r"(?<![\w-])C-\d+(?![\w-])", re.IGNORECASE)
CRM_REFERENCE = re.compile(r"\b(?:khách(?: hàng)?|công ty|tài khoản) (?:đó|này|vừa nêu|ở trên)\b")
CRM_FIELDS = re.compile(r"\b(?:tên|vùng|hạn mức|phân khúc|hồ sơ|trạng thái)\b")
RESEARCH_REQUEST = re.compile(
    r"^(?:hãy |vui lòng )?(?:nhờ|giao cho|yêu cầu|hỏi|dùng) "
    r"(?:(?:research agent|agent nghiên cứu|trợ lý nghiên cứu|a2a)\b)"
)
PYTHON_REQUEST = re.compile(
    r"^(?:hãy |vui lòng )?(?:dùng|sử dụng|chạy) "
    r"(?:(?:công cụ|sandbox) )?python\b"
)


class Conversation(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    tool_calls: list[str]
    denied_tools: list[str]
    pending: list[dict]
    retried_answer: bool


@dataclass
class TurnContext:
    services: ToolServices
    role: str
    thread_key: str
    telemetry: object | None = None
    model: object | None = None


def assistant_model():
    return ChatOpenAI(
        model="llm",
        base_url=ToolServices.setting("LITELLM_URL").rstrip("/") + "/v1",
        api_key=ToolServices.setting("LITELLM_KEY"),
        max_tokens=4096,
        timeout=60,
        max_retries=1,
    )


def explicit_tool_result(messages: list[AnyMessage]) -> AIMessage | None:
    latest = messages[-1]
    if not isinstance(latest, HumanMessage):
        return None
    text = normalize_text(latest.text)
    if RESEARCH_REQUEST.search(text):
        name = "ask_research_agent"
        args = {"question": latest.text}
    elif CRM_REFERENCE.search(text) and CRM_FIELDS.search(text) and not ACCOUNT_ID.search(text):
        # Resolve the reference from user turns in this checkpoint. A turn
        # mentioning multiple accounts leaves the selection to the model.
        account_ids = next(
            (ids for prior in reversed(messages[:-1]) if isinstance(prior, HumanMessage)
             and (ids := set(ACCOUNT_ID.findall(prior.text.upper())))),
            set(),
        )
        if len(account_ids) != 1:
            return None
        name = "read_crm"
        args = {"account_id": account_ids.pop()}
    else:
        return None
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": uuid4().hex}])


async def reply(state: Conversation, runtime: Runtime[TurnContext]) -> dict:
    context = runtime.context
    direct = explicit_tool_result(state["messages"])
    if direct is not None:
        return {"messages": [direct], "pending": direct.tool_calls}
    model = context.model or assistant_model()
    last = state["messages"][-1]
    python_requested = isinstance(last, HumanMessage) and PYTHON_REQUEST.search(normalize_text(last.text))
    if len(state.get("tool_calls", [])) + len(state.get("denied_tools", [])) < 20:
        definitions = await context.services.definitions()
        if python_requested:
            python_tool = [tool for tool in definitions if tool["function"]["name"] == "run_python"]
            if not python_tool:
                raise IntegrationError("Công cụ Python không khả dụng")
            model = model.bind_tools(python_tool, tool_choice="run_python")
        else:
            model = model.bind_tools(definitions)
    system = SystemMessage(content=SYSTEM_PROMPT)
    messages = [system, *state["messages"]]
    try:
        response: AIMessage = await model.ainvoke(messages)
        if python_requested and not any(call["name"] == "run_python" for call in response.tool_calls):
            raise IntegrationError("Mô hình không gửi mã để chạy trong sandbox Python")
        if not response.tool_calls and not response.text.strip() and not state.get("retried_answer"):
            response = await model.ainvoke([
                *messages,
                HumanMessage(content="Hãy tổng hợp câu trả lời bằng tiếng Việt từ kết quả hiện có."),
            ])
            return {"messages": [response], "pending": response.tool_calls, "retried_answer": True}
        return {"messages": [response], "pending": response.tool_calls}
    except OpenAIError as exc:
        raise IntegrationError("Không nhận được câu trả lời từ LiteLLM") from exc


AMOUNT_PATTERN = re.compile(
    r"(?<![\w-])(\d+(?:[.,]\d+)*)(?:\s*(tỷ|tỉ|triệu|nghìn|ngàn|vnd|đồng|₫))?(?!\w)",
    flags=re.IGNORECASE,
)
AMOUNT_MULTIPLIERS = {
    "tỷ": 10**9, "tỉ": 10**9, "triệu": 10**6, "nghìn": 10**3, "ngàn": 10**3,
}


def mentioned_amounts(message: str) -> set[Decimal]:
    values = set()
    for match in AMOUNT_PATTERN.finditer(message):
        number, unit = match.groups()
        groups = re.split(r"[.,]", number)
        multiplier = AMOUNT_MULTIPLIERS.get((unit or "").casefold(), 1)
        decimal_unit = multiplier > 1 and len(groups) == 2 and (
            "," in number or groups[0] == "0" or len(groups[1]) != 3
        )
        if decimal_unit:
            number = ".".join(groups)
        elif len(groups) > 1 and all(len(group) == 3 for group in groups[1:]):
            number = "".join(groups)
        elif len(groups) > 1:
            continue
        values.add(Decimal(number) * multiplier)
    return values


def normalize_text(text: str) -> str:
    return " ".join(text.casefold().split())

def request_fingerprint(thread_key: str, args: CreditRequest) -> str:
    encoded = json.dumps(
        [thread_key, args.account_id, args.requested_vnd, normalize_text(args.reason)],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def execute_tool(state: Conversation, runtime: Runtime[TurnContext]) -> dict:
    context = runtime.context
    call, *remaining = state["pending"]
    name = call["name"]
    args = call["args"]
    calls = state.get("tool_calls", [])
    denied = state.get("denied_tools", [])

    if name not in TOOL_ACCESS[context.role]:
        TOOL_DENIED.labels(tool=name if name in TOOL_ACCESS["admin"] else "unknown", role=context.role).inc()
        denied = [*denied, name]
        content = {"error": f"TỪ CHỐI: Vai trò {context.role} không được gọi {name}."}
    else:
        try:
            if name == "create_credit_request":
                request = CreditRequest.model_validate(args)
                latest_user = next(
                    (message.text for message in reversed(state["messages"])
                     if isinstance(message, HumanMessage)),
                    "",
                )
                user_message = normalize_text(latest_user)
                account_pattern = rf"(?<!\w){re.escape(request.account_id.casefold())}(?![\w-])"
                if (
                    not re.search(account_pattern, user_message)
                    or request.requested_vnd not in mentioned_amounts(user_message)
                    or normalize_text(request.reason) not in user_message
                ):
                    raise IntegrationError("Cần nêu rõ mã khách, số tiền và lý do trong yêu cầu hiện tại")
                decision = interrupt(ApprovalPrompt(**request.model_dump()).model_dump())
                if decision.get("approved") is not True:
                    return tool_result(call, remaining, calls, denied, {
                        "status": "rejected",
                        "message": "Người duyệt đã từ chối yêu cầu.",
                    })
                args = {
                    **request.model_dump(),
                    "idempotency_key": request_fingerprint(context.thread_key, request),
                }

            span = (
                context.telemetry.start_as_current_observation(
                    name=name, as_type="tool", input={"tool": name}
                ) if context.telemetry is not None else nullcontext()
            )
            calls = [*calls, name]
            with span:
                content = await context.services.call(name, args)
            TOOL_CALLS.labels(tool=name, outcome="ok").inc()
        except (IntegrationError, ValidationError) as exc:
            TOOL_CALLS.labels(tool=name, outcome="error").inc()
            detail = str(exc) if isinstance(exc, IntegrationError) else "Tham số công cụ sai định dạng."
            content = {"error": detail}

    return tool_result(call, remaining, calls, denied, content)


def tool_result(call: dict, remaining: list, calls: list, denied: list, content) -> dict:
    return {
        "messages": [ToolMessage(
            name=call["name"],
            tool_call_id=call["id"],
            content=json.dumps(content, ensure_ascii=False),
        )],
        "pending": remaining,
        "tool_calls": calls,
        "denied_tools": denied,
    }


def build_workflow(checkpointer):
    graph = StateGraph(Conversation, context_schema=TurnContext)
    graph.add_node("reply", reply)
    graph.add_node("tool", execute_tool)
    graph.add_edge(START, "reply")
    graph.add_conditional_edges(
        "reply", lambda state: "tool" if state.get("pending") else END, ["tool", END]
    )
    graph.add_conditional_edges(
        "tool", lambda state: "tool" if state["pending"] else "reply", ["tool", "reply"]
    )
    return graph.compile(checkpointer=checkpointer)
