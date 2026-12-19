#!/bin/bash
# Opens the disk image, installs the app, starts it and checks that all four helpers answer,
# that Yahoo prices arrive, that nothing was written inside the app, and that closing it stops the helpers.
set -u
OUT="$PWD/mac-test"; mkdir -p "$OUT"
fail=0
check() { if [ "$2" = 0 ]; then echo "PASS $1"; else echo "FAIL $1"; fail=1; fi; }

DMG=$(ls app/dist/*.dmg); echo "$DMG"; ls -lh app/dist/*.dmg
hdiutil attach "$DMG" -nobrowse -mountpoint /tmp/nqdmg >/dev/null; check "disk image opens" $?
ls -la /tmp/nqdmg
cp -R "/tmp/nqdmg/Nasdaq Dashboard.app" /Applications/; check "app copies to Applications" $?
hdiutil detach /tmp/nqdmg >/dev/null
APP="/Applications/Nasdaq Dashboard.app"
codesign --verify --deep --strict --verbose=2 "$APP"; check "signature is complete" $?
file "$APP/Contents/MacOS/Nasdaq Dashboard"; file -L "$APP/Contents/Resources/python/bin/python3"

open "$APP" --args --remote-debugging-port=9555; check "app starts" $?
sleep 60
for p in 3001 3002 3003 3004; do
  curl -s -m 10 "http://127.0.0.1:$p/api/health" -o "$OUT/health-$p.json"; check "helper on port $p answers" $?
  head -c 300 "$OUT/health-$p.json"; echo
done
curl -s http://127.0.0.1:9555/json > "$OUT/windows.json"
node .github/workflows/test-mac.mjs "$OUT"; check "dashboard page works" $?
screencapture -x "$OUT/screen.png" || true
osascript -e 'quit app "Nasdaq Dashboard"' || pkill -f "MacOS/Nasdaq Dashboard"
sleep 6
pgrep -fl "server.py"; [ $? -ne 0 ]; check "closing the app stops the helpers" $?
codesign --verify --deep --strict "$APP"; check "nothing was changed inside the app" $?
cp -R "$HOME/Library/Application Support/NQ-Dashboard/logs" "$OUT/" 2>/dev/null
tail -n 15 "$OUT"/logs/*.log
exit $fail
