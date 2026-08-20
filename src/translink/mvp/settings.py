"""Local settings and deliberately narrow credential boundary."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from translink.providers import ProxyAPIConfig


@dataclass(frozen=True, slots=True)
class AppSettings:
    base_url: str = "https://openai.api.proxyapi.ru/v1"
    model: str = "openai/gpt-5.6-luna"


class SettingsStore:
    def __init__(self, data_root: Path) -> None:
        self.path = data_root / "settings.json"

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            return AppSettings(**json.loads(self.path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, TypeError):
            return AppSettings()

    def save(self, settings: AppSettings) -> None:
        self.path.write_text(json.dumps(asdict(settings), ensure_ascii=False), encoding="utf-8")

    def proxy_config(self) -> ProxyAPIConfig | None:
        settings = self.load()
        key = os.getenv("PROXYAPI_API_KEY")
        if not key:
            return None
        return ProxyAPIConfig(api_key=key, base_url=settings.base_url, model=settings.model)


def save_runtime_api_key(api_key: str) -> None:
    """Use a process environment on development hosts; avoid plaintext file storage.

    A packaged Windows build can add the optional Credential Manager bridge; if
    it is absent the UI keeps the key only for this running process and explains
    that a credential-store capable build is required for persistent storage.
    """
    if not api_key.strip():
        raise ValueError("API key is empty")
    os.environ["PROXYAPI_API_KEY"] = api_key.strip()
    if sys.platform == "win32":
        try:
            import win32cred  # type: ignore[import-not-found]

            win32cred.CredWrite(
                {
                    "Type": win32cred.CRED_TYPE_GENERIC,
                    "TargetName": "TranslinkTranslator/ProxyAPI",
                    "UserName": "ProxyAPI",
                    "CredentialBlob": api_key.encode(),
                    "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                },
                0,
            )
        except ImportError:
            # No plaintext fallback: the key remains process-only.
            return
