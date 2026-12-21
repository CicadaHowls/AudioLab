// SPDX-License-Identifier: GPL-3.0-or-later
// Reports the active KWin window to AudioLab so game-rule detection works for
// native Wayland windows. The periodic heartbeat lets a restarted AudioLab
// instance pick up the current focus immediately.
const SERVICE = "org.audiolab.Focus";
const PATH = "/Focus";
const IFACE = "org.audiolab.Focus";

function reportFocus() {
    const w = workspace.activeWindow;
    const pid = w ? (w.pid || 0) : 0;
    const wmClass = w ? String(w.resourceClass || "") : "";
    const title = w ? String(w.caption || "") : "";
    callDBus(SERVICE, PATH, IFACE, "Update", pid, wmClass, title);
}

// Keep the timer as a global: a block-scoped timer can be collected after
// script evaluation and then the heartbeat silently stops.
var focusTimer = new QTimer();
focusTimer.interval = 2000;
focusTimer.timeout.connect(reportFocus);
focusTimer.start();
workspace.windowActivated.connect(reportFocus);
for (const window of workspace.windowList ? workspace.windowList() : workspace.stackingOrder) {
    window.captionChanged.connect(reportFocus);
}
workspace.windowAdded.connect(function(window) {
    window.captionChanged.connect(reportFocus);
});
reportFocus();
