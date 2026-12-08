"""Configure the statistics-only password without printing or committing it."""
import getpass
import os
from pathlib import Path

import bcrypt
from dotenv import dotenv_values


def main():
    path = Path(".env")
    content = path.read_text() if path.exists() else ""
    if dotenv_values(path).get("NADREE_STATS_PASSWORD_HASH"):
        raise SystemExit("Statistics password already configured. Existing value was preserved.")
    password = getpass.getpass("Statistics password: ")
    if not password or len(password.encode()) > 72:
        raise SystemExit("Password must contain 1 to 72 UTF-8 bytes.")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match; no changes made.")
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a") as file:
        file.write(("\n" if content and not content.endswith("\n") else "") + "\nNADREE_STATS_PASSWORD_HASH='" + hashed + "'\n")
    print("Statistics password configured for admin. Restart nadree-api to activate.")


if __name__ == "__main__":
    main()
