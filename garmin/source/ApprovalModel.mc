// ApprovalModel.mc — Claude Code permission request shown on the watch.
//
// The daemon notifies APPROVAL_CHAR_UUID with a frame shaped like a history
// frame (see src/ohm/approval.py):
//
//   +--------+--------+--------+--------+----------------+
//   | ver:1  | id:1   | kind:1 | len:1  | text: len B    |
//   +--------+--------+--------+--------+----------------+
//
// kind 0 clears the prompt.  Any other kind opens ApprovalView; START sends
// "allow", BACK sends "deny" by writing [0xA5, id, decision] back to the
// same characteristic.  If the write fails the prompt stays up so the user
// can press again; if nobody answers, the desktop falls back to the normal
// terminal prompt after its timeout.

using Toybox.Application;
using Toybox.Attention;
using Toybox.WatchUi;

module ApprovalModel {
    const KIND_CLEAR = 0x00;
    const KIND_BASH = 0x01;
    const KIND_EDIT = 0x02;
    const KIND_WEB = 0x03;
    const KIND_MCP = 0x04;

    const RESP_MAGIC = 0xa5;
    const DECISION_ALLOW = 0x01;
    const DECISION_DENY = 0x02;

    const STATE_PENDING = 0;
    const STATE_SENDING = 1;
    const STATE_FAILED = 2;

    var _reqId = 0;
    var _kind = KIND_CLEAR;
    var _text = "";
    var _state = STATE_PENDING;
    var _showing = false;

    function getText() {
        return _text;
    }

    function getState() {
        return _state;
    }

    function kindLabel() {
        if (_kind == KIND_BASH) {
            return "bash";
        }
        if (_kind == KIND_EDIT) {
            return "edit";
        }
        if (_kind == KIND_WEB) {
            return "web";
        }
        if (_kind == KIND_MCP) {
            return "mcp";
        }
        return "tool";
    }

    // Apply a decoded frame ({:icon => id, :flags => kind, :text}).
    // Reuses HistoryDecoder because the header layout is identical.
    function applyFrame(frame) {
        var reqId = frame[:icon];
        var kind = frame[:flags];
        if (kind == KIND_CLEAR || reqId == 0) {
            dismiss();
            return;
        }
        if (reqId == _reqId && _showing) {
            // Re-sent copy of the prompt already on screen (reconnect).
            return;
        }
        _reqId = reqId;
        _kind = kind;
        _text = frame[:text];
        _state = STATE_PENDING;
        if (!_showing) {
            _showing = true;
            WatchUi.pushView(
                new ApprovalView(),
                new ApprovalDelegate(),
                WatchUi.SLIDE_UP
            );
        }
        _vibrate();
        WatchUi.requestUpdate();
    }

    // START / BACK pressed on ApprovalView.
    function answer(decision) {
        if (!_showing || _state == STATE_SENDING) {
            return;
        }
        var ble = Application.getApp().bleDelegate;
        var ok = false;
        if (ble != null) {
            ok = ble.sendApprovalDecision(_reqId, decision);
        }
        _state = ok ? STATE_SENDING : STATE_FAILED;
        WatchUi.requestUpdate();
    }

    // Called from BleDelegate.onCharacteristicWrite.
    function onWriteResult(success) {
        if (_state != STATE_SENDING) {
            return;
        }
        if (success) {
            dismiss();
        } else {
            _state = STATE_FAILED;
            WatchUi.requestUpdate();
        }
    }

    // Close the prompt (cleared by the daemon, answered, or link lost).
    function dismiss() {
        _reqId = 0;
        _kind = KIND_CLEAR;
        _text = "";
        _state = STATE_PENDING;
        if (_showing) {
            _showing = false;
            WatchUi.popView(WatchUi.SLIDE_DOWN);
        }
    }

    function _vibrate() {
        if (!(Attention has :vibrate)) {
            return;
        }
        Attention.vibrate([
            new Attention.VibeProfile(100, 250),
            new Attention.VibeProfile(0, 120),
            new Attention.VibeProfile(100, 250),
        ]);
    }
}
