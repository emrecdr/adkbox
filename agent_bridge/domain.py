from __future__ import annotations

import fnmatch
import keyword
import math
import re
from collections.abc import Mapping
from dataclasses import astuple, dataclass, field
from enum import IntEnum
from pathlib import Path, PurePosixPath

_VALID_APP_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*$")
# These names match a pattern below but hold no secret. `cacert.pem` has public certificates, and
# most Python environments contain it.
_ALLOWED_FILE_NAMES = frozenset(
    {".env.example", ".env.sample", ".env.template", ".env.dist", "cacert.pem"}
)
# File names that hold secrets by convention, in lower case. A script could send them to a model.
_SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_*_sk",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    ".netrc",
    "_netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    "credentials.json",
    "application_default_credentials.json",
    "service-account*.json",
    "service_account*.json",
    "*.tfstate",
    "*.tfstate.*",
    "*.tfvars",
)
_SECRET_FILE_RE = re.compile("|".join(map(fnmatch.translate, _SECRET_FILE_PATTERNS)))


# The name of a variable shows that its value is a secret. An app can use any model provider, or
# another service, for example with AZURE_OPENAI_API_KEY or DATABASE_PASSWORD.
_SECRET_NAME_ENDINGS = (
    "_KEY",
    "_SECRET",
    "_TOKEN",
    "_PASSWORD",
    "_PAT",
    "_CONNECTION_STRING",
)


def secret_values(environment: Mapping[str, str]) -> tuple[str, ...]:
    """Return the values that must never be printed."""
    return tuple(
        value.strip()
        for name, value in environment.items()
        if name.upper().endswith(_SECRET_NAME_ENDINGS)
    )


def redact(text: str, secrets: tuple[str, ...]) -> str:
    """Replace every secret in `text`; very short values are skipped, they match normal text."""
    for secret in secrets:
        if len(secret) >= 4:
            text = text.replace(secret, "[REDACTED]")
    return text


class MountConfigurationError(ValueError):
    """Raised when sandbox mount definitions violate safety or filesystem invariants."""


class ExitStatus(IntEnum):
    """Deterministic process exit codes for sandbox script runs."""

    OK = 0
    RUNTIME_ERROR = 1
    VALIDATION_ERROR = 2


