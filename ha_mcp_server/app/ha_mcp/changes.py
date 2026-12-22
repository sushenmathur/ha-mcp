"""Pending-change store: the plan -> confirm -> apply safety model.

Every write is first *planned*. Planning computes a diff against the live state and records
a fingerprint of that state. Applying a change is a separate tool call (which the plugin's
PreToolUse hook always routes to a user permission prompt). Before applying, the live state
is fingerprinted again; if anything changed since the plan, the apply is refused.
Changes are single-use and expire.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import yaml

DEFAULT_TTL_SECONDS = 15 * 60
MAX_PENDING = 50


def fingerprint(value: Any) -> str:
    """Stable hash of a JSON-like value (None means 'does not exist')."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def to_yaml(value: Any) -> str:
    if value is None:
        return ""
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, default_flow_style=False)


def unified_diff(before: Any, after: Any, label: str) -> str:
    before_lines = to_yaml(before).splitlines(keepends=True)
    after_lines = to_yaml(after).splitlines(keepends=True)
    diff = "".join(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"{label} (current)" if before is not None else "/dev/null",
            tofile=f"{label} (planned)" if after is not None else "/dev/null",
        )
    )
    return diff or "(no differences)"


# Re-reads the live state the change depends on; must return the same shape as at plan time.
Snapshot = Callable[[], Awaitable[Any]]
Executor = Callable[[], Awaitable[Any]]


@dataclass
class PendingChange:
    change_id: str
    kind: str
    target: str
    summary: str
    diff: str
    warnings: list[str]
    base_fingerprint: str
    snapshot: Snapshot = field(repr=False)
    execute: Executor = field(repr=False)
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0

    def describe(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "kind": self.kind,
            "target": self.target,
            "summary": self.summary,
            "warnings": self.warnings,
            "expires_in_seconds": max(0, int(self.expires_at - time.time())),
        }


class ChangeError(RuntimeError):
    pass


class ChangeStore:
    def __init__(self, ttl_seconds: int = DEFAULT_TTL_SECONDS, clock: Callable[[], float] = time.time):
        self.ttl = ttl_seconds
        self.clock = clock
        self._pending: dict[str, PendingChange] = {}

    def _purge(self) -> None:
        now = self.clock()
        for cid in [cid for cid, ch in self._pending.items() if ch.expires_at <= now]:
            del self._pending[cid]

    def add(
        self,
        *,
        kind: str,
        target: str,
        summary: str,
        diff: str,
        base: Any,
        snapshot: Snapshot,
        execute: Executor,
        warnings: list[str] | None = None,
    ) -> PendingChange:
        self._purge()
        if len(self._pending) >= MAX_PENDING:
            raise ChangeError(
                f"Too many pending changes ({MAX_PENDING}). Apply or cancel some first."
            )
        now = self.clock()
        change = PendingChange(
            change_id="chg_" + secrets.token_hex(4),
            kind=kind,
            target=target,
            summary=summary,
            diff=diff,
            warnings=list(warnings or []),
            base_fingerprint=fingerprint(base),
            snapshot=snapshot,
            execute=execute,
            created_at=now,
            expires_at=now + self.ttl,
        )
        self._pending[change.change_id] = change
        return change

    def list(self) -> list[PendingChange]:
        self._purge()
        return sorted(self._pending.values(), key=lambda c: c.created_at)

    def get(self, change_id: str) -> PendingChange:
        self._purge()
        change = self._pending.get(change_id)
        if change is None:
            raise ChangeError(
                f"No pending change '{change_id}'. It may have expired, been applied or been "
                "cancelled. Plan the change again."
            )
        return change

    def cancel(self, change_id: str) -> bool:
        return self._pending.pop(change_id, None) is not None

    async def apply(self, change_id: str) -> tuple[PendingChange, Any]:
        self._purge()
        change = self._pending.pop(change_id, None)  # single use, even if it fails
        if change is None:
            raise ChangeError(
                f"No pending change '{change_id}'. It may have expired, been applied or been "
                "cancelled. Plan the change again."
            )
        current = await change.snapshot()
        if fingerprint(current) != change.base_fingerprint:
            raise ChangeError(
                f"{change.target} changed in Home Assistant after this plan was made. Nothing was "
                "applied. Plan the change again and review the new diff."
            )
        result = await change.execute()
        return change, result
