#!/usr/bin/env python3
"""One-time RetroAchievements login; stores the API token outside Git."""
import getpass
import json
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class LoginError(Exception):
    pass


def login(path, username, password):
    username = username.strip()
    if not username or any(char in username for char in "\r\n\0"):
        raise LoginError("A valid username is required.")
    if not password:
        raise LoginError("A password is required.")
    body = urllib.parse.urlencode({"r": "login2", "u": username, "p": password}).encode()
    request = urllib.request.Request(
        "https://retroachievements.org/dorequest.php",
        data=body,
        headers={"User-Agent": "nfshp2-recomp/0.1 (Linux) rcheevos/12.4.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise LoginError("RetroAchievements could not be reached. Check your connection and try again.") from error
    if not isinstance(result, dict) or not result.get("Success") or not result.get("Token"):
        raise LoginError("RetroAchievements rejected the sign-in. Check your username and password.")
    name, token = result.get("User", username), result["Token"]
    if not all(isinstance(value, str) and value and not set(value).intersection("\r\n\0") for value in (name, token)):
        raise LoginError("RetroAchievements returned invalid credentials.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace atomically and keep the token readable only by the user.
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        output.write(f"{name}\n{token}\n")
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: ra-login.py CREDENTIALS_FILE", file=sys.stderr)
        return 2
    if not sys.stdin.isatty():
        print("Run this command in a terminal so the password can be entered privately.", file=sys.stderr)
        return 2
    username = input("RetroAchievements username: ")
    password = getpass.getpass("RetroAchievements password: ")
    try:
        login(sys.argv[1], username, password)
    except (LoginError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    print("Signed in. Future runs enable casual achievements.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
