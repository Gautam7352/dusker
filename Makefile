.PHONY: setup build-daemon test init-vault run-daemon restart stop

UV := uv
GO := go

setup:
	cd agent && $(UV) sync --python 3.12 --extra dev

build-daemon:
	cd daemon && $(GO) build -o bin/duskerd ./cmd/duskerd

init-vault:
	cd agent && $(UV) run dusker init-vault

test:
	cd agent && $(UV) run pytest ../tests -v

run-daemon: build-daemon
	./daemon/bin/duskerd -config config.yaml

restart:
ifeq ($(OS),Windows_NT)
	powershell -ExecutionPolicy Bypass -File scripts/restart.ps1
else
	bash scripts/restart.sh
endif

stop:
ifeq ($(OS),Windows_NT)
	powershell -ExecutionPolicy Bypass -File scripts/restart.ps1 -StopOnly
else
	bash scripts/restart.sh --stop
endif
