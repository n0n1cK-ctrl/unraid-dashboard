#!/bin/sh
# A single X server and a full screen browser. If one ends, the container ends.
URL="${URL:-http://SERVER-IP:8090}"
until curl -sf -m 3 "$URL/health" >/dev/null; do sleep 5; done
# The server reports the eGalax POS monitor as a touchpad. Treat it as a touchscreen in this container only.
if [ -d /run/udev-host ]; then
  rm -rf /run/udev; cp -a /run/udev-host /run/udev
  for e in /sys/class/input/event*; do
    grep -qi egalax "$e/device/name" || continue
    f="/run/udev/data/c$(cat "$e/dev")"
    p="/run/udev/data/+input:$(basename "$(readlink -f "$e/device")")"
    for x in "$f" "$p"; do [ -f "$x" ] && sed -i 's/^E:ID_INPUT_TOUCHPAD=1/E:ID_INPUT_TOUCHSCREEN=1/; /^E:ID_INPUT_TOUCHPAD_INTEGRATION/d' "$x"; done
  done
fi
cat > /tmp/session.sh <<EOS
exec chromium-browser --kiosk --no-sandbox --disable-gpu --disable-dev-shm-usage --noerrdialogs --disable-infobars --no-first-run --password-store=basic --disable-features=Translate --touch-events=enabled --overscroll-history-navigation=0 --disable-pinch --user-data-dir=/tmp/chrome --window-position=0,0 --window-size=1024,768 "$URL"
EOS
exec xinit /bin/sh /tmp/session.sh -- /usr/libexec/Xorg :0 vt7 -nocursor -nolisten tcp -s 0 -dpms
