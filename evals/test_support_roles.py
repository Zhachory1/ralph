import unittest

from bootstrap import support_roles


SUPPORT_IDS = {role: f"id-{role}" for role in ("researcher", "writer", "chat-triage")}


class NativeRoles:
    def __init__(self):
        self.agents = []
        self.writes = []
        self.workspace = "ws"

    def __call__(self, *args):
        if args == ("agent", "list", "--include-archived"):
            return self.agents
        if args[:2] == ("agent", "get"):
            return next(agent for agent in self.agents if agent["id"] == args[2])
        if args[:2] == ("agent", "create"):
            self.writes.append(args)
            flags = dict(zip(args[2::2], args[3::2]))
            record = {"id": f"00000000-0000-4000-8000-6{len(self.agents):011d}", "workspace_id": self.workspace,
                      "name": flags["--name"], "runtime_id": flags["--runtime-id"],
                      "model": flags["--model"], "instructions": flags["--instructions"],
                      "thinking_level": flags.get("--thinking-level", ""), "max_concurrent_tasks": 1,
                      "permission_mode": flags["--permission-mode"]}
            self.agents.append(record)
            return record
        raise AssertionError(args)


class SupportRolesTest(unittest.TestCase):
    def test_fresh_roles_and_rerun_without_dispatch(self):
        native = NativeRoles()
        ids = support_roles.prepare(native, "ws", "rt")
        self.assertEqual(set(ids), set(SUPPORT_IDS))
        self.assertEqual([agent["name"] for agent in native.agents],
                         ["Researcher", "Writer", "Chat Triage Agent"])
        triage = native.agents[-1]
        self.assertEqual(triage["model"], "openai/gpt-5.4-mini")
        for outcome in ("No reply", "Routine reply", "Owner decision", "Larger work"):
            self.assertIn(outcome, triage["instructions"])
        self.assertTrue(all(args[:2] == ("agent", "create") and "--custom-env-stdin" not in args
                            for args in native.writes))
        native.agents[1]["instructions"] = "Owner-customized Writer instructions"
        native.agents[1]["runtime_id"] = "owner-selected-isolated-runtime"
        self.assertEqual(support_roles.prepare(native, "ws", "rt"), ids)
        self.assertEqual(len(native.writes), 3)
        self.assertEqual(native.agents[1]["instructions"], "Owner-customized Writer instructions")
        self.assertEqual(native.agents[1]["runtime_id"], "owner-selected-isolated-runtime")

    def test_wrong_workspace_record_refuses_before_creating_other_roles(self):
        native = NativeRoles()
        native.agents.append({"id": "foreign", "name": "Writer", "workspace_id": "other",
                              "runtime_id": "rt", "permission_mode": "private"})
        with self.assertRaisesRegex(ValueError, "Writer"):
            support_roles.prepare(native, "ws", "rt")
        self.assertEqual(native.writes, [])
