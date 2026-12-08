from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bootstrap import hindsight_setup as memory
from bootstrap.multica_setup import initialize as initialize_ralph


class HindsightSetupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "ralph"
        initialize_ralph(self.home)

    def test_preparation_is_private_idempotent_and_distinct_per_system(self):
        first = memory.prepare(self.home, port=8888)
        self.assertEqual(first["embeddings"], "local")
        self.assertEqual(memory.prepare(self.home), first)
        self.assertEqual((self.home / "hindsight.json").stat().st_mode & 0o777, 0o600)
        other = self.home.with_name("other-ralph")
        initialize_ralph(other)
        second = memory.prepare(other, port=8889)
        self.assertNotEqual(first["system_id"], second["system_id"])
        self.assertEqual(len({settings[key] for settings in (first, second) for key in memory.CREDENTIALS}), 6)
        for key in memory.CREDENTIALS:
            self.assertNotIn(first[key], json.dumps(memory.summary(first)))
        with self.assertRaisesRegex(ValueError, "port differs"):
            memory.prepare(self.home, port=9999)
        before_start = memory.prepare(self.home, embeddings="openai")
        self.assertEqual(before_start["embeddings"], "openai")
        self.assertEqual(before_start["token"], first["token"])
        memory.write_settings(self.home / "hindsight.json", {**before_start, "engine_id": "local-engine-a"})
        with self.assertRaisesRegex(ValueError, "embeddings differ"):
            memory.prepare(self.home, embeddings="local")

    def test_refuses_symlink_nonprivate_file_or_non_ralph_home(self):
        path = self.home / "hindsight.json"
        target = self.home / "target"
        target.write_text("keep")
        path.symlink_to(target)
        with self.assertRaises((ValueError, OSError)):
            memory.prepare(self.home)
        self.assertEqual(target.read_text(), "keep")
        path.unlink()
        memory.prepare(self.home)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            memory.prepare(self.home)
        with self.assertRaises(ValueError):
            memory.prepare(self.home.with_name("no-ralph"))

    def test_concurrent_preparation_publishes_one_single_link_file(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: memory.prepare(self.home), range(4)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual((self.home / "hindsight.json").stat().st_nlink, 1)

    def test_running_project_uses_the_private_installed_gateway_not_the_checkout(self):
        settings = memory.prepare(self.home)
        script = self.home / "hindsight-gateway.py"
        compose = self.home / "hindsight-compose.yaml"
        self.assertEqual(script.read_bytes(), memory.GATEWAY.read_bytes())
        self.assertEqual(compose.read_bytes(), memory.COMPOSE.read_bytes())
        self.assertEqual(script.stat().st_mode & 0o777, 0o644)
        argv, _ = memory.compose_command(settings, "unix:///example/docker.sock", self.home)
        self.assertEqual(argv[-1], str(compose))

    def test_compose_projects_do_not_share_storage_or_publish_nonloopback_ports(self):
        first = memory.prepare(self.home)
        other = self.home.with_name("other-ralph")
        initialize_ralph(other)
        second = memory.prepare(other, port=8889)
        rendered = []
        for settings, home in ((first, self.home), (second, other)):
            argv, env = memory.compose_command(settings, "unix:///example/docker.sock", home)
            result = subprocess.run(["docker", *argv[3:], "config", "--format", "json"],
                                    capture_output=True, text=True, env=env, check=True)
            config = json.loads(result.stdout)
            service = config["services"]["memory"]
            gateway = config["services"]["gateway"]
            self.assertEqual(set(config["services"]), {"memory", "gateway"})
            self.assertNotIn("ports", service)
            self.assertRegex(service["image"], r":1\.3\.1@sha256:[0-9a-f]{64}$")
            self.assertEqual(len(gateway["ports"]), 1)
            port = gateway["ports"][0]
            self.assertEqual((port["host_ip"], port["target"], port["published"]),
                             ("127.0.0.1", 8888, str(settings["port"])))
            self.assertEqual(service["volumes"][0]["target"], "/home/hindsight/.pg0")
            auth = service["environment"]
            self.assertTrue(auth["HINDSIGHT_API_TENANT_EXTENSION"].endswith(":ApiKeyTenantExtension"))
            self.assertEqual(auth["HINDSIGHT_API_TENANT_API_KEY"], settings["token"])
            self.assertEqual(auth["HINDSIGHT_API_TENANT_MCP_AUTH_DISABLED"], "false")
            self.assertEqual(auth["HINDSIGHT_API_MCP_ENABLED_TOOLS"], "recall,retain,sync_retain")
            self.assertEqual(auth["HINDSIGHT_API_MCP_STATELESS"], "true")
            self.assertEqual(auth["HINDSIGHT_API_LLM_PROVIDER"], "none")
            self.assertEqual(auth["HINDSIGHT_API_RETAIN_EXTRACTION_MODE"], "chunks")
            self.assertEqual(auth["HINDSIGHT_API_EMBEDDINGS_PROVIDER"], "local")
            self.assertNotIn("HINDSIGHT_API_LLM_API_KEY", auth)
            self.assertEqual(gateway["environment"]["RALPH_MEMORY_READER"], settings["reader_token"])
            self.assertEqual(gateway["environment"]["RALPH_MEMORY_WRITER"], settings["writer_token"])
            self.assertTrue(gateway["volumes"][0]["read_only"])
            self.assertEqual(Path(gateway["volumes"][0]["source"]).resolve(), (home / "hindsight-gateway.py").resolve())
            rendered.append(config)
        self.assertNotEqual(rendered[0]["name"], rendered[1]["name"])
        self.assertNotEqual(rendered[0]["volumes"]["memory-data"]["name"],
                            rendered[1]["volumes"]["memory-data"]["name"])

    def test_openai_embeddings_require_key_and_start_rejects_remote_docker(self):
        memory.prepare(self.home, embeddings="openai")
        with patch.dict(os.environ, {}, clear=True), patch.object(memory.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                memory.operate(self.home, "start")
            run.assert_not_called()
        env = {"OPENAI_API_KEY": "example-embeddings-key"}
        with patch.dict(os.environ, env, clear=True), patch.object(memory.subprocess, "run") as run:
            run.return_value.stdout = "ssh://not-local"
            with self.assertRaisesRegex(ValueError, "local Docker"):
                memory.operate(self.home, "start")
            self.assertEqual(run.call_count, 1)

    def test_check_only_sends_the_key_inside_the_expected_container(self):
        settings = memory.prepare(self.home)
        container = "a" * 64
        gateway = "b" * 64
        with patch.object(memory, "docker_output", side_effect=[container, gateway, "", "127.0.0.1:9999"]) as run:
            with self.assertRaisesRegex(ValueError, "loopback"):
                memory.check(settings, "unix:///example/docker.sock")
            self.assertEqual(run.call_count, 4)
            self.assertTrue(all("input" not in call.kwargs for call in run.call_args_list))
        with patch.object(memory, "docker_output",
                          side_effect=[container, gateway, "", "127.0.0.1:8888", "", ""]) as run:
            memory.check(settings, "unix:///example/docker.sock")
        self.assertIn("label=com.docker.compose.project=" + memory.summary(settings)["project"],
                      run.call_args_list[0].args[0])
        argv = run.call_args_list[4].args[0]
        self.assertEqual(argv[3:6], ["exec", "-i", container])
        self.assertNotIn(settings["token"], argv)
        self.assertEqual(run.call_args_list[4].kwargs["input"], settings["token"])
        self.assertEqual(run.call_args.args[0][3:6], ["exec", "-i", gateway])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]),
                         [settings["reader_token"], settings["writer_token"]])

    def test_start_passes_the_openai_key_only_to_the_embeddings_configuration(self):
        settings = memory.prepare(self.home, embeddings="openai")
        env = {"DOCKER_HOST": "ssh://wrong-host", "COMPOSE_PROJECT_NAME": "wrong-project",
               "RALPH_MEMORY_TOKEN": "wrong-token", "RALPH_MEMORY_PORT": "9900",
               "OPENAI_API_KEY": "example-embeddings-key"}
        with patch.dict(os.environ, env, clear=True), patch.object(memory.subprocess, "run") as run:
            with patch.object(memory, "check"):
                run.side_effect = [subprocess.CompletedProcess([], 0, "unix:///example/docker.sock", ""),
                                   subprocess.CompletedProcess([], 0, "local-engine-a", ""),
                                   subprocess.CompletedProcess([], 0, "", "")]
                memory.operate(self.home, "start")
        argv = run.call_args_list[-1].args[0]
        actual = run.call_args_list[-1].kwargs["env"]
        self.assertNotIn("DOCKER_HOST", actual)
        self.assertNotIn("COMPOSE_PROJECT_NAME", actual)
        self.assertIn(memory.summary(settings)["project"], argv)
        self.assertEqual(actual["RALPH_MEMORY_TOKEN"], settings["token"])
        self.assertEqual(actual["RALPH_MEMORY_PORT"], str(settings["port"]))
        self.assertEqual(actual["RALPH_MEMORY_EMBEDDINGS"], "openai")
        self.assertEqual(actual["RALPH_MEMORY_OPENAI_KEY"], env["OPENAI_API_KEY"])
        self.assertNotIn("OPENAI_API_KEY", actual)
        self.assertNotIn(settings["token"], argv)
        self.assertNotIn(env["OPENAI_API_KEY"], argv)
        self.assertNotIn("--no-recreate", argv)

    def test_only_openai_embeddings_receive_an_ambient_openai_key(self):
        key = "example-embeddings-key"
        for mode in ("local", "openai"):
            with self.subTest(mode=mode), patch.dict(os.environ, {"OPENAI_API_KEY": key}):
                home = self.home.with_name(f"ralph-{mode}")
                initialize_ralph(home)
                settings = memory.prepare(home, embeddings=mode)
                command, environment = memory.compose_command(settings, "unix:///example/docker.sock", home)
                result = subprocess.run(["docker", *command[3:], "config", "--format", "json"],
                                        env={**environment, **memory.embedding_credentials(settings)},
                                        capture_output=True, text=True, check=True)
                services = json.loads(result.stdout)["services"]
                native = services["memory"]["environment"]
                self.assertEqual(native["HINDSIGHT_API_LLM_PROVIDER"], "none")
                self.assertEqual(native["HINDSIGHT_API_RETAIN_EXTRACTION_MODE"], "chunks")
                self.assertNotIn("HINDSIGHT_API_LLM_API_KEY", native)
                self.assertEqual(native["HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY"],
                                 key if mode == "openai" else "")
                self.assertNotIn(key, services["gateway"]["environment"].values())

    def test_rejects_other_local_engine_after_binding(self):
        memory.prepare(self.home)
        with patch.object(memory, "local_engine", side_effect=[
                 ("unix:///example/a", "local-engine-a"), ("unix:///example/b", "local-engine-b")]), \
             patch.object(memory, "run_compose") as compose, patch.object(memory, "check"):
            memory.operate(self.home, "start")
            with self.assertRaisesRegex(ValueError, "different Docker engine"):
                memory.operate(self.home, "stop")
        compose.assert_called_once()

    def test_start_stops_same_project_if_authentication_is_unverified(self):
        memory.prepare(self.home)
        host = "unix:///example/a"
        with patch.object(memory, "local_engine", return_value=(host, "local-engine-a")), \
             patch.object(memory, "engine_identity", return_value="local-engine-a"), \
             patch.object(memory, "run_compose") as compose, \
             patch.object(memory, "check", side_effect=ValueError("invalid auth")):
            with self.assertRaisesRegex(ValueError, "invalid auth"):
                memory.operate(self.home, "start")
        self.assertEqual([call.args[1:3] for call in compose.call_args_list],
                         [(host, "start"), (host, "stop")])


if __name__ == "__main__":
    unittest.main()
