import argparse
import getpass
import re

from sqlalchemy import select

from app.auth.security import hash_password, validate_password
from app.database import SessionLocal
from app.models import User


def create_admin() -> None:
    username = input("Administrator username: ").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", username):
        raise SystemExit("Username must be 3-64 ASCII letters, numbers, '.', '_' or '-'")

    password = getpass.getpass("Administrator password: ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    try:
        validate_password(password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    with SessionLocal() as db:
        existing_admin = db.scalar(select(User.id).where(User.role == "admin").limit(1))
        if existing_admin is not None:
            raise SystemExit("An administrator already exists")
        if db.scalar(select(User.id).where(User.username == username)) is not None:
            raise SystemExit("That username already exists")
        db.add(User(username=username, password_hash=hash_password(password), role="admin"))
        db.commit()
    print("Administrator account created.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage local Powerdeck accounts")
    parser.add_argument("command", choices=["create-admin"])
    args = parser.parse_args()
    if args.command == "create-admin":
        create_admin()


if __name__ == "__main__":
    main()
