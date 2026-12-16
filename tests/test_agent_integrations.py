import json
import os
import unittest
from unittest.mock import patch

import httpx

from agent_api.integrations import IntegrationError, ToolForbidden, ToolServices


class GatewayContractTest(unittest.IsolatedAsyncioTestCase):
    def transport(self, handler):
        async_client = httpx.AsyncClient
        self.enterContext(patch("agent_api.integrations.httpx.AsyncClient", side_effect=lambda **options:
                                async_client(transport=httpx.MockTransport(handler), **options)))
        self.enterContext(patch.dict(os.environ, {
            "LITELLM_URL": "http://litellm:4000",
            "LITELLM_KEY": "test-agent-key",
            "RESEARCH_AGENT_URL": "http://research-agent:8000/",
            "A2A_TOKEN": "test-a2a-token",
        }))

    async def test_mcp_gateway_uses_server_ids_and_decodes_sse(self):
        methods = []

        def gateway(request):
            self.assertEqual(request.url.path, "/mcp")
            self.assertEqual(request.headers["authorization"], "Bearer test-agent-key")
            for name in ("mcp_data", "mcp_knowledge", "mcp_actions"):
                self.assertEqual(request.headers[f"x-mcp-{name}-authorization"], "Bearer viewer-jwt")
            message = json.loads(request.content)
            methods.append(message["method"])
            if message["method"] == "tools/list":
                result = {"tools": [
                    {"name": "mcp_data-read_crm", "inputSchema": {"type": "object"}},
                    {"name": "mcp_data-read_erp", "inputSchema": {"type": "object"}},
                ]}
            elif message["params"]["name"] == "mcp_data-read_erp":
                result = {"isError": True, "content": [
                    {"type": "text", "text": "Error executing tool read_erp: FORBIDDEN: viewer"}
                ]}
            else:
                self.assertEqual(message["params"]["name"], "mcp_data-read_crm")
                result = {"structuredContent": {"rows": [{"id": "C-1023"}]}}
            envelope = {"jsonrpc": "2.0", "id": message["id"], "result": result}
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text="event: message\ndata: " + json.dumps(envelope) + "\n\n")

        self.transport(gateway)
        client = ToolServices("viewer-jwt")
        self.assertEqual(await client.call("read_crm", {}), {"rows": [{"id": "C-1023"}]})
        with self.assertRaises(ToolForbidden):
            await client.call("read_erp", {})
        self.assertEqual(methods, ["tools/list", "tools/call", "tools/call"])

    async def test_a2a_v1_reads_answer_and_sources_and_checks_task_status(self):
        states = iter(["TASK_STATE_COMPLETED", "TASK_STATE_FAILED"])

        def research(request):
            self.assertEqual(request.headers["authorization"], "Bearer test-a2a-token")
            self.assertEqual(request.headers["a2a-version"], "1.0")
            message = json.loads(request.content)
            self.assertEqual(message["method"], "SendMessage")
            self.assertEqual(message["params"]["message"]["role"], "ROLE_USER")
            return httpx.Response(200, json={"result": {"task": {
                "status": {"state": next(states)},
                "artifacts": [
                    {"name": "answer", "parts": [{"text": "Chính sách [DOC-CREDIT-03]."}]},
                    {"name": "sources", "parts": [{"data": {"doc_ids": ["DOC-CREDIT-03"]}}]},
                ],
            }}})

        self.transport(research)
        client = ToolServices("user-jwt")
        self.assertEqual(await client.research({"question": "Trần hạn mức?"}), {
            "answer": "Chính sách [DOC-CREDIT-03].", "sources": ["DOC-CREDIT-03"],
        })
        with self.assertRaises(IntegrationError):
            await client.research({"question": "Trần hạn mức?"})

