"""Typed errors (Phase 1). The legacy code raises bare ValueError;
new code raises these so callers can tell a bad provider name from a
bad task file from a broken run."""

from __future__ import annotations


class ExtractEvalError(Exception):
    """Base class for all ExtractEval errors."""


class UnknownProviderError(ExtractEvalError):
    """No provider with this name is registered."""


class UnknownTaskError(ExtractEvalError):
    """No task file exists at this path, or it does not parse."""


class UnknownRuleError(ExtractEvalError):
    """A task YAML names a validation rule the engine does not know."""


class InvalidTransitionError(ExtractEvalError):
    """The state machine was asked for an illegal transition."""


class VerificationFailedError(ExtractEvalError):
    """A deterministic verification check failed on an eval run."""


class NotFoundError(ExtractEvalError):
    """A run or review item with this id does not exist."""


class AlreadyDecidedError(ExtractEvalError):
    """A review item already has a decision; deciding twice is a conflict."""
