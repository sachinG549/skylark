"""App settings (~/.skylark/settings.json) and API keys (macOS login Keychain, via /usr/bin/security).

Keys never touch a file: they live in the Keychain and are handed to the model client through this process's
environment when a request starts."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

PATH = Path.home() / ".skylark" / "settings.json"
SERVICE = {"anthropic": "skylark.anthropic-api-key", "gemini": "skylark.gemini-api-key"}
ENV = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}

MODELS = [  # (provider string, menu title)
    ("anthropic:claude-haiku-5-5", "Claude Haiku 5.5 (fastest, cheapest)"),
    ("anthropic:claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("gemini", "Gemini (free tier, auto-picks a Flash model)"),
    ("tree", "No model: accessibility tree only"),
]


@dataclass
class Settings:
    provider: str = "anthropic:claude-haiku-5-5"
    live: bool = False          # False = dry run: show where it would act, never click
    welcomed: bool = False

    @classmethod
    def load(cls) -> "Settings":
        try:
            d = json.loads(PATH.read_text())
            return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        except Exception:  # noqa: BLE001 - first run or a corrupt file: defaults
            return cls()

    def save(self) -> None:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(asdict(self), indent=1))

    @property
    def vendor(self) -> str:
        return self.provider.split(":", 1)[0]

    @property
    def title(self) -> str:
        return next((t for p, t in MODELS if p == self.provider), self.provider)


def get_key(vendor: str) -> str | None:
    if vendor not in SERVICE:
        return None
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE[vendor], "-a", "skylark", "-w"],
                       capture_output=True, text=True)
    key = r.stdout.strip()
    return key or None


def set_key(vendor: str, key: str) -> bool:
    r = subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", SERVICE[vendor], "-a", "skylark",
                        "-w", key], capture_output=True, text=True)
    return r.returncode == 0


def export_key(vendor: str) -> bool:
    """Put a usable key (environment, else Keychain) into the environment for this request."""
    if vendor not in ENV:
        return True
    from .setup import key_format_problem
    for key in (os.environ.get(ENV[vendor], ""), get_key(vendor) or ""):
        if key and key_format_problem(vendor, key) is None:
            os.environ[ENV[vendor]] = key
            return True
    os.environ.pop(ENV[vendor], None)
    return False
