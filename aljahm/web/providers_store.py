"""Stores reusable provider profiles (base URL, model and API key) on disk, so a key need not be re-pasted each run.

The API key is written only here, at 0600, and is never returned by `list` — callers read it with `key` when they
start a run and feed it to the existing per-run secret path. A corrupted file raises rather than silently losing
profiles.
"""

import json
import os
import threading
import uuid
from pathlib import Path

from aljahm.jsontypes import JsonObject

MAX_NAME = 80
PROVIDERS = ("ollama", "openai")


class ProfileError(ValueError):
    pass


class ProviderStore:
    """Reads and writes data/providers.json. One instance per server; writes are serialised and atomic."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _read(self) -> dict[str, JsonObject]:
        if not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ProfileError(f"the provider profiles file at {self._path} is unreadable: {error}") from error
        if not isinstance(raw, dict):
            raise ProfileError(f"the provider profiles file at {self._path} is not a JSON object")
        return {name: profile for name, profile in raw.items() if isinstance(profile, dict)}

    def _write(self, profiles: dict[str, JsonObject]) -> None:
        temporary = self._path.with_name(f".{self._path.name}.{uuid.uuid4().hex}.part")
        temporary.write_text(json.dumps(profiles, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self._path)

    def list(self) -> list[JsonObject]:
        """Every profile without its key, newest name order, safe to return to the browser."""
        with self._lock:
            profiles = self._read()
        return [
            {
                "name": name,
                "provider": str(profile.get("provider", "openai")),
                "base_url": str(profile.get("base_url", "")),
                "model": str(profile.get("model", "")),
                "context_window": profile.get("context_window"),
            }
            for name, profile in sorted(profiles.items())
        ]

    def key(self, name: str) -> str | None:
        """The stored API key for a profile, or None if there is no such profile. Never exposed over the API."""
        with self._lock:
            profiles = self._read()
        profile = profiles.get(name)
        if profile is None:
            return None
        return str(profile.get("api_key", ""))

    def save(self, profile: JsonObject) -> JsonObject:
        name = str(profile.get("name", "")).strip()
        if not name or len(name) > MAX_NAME:
            raise ProfileError("a profile needs a name of 1 to 80 characters")
        provider = str(profile.get("provider", "openai"))
        if provider not in PROVIDERS:
            raise ProfileError(f"provider must be one of {', '.join(PROVIDERS)}")
        base_url = str(profile.get("base_url", "")).strip()
        if not base_url:
            raise ProfileError("a profile needs a base URL")
        context_window = profile.get("context_window")
        if context_window is not None and not (isinstance(context_window, int) and not isinstance(context_window, bool)):
            raise ProfileError("context_window must be a whole number of tokens, or omitted")
        stored: JsonObject = {
            "name": name,
            "provider": provider,
            "base_url": base_url,
            "model": str(profile.get("model", "")).strip(),
            "context_window": context_window,
            "api_key": str(profile.get("api_key", "")),
        }
        with self._lock:
            profiles = self._read()
            profiles[name] = stored
            self._write(profiles)
        return {key: value for key, value in stored.items() if key != "api_key"}

    def delete(self, name: str) -> None:
        with self._lock:
            profiles = self._read()
            if name in profiles:
                del profiles[name]
                self._write(profiles)
