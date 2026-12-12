"""Configuration shared by the CLI and model benchmark."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

AGENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = AGENT_DIR.parent
PROVIDERS = ("cloud", "local")


def local_env() -> dict[str, str]:
    path = AGENT_DIR / ".env"
    if not path.is_file():
        return {}
    values = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = raw.strip().partition("=")
        if not sep or key.lstrip().startswith("#"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[0] == value[-1]:
            value = value[1:-1]
        values[key.strip()] = value
    return values


@dataclass(frozen=True)
class Settings:
    provider: str
    api_base: str = field(default="", repr=False)
    api_key: str = field(default="", repr=False)
    model: str = ""
    database_url: str = field(default="", repr=False)
    manifest_path: Path = PROJECT_ROOT / "artifacts" / "latest.json"
    request_timeout: float = 90.0
    env_prefix: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, provider: str | None = None, *, endpoint: str | None = None) -> Settings:
        values = local_env()

        def get(name, default=""):
            return os.environ.get(name, values.get(name, default)).strip()

        selected = (provider or get("AGENT_PROVIDER") or "cloud").lower()
        if selected not in PROVIDERS:
            raise ValueError("AGENT_PROVIDER 必须是 cloud 或 local")
        timeout = float(get("AGENT_REQUEST_TIMEOUT") or "90")
        if not math.isfinite(timeout) or not 1 <= timeout <= 600:
            raise ValueError("AGENT_REQUEST_TIMEOUT 必须在 1 到 600 秒之间")
        prefix = f"AGENT_{endpoint or selected.upper()}"
        manifest = get("AGENT_MANIFEST") or "artifacts/latest.json"
        return cls(selected, get(f"{prefix}_API_BASE").rstrip("/"), get(f"{prefix}_API_KEY"),
                   get(f"{prefix}_MODEL"), get("CATALOG_DATABASE_URL"), PROJECT_ROOT / manifest,
                   timeout, prefix)

    def validate_provider(self) -> None:
        values = {"API_BASE": self.api_base, "MODEL": self.model}
        if self.provider == "cloud":
            values["API_KEY"] = self.api_key
        prefix = self.env_prefix or f"AGENT_{self.provider.upper()}"
        missing = [f"{prefix}_{key}" for key, value in values.items() if not value]
        if missing:
            raise ValueError("模型尚未配置，缺少 " + ", ".join(missing))
        url = urlsplit(self.api_base)
        if not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("API_BASE 应为不带账号、查询参数或片段的 HTTP(S) 地址")
        if url.scheme != "https" and not (self.provider == "local" and url.scheme == "http"
                                           and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("云端 API 使用 HTTPS，本地回环地址可以使用 HTTP")
