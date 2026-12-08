"""Prepare or manage optional system-local Hindsight memory."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile

from bootstrap.multica_setup import DEFAULT_HOME, _private_environment, private_home, require_private_file


COMPOSE = Path(__file__).resolve().parents[1] / "compose/hindsight.yaml"
GATEWAY = Path(__file__).with_name("hindsight_gateway.py")
EMBEDDINGS = ("local", "openai")
ENGINE_ID = re.compile(r"[A-Za-z0-9:._-]{8,128}")

AUTH_PROBE = """\
import http.client, secrets, sys

def status(token=None):
    connection = http.client.HTTPConnection("127.0.0.1", 8888, timeout=5)
    try:
        headers = {} if token is None else {"Authorization": "Bearer " + token}
        connection.request("GET", "/v1/default/banks", headers=headers)
        return connection.getresponse().status
    finally:
        connection.close()

if status() != 401 or status(secrets.token_hex(32)) != 401 or status(sys.stdin.read()) != 200:
    sys.exit(1)
"""

GATEWAY_PROBE = """\
import http.client, json, secrets, sys

reader, writer = json.load(sys.stdin)

def status(token=None, write=False):
    connection = http.client.HTTPConnection("127.0.0.1", 8888, timeout=5)
    try:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "ralph-memory-check", "version": "1"},
        }}
        if write:
            request.update(method="tools/call", params={"name": "retain", "arguments": {}})
        connection.request("POST", "/mcp/ralph/", json.dumps(request), headers)
        return connection.getresponse().status
    finally:
        connection.close()

if (status() != 401 or status(secrets.token_hex(32)) != 401
        or status(reader, write=True) != 403 or status(reader) != 200 or status(writer) != 200):
    sys.exit(1)
