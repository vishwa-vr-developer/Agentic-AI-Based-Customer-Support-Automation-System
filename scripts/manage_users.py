"""Create API accounts and set passwords (there is no self-registration).

Usage (from the repository root):
    python scripts/manage_users.py set-password admin@example.com
    python scripts/manage_users.py create new.agent@example.com --name "New Agent" --role SUPPORT_AGENT

The password is asked for twice and never shown, logged or taken from the command line.
For automation, ``--password-stdin`` reads it from standard input:
    printf '%s' "$PASSWORD" | python scripts/manage_users.py set-password user@example.com --password-stdin
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.exceptions import AppError  # noqa: E402
from app.database.session import session_scope  # noqa: E402
from app.models import UserRole  # noqa: E402
from app.repositories import user_repository  # noqa: E402
from app.services import auth_service  # noqa: E402


def ask_password(from_stdin: bool = False) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("New password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise SystemExit("The passwords do not match.")
    return password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    change = commands.add_parser("set-password")
    change.add_argument("email")
    create = commands.add_parser("create")
    create.add_argument("email")
    create.add_argument("--name", required=True)
    create.add_argument("--role", required=True, choices=[r.value for r in UserRole])
    for command in (change, create):
        command.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    args = parser.parse_args()

    try:
        with session_scope() as session:
            if args.command == "set-password":
                user = user_repository.get_by_email(session, args.email)
                if user is None:
                    print("No account with that email.", file=sys.stderr)
                    return 1
                auth_service.set_password(session, user, ask_password(args.password_stdin))
            else:
                auth_service.create_user(
                    session, email=args.email, full_name=args.name,
                    role=UserRole(args.role), password=ask_password(args.password_stdin),
                )
    except AppError as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # database problems: no driver details (they can hold the URL)
        print(f"Failed: {type(exc).__name__} (is the database set up and migrated?)", file=sys.stderr)
        return 1
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
