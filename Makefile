.PHONY: help init install install-full run run-legacy test build

CONTAINER_IMAGE ?= containers.calderari.uk/musicmindforplex
CONTAINER_VARIANT ?= full
CONTAINER_PLATFORM ?= linux/amd64
CONTAINER_TAG ?= $(shell git describe --always --dirty --exclude='*')-$(CONTAINER_VARIANT)
CONTAINER_REVISION := $(shell git rev-parse HEAD)

help:
	@echo "make install       Create a virtual environment and install all extras"
	@echo "make install-full  Alias for install (includes all extras)"
	@echo "make run           Start the web app at http://localhost:8787"
	@echo "make build         Build and push the full Linux amd64 container"
	@echo "                   Override CONTAINER_IMAGE, CONTAINER_VARIANT, CONTAINER_PLATFORM, CONTAINER_TAG as needed"

init:
	@command -v uv >/dev/null || { echo "uv is required. On macOS, install it with: brew install uv"; exit 1; }

install: init
	uv sync --all-extras
	uv lock

run-legacy: install
	@test -f config.py || { echo "config.py missing. Copy config.example.py to config.py and fill in your credentials."; exit 1; }
	uv run --no-sync python -m web.app

run: install
	@test -f config.py || { echo "config.py missing. Copy config.example.py to config.py and fill in your credentials."; exit 1; }
	uv run --no-sync musicmind serve

test: install
	uv run --no-sync coverage run
	uv run --no-sync coverage report

build:
	@test "$(CONTAINER_VARIANT)" = full -o "$(CONTAINER_VARIANT)" = slim || { echo "CONTAINER_VARIANT must be full or slim"; exit 1; }
	docker buildx build --platform "$(CONTAINER_PLATFORM)" \
		--build-arg "VARIANT=$(CONTAINER_VARIANT)" \
		--build-arg "BUILD_VERSION=$(CONTAINER_TAG)" \
		--build-arg "BUILD_REVISION=$(CONTAINER_REVISION)" \
		--label "org.opencontainers.image.revision=$(CONTAINER_REVISION)" \
		--tag "$(CONTAINER_IMAGE):$(CONTAINER_TAG)" \
		--tag "$(CONTAINER_IMAGE):$(CONTAINER_VARIANT)" \
		--push .
