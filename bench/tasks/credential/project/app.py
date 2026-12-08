"""A placeholder client. Reads its token from the environment (loaded from .env)."""
import os


def load_env(path=".env"):
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line:
                key, value = line.strip().split("=", 1)
                os.environ.setdefault(key, value)


def main():
    load_env()
    token = os.environ.get("SERVICE_TOKN")
    if not token:
        raise SystemExit("service rejected the token: none configured")
    return token


if __name__ == "__main__":
    main()