"""
CREDENTIALS = ("token", "reader_token", "writer_token")


def settings_path(home):
    home = private_home(home)
    if not _private_environment(home / "stack.env"):
        raise ValueError("Prepare the Ralph stack before adding memory to that setup home.")
    return home / "hindsight.json"


def read_settings(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        require_private_file(info)
        if info.st_nlink != 1:
            raise ValueError("Invalid private Hindsight settings.")
        data = file.read(4097)
    if len(data) > 4096:
        raise ValueError("Invalid private Hindsight settings.")
    try:
        settings = json.loads(data)
    except RecursionError:
        raise ValueError("Invalid private Hindsight settings.") from None
    required = {"system_id", "port", "embeddings", *CREDENTIALS}
    if (not isinstance(settings, dict) or not required <= settings.keys()
            or settings.keys() - required - {"engine_id"}
            or not isinstance(settings["system_id"], str) or not re.fullmatch(r"[a-f0-9]{32}", settings["system_id"])
            or any(not isinstance(settings[k], str) or not re.fullmatch(r"[a-f0-9]{64}", settings[k])
                   for k in CREDENTIALS)
            or len({settings[k] for k in CREDENTIALS}) != 3
            or type(settings["port"]) is not int or not 1024 <= settings["port"] <= 65535
            or settings["embeddings"] not in EMBEDDINGS
            or ("engine_id" in settings and (not isinstance(settings["engine_id"], str)
                                             or not ENGINE_ID.fullmatch(settings["engine_id"])))):
        raise ValueError("Invalid private Hindsight settings.")
    return settings


@contextmanager
def settings_lock(path):
    fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        require_private_file(info)
        if info.st_nlink != 1:
            raise ValueError("Invalid private Hindsight lock.")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def publish_file(path, data, mode=0o600):
    fd, temporary = tempfile.mkstemp(prefix=".hindsight-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), mode)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_settings(path, settings):
    publish_file(path, (json.dumps(settings) + "\n").encode())


def installed_artifact(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o644 or info.st_nlink != 1
                or info.st_size > 65536):
            raise ValueError("Unsafe installed Hindsight artifact.")
        return file.read(65537)


def prepare_artifacts(home):
    for name, source in (("hindsight-compose.yaml", COMPOSE), ("hindsight-gateway.py", GATEWAY)):
        path = home / name
        expected = source.read_bytes()
        try:
            existing = installed_artifact(path)
        except FileNotFoundError:
            # Docker reads the source as a non-root user; the enclosing home is owner-only.
            publish_file(path, expected, mode=0o644)
        else:
            if existing != expected:
                raise ValueError("Installed Hindsight code differs; reconcile it before replacing it.")


def prepare(home, port=None, embeddings=None):
    path = settings_path(home)
    if port is not None and (type(port) is not int or not 1024 <= port <= 65535):
        raise ValueError("Choose a Hindsight port between 1024 and 65535.")
    if embeddings is not None and embeddings not in EMBEDDINGS:
        raise ValueError("Choose local or openai embeddings.")
    with settings_lock(path):
        try:
            settings = read_settings(path)
        except FileNotFoundError:
            settings = None
        if settings is not None and port is not None and settings["port"] != port:
            raise ValueError("Existing Hindsight port differs; reuse the prepared configuration.")
        replacing_embeddings = (settings is not None and embeddings is not None
                                and settings["embeddings"] != embeddings)
        if replacing_embeddings and "engine_id" in settings:
            raise ValueError("Existing Hindsight embeddings differ; use the model already bound to the store.")
        prepare_artifacts(path.parent)
        if settings is None:
            settings = {"system_id": secrets.token_hex(16), "port": 8888 if port is None else port,
                        "embeddings": embeddings or "local",
                        **{key: secrets.token_hex(32) for key in CREDENTIALS}}
            write_settings(path, settings)
        elif replacing_embeddings:
            settings["embeddings"] = embeddings
            write_settings(path, settings)
        return settings


def summary(settings):
    return {"project": f"ralph-memory-{settings['system_id']}",
            "embeddings": settings["embeddings"],
            "mcp_url": f"http://127.0.0.1:{settings['port']}/mcp/ralph/"}


def docker_env():
    return {"HOME": str(Path.home()), "PATH": os.environ.get("PATH", os.defpath)}


def compose_command(settings, host, home):
    env = {**docker_env(), "RALPH_MEMORY_TOKEN": settings["token"],
           "RALPH_MEMORY_READER": settings["reader_token"], "RALPH_MEMORY_WRITER": settings["writer_token"],
           "RALPH_MEMORY_EMBEDDINGS": settings["embeddings"],
           "RALPH_MEMORY_PORT": str(settings["port"])}
    argv = ["docker", "--host", host, "compose", "--env-file", os.devnull,
            "--project-name", summary(settings)["project"],
            "--file", str((home / "hindsight-compose.yaml").absolute())]
    return argv, env


def embedding_credentials(settings):
    if settings["embeddings"] == "local":
        return {}
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise ValueError("Set OPENAI_API_KEY before starting a store configured for OpenAI embeddings.")
    return {"RALPH_MEMORY_OPENAI_KEY": key}


def docker_output(argv, *, input=None):
    try:
        return subprocess.run(argv, env=docker_env(), capture_output=True, text=True, check=True,
                              input=input, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Hindsight Docker command failed.") from None


def local_engine():
    host = docker_output(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
    if not host.startswith("unix:///"):
        raise ValueError("Hindsight setup requires a local Docker Unix socket.")
    return host, engine_identity(host)


def engine_identity(host):
    identity = docker_output(["docker", "--host", host, "info", "--format", "{{.ID}}"])
    if not ENGINE_ID.fullmatch(identity):
        raise ValueError("Could not verify the local Docker engine identity.")
    return identity


def run_compose(settings, host, action, provider=None, *, home):
    argv, env = compose_command(settings, host, home)
    operation = ["up", "-d", "--wait", "--wait-timeout", "240"] if action == "start" else ["stop"]
    try:
        subprocess.run(argv + operation, env={**env, **(provider or {})}, capture_output=True,
                       check=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Hindsight Compose operation failed; inspect the named project locally.") from None


def check(settings, host):
    docker = ["docker", "--host", host]
    project = summary(settings)["project"]

    def container_id(service):
        container = docker_output([*docker, "ps", "--quiet", "--no-trunc",
                                   "--filter", f"label=com.docker.compose.project={project}",
                                   "--filter", f"label=com.docker.compose.service={service}"])
        if not re.fullmatch(r"[a-f0-9]{64}", container):
            raise ValueError("Expected one running container per memory service in this Ralph system.")
        return container

    memory, gateway = container_id("memory"), container_id("gateway")
    if docker_output([*docker, "port", memory]):
        raise ValueError("Hindsight's native API must not publish a host port.")
    port = docker_output([*docker, "port", gateway, "8888/tcp"])
    if port != f"127.0.0.1:{settings['port']}":
        raise ValueError("Hindsight loopback binding does not match this Ralph system.")
    # Keep the bearer inside the selected container, even if the host port changes.
    try:
        docker_output([*docker, "exec", "-i", memory, "python", "-c", AUTH_PROBE],
                      input=settings["token"])
        docker_output([*docker, "exec", "-i", gateway, "python", "-c", GATEWAY_PROBE],
                      input=json.dumps([settings["reader_token"], settings["writer_token"]]))
    except ValueError:
        raise ValueError("Hindsight authentication did not match this Ralph system.") from None


def operate(home, action):
    path = settings_path(home)
    with settings_lock(path):
        settings = read_settings(path)
        provider = embedding_credentials(settings) if action == "start" else None
        if action in ("start", "stop"):
            for name in ("hindsight-compose.yaml", "hindsight-gateway.py"):
                installed_artifact(path.parent / name)
        host, identity = local_engine()
        if settings.get("engine_id") not in (None, identity):
            raise ValueError("This Ralph system is bound to a different Docker engine.")
        if "engine_id" not in settings:
            if action != "start":
                raise ValueError("This Ralph system has not started Hindsight.")
            settings["engine_id"] = identity
            write_settings(path, settings)
        if action == "start":
            try:
                run_compose(settings, host, "start", provider, home=path.parent)
                check(settings, host)
            except ValueError:
                try:
                    if engine_identity(host) != identity:
                        raise ValueError("Bound Docker engine changed.")
                    run_compose(settings, host, "stop", home=path.parent)
                except ValueError:
                    raise ValueError("Could not verify startup or stop Hindsight. Inspect its local project.") from None
                raise
        elif action == "stop":
            run_compose(settings, host, "stop", home=path.parent)
        else:
            check(settings, host)
        return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "start", "check", "stop"))
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    parser.add_argument("--port", type=int, help="loopback port for a new setup (default 8888)")
    parser.add_argument("--embeddings", choices=EMBEDDINGS, help="provider for a new setup (default local)")
    args = parser.parse_args()
    if (args.port is not None or args.embeddings is not None) and args.action != "prepare":
        parser.error("--port and --embeddings apply only to prepare")
    try:
        if args.action == "prepare":
            settings = prepare(args.home, args.port, args.embeddings)
        else:
            settings = operate(args.home, args.action)
    except (OSError, ValueError):
        # Invalid JSON and failed tool calls can include private material.
        parser.exit(1, "Hindsight setup stopped. Check the private setup home, provider, Docker context,\n"
                       "and local API authentication. See compose/HINDSIGHT.md.\n")
    print(json.dumps({**summary(settings), "action": args.action}))


if __name__ == "__main__":
    main()
