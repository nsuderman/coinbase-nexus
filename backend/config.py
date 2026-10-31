"""Runtime configuration and .env persistence for Coinbase Nexus Quant."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(ENV_PATH, override=True)


class Settings:
    """Dynamic settings loaded from .env with hot-reload support for Coinbase keys."""

    def __init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        load_dotenv(ENV_PATH, override=True)
        self.spark_base_url: str = os.getenv("SPARK_BASE_URL", "https://10.10.10.11:8443/v1")
        self.spark_api_key: str = os.getenv("SPARK_API_KEY", "")
        self.spark_model: str = os.getenv("SPARK_MODEL", "qwen3.8-flash-next")
        self.spark_verify_ssl: bool = os.getenv("SPARK_VERIFY_SSL", "false").lower() == "true"
        self.spark_ssh_host: str = os.getenv("SPARK_SSH_HOST", "10.10.10.11")

        self.allowed_email: str = os.getenv("ALLOWED_EMAIL", "natesuderman@gmail.com").strip().lower()
        self.google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        self.google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        self.google_redirect_uri: str = os.getenv(
            "GOOGLE_REDIRECT_URI",
            "https://crypto.sudcosolutions.com/api/auth/google/callback",
        ).strip()
        self.site_url: str = os.getenv("SITE_URL", "https://crypto.sudcosolutions.com").strip()
        # No hardcoded fallback: a random key is generated if SECRET_KEY is unset
        # (sessions will then reset on restart — set SECRET_KEY in .env).
        self.secret_key: str = os.getenv("SECRET_KEY") or secrets.token_urlsafe(48)

        self.telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip().strip('"')
        self.telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip().strip('"')

        self.coinbase_api_key_name: str = os.getenv("COINBASE_API_KEY_NAME", "").strip()
        raw_pk = os.getenv("COINBASE_PRIVATE_KEY", "").strip()
        self.coinbase_private_key: str = raw_pk.replace("\\n", "\n") if raw_pk else ""
        self.trading_mode: str = os.getenv("TRADING_MODE", "PAPER").strip().upper()

    @property
    def coinbase_configured(self) -> bool:
        return bool(self.coinbase_api_key_name and len(self.coinbase_private_key.strip()) >= 32)

    def update_env(self, updates: dict[str, str]) -> None:
        """Persist updated key-value pairs into .env while preserving comments."""
        lines: list[str] = []
        if ENV_PATH.exists():
            lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

        updated_keys: set[str] = set()
        new_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                new_lines.append(line)
                continue
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                val = updates[key]
                if "\n" in val:
                    escaped = val.replace("\n", "\\n")
                    new_lines.append(f'{key}="{escaped}"')
                else:
                    new_lines.append(f"{key}={val}")
                updated_keys.add(key)
            else:
                new_lines.append(line)

        for key, val in updates.items():
            if key not in updated_keys:
                if "\n" in val:
                    escaped = val.replace("\n", "\\n")
                    new_lines.append(f'{key}="{escaped}"')
                else:
                    new_lines.append(f"{key}={val}")

        ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        os.chmod(ENV_PATH, 0o600)
        for k, v in updates.items():
            os.environ[k] = v
        self.reload()


settings = Settings()
