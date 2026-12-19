"""
approval_relay.py — Claude Code ``PermissionRequest`` hook that lets the user
allow or deny a tool call by pressing a button on the watch.

Behaviour
---------
1. Read the PermissionRequest JSON from stdin.
2. Send an ``approval_request`` message to the daemon and wait for its reply
   (the daemon answers at once with no decision when no watch is connected).
3. On ``allow`` / ``deny`` print the PermissionRequest decision JSON.
4. On anything else (daemon down, timeout, no watch, feature disabled, bad
   input) print nothing and exit 0, so Claude Code's own terminal prompt
   decides — the hook never blocks or denies by accident.

Claude Code shows its terminal prompt while this hook runs; whichever answers
first wins.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

from ohm.protocol import CanonicalIpcMessage, request_from_daemon

# Extra slack on top of the daemon-side timeout for the IPC round trip.
_IPC_SLACK_S = 5.0

DENY_MESSAGE = "Denied from the watch."


def _read_stdin() -> dict:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_decision_output(decision: str) -> dict | None:
    """Return the hook stdout JSON for *decision*, or None for no decision."""
    if decision == "allow":
        body: dict = {"behavior": "allow"}
    elif decision == "deny":
        body = {"behavior": "deny", "message": DENY_MESSAGE}
    else:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": body,
        }
    }


async def _ask_daemon(payload: dict) -> str | None:
    from ohm.config import load_config

    cfg = load_config()
    if not cfg.approval_enabled:
        return None
    tool_input = payload.get("tool_input")
    msg = CanonicalIpcMessage(
        provider="claude",
        provider_event="PermissionRequest",
        canonical_event="approval_request",
        session_id=payload.get("session_id"),
        tool_name=payload.get("tool_name"),
        ts=time.time(),
        meta={
            "tool_input": tool_input if isinstance(tool_input, dict) else {},
            "timeout_s": cfg.approval_timeout_s,
        },
    )
    reply = await request_from_daemon(msg, cfg.approval_timeout_s + _IPC_SLACK_S)
    if not reply:
        return None
    decision = reply.get("decision")
    return decision if decision in ("allow", "deny") else None


def main() -> None:
    """Entry point: always exits 0; prints a decision only on allow/deny."""
    payload = _read_stdin()
    decision = None
    if payload.get("hook_event_name", "PermissionRequest") == "PermissionRequest":
        try:
            decision = asyncio.run(_ask_daemon(payload))
        except Exception:
            decision = None
    out = build_decision_output(decision) if decision else None
    if out is not None:
        sys.stdout.write(json.dumps(out))
        sys.stdout.flush()
    sys.exit(0)


if __name__ == "__main__":
    main()
