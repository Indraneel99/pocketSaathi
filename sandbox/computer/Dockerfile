# Per-user agent computer: headed Chromium on a virtual display, live view via noVNC,
# and the Chrome DevTools Protocol for Playwright (see docs/ARCHITECTURE.md section 2).
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=Asia/Kolkata \
    LANG=en_IN.UTF-8 \
    DISPLAY=:99 \
    SCREEN_WIDTH=1280 \
    SCREEN_HEIGHT=800

RUN apt-get update && apt-get install -y --no-install-recommends \
        chromium \
        xvfb fluxbox x11vnc \
        novnc websockify \
        supervisor socat curl ca-certificates tzdata locales \
        fonts-noto-core fonts-noto-ui-core fonts-noto-color-emoji fonts-liberation \
    && sed -i 's/# en_IN UTF-8/en_IN UTF-8/' /etc/locale.gen && locale-gen \
    && ln -sf /usr/share/novnc/vnc.html /usr/share/novnc/index.html \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 agent \
    && mkdir -p /profile /var/log/supervisor \
    && chown -R agent:agent /profile

COPY --chown=agent:agent fluxbox/ /home/agent/.fluxbox/
COPY supervisord.conf /etc/supervisor/conf.d/computer.conf
COPY start-chromium.sh /usr/local/bin/start-chromium.sh
RUN chmod +x /usr/local/bin/start-chromium.sh
# The user signs in to sites during take-over; never keep their passwords or cards in the profile volume.
COPY chromium-policy.json /etc/chromium/policies/managed/pocketsaathi.json

# 9223: CDP (socat -> Chromium's localhost-only 9222). 6080: noVNC web + websocket.
EXPOSE 9223 6080
VOLUME ["/profile"]

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
    CMD curl -fs http://127.0.0.1:9222/json/version > /dev/null || exit 1

CMD ["/usr/bin/supervisord", "-n", "-c", "/etc/supervisor/supervisord.conf"]
