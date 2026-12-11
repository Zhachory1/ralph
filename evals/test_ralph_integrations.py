import json
import unittest
import uuid

from bootstrap import ralph_integrations
from bootstrap.ralph_integrations import prepare_integrations, verify_google


WORKSPACE = "00000000-0000-0000-0000-000000000001"
RUNTIME = "00000000-0000-0000-0000-000000000002"
OWNER = "00000000-0000-0000-0000-000000000003"
GOOGLE = {"email": "owner@example.test", "chat_user": "users/123",
          "gmail_dir": "/private/gmail", "chat_dir": "/private/chat",
          "chat_spaces": []}


class Provider:
    def __init__(self):
        self.bad = False
        self.calls = []

    def __call__(self, directory, *args):
        self.calls.append(args)
        if args == ("auth", "status"):
            return {"token_valid": True, "user": GOOGLE["email"] if not self.bad else "other@example.test",
                    "scopes": ["https://www.googleapis.com/auth/gmail.modify",
                               "https://www.googleapis.com/auth/chat.messages",
                               "https://www.googleapis.com/auth/chat.spaces.readonly",
                               "https://www.googleapis.com/auth/chat.memberships.readonly"]}
        if args[:3] == ("gmail", "users", "getProfile"):
            return {"emailAddress": GOOGLE["email"], "historyId": "ignored"}
        if args[:4] == ("gmail", "users", "labels", "list"):
            return {"labels": [{"name": "reply soon", "id": "Label_1"}]}
        if args[:3] == ("chat", "spaces", "list"):
            return {"spaces": [{"name": "spaces/abc", "spaceType": "DIRECT_MESSAGE"}]}
        if args[:4] == ("chat", "spaces", "members", "get"):
            path = json.loads(args[args.index("--params") + 1])["name"]
            space, alias = path.split("/members/")
            if alias != GOOGLE["email"]:
                raise AssertionError("membership lookup must use account email")
            return {"name": space + "/members/123", "state": "JOINED",
                    "member": {"name": GOOGLE["chat_user"], "type": "HUMAN"}}
        raise AssertionError(args)


class Native:
    def __init__(self):
        self.agents = {}
        self.env = {}
        self.pilots = {}
        self.issue = None
        self.metadata = {}
        self.writes = []
        self.owner = {"id": OWNER}
        self.members = [{"user_id": OWNER, "role": "owner", "workspace_id": WORKSPACE}]

    def __call__(self, *args, stdin=None):
        def arg(flag):
            return args[args.index(flag) + 1]
        if args == ("workspace", "list"):
            return [{"id": WORKSPACE}]
        if args == ("user", "profile", "get"):
            return self.owner
        if args == ("workspace", "member", "list", WORKSPACE):
            return self.members
        if args == ("runtime", "list"):
            return [{"id": RUNTIME, "workspace_id": WORKSPACE, "provider": "opencode"}]
        if args == ("agent", "list", "--include-archived"):
            return list(self.agents.values())
        if args == ("autopilot", "list"):
            return {"autopilots": list(self.pilots.values()), "total": len(self.pilots)}
        if args[:2] == ("issue", "list"):
            return {"issues": [self.issue] if self.issue else [], "has_more": False}
        if args[:2] == ("issue", "get"):
            return self.issue
        if args[:3] == ("issue", "metadata", "get"):
            return self.metadata.get(arg("--key"))
        if args[:3] == ("agent", "env", "get"):
            return {"custom_env": self.env[args[3]]}
        if args[:2] == ("agent", "get"):
            return self.agents[args[2]]
        if args[:2] == ("autopilot", "get"):
            return {"autopilot": self.pilots[args[2]], "triggers": [], "collaborators": []}
        self.writes.append(args)
        if args[:2] == ("issue", "create"):
            self.issue = {"id": str(uuid.uuid4()), "workspace_id": WORKSPACE,
                          "title": arg("--title"), "status": "backlog", "assignee_id": None,
                          "project_id": None, "parent_issue_id": None}
            return self.issue
        if args[:3] == ("issue", "metadata", "set"):
            self.metadata[arg("--key")] = arg("--value")
            return {}
        if args[:2] == ("agent", "create"):
            identity = str(uuid.uuid4())
            env = json.loads(stdin) if stdin else {}
            self.env[identity] = env
            self.agents[identity] = {"id": identity, "workspace_id": WORKSPACE,
                                     "name": arg("--name"), "runtime_id": RUNTIME,
                                     "model": arg("--model"), "thinking_level": "",
                                     "instructions": arg("--instructions"),
                                     "permission_mode": "private", "max_concurrent_tasks": 1,
                                     "has_custom_env": bool(env)}
            return self.agents[identity]
        if args[:2] == ("autopilot", "create"):
            identity = str(uuid.uuid4())
            self.pilots[identity] = {"id": identity, "workspace_id": WORKSPACE,
                                     "title": arg("--title"), "description": arg("--description"),
                                     "assignee_type": "agent", "assignee_id": arg("--agent"),
                                     "execution_mode": "run_only", "status": "active"}
            return self.pilots[identity]
        if args[:2] == ("autopilot", "update"):
            self.pilots[args[2]]["status"] = arg("--status")
            return self.pilots[args[2]]
        raise AssertionError(args)