@dataclass(frozen=True, slots=True, order=True)
class AppName:
    """Validated identifier for a standalone ADK application and virtual submodule."""

    value: str

    def __post_init__(self) -> None:
        if (
            self.value == "user"
            or keyword.iskeyword(self.value)
            or not _VALID_APP_NAME_RE.match(self.value)
        ):
            raise ValueError(
                f"Invalid ADK app name '{self.value}': must be a valid non-keyword Python "
                "identifier starting with a letter (letters, digits, underscores) and not 'user'."
            )

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class AppProgram:
    """One app that the user allows, with the only environment variables that its process gets."""

    name: AppName
    apps_dir: Path
    environment: Mapping[str, str] = field(repr=False)  # It can hold a key.


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """Model calls and tokens of one app in one run. Output includes thinking tokens."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: ModelUsage) -> ModelUsage:
        return ModelUsage(
            self.calls + other.calls,
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
        )


@dataclass(frozen=True, slots=True)
class ReadOnlyMount:
    """Immutable mapping from a real host directory to a virtual POSIX path in Monty."""

    host_dir: Path
    virtual_path: str

    def __post_init__(self) -> None:
        raw = self.virtual_path
        if not raw.startswith("/") or raw.startswith("//"):
            raise MountConfigurationError(
                f"Virtual mount path must be a non-root absolute POSIX path: '{raw}'"
            )
        segments = [seg for seg in raw.split("/") if seg]
        if not segments or any(seg in {".", ".."} for seg in segments):
            raise MountConfigurationError(
                "Virtual mount path must be a normalized non-root absolute POSIX path "
                f"without '.' or '..' segments: '{raw}'"
            )
        object.__setattr__(self, "host_dir", self.host_dir.resolve())
        object.__setattr__(self, "virtual_path", "/" + "/".join(segments))


def _is_secret_file(name: str) -> bool:
    """Match secret files in any letter case, except the names in `_ALLOWED_FILE_NAMES`."""
    name = name.casefold()
    return name not in _ALLOWED_FILE_NAMES and _SECRET_FILE_RE.match(name) is not None


def _find_secret_file(root: Path) -> Path | None:
    """Return the first secret file under `root`; scripts can read every subfolder."""
    for dir_path, dir_names, file_names in root.walk():
        dir_names.sort()
        for file_name in sorted(file_names):
            if _is_secret_file(file_name):
                return dir_path / file_name
    return None


def validate_disjoint_mounts(
    mounts: tuple[ReadOnlyMount, ...],
    *,
    forbidden_roots: tuple[Path, ...] = (),
) -> None:
    """Ensure mounts exist, stay disjoint, and never expose forbidden roots or secret files."""
    resolved_forbidden = tuple(root.resolve() for root in forbidden_roots)
    resolved_items: list[tuple[Path, PurePosixPath]] = []
    for mount in mounts:
        # Listing also finds a folder that exists but that the system does not let us read.
        try:
            next(mount.host_dir.iterdir(), None)
        except OSError as exc:
            raise MountConfigurationError(
                f"Cannot read the directory {mount.host_dir}: {exc.strerror}"
            ) from exc
        if (secret_file := _find_secret_file(mount.host_dir)) is not None:
            raise MountConfigurationError(
                f"Refusing to mount '{mount.host_dir}': it contains the secret file "
                f"'{secret_file.relative_to(mount.host_dir)}'."
            )
        for forbidden in resolved_forbidden:
            if forbidden.is_relative_to(mount.host_dir):
                raise MountConfigurationError(
                    f"Refusing to mount forbidden root or ancestor directory: {mount.host_dir}"
                )
        vpath = PurePosixPath(mount.virtual_path)
        for prev_host, prev_vpath in resolved_items:
            if vpath.is_relative_to(prev_vpath) or prev_vpath.is_relative_to(vpath):
                raise MountConfigurationError(
                    f"Overlapping virtual mount paths: '{vpath}' and '{prev_vpath}'"
                )
            if mount.host_dir.is_relative_to(prev_host) or prev_host.is_relative_to(mount.host_dir):
                raise MountConfigurationError(
                    f"Overlapping host mount directories: '{mount.host_dir}' and '{prev_host}'"
                )
        resolved_items.append((mount.host_dir, vpath))


@dataclass(frozen=True, slots=True)
class SandboxQuota:
    """Resource bounds enforced on each sandboxed Python execution."""

    max_memory_bytes: int = 32_000_000
    max_feed_duration_secs: float = 5.0
    max_recursion_depth: int = 100
    max_suspensions: int = 1000
    max_output_bytes: int = 65_536
    max_wall_duration_secs: float = 600.0

    def __post_init__(self) -> None:
        if not all(0 < limit < math.inf for limit in astuple(self)):
            raise ValueError("All SandboxQuota limits must be positive finite numbers.")


@dataclass(frozen=True, slots=True)
class HostCallPolicy:
    """Bounds for outbound host ADK invocations. Each one can cost money."""

    max_concurrency: int = 8
    call_timeout_secs: float = 120.0
    max_calls: int = 50

    def __post_init__(self) -> None:
        if min(self.max_concurrency, self.max_calls) < 1:
            raise ValueError("HostCallPolicy requires max_concurrency and max_calls >= 1.")
        if not 0 < self.call_timeout_secs < math.inf:
            raise ValueError("HostCallPolicy requires a finite timeout > 0.")


@dataclass(frozen=True, slots=True)
class SandboxRequest:
    """Command object describing a single sandbox script execution."""

    code: str
    args: tuple[str, ...] = ()
    piped_text: str = ""
    mounts: tuple[ReadOnlyMount, ...] = ()
    quota: SandboxQuota = field(default_factory=SandboxQuota)
    forbidden_roots: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    """Immutable result of running a sandbox script."""

    exit_code: ExitStatus
    stdout: str = ""
    stderr: str = ""
