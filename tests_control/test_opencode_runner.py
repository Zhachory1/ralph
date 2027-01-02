"""OpenCode worker config uses only the gateway token, never a provider key."""

import json
import unittest

from ralph_control.opencode_runner import opencode_config


class OpenCodeRunnerTests(unittest.TestCase):
    def test_custom_provider_uses_gateway_token_environment_reference(self):
        config = json.loads(opencode_config("http://host.docker.internal:8788/api/v1", "provider/model"))
        provider = config["providers"]["ralph"]
        self.assertEqual(provider["settings"]["baseURL"], "http://host.docker.internal:8788/api/v1")
        self.assertEqual(provider["settings"]["apiKey"], "{env:RALPH_GATEWAY_TOKEN}")
        self.assertEqual(provider["env"], ["RALPH_GATEWAY_TOKEN"])
        self.assertEqual(provider["models"]["worker"]["modelID"], "provider/model")
        self.assertEqual(config["model"], "ralph/worker")
        self.assertNotIn("OPENROUTER", json.dumps(config).upper())


if __name__ == "__main__":
    unittest.main()
