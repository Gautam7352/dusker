.PHONY: setup build-daemon test init-vault run-daemon

UV := uv
GO := go

setup:
	cd agent && $(UV) sync --python 3.12

build-daemon:
	cd daemon && $(GO) build -o bin/duskerd ./cmd/duskerd

init-vault:
	cd agent && $(UV) run dusker init-vault

test:
	cd agent && $(UV) run pytest ../tests -v

run-daemon: build-daemon
	./daemon/bin/duskerd -config config.yaml
