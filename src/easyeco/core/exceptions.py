"""Domain exceptions and deterministic exit codes for EasyECO."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Process exit codes mandated by EasyECO workflow states."""

    EXIT_SUCCESS = 0
    EXIT_INTERNAL_ERROR = 1
    EXIT_INVALID_INPUT = 2
    EXIT_SAFETY_BLOCKED = 3
    EXIT_VERIFY_FAILED = 4


class EasyECOError(Exception):
    """Base error carrying a deterministic exit code and symbolic name."""

    exit_code: ExitCode = ExitCode.EXIT_INTERNAL_ERROR
    code_name: str = "EXIT_INTERNAL_ERROR"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class InvalidInputError(EasyECOError):
    """Raised on missing, corrupted, or structurally invalid .eprj3 inputs."""

    exit_code = ExitCode.EXIT_INVALID_INPUT
    code_name = "EXIT_INVALID_INPUT"


class SafetyBlockedError(EasyECOError):
    """Raised when an operation violates a deterministic safety rule."""

    exit_code = ExitCode.EXIT_SAFETY_BLOCKED
    code_name = "EXIT_SAFETY_BLOCKED"


class VerifyFailedError(EasyECOError):
    """Raised when CLI or topological verification fails after retries."""

    exit_code = ExitCode.EXIT_VERIFY_FAILED
    code_name = "EXIT_VERIFY_FAILED"


class CliUnavailableError(EasyECOError):
    """Raised when the JLCEDA Pro CLI executable or bridge cannot be invoked."""

    exit_code = ExitCode.EXIT_VERIFY_FAILED
    code_name = "EXIT_VERIFY_FAILED"
