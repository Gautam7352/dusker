.PHONY: setup build-daemon init-vault test run-daemon dashboard collect status restart stop

UV := uv
GO := go

ifeq ($(OS),Windows_NT)
EXE := .exe
DAEMON_BIN := daemon\bin\duskerd.exe
RUN_DAEMON := $(DAEMON_BIN) -config config.yaml -agent-dir agent
RESTART_CMD := powershell -NoProfile -ExecutionPolicy Bypass -File scripts/restart.ps1
STOP_CMD := powershell -NoProfile -ExecutionPolicy Bypass -File scripts/restart.ps1 -StopOnly
else
EXE :=
DAEMON_BIN := ./daemon/bin/duskerd
RUN_DAEMON := $(DAEMON_BIN) -config config.yaml -agent-dir agent
RESTART_CMD := bash scripts/restart.sh
STOP_CMD := bash scripts/restart.sh --stop
endif

setup:
	cd agent && $(UV) sync --python 3.12 --extra dev

build-daemon:
	cd daemon && $(GO) build -o bin/duskerd$(EXE) ./cmd/duskerd

init-vault:
	cd agent && $(UV) run dusker --config ../config.yaml init-vault

test:
	cd agent && $(UV) run pytest ../tests -v

run-daemon: build-daemon
	$(RUN_DAEMON)

dashboard:
	cd agent && $(UV) run dusker --config ../config.yaml dashboard --host 127.0.0.1 --port 7860

collect:
	cd agent && $(UV) run dusker --config ../config.yaml collect

status:
	cd agent && $(UV) run dusker --config ../config.yaml status

restart:
	$(RESTART_CMD)

stop:
	$(STOP_CMD)
