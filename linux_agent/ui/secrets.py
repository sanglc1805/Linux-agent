"""OS keyring integration for provider API keys.

Secrets are stored through the operating system keyring (Python ``keyring`` /
Secret Service or the ``secret-tool`` CLI). There is deliberately no plaintext
fallback: when no keyring is available the UI reports that and keeps using
environment variables read-only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any, Protocol

SERVICE_NAME = "linux-agent"
PROVIDER_ENV = {
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
}


class SecretStoreError(RuntimeError):
    """The OS keyring could not complete an operation."""


class KeyringBackend(Protocol):
    name: str
    available: bool

    def get(self, service: str, username: str) -> str | None: ...

    def set(self, service: str, username: str, secret: str) -> None: ...

    def delete(self, service: str, username: str) -> None: ...


class MemoryKeyringBackend:
    """In-memory backend used by tests; never used by the running app."""

    name = "memory (test)"
    available = True

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set(self, service: str, username: str, secret: str) -> None:
        self.values[(service, username)] = secret

    def delete(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class SystemKeyringBackend:
    """Resolve the real OS keyring lazily so headless tests keep working."""

    def __init__(self) -> None:
        self._kind: str | None = None
        self._backend: Any = None
        self.name = "unavailable"
        self._detect()

    def _detect(self) -> None:
        try:
            import keyring  # type: ignore[import-not-found]

            backend = keyring.get_keyring()
            module = type(backend).__module__.lower()
            if "fail" not in module and "null" not in module:
                self._kind = "python-keyring"
                self._backend = backend
                self.name = f"python-keyring ({type(backend).__name__})"
                return
        except Exception:
            pass
        if shutil.which("secret-tool"):
            self._kind = "secret-tool"
            self.name = "secret-tool (libsecret)"
            return
        self._kind = None
        self._backend = None
        self.name = "unavailable"

    @property
    def available(self) -> bool:
        return self._kind is not None

    def _require(self) -> None:
        if not self.available:
            raise SecretStoreError(
                "No OS keyring is available. Install the 'keyring' package or "
                "libsecret's secret-tool, and make sure a Secret Service is running."
            )

    def get(self, service: str, username: str) -> str | None:
        self._require()
        if self._kind == "python-keyring":
            try:
                value = self._backend.get_password(service, username)
            except Exception as exc:
                raise SecretStoreError(f"OS keyring read failed: {type(exc).__name__}: {exc}") from exc
            return str(value) if value else None
        try:
            proc = subprocess.run(
                ["secret-tool", "lookup", "service", service, "username", username],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SecretStoreError(f"secret-tool failed: {exc}") from exc
        if proc.returncode != 0:
            return None
        value = proc.stdout.strip()
        return value or None

    def set(self, service: str, username: str, secret: str) -> None:
        self._require()
        if self._kind == "python-keyring":
            try:
                self._backend.set_password(service, username, secret)
            except Exception as exc:
                raise SecretStoreError(f"OS keyring write failed: {type(exc).__name__}: {exc}") from exc
            return
        try:
            proc = subprocess.run(
                [
                    "secret-tool",
                    "store",
                    "--label",
                    f"Linux Agent ({username})",
                    "service",
                    service,
                    "username",
                    username,
                ],
                input=secret,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SecretStoreError(f"secret-tool failed: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()[:200]
            raise SecretStoreError(f"secret-tool could not store the key: {detail or 'unknown error'}")

    def delete(self, service: str, username: str) -> None:
        self._require()
        if self._kind == "python-keyring":
            try:
                self._backend.delete_password(service, username)
            except Exception as exc:
                # Deleting a missing key is not an error for our callers.
                if "not found" not in str(exc).lower() and "password" not in type(exc).__name__.lower():
                    raise SecretStoreError(
                        f"OS keyring delete failed: {type(exc).__name__}: {exc}"
                    ) from exc
            return
        try:
            subprocess.run(
                ["secret-tool", "clear", "service", service, "username", username],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SecretStoreError(f"secret-tool failed: {exc}") from exc


class SecretStore:
    """Provider API-key lookup with keyring-first precedence."""

    def __init__(
        self,
        backend: KeyringBackend | None = None,
        service: str = SERVICE_NAME,
    ) -> None:
        self.backend: KeyringBackend = backend or SystemKeyringBackend()
        self.service = service

    @staticmethod
    def env_var(provider: str) -> str:
        return PROVIDER_ENV.get(provider, f"{provider.upper()}_API_KEY")

    def get_from_keyring(self, provider: str) -> str | None:
        if not self.backend.available:
            return None
        try:
            value = self.backend.get(self.service, provider)
        except SecretStoreError:
            return None
        return value or None

    def get(self, provider: str) -> str | None:
        value = self.get_from_keyring(provider)
        if value:
            return value
        env_value = os.environ.get(self.env_var(provider))
        return env_value or None

    def status(self, provider: str) -> dict[str, Any]:
        keyring_value = self.get_from_keyring(provider)
        env_value = os.environ.get(self.env_var(provider)) or ""
        if keyring_value:
            source = "keyring"
        elif env_value:
            source = "environment"
        else:
            source = "missing"
        return {
            "provider": provider,
            "env_var": self.env_var(provider),
            "source": source,
            "configured": source != "missing",
            "keyring_configured": bool(keyring_value),
            "keyring_available": bool(self.backend.available),
            "keyring_backend": self.backend.name,
            "env_configured": bool(env_value),
        }

    def set(self, provider: str, api_key: str) -> dict[str, Any]:
        if not self.backend.available:
            raise SecretStoreError(
                "No OS keyring is available on this host. Install the 'keyring' "
                "package or libsecret's secret-tool, then try again."
            )
        try:
            self.backend.set(self.service, provider, api_key)
        except SecretStoreError:
            raise
        except Exception as exc:
            raise SecretStoreError(f"OS keyring write failed: {type(exc).__name__}: {exc}") from exc
        return self.status(provider)

    def delete(self, provider: str) -> dict[str, Any]:
        if not self.backend.available:
            raise SecretStoreError("No OS keyring is available on this host.")
        try:
            self.backend.delete(self.service, provider)
        except SecretStoreError:
            raise
        except Exception as exc:
            raise SecretStoreError(f"OS keyring delete failed: {type(exc).__name__}: {exc}") from exc
        return self.status(provider)
