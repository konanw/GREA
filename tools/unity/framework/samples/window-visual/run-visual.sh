# Runs the window visual player in the background: no window, Metal, offscreen frames; samples the front process.
set -u
o="$(cd "$(dirname "$0")" && pwd)"; app="$o/Build/GreaWindowVisual.app"; out="$o/run-$(date +%H%M%S)"
mkdir -p "$out"
plist="$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Print :LSBackgroundOnly" "$plist" >/dev/null 2>&1 || {
  /usr/libexec/PlistBuddy -c "Add :LSBackgroundOnly bool true" "$plist"
  codesign --force --deep -s - "$app" > "$out/codesign.txt" 2>&1
}
exe="$app/Contents/MacOS/$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$plist")"
front() { lsappinfo info -only name "$(lsappinfo front)" 2>/dev/null | head -1 | cut -d: -f1; }
echo "before $(front)" > "$out/front.txt"
GREA_WINDOW_VISUAL_OUT="$out" "$exe" -batchmode -force-metal -logFile "$out/player.log" > "$out/console.log" 2>&1 &
pid=$!; echo "pid $pid" >> "$out/front.txt"
for i in $(seq 1 120); do
  kill -0 $pid 2>/dev/null || break
  echo "during $(front)" >> "$out/front.txt"; perl -e 'select(undef,undef,undef,.5)'
done
kill -0 $pid 2>/dev/null && { echo "budget exceeded, stopping" >> "$out/front.txt"; kill $pid; }
wait $pid; echo "exit $?" >> "$out/front.txt"
echo "after $(front)" >> "$out/front.txt"
echo "$out"
