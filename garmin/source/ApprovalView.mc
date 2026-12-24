// ApprovalView.mc — Full-screen Claude Code permission prompt.
//
//   [ claude.approve ]          ← header, chrome gray
//        bash                   ← request kind, amber
//    rm -rf build               ← command / file / host (up to 18 bytes)
//    START allow                ← green
//    BACK deny                  ← amber
//
// Pushed by ApprovalModel.applyFrame and popped by ApprovalModel.dismiss.
// Only START (allow) and BACK (deny) act; taps, swipes and the menu are
// swallowed so the prompt can't be closed without an answer.

using Toybox.Graphics;
using Toybox.System;
using Toybox.WatchUi;

class ApprovalView extends WatchUi.View {
    function initialize() {
        View.initialize();
    }

    function onLayout(dc) {}

    function onUpdate(dc) {
        var w = dc.getWidth();
        var h = dc.getHeight();
        var shape = System.getDeviceSettings().screenShape;

        dc.setColor(Palette.bg(), Palette.bg());
        dc.clear();

        var center = Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER;

        dc.setColor(Palette.chrome(), Graphics.COLOR_TRANSPARENT);
        dc.drawText(
            w / 2,
            h * 0.14,
            Graphics.FONT_XTINY,
            WatchUi.loadResource(Rez.Strings.ApprovalHeader),
            center
        );

        dc.setColor(Palette.active(), Graphics.COLOR_TRANSPARENT);
        dc.drawText(
            w / 2,
            h * 0.3,
            Graphics.FONT_SMALL,
            ApprovalModel.kindLabel(),
            center
        );

        var textY = (h * 0.46).toNumber();
        var avail = (TextUtil.getChordWidth(w, h, textY, shape) * 0.9).toNumber();
        dc.setColor(Palette.text(), Graphics.COLOR_TRANSPARENT);
        dc.drawText(
            w / 2,
            textY,
            Graphics.FONT_SMALL,
            TextUtil.fitMiddleTruncate(
                dc,
                ApprovalModel.getText(),
                Graphics.FONT_SMALL,
                avail
            ),
            center
        );

        var state = ApprovalModel.getState();
        if (state == ApprovalModel.STATE_SENDING) {
            dc.setColor(Palette.chrome(), Graphics.COLOR_TRANSPARENT);
            dc.drawText(
                w / 2,
                h * 0.7,
                Graphics.FONT_XTINY,
                WatchUi.loadResource(Rez.Strings.ApprovalSending),
                center
            );
            return;
        }

        if (state == ApprovalModel.STATE_FAILED) {
            dc.setColor(Palette.active(), Graphics.COLOR_TRANSPARENT);
            dc.drawText(
                w / 2,
                h * 0.6,
                Graphics.FONT_XTINY,
                WatchUi.loadResource(Rez.Strings.ApprovalFailed),
                center
            );
        }

        dc.setColor(Palette.done(), Graphics.COLOR_TRANSPARENT);
        dc.drawText(
            w / 2,
            h * 0.72,
            Graphics.FONT_TINY,
            WatchUi.loadResource(Rez.Strings.ApprovalAllowHint),
            center
        );
        dc.setColor(Palette.active(), Graphics.COLOR_TRANSPARENT);
        dc.drawText(
            w / 2,
            h * 0.85,
            Graphics.FONT_TINY,
            WatchUi.loadResource(Rez.Strings.ApprovalDenyHint),
            center
        );
    }
}

class ApprovalDelegate extends WatchUi.BehaviorDelegate {
    function initialize() {
        BehaviorDelegate.initialize();
    }

    // START / SELECT — allow.
    function onSelect() {
        ApprovalModel.answer(ApprovalModel.DECISION_ALLOW);
        return true;
    }

    // BACK — deny.  Returning true keeps the view on screen; it closes once
    // the answer is delivered.
    function onBack() {
        ApprovalModel.answer(ApprovalModel.DECISION_DENY);
        return true;
    }

    // Swallow everything else so a stray touch can't answer or close it.
    function onTap(evt) {
        return true;
    }

    function onMenu() {
        return true;
    }

    function onNextPage() {
        return true;
    }

    function onPreviousPage() {
        return true;
    }
}
