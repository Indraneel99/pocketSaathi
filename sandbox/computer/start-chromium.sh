#!/bin/sh
# Wait for the X server before launching Chromium.
for _ in $(seq 1 50); do
  [ -e /tmp/.X11-unix/X99 ] && break
  sleep 0.2
done

# A crashed previous run leaves a lock that blocks startup on the persistent profile.
rm -f /profile/SingletonLock /profile/SingletonSocket /profile/SingletonCookie
# After an unclean exit (e.g. Docker quit) Chromium shows a "Restore pages?" bubble over the page.
if [ -f /profile/Default/Preferences ]; then
  sed -i 's/"exit_type":"Crashed"/"exit_type":"Normal"/; s/"exited_cleanly":false/"exited_cleanly":true/' \
    /profile/Default/Preferences
fi

# --no-sandbox: the container has no user namespaces; isolation comes from Docker.
# --test-type: hides the "unsupported command-line flag --no-sandbox" banner.
exec /usr/bin/chromium \
  --no-sandbox \
  --test-type \
  --hide-crash-restore-bubble \
  --user-data-dir=/profile \
  --remote-debugging-port=9222 \
  --no-first-run \
  --no-default-browser-check \
  --disable-dev-shm-usage \
  --password-store=basic \
  --disable-features=Translate \
  --lang=en-IN \
  --window-position=0,0 \
  --window-size="${SCREEN_WIDTH},${SCREEN_HEIGHT}" \
  --start-maximized \
  about:blank
