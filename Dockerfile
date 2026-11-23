# Shared base: system tools plus the application with its runtime dependencies.
FROM python:3.12-alpine AS base
RUN apk add --no-cache ffmpeg aria2
# The container runs as an arbitrary unprivileged user (PUID/PGID) without a home directory.
ENV HOME=/tmp XDG_CACHE_HOME=/tmp/.cache
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
COPY plugin/plugin.js ./plugin/plugin.js
# Installing without a pin pulls the freshest yt-dlp, which tracks site changes.
RUN pip install --no-cache-dir .

# Test image: base plus dev dependencies, so integration tests can use ffmpeg, aria2 and yt-dlp.
FROM base AS test
# Keep in sync with the dev dependency group in pyproject.toml (the bundled pip is too old for --group).
RUN pip install --no-cache-dir pytest pytest-asyncio
COPY tests ./tests
CMD ["pytest", "-v", "-p", "no:cacheprovider"]

# Runtime image. The user is chosen by compose (PUID/PGID) to match NAS file ownership.
FROM base AS runtime
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=4)"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8787"]
