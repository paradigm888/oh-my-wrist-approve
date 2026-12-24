"""
test_approval.py — Watch-side approval of Claude Code permission requests.

Covers the frame codec, the ApprovalBroker queue, the daemon wiring
(GATT write → decision, IPC reply, disconnect handling) and the
``oh-my-wrist approve`` hook output, including an end-to-end round trip over
a real Unix socket.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ohm import approval_relay
from ohm.approval import (
    CLEAR_FRAME,
    ApprovalBroker,
    decode_approval_response,
    encode_approval_frame,
    summarize_request,
)
from ohm.ble_daemon import BleDaemon
from ohm.config import Config
from ohm.protocol import (
    APPROVAL_CHAR_UUID,
    APPROVAL_DECISION_ALLOW,
    APPROVAL_DECISION_DENY,
    APPROVAL_KIND_BASH,
    APPROVAL_KIND_CLEAR,
    APPROVAL_KIND_EDIT,
    APPROVAL_KIND_MCP,
    APPROVAL_KIND_OTHER,
    APPROVAL_KIND_WEB,
    APPROVAL_RESP_MAGIC,
    MAX_FRAME_LEN,
    PROTOCOL_VERSION,
    CanonicalIpcMessage,
)


def _resp(req_id: int, decision: int) -> bytes:
    return bytes([APPROVAL_RESP_MAGIC, req_id, decision])


def _cfg(**over) -> Config:
    return Config({"approval_enabled": True, "approval_timeout_s": 60, **over})


# ---------------------------------------------------------------------------
# Codec
# ---------------------------------------------------------------------------


class TestSummarize:
    def test_bash_uses_collapsed_command(self):
        assert summarize_request("Bash", {"command": "rm  -rf\n build"}) == (
            APPROVAL_KIND_BASH,
            "rm -rf build",
        )

    def test_edit_uses_file_basename(self):
        assert summarize_request("Edit", {"file_path": "/a/b/main.py"}) == (
            APPROVAL_KIND_EDIT,
            "main.py",
        )

    def test_windows_path_basename(self):
        assert summarize_request("Write", {"file_path": r"C:\x\y.txt"})[1] == "y.txt"

    def test_webfetch_uses_host(self):
        assert summarize_request("WebFetch", {"url": "https://example.com/a?b"}) == (
            APPROVAL_KIND_WEB,
            "example.com",
        )

    def test_mcp_uses_tool_part(self):
        assert summarize_request("mcp__github__create_issue", {}) == (
            APPROVAL_KIND_MCP,
            "create_issue",
        )

    def test_other_tool_name(self):
        assert summarize_request("Skill", None) == (APPROVAL_KIND_OTHER, "Skill")


class TestFrames:
    def test_frame_layout(self):
        frame = encode_approval_frame(7, APPROVAL_KIND_BASH, "ls")
        assert frame == bytes([PROTOCOL_VERSION, 7, APPROVAL_KIND_BASH, 2]) + b"ls"

    def test_frame_fits_max_len(self):
        frame = encode_approval_frame(1, APPROVAL_KIND_BASH, "x" * 100)
        assert len(frame) == MAX_FRAME_LEN

    def test_truncation_keeps_valid_utf8(self):
        frame = encode_approval_frame(1, APPROVAL_KIND_BASH, "刪除" * 10)
        frame[4:].decode("utf-8")  # must not raise
        assert len(frame) <= MAX_FRAME_LEN

    def test_clear_frame(self):
        assert CLEAR_FRAME == bytes([PROTOCOL_VERSION, 0, APPROVAL_KIND_CLEAR, 0])

    def test_decode_allow_and_deny(self):
        assert decode_approval_response(_resp(3, APPROVAL_DECISION_ALLOW)) == (
            3,
            "allow",
        )
        assert decode_approval_response(_resp(3, APPROVAL_DECISION_DENY)) == (
            3,
            "deny",
        )

    @pytest.mark.parametrize(
        "raw", [b"", b"\x01\x00", bytes([0xA5, 0, 1]), bytes([0xA5, 1, 9]), b"\x00" * 3]
    )
    def test_decode_rejects_malformed(self, raw):
        assert decode_approval_response(raw) is None


# ---------------------------------------------------------------------------
# Broker
# ---------------------------------------------------------------------------


class TestBroker:
    async def test_allow_resolves_request_and_clears(self):
        frames: list[bytes] = []
        broker = ApprovalBroker(frames.append)
        task = asyncio.ensure_future(broker.request("Bash", {"command": "ls"}, 5))
        await asyncio.sleep(0)
        req_id = frames[-1][1]
        assert broker.handle_response(_resp(req_id, APPROVAL_DECISION_ALLOW))
        assert await task == "allow"
        assert frames[-1] == CLEAR_FRAME
        assert broker.pending_count == 0

    async def test_timeout_returns_none(self):
        frames: list[bytes] = []
        broker = ApprovalBroker(frames.append)
        assert await broker.request("Bash", {"command": "ls"}, 0.01) is None
        assert frames[-1] == CLEAR_FRAME

    async def test_wrong_id_ignored(self):
        broker = ApprovalBroker(lambda f: None)
        task = asyncio.ensure_future(broker.request("Bash", {}, 0.05))
        await asyncio.sleep(0)
        assert not broker.handle_response(_resp(99, APPROVAL_DECISION_ALLOW))
        assert await task is None

    async def test_fifo_shows_next_request(self):
        frames: list[bytes] = []
        broker = ApprovalBroker(frames.append)
        t1 = asyncio.ensure_future(broker.request("Bash", {"command": "a"}, 5))
        t2 = asyncio.ensure_future(broker.request("Bash", {"command": "b"}, 5))
        await asyncio.sleep(0)
        assert frames[-1].endswith(b"a")
        broker.handle_response(_resp(frames[-1][1], APPROVAL_DECISION_DENY))
        assert await t1 == "deny"
        assert frames[-1].endswith(b"b")
        broker.handle_response(_resp(frames[-1][1], APPROVAL_DECISION_ALLOW))
        assert await t2 == "allow"
        assert frames[-1] == CLEAR_FRAME

    async def test_cancel_clears_watch(self):
        frames: list[bytes] = []
        broker = ApprovalBroker(frames.append)
        task = asyncio.ensure_future(broker.request("Bash", {}, 5))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert frames[-1] == CLEAR_FRAME
        assert broker.pending_count == 0

    async def test_cancel_all_returns_none(self):
        broker = ApprovalBroker(lambda f: None)
        task = asyncio.ensure_future(broker.request("Bash", {}, 5))
        await asyncio.sleep(0)
        broker.cancel_all()
        assert await task is None


# ---------------------------------------------------------------------------
# Daemon wiring
# ---------------------------------------------------------------------------


def _ready_daemon() -> tuple[BleDaemon, MagicMock, dict]:
    daemon = BleDaemon()
    chars: dict[str, MagicMock] = {}

    def _get(uuid):
        return chars.setdefault(uuid, MagicMock())

    server = MagicMock()
    server.get_characteristic.side_effect = _get
    daemon._server = server
    daemon._device_connected = True
    daemon._has_subscribers = True
    return daemon, server, chars


def _approval_msg(timeout_s: int = 5) -> CanonicalIpcMessage:
    return CanonicalIpcMessage(
        provider="claude",
        provider_event="PermissionRequest",
        canonical_event="approval_request",
        tool_name="Bash",
        meta={"tool_input": {"command": "rm -rf build"}, "timeout_s": timeout_s},
    )


def _write_char():
    ch = MagicMock()
    ch.uuid = APPROVAL_CHAR_UUID
    return ch


class TestDaemon:
    async def test_watch_answer_resolves_decision(self):
        daemon, _, chars = _ready_daemon()
        daemon._loop = asyncio.get_running_loop()
        with patch("ohm.ble_daemon.load_config", return_value=_cfg()):
            task = asyncio.ensure_future(daemon._decide_approval(_approval_msg()))
            await asyncio.sleep(0.01)
            frame = bytes(chars[APPROVAL_CHAR_UUID].value)
            assert frame[2] == APPROVAL_KIND_BASH and frame.endswith(b"rm -rf build")
            daemon._handle_write(_write_char(), _resp(frame[1], APPROVAL_DECISION_DENY))
            assert await task == "deny"
        assert bytes(chars[APPROVAL_CHAR_UUID].value) == CLEAR_FRAME

    async def test_no_watch_returns_none_immediately(self):
        daemon, _, _ = _ready_daemon()
        daemon._device_connected = False
        with patch("ohm.ble_daemon.load_config", return_value=_cfg()):
            assert await daemon._decide_approval(_approval_msg()) is None

    async def test_disabled_returns_none(self):
        daemon, _, _ = _ready_daemon()
        with patch(
            "ohm.ble_daemon.load_config",
            return_value=_cfg(approval_enabled=False),
        ):
            assert await daemon._decide_approval(_approval_msg()) is None

    async def test_hook_disconnect_withdraws_request(self):
        daemon, _, chars = _ready_daemon()
        gone = asyncio.get_running_loop().create_future()
        with patch("ohm.ble_daemon.load_config", return_value=_cfg()):
            task = asyncio.ensure_future(
                daemon._decide_approval(_approval_msg(), disconnected=gone)
            )
            await asyncio.sleep(0.01)
            gone.set_result(b"")
            assert await task is None
        assert bytes(chars[APPROVAL_CHAR_UUID].value) == CLEAR_FRAME

    def test_response_not_treated_as_cccd(self):
        daemon, _, _ = _ready_daemon()
        daemon._handle_write(_write_char(), _resp(1, APPROVAL_DECISION_ALLOW))
        assert daemon._deferred_push_handle is None

    def test_read_returns_current_frame(self):
        daemon, _, _ = _ready_daemon()
        ch = MagicMock()
        ch.uuid = APPROVAL_CHAR_UUID
        assert bytes(daemon._handle_read(ch)) == CLEAR_FRAME


# ---------------------------------------------------------------------------
# Hook output
# ---------------------------------------------------------------------------


class TestHookOutput:
    def test_allow_output(self):
        assert approval_relay.build_decision_output("allow") == {
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow"},
            }
        }

    def test_deny_output_has_message(self):
        out = approval_relay.build_decision_output("deny")
        assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"
        assert out["hookSpecificOutput"]["decision"]["message"]

    def test_none_output(self):
        assert approval_relay.build_decision_output("") is None

    def _run_main(self, monkeypatch, payload: dict) -> str:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        with pytest.raises(SystemExit) as exc:
            approval_relay.main()
        assert exc.value.code == 0
        return out.getvalue()

    def test_daemon_down_prints_nothing(self, monkeypatch):
        async def _boom(*a, **k):
            raise ConnectionRefusedError

        monkeypatch.setattr(approval_relay, "request_from_daemon", _boom)
        with patch("ohm.config.load_config", return_value=_cfg()):
            out = self._run_main(
                monkeypatch,
                {"hook_event_name": "PermissionRequest", "tool_name": "Bash"},
            )
        assert out == ""

    def test_allow_prints_decision(self, monkeypatch):
        async def _reply(*a, **k):
            return {"decision": "allow"}

        monkeypatch.setattr(approval_relay, "request_from_daemon", _reply)
        with patch("ohm.config.load_config", return_value=_cfg()):
            out = self._run_main(
                monkeypatch,
                {"hook_event_name": "PermissionRequest", "tool_name": "Bash"},
            )
        assert json.loads(out)["hookSpecificOutput"]["decision"]["behavior"] == "allow"

    def test_disabled_skips_daemon(self, monkeypatch):
        called = []

        async def _reply(*a, **k):
            called.append(1)
            return {"decision": "allow"}

        monkeypatch.setattr(approval_relay, "request_from_daemon", _reply)
        with patch("ohm.config.load_config", return_value=_cfg(approval_enabled=False)):
            out = self._run_main(monkeypatch, {"hook_event_name": "PermissionRequest"})
        assert out == "" and not called


# ---------------------------------------------------------------------------
# End-to-end over a real Unix socket
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket transport")
class TestEndToEnd:
    async def test_hook_gets_watch_decision(self):
        tmp = Path(tempfile.mkdtemp(prefix="ohm", dir="/tmp"))
        sock = str(tmp / "s.sock")
        daemon, _, chars = _ready_daemon()
        daemon._loop = asyncio.get_running_loop()
        try:
            with (
                patch("ohm.ble_daemon.SOCKET_PATH", sock),
                patch("ohm.protocol.SOCKET_PATH", sock),
                patch("ohm.ble_daemon.load_config", return_value=_cfg()),
                patch("ohm.config.load_config", return_value=_cfg()),
            ):
                server = await daemon._start_unix_server()
                async with server:
                    hook = asyncio.ensure_future(
                        approval_relay._ask_daemon(
                            {"tool_name": "Bash", "tool_input": {"command": "ls"}}
                        )
                    )
                    for _ in range(100):
                        await asyncio.sleep(0.01)
                        val = chars.get(APPROVAL_CHAR_UUID)
                        if val is not None and bytes(val.value) != CLEAR_FRAME:
                            break
                    frame = bytes(chars[APPROVAL_CHAR_UUID].value)
                    assert frame.endswith(b"ls")
                    daemon._handle_write(
                        _write_char(), _resp(frame[1], APPROVAL_DECISION_ALLOW)
                    )
                    assert await asyncio.wait_for(hook, 2) == "allow"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
