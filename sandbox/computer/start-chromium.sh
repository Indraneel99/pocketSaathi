#!/bin/sh
# Wait for the X server before launching Chromium.
for _ in $(seq 1 50); do
  [ -e /tmp/.X11-unix/X99 ] && break
  sleep 0.2
done

# A crashed previous run leaves a lock that blocks startup on the persistent profile.
rm -f /profile/SingletonLock /profile/SingletonSocket /profile/SingletonCookie

# --no-sandbox: the container has no user namespaces; isolation comes from Docker.
exec /usr/bin/chromium \
  --no-sandbox \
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
