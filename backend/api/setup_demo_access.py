"""create fake user credentials in the ignored .env without displaying them."""

# file flow:
# prepare distinct local demo tokens without printing their values or changing database
# grants.

from io import StringIO
from pathlib import Path
from secrets import token_urlsafe

from dotenv import dotenv_values

from backend.api.auth import PERMISSIONS, TokenAuthenticator


def main():
    path = Path(__file__).resolve().parents[2] / ".env"
    existing = dotenv_values(path)
    tokens = {
        role: existing.get(f"IOT_{role.upper()}_TOKEN") or token_urlsafe(32) for role in PERMISSIONS
    }
    TokenAuthenticator(tokens)
    # write once, preserving non-token settings and comments. some windows editors
    # permit in-place writes but lock the file against dotenv's atomic replacement.
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    updates = {f"IOT_{role.upper()}_TOKEN": token for role, token in tokens.items()}
    lines, seen = [], set()
    for line in text.splitlines():
        key = line.split("=", 1)[0].strip()
        if key in updates and "=" in line:
            lines.append(key + "='" + updates[key] + "'")
            seen.add(key)
        else:
            lines.append(line)
    lines.extend(key + "='" + value + "'" for key, value in updates.items() if key not in seen)
    rendered = "\n".join(lines) + "\n"
    expected = dict(existing) | updates
    if dict(dotenv_values(stream=StringIO(rendered))) != expected:
        raise RuntimeError("refusing to write a configuration that changes unrelated settings")
    path.write_text(rendered, encoding="utf-8")
    print("demo credentials saved to private .env; existing credentials were preserved")
    print("noah: write only; sami: read only; admin: read and write")


if __name__ == "__main__":
    main()
