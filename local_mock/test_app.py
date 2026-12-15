import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from local_mock.app import create_app


class MockRestartTest(unittest.TestCase):
    def test_persists_conversation_and_approval_across_app_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "mock.sqlite3"
            with TestClient(create_app(db)) as client:
                analyst = self.login(client, "analyst")
                response = client.post("/chat", headers=analyst, json={
                    "thread_id": "memory", "message": "Hạn mức của C-9001 là bao nhiêu?",
                })
                self.assertEqual(response.headers["X-Day28-Mode"], "mock")
                self.assertIn("100,000,000", response.json()["answer"])
                pending = client.post("/chat", headers=analyst, json={
                    "thread_id": "approval",
                    "message": "Tạo yêu cầu cho C-9001, 125 triệu, lý do bổ sung tồn kho",
                })
                self.assertEqual(pending.json()["status"], "approval_required", pending.text)

            with TestClient(create_app(db)) as client:
                analyst = self.login(client, "analyst")
                viewer = self.login(client, "viewer")
                response = client.post("/chat", headers=analyst, json={
                    "thread_id": "memory", "message": "Hạn mức của khách hàng đó?",
                })
                self.assertIn("C-9001", response.json()["answer"])
                decision = {"thread_id": "approval", "approve": True}
                self.assertEqual(client.post("/chat/resume", headers=viewer, json=decision).status_code, 403)
                approved = client.post("/chat/resume", headers=analyst, json=decision)
                self.assertEqual(approved.json()["status"], "done", approved.text)
                self.assertIn("submitted", approved.json()["answer"])

                def requests():
                    response = client.post("/tools/call", headers=analyst, json={
                        "tool": "read_erp",
                        "args": {"kind": "credit_requests", "account_id": "C-9001"},
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()["result"]

                first = requests()
                self.assertEqual(len(first), 1)
                self.assertEqual(first[0]["requested_vnd"], 125_000_000)
                client.post("/chat", headers=analyst, json={
                    "thread_id": "approval",
                    "message": "Tạo yêu cầu cho C-9001, 125 triệu, lý do bổ sung tồn kho",
                })
                client.post("/chat/resume", headers=analyst, json=decision)
                self.assertEqual(requests(), first)

    def login(self, client, role):
        response = client.post(
            "/auth/login", json={"username": role, "password": f"mock-{role}"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}


if __name__ == "__main__":
    unittest.main()
