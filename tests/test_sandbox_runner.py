import unittest
from unittest.mock import Mock

from requests.exceptions import ReadTimeout

from sandbox_runner.main import run_in_container


class SandboxRunnerTest(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.info.return_value = {"Runtimes": {"runc": {}}}
        self.container = self.client.containers.create.return_value
        self.container.attrs = {
            "State": {"Running": False, "OOMKilled": False},
            "HostConfig": {"Runtime": "runc"},
        }
        self.container.wait.return_value = {"StatusCode": 0}
        self.container.logs.side_effect = [b"15\n", b""]

    def test_runner_configures_the_container_and_cleans_it_up(self):
        result = run_in_container(self.client, "print(sum(range(1, 6)))")
        settings = self.client.containers.create.call_args.kwargs
        self.assertEqual(settings["network_mode"], "none")
        self.assertTrue(settings["read_only"])
        self.assertEqual(settings["user"], "65534:65534")
        self.assertEqual(settings["cap_drop"], ["ALL"])
        self.assertNotIn("volumes", settings)
        self.assertEqual(result.stdout, "15\n")
        self.assertEqual(result.runtime, "runc")
        self.container.remove.assert_called_once_with(force=True)

    def test_timeout_kills_and_removes_container(self):
        self.container.attrs["State"]["Running"] = True
        self.container.wait.side_effect = [ReadTimeout(), {"StatusCode": 137}]
        result = run_in_container(self.client, "while True: pass")
        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, 137)
        self.container.kill.assert_called_once()
        self.container.remove.assert_called_once_with(force=True)


if __name__ == "__main__":
    unittest.main()
