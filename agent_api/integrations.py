import asyncio
import json
import os
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .policy import ALL_TOOLS, CreditRequest

MCP_SERVERS = ("mcp-data", "mcp-knowledge", "mcp-actions")


class IntegrationError(Exception):
    pass


@dataclass
class ToolServices:
    user_token: str = field(repr=False)
    remote_tools: dict[str, tuple[str, dict]] | None = field(default=None, init=False)

    @staticmethod
    def setting(name: str) -> str:
        value = os.environ.get(name)
        if not value:
            raise IntegrationError(f"Thiếu cấu hình {name}")
        return value

    def gateway(self):
        url = self.setting("LITELLM_MCP_URL")
        headers = {"Authorization": f"Bearer {self.setting('AGENT_LITELLM_KEY')}"}
        headers.update({
            f"x-mcp-{server}-authorization": f"Bearer {self.user_token}"
            for server in MCP_SERVERS
        })
        return streamablehttp_client(url, headers=headers)

    async def discover(self) -> dict[str, tuple[str, dict]]:
        if self.remote_tools is not None:
            return self.remote_tools
        tools = {}
        try:
            async with self.gateway() as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    cursor = None
                    while True:
                        result = await session.list_tools(cursor=cursor)
                        for item in result.tools:
                            normalized = item.name.replace("_", "-")
                            for short in ALL_TOOLS - {"run_python", "ask_research_agent"}:
                                if item.name == short or normalized.endswith(
                                    "-" + short.replace("_", "-")
                                ):
                                    if short in tools:
                                        raise IntegrationError(f"Trùng tên công cụ MCP {short}")
                                    tools[short] = (item.name, {
                                        "name": short,
                                        "description": item.description or short,
                                        "parameters": item.inputSchema,
                                    })
                        cursor = result.nextCursor
                        if not cursor:
                            break
        except Exception as exc:
            if isinstance(exc, IntegrationError):
                raise
            raise IntegrationError("Không lấy được danh sách công cụ MCP") from exc
        self.remote_tools = tools
        return tools

    async def definitions(self) -> list[dict]:
        definitions = []
        for name, (_, definition) in (await self.discover()).items():
            if name == "create_credit_request":
                definition = {
                    **definition,
                    "parameters": CreditRequest.model_json_schema(),
                }
            definitions.append(definition)
        definitions.extend([
            {
                "name": "run_python",
                "description": "Chạy Python trong sandbox để tính toán. In kết quả bằng print.",
                "parameters": {
                    "type": "object",
                    "properties": {"code": {"type": "string", "maxLength": 8000}},
                    "required": ["code"],
                },
            },
            {
                "name": "ask_research_agent",
                "description": "Nhờ research agent tìm chính sách và nguồn qua A2A.",
                "parameters": {
                    "type": "object",
                    "properties": {"question": {"type": "string"}},
                    "required": ["question"],
                },
            },
        ])
        return [{"type": "function", "function": definition} for definition in definitions]

    async def call(self, name: str, args: dict):
        if name == "run_python":
            return await self.sandbox("POST", "/run", args)
        if name == "ask_research_agent":
            return await self.research(args)
        tools = await self.discover()
        if name not in tools:
            raise IntegrationError(f"Công cụ {name} chưa có trên gateway")
        try:
            async with self.gateway() as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    result = await session.call_tool(tools[name][0], arguments=args)
        except Exception as exc:
            raise IntegrationError(f"Gọi MCP thất bại ({name})") from exc
        if result.isError:
            raise IntegrationError(f"MCP báo lỗi khi gọi {name}")
        if result.structuredContent is not None:
            return result.structuredContent
        content = [item.text for item in result.content if item.type == "text"]
        if len(content) == 1:
            try:
                return json.loads(content[0])
            except json.JSONDecodeError:
                return content[0]
        return content

    async def sandbox(self, method: str, path: str, args: dict | None = None):
        url = self.setting("SANDBOX_URL").rstrip("/") + path
        headers = {"Authorization": f"Bearer {self.setting('SANDBOX_TOKEN')}"}
        try:
            async with httpx.AsyncClient(timeout=25) as client:
                response = await client.request(method, url, headers=headers, json=args)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise IntegrationError("Không nhận được kết quả từ sandbox-runner") from exc

    async def research(self, args: dict):
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            raise IntegrationError("Câu hỏi nghiên cứu phải có nội dung")
        url = self.setting("A2A_URL")
        headers = {"Authorization": f"Bearer {self.setting('A2A_TOKEN')}"}

        async def rpc(client: httpx.AsyncClient, method: str, params: dict) -> dict:
            response = await client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": str(uuid4()), "method": method, "params": params,
            })
            response.raise_for_status()
            result = response.json()
            if "error" in result or not isinstance(result.get("result"), dict):
                raise IntegrationError("Research agent trả lỗi A2A")
            return result["result"]

        try:
            async with asyncio.timeout(60), httpx.AsyncClient(timeout=55) as client:
                task = await rpc(client, "message/send", {"message": {
                    "kind": "message", "messageId": str(uuid4()), "role": "user",
                    "parts": [{"kind": "text", "text": question}],
                }})
                while task.get("status", {}).get("state") in {"submitted", "working"}:
                    await asyncio.sleep(1)
                    task = await rpc(client, "tasks/get", {"id": task["id"]})
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError) as exc:
            raise IntegrationError("Không nhận được kết quả từ research agent") from exc
        if task.get("status", {}).get("state") != "completed":
            raise IntegrationError("Research agent không hoàn thành tác vụ")
        return {"artifacts": task.get("artifacts", [])}
