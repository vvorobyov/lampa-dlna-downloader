test:
	docker build --target test -t lnd:test . && docker run --rm lnd:test

test-unit:
	uv run --python 3.12 pytest -m "not integration"

test-plugin:
	cd plugin && npm ci && npm test

# Folders come from .env when it exists, else the compose defaults.
up:
	set -a; [ ! -f .env ] || . ./.env; set +a; \
	mkdir -p "$${MEDIA_HOST_DIR:-./data/media}" "$${STATE_HOST_DIR:-./data/state}" && \
	docker compose up -d --build

.PHONY: test test-unit test-plugin up
