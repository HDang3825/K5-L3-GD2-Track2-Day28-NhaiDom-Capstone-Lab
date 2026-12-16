import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent_api.integrations import ToolServices
from agent_api.main import create_app
from agent_api.workflow import build_workflow, mentioned_amounts


class CreditModel:
    def bind_tools(self, definitions):
        return self

    async def ainvoke(self, messages):
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content=messages[-1].content)
        assert isinstance(messages[-1], HumanMessage)
        return AIMessage(content="", tool_calls=[{
            "name": "create_credit_request",
            "args": {
                "account_id": "C-5912",
                "requested_vnd": 125_000_000,
                "reason": "bổ sung tồn kho",
            },
            "id": "credit-call",
        }])


class AgentApiTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(patch.dict(os.environ, {
            "JWT_SECRET": "local-test-secret-for-auth-verification",
            "ANALYST_PASSWORD": "analyst-password-for-test",
            "VIEWER_PASSWORD": "viewer-password-for-test",
        }))
        for key in ("DATABASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
            stack.pop(key, None)
        self.app = create_app()
        self.client = self.enterContext(TestClient(self.app))
        self.app.state.workflow = build_workflow(InMemorySaver())
        self.enterContext(patch("agent_api.workflow.assistant_model", return_value=CreditModel()))
        self.enterContext(patch.object(ToolServices, "definitions", return_value=[]))
        self.tool = self.enterContext(patch.object(
            ToolServices, "call", return_value={"request_id": "R-123", "status": "submitted"}
        ))
        self.analyst = self.login("analyst")
        self.viewer = self.login("viewer")

    def login(self, role):
        response = self.client.post("/auth/login", json={
            "username": role, "password": f"{role}-password-for-test",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["role"], role)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def chat(self, headers, text="Tạo yêu cầu cho C-5912, 125 triệu, lý do bổ sung tồn kho"):
        return self.client.post("/chat", headers=headers, json={"message": text, "thread_id": "credit"})

    def resume(self, headers, approve):
        return self.client.post("/chat/resume", headers=headers, json={
            "thread_id": "credit", "approve": approve,
        })

    def test_health_and_routes_enforce_authentication(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertEqual(self.client.get("/metrics").status_code, 200)
        self.assertEqual(self.client.get("/metrics", headers=self.viewer).status_code, 200)
        bad_login = self.client.post("/auth/login", json={"username": "viewer", "password": "wrong"})
        self.assertEqual(bad_login.status_code, 401)
        bad_token = self.client.get("/threads/credit", headers={"Authorization": "Bearer bad"})
        self.assertEqual(bad_token.status_code, 401)

    def test_approval_is_required_and_replay_uses_same_key(self):
        for _ in range(2):
            chat = self.chat(self.analyst)
            self.assertEqual(chat.status_code, 200, chat.text)
            self.assertEqual(chat.json()["status"], "approval_required")
            denied = self.resume(self.viewer, approve=True)
            self.assertEqual(denied.status_code, 403)
            done = self.resume(self.analyst, approve=True)
            self.assertEqual(done.status_code, 200, done.text)
            self.assertEqual(done.json()["status"], "done")
            self.assertIn("R-123", done.json()["answer"])
        calls = self.tool.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args[1]["idempotency_key"], calls[1].args[1]["idempotency_key"])

    def test_reject_and_thread_isolation(self):
        self.assertEqual(self.chat(self.analyst).json()["status"], "approval_required")
        self.tool.assert_not_awaited()
        self.assertEqual(self.client.get("/threads/credit", headers=self.viewer).status_code, 404)
        owned = self.client.get("/threads/credit", headers=self.analyst)
        self.assertEqual(owned.status_code, 200, owned.text)
        done = self.resume(self.analyst, approve=False)
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["status"], "done")
        self.tool.assert_not_awaited()
        self.assertEqual(self.resume(self.analyst, approve=True).status_code, 409)

    def test_viewer_cannot_call_erp_or_open_an_approval(self):
        response = self.client.post("/tools/call", headers=self.viewer, json={
            "tool": "read_erp", "args": {"account_id": "C-5912"},
        })
        self.assertEqual(response.status_code, 403, response.text)
        denied = self.chat(self.viewer)
        self.assertEqual(denied.json()["denied_tools"], ["create_credit_request"])
        self.assertEqual(denied.json()["status"], "done")
        self.tool.assert_not_awaited()

    def test_direct_call_cannot_skip_credit_approval(self):
        response = self.client.post("/tools/call", headers=self.analyst, json={
            "tool": "create_credit_request", "args": {},
        })
        self.assertEqual(response.status_code, 403)
        self.tool.assert_not_awaited()

    def test_credit_request_needs_grounded_amount_and_reason(self):
        for message in (
            "Tóm tắt tài liệu về C-5912",
            "Tạo yêu cầu cho C-5912, 200 triệu, lý do bổ sung tồn kho",
            "Tạo yêu cầu cho C-5912, 125 triệu, lý do giao dịch mới",
        ):
            response = self.chat(self.analyst, message)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], "done")
            self.assertNotIn("create_credit_request", response.json()["tool_calls"])
            self.tool.assert_not_awaited()

    def test_amount_formats(self):
        for expression in ("125 triệu", "125.000.000 VND", "125,000,000 đồng", "0,125 tỷ", "125000000"):
            self.assertIn(125_000_000, mentioned_amounts(expression), expression)


if __name__ == "__main__":
    unittest.main()
