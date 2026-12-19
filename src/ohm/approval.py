"""
approval.py — Approve or deny Claude Code permission requests from the watch.

Flow
----
1. Claude Code runs the ``oh-my-wrist approve`` hook on ``PermissionRequest``
   (see :mod:`ohm.approval_relay`).  The hook sends an ``approval_request``
   message to the daemon and keeps the socket open waiting for an answer.
2. The daemon hands the request to :class:`ApprovalBroker`, which assigns a
   1..255 id, encodes a compact frame (:func:`encode_approval_frame`) and
   pushes it to the watch on ``APPROVAL_CHAR_UUID``.
3. The watch shows the request; the user presses START (allow) or BACK (deny)
   and the watch writes ``[APPROVAL_RESP_MAGIC, id, decision]`` back to the
   same characteristic.
4. :meth:`ApprovalBroker.handle_response` resolves the waiting request and the
   daemon replies to the hook, which prints the ``PermissionRequest`` decision
   JSON for Claude Code.

When the watch is not connected, the request times out, or the hook goes away
(the user answered in the terminal first), the request resolves to ``None``
and the watch is told to clear its prompt.  ``None`` means "no decision": the
hook prints nothing and Claude Code's normal terminal prompt decides.

Only one request is shown on the watch at a time.  Others wait in FIFO order
(their own timeouts keep running).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlparse

from ohm.protocol import (
    APPROVAL_DECISION_ALLOW,
    APPROVAL_DECISION_DENY,
    APPROVAL_KIND_BASH,
    APPROVAL_KIND_CLEAR,
    APPROVAL_KIND_EDIT,
    APPROVAL_KIND_MCP,
    APPROVAL_KIND_OTHER,
    APPROVAL_KIND_WEB,
    APPROVAL_RESP_MAGIC,
    ENTRY_TEXT_MAX,
    PROTOCOL_VERSION,
)

APPROVAL_TEXT_MAX = ENTRY_TEXT_MAX

Decision = str  # "allow" | "deny"

_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_WEB_TOOLS = {"WebFetch", "WebSearch"}


# ---------------------------------------------------------------------------
# Frame encoding / decoding
# ---------------------------------------------------------------------------


def _truncate_utf8(text: str, max_bytes: int) -> bytes:
    """Encode *text* as UTF-8, cut to *max_bytes* without splitting a char."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return raw
    return raw[:max_bytes].decode("utf-8", errors="ignore").encode("utf-8")


def summarize_request(
    tool_name: str | None, tool_input: dict | None
) -> tuple[int, str]:
    """Return ``(kind, text)`` describing a permission request for the watch."""
    tool = (tool_name or "").strip()
    inp = tool_input if isinstance(tool_input, dict) else {}

    if tool == "Bash":
        cmd = " ".join(str(inp.get("command") or "").split())
        return APPROVAL_KIND_BASH, cmd or "Bash"

    if tool in _EDIT_TOOLS:
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return APPROVAL_KIND_EDIT, name or tool

    if tool in _WEB_TOOLS:
        url = str(inp.get("url") or "")
        if url:
            host = urlparse(url).netloc or url
            return APPROVAL_KIND_WEB, host
        query = " ".join(str(inp.get("query") or "").split())
        return APPROVAL_KIND_WEB, query or tool

    if tool.startswith("mcp__"):
        parts = tool.split("__")
        return APPROVAL_KIND_MCP, parts[-1] if len(parts) >= 3 else tool

    return APPROVAL_KIND_OTHER, tool or "?"


def encode_approval_frame(req_id: int, kind: int, text: str) -> bytes:
    """Encode one approval frame: ``[ver, id, kind, len, text…]``."""
    body = (
        _truncate_utf8(text, APPROVAL_TEXT_MAX) if kind != APPROVAL_KIND_CLEAR else b""
    )
    return bytes([PROTOCOL_VERSION, req_id & 0xFF, kind & 0xFF, len(body)]) + body


CLEAR_FRAME = encode_approval_frame(0, APPROVAL_KIND_CLEAR, "")


def decode_approval_response(raw: bytes) -> tuple[int, Decision] | None:
    """Decode a watch write ``[magic, id, decision]``; None when malformed."""
    if len(raw) != 3 or raw[0] != APPROVAL_RESP_MAGIC or raw[1] == 0:
        return None
    if raw[2] == APPROVAL_DECISION_ALLOW:
        return raw[1], "allow"
    if raw[2] == APPROVAL_DECISION_DENY:
        return raw[1], "deny"
    return None


# ---------------------------------------------------------------------------
# Broker
# ---------------------------------------------------------------------------


@dataclass
class _Pending:
    req_id: int
    kind: int
    text: str
    future: asyncio.Future = field(repr=False)

    @property
    def frame(self) -> bytes:
        return encode_approval_frame(self.req_id, self.kind, self.text)


class ApprovalBroker:
    """Queue of pending permission requests; one is shown on the watch at a time.

    ``push_frame`` is called with the frame the watch should display whenever
    the head of the queue changes (``CLEAR_FRAME`` when the queue empties).
    """

    def __init__(self, push_frame: Callable[[bytes], None]) -> None:
        self._push_frame = push_frame
        self._queue: list[_Pending] = []
        self._last_id = 0
        self._current_frame = CLEAR_FRAME

    @property
    def current_frame(self) -> bytes:
        return self._current_frame

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    def _alloc_id(self) -> int:
        in_use = {p.req_id for p in self._queue}
        for _ in range(255):
            self._last_id = self._last_id % 255 + 1
            if self._last_id not in in_use:
                return self._last_id
        raise RuntimeError("too many pending approval requests")

    def _show(self, frame: bytes) -> None:
        self._current_frame = frame
        try:
            self._push_frame(frame)
        except Exception:
            pass

    async def request(
        self, tool_name: str | None, tool_input: dict | None, timeout: float
    ) -> Decision | None:
        """Ask the watch; return "allow", "deny", or None (no decision).

        Cancelling the awaiting task (e.g. the hook disconnected) removes the
        request and clears the watch prompt.
        """
        kind, text = summarize_request(tool_name, tool_input)
        loop = asyncio.get_running_loop()
        pending = _Pending(self._alloc_id(), kind, text, loop.create_future())
        self._queue.append(pending)
        if self._queue[0] is pending:
            self._show(pending.frame)
        try:
            return await asyncio.wait_for(asyncio.shield(pending.future), timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._remove(pending)

    def _remove(self, pending: _Pending) -> None:
        if pending not in self._queue:
            return
        was_head = self._queue[0] is pending
        self._queue.remove(pending)
        if not pending.future.done():
            pending.future.cancel()
        if was_head:
            self._show(self._queue[0].frame if self._queue else CLEAR_FRAME)

    def handle_response(self, raw: bytes) -> bool:
        """Apply a watch write.  Returns True when it resolved a request."""
        decoded = decode_approval_response(raw)
        if decoded is None or not self._queue:
            return False
        req_id, decision = decoded
        head = self._queue[0]
        if head.req_id != req_id or head.future.done():
            return False
        head.future.set_result(decision)
        return True

    def cancel_all(self) -> None:
        """Resolve every pending request as "no decision" (watch went away)."""
        for p in list(self._queue):
            if not p.future.done():
                p.future.set_result(None)