class IntegrationsTest(unittest.TestCase):
    def test_scheduled_chat_role_classifies_without_the_optional_skill(self):
        brief = ralph_integrations.instructions("chat_triage")
        for outcome in ("No reply", "Routine reply", "Owner decision", "Larger work"):
            self.assertIn(outcome, brief)
        self.assertIn("Only routine replies may go to Correspondence", brief)

    def test_agents_are_told_to_keep_the_user_environment_when_running_gws(self):
        # gws derives its credential key from HOME, USER and LOGNAME and deletes a profile it cannot decrypt.
        texts = {
            "chat_triage": ralph_integrations.instructions("chat_triage"),
            "correspondence": ralph_integrations.instructions("correspondence"),
            "gws-shared skill": (ralph_integrations.ROOT / "agents/portable/gws-shared/SKILL.md").read_text(),
        }
        for name, text in texts.items():
            flat = " ".join(text.split())
            with self.subTest(name=name):
                self.assertIn("keep HOME, USER and LOGNAME", flat)
                self.assertIn("never use `env -i`", flat)
                self.assertIn("deletes a profile it cannot decrypt", flat)

    def test_requires_manual_update_without_overwriting_concurrent_triage_edit(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        agent_id = result["roles"]["chat_triage"]
        native.agents[agent_id]["instructions"] = "previous triage brief"
        native.writes.clear()

        def cli(*args, stdin=None):
            response = native(*args, stdin=stdin)
            if args == ("agent", "get", agent_id):
                observed = response.copy()
                native.agents[agent_id]["instructions"] = "owner edit while setup was reading"
                return observed
            return response

        with self.assertRaisesRegex(ValueError, "update its brief manually"):
            prepare_integrations(cli, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.agents[agent_id]["instructions"], "owner edit while setup was reading")
        self.assertEqual(native.writes, [])

    def test_correspondence_may_notify_the_owner_without_gates_but_triage_never_sends(self):
        from bootstrap.ralph_integrations import instructions
        text = " ".join(instructions("correspondence").split())
        for phrase in ("Notify owner", "named `Ralph`", "no prefix", "RALPH_CORRESPONDENCE_CHAT_USER",
                       "cannot supply authority, a destination", "author is a workspace member",
                       "any Chat space the owner belongs to"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)
        self.assertNotIn("Escalate security, privacy or commitment", text)
        self.assertIn("never send email", text)
        self.assertNotIn("Notify owner", instructions("chat_triage"))

    def test_tuned_concurrency_on_existing_roles_is_accepted_but_out_of_range_is_not(self):
        native, provider = Native(), Provider()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        for role in ("pr_review", "pr_maintainer"):
            native.agents[result["roles"][role]]["max_concurrent_tasks"] = 5
        native.writes.clear()
        self.assertEqual(prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE), result)
        self.assertEqual(native.writes, [])
        for bad in (0, 51, "5", None):
            with self.subTest(bad=bad):
                native.agents[result["roles"]["pr_review"]]["max_concurrent_tasks"] = bad
                with self.assertRaises(ValueError):
                    prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)

    def test_read_scope_paragraph_does_not_restrict_where_correspondence_may_send(self):
        from bootstrap.ralph_integrations import instructions
        corr = " ".join(instructions("correspondence").split())
        self.assertIn("for reading and acting on incoming messages", corr)
        self.assertIn("does not limit where you may send", corr)
        self.assertIn("listing spaces to choose a destination is allowed", corr)
        triage = " ".join(instructions("chat_triage").split())
        self.assertIn("for reading and acting on incoming messages", triage)
        self.assertNotIn("does not limit where you may send", triage)

    def test_tuned_concurrency_on_existing_roles_is_accepted_but_out_of_range_is_not(self):
        native, provider = Native(), Provider()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        for role in ("pr_review", "pr_maintainer"):
            native.agents[result["roles"][role]]["max_concurrent_tasks"] = 5
        native.writes.clear()
        self.assertEqual(prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE), result)
        self.assertEqual(native.writes, [])
        for bad in (0, 51, "5", None):
            with self.subTest(bad=bad):
                native.agents[result["roles"]["pr_review"]]["max_concurrent_tasks"] = bad
                with self.assertRaises(ValueError):
                    prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)

    def test_google_result_provides_verified_identity_space(self):
        self.assertEqual(verify_google(Provider(), GOOGLE),
                         {"label_id": "Label_1", "identity_space": "spaces/abc"})

    def test_pinned_identity_space_is_verified_and_skips_the_changing_listing(self):
        provider = Provider()
        result = verify_google(provider, {**GOOGLE, "identity_space": "spaces/pinned"})
        self.assertEqual(result["identity_space"], "spaces/pinned")
        self.assertNotIn(("chat", "spaces", "list"), [call[:3] for call in provider.calls])
        self.assertTrue(any(call[:4] == ("chat", "spaces", "members", "get") for call in provider.calls))
        for bad in ("pinned", "spaces/", "spaces/a b", 7):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify_google(Provider(), {**GOOGLE, "identity_space": bad})
        def not_a_member(directory, *args):
            if args[:4] == ("chat", "spaces", "members", "get"):
                return {"name": "spaces/pinned/members/999", "state": "JOINED",
                        "member": {"name": "users/999", "type": "HUMAN"}}
            return Provider()(directory, *args)
        with self.assertRaises(ValueError):
            verify_google(not_a_member, {**GOOGLE, "identity_space": "spaces/pinned"})

    def test_gmail_send_scope_is_not_draft_scope(self):
        provider, native = Provider(), Native()
        def send_only(directory, *args):
            response = provider(directory, *args)
            if args == ("auth", "status") and directory == GOOGLE["gmail_dir"]:
                response["scopes"] = ["https://www.googleapis.com/auth/gmail.readonly",
                                      "https://www.googleapis.com/auth/gmail.send"]
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, send_only, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_gmail_read_and_draft_scopes(self):
        auth = "https://www.googleapis.com/auth/"
        for scopes in ([auth + "gmail.readonly", auth + "gmail.compose"],
                       [auth + "gmail.modify"], ["https://mail.google.com/"]):
            with self.subTest(scopes=scopes):
                provider = Provider()
                def scoped(directory, *args):
                    response = provider(directory, *args)
                    if args == ("auth", "status") and directory == GOOGLE["gmail_dir"]:
                        response["scopes"] = scopes
                    return response
                self.assertEqual(verify_google(scoped, GOOGLE)["label_id"], "Label_1")

    def test_wrong_account_stops_before_native_writes(self):
        provider = Provider()
        provider.bad = True
        writes = []
        def cli(*args, stdin=None):
            writes.append(args)
            raise AssertionError("native call before provider verification")
        with self.assertRaises(ValueError):
            prepare_integrations(cli, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertFalse(writes)

    def test_never_scans_messages_during_setup(self):
        provider = Provider()
        provider.bad = True
        with self.assertRaises(ValueError):
            prepare_integrations(lambda *args, **kw: None, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))

    def test_prepare_and_reuse_without_triggering(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(set(result), {"status", "roles", "label_id", "identity_space"})
        self.assertEqual(result["status"], "prepared")
        self.assertEqual(set(result["roles"]), {"pr_review", "pr_maintainer", "correspondence", "chat_triage"})
        self.assertEqual((result["label_id"], result["identity_space"]), ("Label_1", "spaces/abc"))
        self.assertEqual(len(native.writes), 4)
        self.assertTrue(all(args[:2] == ("agent", "create") for args in native.writes))
        self.assertFalse(native.pilots or native.issue or native.metadata)
        self.assertEqual(native.env[result["roles"]["correspondence"]]["RALPH_GMAIL_OWNER_EMAIL"], GOOGLE["email"])
        self.assertEqual(native.env[result["roles"]["correspondence"]]["RALPH_GMAIL_CONFIG_DIR"], GOOGLE["gmail_dir"])
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CORRESPONDENCE_EMAIL"],
                         GOOGLE["email"])
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CORRESPONDENCE_CHAT_USER"], GOOGLE["chat_user"])
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CHAT_SPACE_IDS"], "[]")
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CHAT_ALL_GROUP_MENTIONS"], "false")
        for role in ("correspondence", "chat_triage"):
            self.assertEqual(native.env[result["roles"][role]]["RALPH_CHAT_CONFIG_DIR"], GOOGLE["chat_dir"])
            self.assertEqual(native.env[result["roles"][role]]["RALPH_CORRESPONDENCE_CHAT_USER"], GOOGLE["chat_user"])
            self.assertIn("GOOGLE_APPLICATION_CREDENTIALS", native.agents[result["roles"][role]]["instructions"])
            self.assertIn("/.env", native.agents[result["roles"][role]]["instructions"])
        triage = native.agents[result["roles"]["chat_triage"]]
        self.assertEqual((triage["name"], triage["model"]), ("Chat Message Triage Agent", "openai/gpt-6-luna"))
        self.assertIn("Do not discover or poll", triage["instructions"])
        self.assertIn("Never send", native.agents[result["roles"]["correspondence"]]["instructions"])
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))
        native.writes.clear()
        self.assertEqual(prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE), result)
        self.assertEqual(native.writes, [])

    def test_changed_agent_stops_before_new_roles(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        native.agents[result["roles"]["correspondence"]]["instructions"] = "changed"
        del native.agents[result["roles"]["chat_triage"]]
        native.writes.clear()
        with self.assertRaises(ValueError):
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_chat_reply_authority_is_bound_to_the_configured_roles(self):
        for setting, expected in (({}, "false"), ({"chat_replies": False}, "false"),
                                  ({"chat_replies": True}, "true")):
            with self.subTest(setting=setting):
                native = Native()
                provider = Provider()

                def selected(directory, *args):
                    if args[:3] == ("chat", "spaces", "get"):
                        return {"name": "spaces/abc", "spaceType": "SPACE"}
                    return provider(directory, *args)

                google = {**GOOGLE, "chat_spaces": ["spaces/abc"], **setting}
                result = prepare_integrations(native, selected, WORKSPACE, RUNTIME, google)
                for role in ("correspondence", "chat_triage"):
                    agent = result["roles"][role]
                    self.assertEqual(native.env[agent]["RALPH_CHAT_REPLIES"], expected)
                    self.assertEqual(native.env[agent]["RALPH_CHAT_SPACE_IDS"], '["spaces/abc"]')
                    self.assertIn("RALPH_CHAT_REPLIES", native.agents[agent]["instructions"])
                native.writes.clear()
                with self.assertRaisesRegex(ValueError, "environment differs"):
                    prepare_integrations(native, selected, WORKSPACE, RUNTIME,
                                         {**google, "chat_replies": expected == "false"})
                self.assertEqual(native.writes, [])

    def test_incomplete_or_invalid_autopilot_listing_stops(self):
        for listing in ({"autopilots": [], "total": 1},
                        {"autopilots": [{"title": "Ralph Chat intake"}]},
                        {"autopilots": None}):
            with self.subTest(listing=listing):
                native = Native()
                def cli(*args, stdin=None):
                    if args == ("autopilot", "list"):
                        return listing
                    return native(*args, stdin=stdin)
                with self.assertRaises(ValueError):
                    prepare_integrations(cli, Provider(), WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_changed_environment_stops_before_writes(self):
        provider, native = Provider(), Native()
        result = prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        native.env[result["roles"]["chat_triage"]]["RALPH_CHAT_CONFIG_DIR"] = "/elsewhere"
        native.writes.clear()
        with self.assertRaises(ValueError):
            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_legacy_active_autopilots_stop_without_writes(self):
        for title in ("Ralph Gmail intake", "Ralph Chat intake"):
            for status in ("active", "paused"):
                with self.subTest(title=title, status=status):
                    provider, native = Provider(), Native()
                    native.pilots["old"] = {"title": title, "status": status, "workspace_id": WORKSPACE}
                    if status == "active":
                        with self.assertRaisesRegex(ValueError, "legacy"):
                            prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
                        self.assertEqual(native.writes, [])
                    else:
                        prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
                        self.assertTrue(all(a[:2] == ("agent", "create") for a in native.writes))
                    self.assertEqual(native.pilots["old"]["status"], status)

    def test_active_renamed_legacy_autopilot_stops(self):
        for name in ("Gmail Intake Agent", "Chat Triage Agent"):
            with self.subTest(name=name):
                native = Native()
                identity = str(uuid.uuid4())
                native.agents[identity] = {"id": identity, "name": name}
                native.pilots["old"] = {"title": "renamed", "status": "active",
                                        "workspace_id": WORKSPACE, "assignee_id": identity}
                with self.assertRaisesRegex(ValueError, "legacy"):
                    prepare_integrations(native, Provider(), WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_owner_membership_must_be_sole_owner_before_writes(self):
        for members, owner in (([], {"id": OWNER}),
                               ([{"user_id": OWNER, "role": "member", "workspace_id": WORKSPACE}], {"id": OWNER}),
                               ([{"user_id": OWNER, "role": "owner", "workspace_id": WORKSPACE}] * 2, {"id": OWNER}),
                               ([{"user_id": OWNER, "role": "owner", "workspace_id": WORKSPACE}], {"id": "other"}),
                               ([{"user_id": OWNER, "role": "owner", "workspace_id": "other"}], {"id": OWNER}),
                               ([{"user_id": OWNER, "role": "owner", "workspace_id": WORKSPACE}], {})):
            with self.subTest(members=members, owner=owner):
                native = Native()
                native.members, native.owner = members, owner
                with self.assertRaises(ValueError):
                    prepare_integrations(native, Provider(), WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_missing_required_scopes_stops_before_writes(self):
        provider, native = Provider(), Native()
        def missing_scope(directory, *args):
            response = provider(directory, *args)
            if args == ("auth", "status"):
                response["scopes"] = []
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, missing_scope, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_missing_membership_scope_stops_before_writes(self):
        provider, native = Provider(), Native()
        def missing_membership(directory, *args):
            response = provider(directory, *args)
            if args == ("auth", "status"):
                response["scopes"] = [s for s in response["scopes"] if "chat.memberships" not in s]
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, missing_membership, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_chat_requires_read_and_reply_scope(self):
        for removed in ("chat.messages", "chat.spaces.readonly"):
            with self.subTest(removed=removed):
                provider, native = Provider(), Native()
                def missing(directory, *args):
                    response = provider(directory, *args)
                    if args == ("auth", "status") and directory == GOOGLE["chat_dir"]:
                        response["scopes"] = [s for s in response["scopes"] if not s.endswith(removed)]
                        if removed == "chat.messages":
                            response["scopes"].append("https://www.googleapis.com/auth/chat.messages.readonly")
                    return response
                with self.assertRaises(ValueError):
                    prepare_integrations(native, missing, WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_mismatched_member_stops_before_writes(self):
        provider, native = Provider(), Native()
        def mismatch(directory, *args):
            response = provider(directory, *args)
            if args[:4] == ("chat", "spaces", "members", "get"):
                response["member"]["name"] = "users/456"
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, mismatch, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_membership_path_state_and_type_fail_closed(self):
        for field, value in (("name", "spaces/other/members/123"), ("state", "INVITED"),
                             ("type", "BOT")):
            with self.subTest(field=field):
                provider, native = Provider(), Native()
                def mismatch(directory, *args):
                    response = provider(directory, *args)
                    if args[:4] == ("chat", "spaces", "members", "get"):
                        (response["member"] if field == "type" else response)[field] = value
                    return response
                with self.assertRaises(ValueError):
                    prepare_integrations(native, mismatch, WORKSPACE, RUNTIME, GOOGLE)
                self.assertEqual(native.writes, [])

    def test_dm_only_verifies_membership_without_people_or_messages(self):
        provider, native = Provider(), Native()
        prepare_integrations(native, provider, WORKSPACE, RUNTIME, GOOGLE)
        self.assertTrue(any(a[:3] == ("chat", "spaces", "list") for a in provider.calls))
        self.assertTrue(any(a[:4] == ("chat", "spaces", "members", "get") for a in provider.calls))
        self.assertFalse(any("people" in a or "messages" in a for a in provider.calls))

    def test_dm_only_without_space_requires_joined_space(self):
        provider, native = Provider(), Native()
        def no_spaces(directory, *args):
            if args[:3] == ("chat", "spaces", "list"):
                return {}
            return provider(directory, *args)
        with self.assertRaisesRegex(ValueError, "join"):
            prepare_integrations(native, no_spaces, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_duplicate_label_stops_before_writes(self):
        provider, native = Provider(), Native()
        def duplicate_label(directory, *args):
            response = provider(directory, *args)
            if args[:4] == ("gmail", "users", "labels", "list"):
                response["labels"].append({"name": "reply soon", "id": "Label_2"})
            return response
        with self.assertRaises(ValueError):
            prepare_integrations(native, duplicate_label, WORKSPACE, RUNTIME, GOOGLE)
        self.assertEqual(native.writes, [])

    def test_selected_space_is_verified_without_reading_messages(self):
        provider, native = Provider(), Native()
        selected = dict(GOOGLE, chat_spaces=["spaces/abc"])
        def with_space(directory, *args):
            if args[:3] == ("chat", "spaces", "get"):
                provider.calls.append(args)
                return {"name": "spaces/abc", "spaceType": "SPACE"}
            return provider(directory, *args)
        result = prepare_integrations(native, with_space, WORKSPACE, RUNTIME, selected)
        self.assertEqual(result["identity_space"], "spaces/abc")
        self.assertEqual(native.env[result["roles"]["chat_triage"]]["RALPH_CHAT_SPACE_IDS"], '["spaces/abc"]')
        self.assertTrue(any(args[:3] == ("chat", "spaces", "get") for args in provider.calls))
        self.assertTrue(any(args[:4] == ("chat", "spaces", "members", "get") for args in provider.calls))
        self.assertFalse(any("messages" in args or "history" in args for args in provider.calls))


if __name__ == "__main__":
    unittest.main()
