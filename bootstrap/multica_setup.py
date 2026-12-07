"""Create private, reusable secrets for the native local Multica stack."""

import argparse
import os
from pathlib import Path
import secrets
import stat
import tempfile


DEFAULT_HOME = Path.home() / ".local/share/ralph-multica"


def _private_environment(file):
    try:
        info = file.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError("Stack environment must be an owner-only regular file.")
    return True


def initialize(home, web_port=3001, api_port=8081):
    home = Path(home).expanduser()
    if home.is_symlink():
        raise ValueError("Stack home must not be a symlink.")
    resolved = home.resolve()
    if any(os.path.lexists(path / ".git") for path in (resolved, *resolved.parents)):
        raise ValueError("Stack home must be outside Git.")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = home.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Stack home must have owner-only mode 0700.")
    file = home / "stack.env"
    if _private_environment(file):
        return file
    fd, temporary = tempfile.mkstemp(prefix=".stack-", dir=home)
    try:
        with os.fdopen(fd, "w") as output:
            output.write(
                f"MULTICA_DB_PASSWORD={secrets.token_hex(32)}\n"
                f"MULTICA_JWT_SECRET={secrets.token_hex(32)}\n"
                f"MULTICA_WEB_PORT={web_port}\n"
                f"MULTICA_API_PORT={api_port}\n"
            )
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, file)
        except FileExistsError:
            if not _private_environment(file):
                raise ValueError("Stack environment disappeared during initialization.") from None
    finally:
        os.unlink(temporary)
    return file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    args = parser.parse_args()
    try:
        print(initialize(args.home))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Setup stopped: {error}\n")


if __name__ == "__main__":
    main()
