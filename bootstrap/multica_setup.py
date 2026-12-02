"""Create private, reusable secrets for the native local Multica stack."""

import argparse
import os
from pathlib import Path
import secrets
import tempfile


DEFAULT_HOME = Path.home() / ".local/share/ralph-multica"


def initialize(home, web_port=3001, api_port=8081):
    home = Path(home).expanduser()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    file = home / "stack.env"
    if file.exists():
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
            pass
    finally:
        os.unlink(temporary)
    return file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    args = parser.parse_args()
    print(initialize(args.home))


if __name__ == "__main__":
    main()
