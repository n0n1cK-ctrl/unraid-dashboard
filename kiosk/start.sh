#!/bin/sh
# A single X server and one browser in full screen. If one of them exits, the container exits.
URL="${URL:-http://SERVER-IP:8090}"
until curl -sf -m 3 "$URL/health" >/dev/null; do sleep 5; done
# After a power cut or reboot, screen and touch are often not ready yet: wait up to 3 minutes for them.
bereit() {
  grep -qx connected /sys/class/drm/card*-HDMI*/status 2>/dev/null || return 1
  for e in /sys/class/input/event*; do
    grep -qi egalax "$e/device/name" 2>/dev/null || continue
    grep -q "^E:ID_INPUT" "/run/udev-host/data/c$(cat "$e/dev")" 2>/dev/null && return 0
  done
  return 1
}
i=0; until bereit; do i=$((i+1)); [ $i -ge 90 ] && { echo "Bildschirm/Touch nach 3 Minuten nicht bereit, starte trotzdem"; break; }; sleep 2; done
[ $i -gt 0 ] && sleep 5
echo "Start nach $i Warterunden"
# The server reports the eGalax cash register monitor as a touchpad. Treat it as a touchscreen in this container only.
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
