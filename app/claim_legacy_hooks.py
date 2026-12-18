"""Give hooks that existed before Phase 8 an owner.

Before accounts existed hooks had no owner, so the Phase 8 migration leaves
hooks.user_id empty. Those hooks keep receiving webhooks and relaying, but
no account can see or edit them until someone claims them:

    python -m app.claim_legacy_hooks --email you@example.com

You must already have registered that account. The command only touches hooks
that have no owner; it never takes a hook away from another user.
"""

import argparse
import sys

from sqlalchemy import update
from sqlmodel import Session

from app.database.connection import get_engine
from app.models.hook import Hook
from app.repositories import user_repository
from app.services.auth_service import normalize_email


def claim(session: Session, email: str) -> int | None:
    """Assign every unowned hook to the user. Returns how many, or None if there
    is no such user."""
    user = user_repository.get_by_email(session, normalize_email(email))
    if user is None:
        return None
    result = session.execute(
        update(Hook).where(Hook.user_id.is_(None)).values(user_id=user.id)
    )
    session.commit()
    return result.rowcount


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assign hooks without an owner to a user.")
    parser.add_argument("--email", required=True, help="the registered email of the new owner")
    args = parser.parse_args(argv)
    with Session(get_engine()) as session:
        count = claim(session, args.email)
    if count is None:
        print("No user with that email. Register in the dashboard first.", file=sys.stderr)
        return 1
    print(f"Assigned {count} hook(s) to {normalize_email(args.email)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
