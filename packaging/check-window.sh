#!/bin/sh
# Starts the AppImage and looks: does its own window load the page? For a computer without a screen: xvfb-run -a packaging/check-window.sh
set -u
cd "$(dirname "$0")/.."
home=$(mktemp -d)
export XDG_CONFIG_HOME="$home/.config" HOME="$home" APPIMAGE_EXTRACT_AND_RUN=1
setsid dist/ModShuttle-x86_64.AppImage >"$home/log" 2>&1 &
app=$!
ok=1
for _ in $(seq 40); do
  sleep 1
  # our own browser engine runs (a normal browser would not count), and the page keeps its line to the program open
  if pgrep -g "$app" -f QtWebEngineProcess >/dev/null && [ -n "$(ss -Htn state established '( dport = :8797 )')" ]; then ok=0; break; fi
done
cat "$home/log"
kill -- "-$app" 2>/dev/null
sleep 1
rm -rf "$home"
[ "$ok" = 0 ] && echo "The window opened." || echo "NO WINDOW"
exit "$ok"
