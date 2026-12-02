#!/bin/bash
# Keep the read-only test desktop available between browser sessions and router reboots.
set -eu
umask 077
runtime="$HOME/.router-viewer"
export DISPLAY=:93
export XAUTHORITY="$runtime/Xauthority"
mkdir -p "$runtime"

viewer_ready() {
    [[ -S "$runtime/vnc.sock" ]] && xdpyinfo >/dev/null 2>&1 || return 1
    # A cached noVNC page can load even when the desktop has gone away.
    /usr/bin/python3 - "$1" 2>/dev/null <<'PY'
import socket
import sys
from websockify.websocket import WebSocket

socket.setdefaulttimeout(1)
connection = WebSocket()
try:
    connection.connect(f"ws://127.0.0.1:{int(sys.argv[1])}/websockify", protocols=["binary"])
    banner = connection.recv()
    sys.exit(0 if banner and banner.startswith(b"RFB ") else 1)
finally:
    if connection.socket is not None:
        connection.socket.close()
PY
}

if [[ ${1:-} == serve ]]; then
    exec 9>"$runtime/desktop.lock"
    flock -n 9 || exit 0
    touch "$XAUTHORITY"
    xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
    Xtigervnc "$DISPLAY" -desktop 'EDGE Router test browser' -geometry 1680x1050 -depth 24 \
        -nolisten tcp -noreset -auth "$XAUTHORITY" -SecurityTypes None -rfbport -1 \
        -rfbunixpath "$runtime/vnc.sock" -AcceptKeyEvents=0 -AcceptPointerEvents=0 \
        -AcceptCutText=0 -SendCutText=0 -AcceptSetDesktopSize=0 9>&- &
    desktop=$!
    viewer=
    wm=
    trap 'kill "$desktop" ${viewer:+"$viewer"} ${wm:+"$wm"} 2>/dev/null || true' EXIT
    trap 'exit 0' TERM INT
    for ((attempt=0; attempt<100; attempt++)); do
        if xdpyinfo >/dev/null 2>&1; then break; fi
        kill -0 "$desktop" || exit 1
        sleep 0.1
    done
    xdpyinfo >/dev/null
    openbox --sm-disable 9>&- &
    wm=$!
    # Host networking shares ports with local applications, including VS Code's forwarder.
    for port in {6080..6089}; do
        [[ -z $(ss -H -ltn "sport = :$port") ]] || continue
        /usr/bin/websockify --web /usr/share/novnc --unix-target "$runtime/vnc.sock" "127.0.0.1:$port" 9>&- &
        viewer=$!
        for ((attempt=0; attempt<30; attempt++)); do
            kill -0 "$viewer" 2>/dev/null || break
            if viewer_ready "$port"; then
                printf '%s\n' "$port" > "$runtime/port.tmp"
                mv "$runtime/port.tmp" "$runtime/port"
                wait -n "$desktop" "$viewer"
                exit $?
            fi
            sleep 0.1
        done
        kill "$viewer" 2>/dev/null || true
        wait "$viewer" || true
        viewer=
        kill -0 "$desktop" || exit 1
    done
    echo 'Could not start the noVNC bridge on loopback ports 6080–6089.' >&2
    exit 1
fi

show_viewer() {
    local port=6080
    if [[ -s "$runtime/port" ]]; then read -r port < "$runtime/port"; fi
    if [[ $port =~ ^608[0-9]$ ]] && viewer_ready "$port"; then
        echo "EDGE Router test browser: http://127.0.0.1:$port/vnc.html?autoconnect=1&resize=scale"
        return 0
    fi
    return 1
}

show_viewer && exit 0
# A completed VS Code lifecycle command or closed terminal may release its process group.
nohup setsid "$0" serve </dev/null >>"$runtime/viewer.log" 2>&1 &
for ((attempt=0; attempt<100; attempt++)); do
    show_viewer && exit 0
    sleep 0.1
done
echo "EDGE Router test browser startup failed. See $runtime/viewer.log" >&2
tail -n 8 "$runtime/viewer.log" >&2
exit 1
