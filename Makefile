PYTHON ?= .venv/bin/python

.PHONY: help test check tools read-only-demo lab-demo ui-build ui ui-tauri

help:
	@echo "make test        run the full unittest suite"
	@echo "make check       syntax-check Python and shell files"
	@echo "make tools       list MCP tools (no API key needed)"
	@echo "make lab-demo    isolated write demo in /tmp (no root, no API writes to the host)"
	@echo "make ui          build the React frontend and open it in the browser via the local backend"
	@echo "make ui-build    install frontend dependencies and build ui/dist"
	@echo "make ui-tauri    build the Tauri desktop binary (ui/src-tauri/target/release/linux-agent)"

test:
	$(PYTHON) -m unittest discover -v

check:
	$(PYTHON) -m compileall -q linux_agent server.py agent.py
	bash -n scripts/*.sh

tools:
	$(PYTHON) agent.py --list-tools

read-only-demo:
	$(PYTHON) agent.py --prompt "Give me a short health summary: host, uptime, disk usage and whether nginx is running. Use the tools."

lab-demo:
	bash scripts/lab_demo.sh

ui-build:
	cd ui && npm install --no-audit --no-fund && npm run build

ui: ui-build
	$(PYTHON) -m linux_agent.ui.app --open

ui-tauri: ui-build
	cd ui/src-tauri && PATH="$(HOME)/.cargo/bin:$$PATH" cargo build --release
	@echo "Desktop binary: ui/src-tauri/target/release/linux-agent"
