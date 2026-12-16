"""Exercise the production checkpointer with a scripted model and disposable PostgreSQL."""

import asyncio
import os
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent_api.auth import AuthSettings
from agent_api.main import create_app
from local_mock.app import MockServices, ScriptedMockModel


@unittest.skipUnless(os.environ.get("TEST_AGENT_POSTGRES_DSN"), "Cần DSN Postgres thử nghiệm")
class PostgresCheckpointTest(unittest.TestCase):
    def test_restores_conversation_after_restart(self):
        def app_client():
            app = create_app(
                auth_settings=AuthSettings(
                    "checkpoint-test-key-not-for-production", "unused-viewer", "checkpoint-analyst"
                ),
                model=ScriptedMockModel(),
                services=lambda token: MockServices(Path("unused-by-crm-tool.sqlite3")),
                telemetry_factory=lambda: None,
            )
            return TestClient(app, backend_options={"loop_factory": asyncio.SelectorEventLoop})

        def login(client):
            response = client.post(
                "/auth/login", json={"username": "analyst", "password": "checkpoint-analyst"}
            )
            self.assertEqual(response.status_code, 200)
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        thread = f"checkpoint-{uuid4().hex}"
        path = f"/threads/{thread}"
        with patch.dict(os.environ, AGENT_DATABASE_URL=os.environ["TEST_AGENT_POSTGRES_DSN"]):
            with app_client() as first:
                headers = login(first)
                reply = first.post("/chat", headers=headers, json={
                    "thread_id": thread, "message": "Hạn mức của C-9001 là bao nhiêu?",
                })
                self.assertEqual(reply.status_code, 200, reply.text)
                self.assertIn("100,000,000", reply.json()["answer"])
                saved = first.get(path, headers=headers).json()
                self.assertTrue(saved["checkpoint_id"])

            with app_client() as second:
                headers = login(second)
                restored = second.get(path, headers=headers).json()
                self.assertEqual(restored["checkpoint_id"], saved["checkpoint_id"])
                reply = second.post("/chat", headers=headers, json={
                    "thread_id": thread, "message": "Hạn mức của khách hàng đó?",
                })
                self.assertEqual(reply.status_code, 200, reply.text)
                self.assertIn("C-9001", reply.json()["answer"])
                after = second.get(path, headers=headers).json()
                self.assertGreater(after["messages"], saved["messages"])


if __name__ == "__main__":
    unittest.main()
