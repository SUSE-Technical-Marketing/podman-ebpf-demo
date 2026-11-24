# Demo build/test entry points. Integration tests need no root.
PY := .venv/bin/python
PODMAN := podman

.PHONY: test demo-app visualizer smoke record stop

test: .venv/.installed
	$(PY) -m pytest -q

.venv/.installed: requirements.txt
	python3 -m venv .venv
	$(PY) -m pip install -q -r requirements.txt
	touch $@

demo-app:
	$(PODMAN) build -t localhost/ebpf-demo-app:latest demo-app

visualizer:
	$(PODMAN) build -t localhost/ebpf-demo-visualizer:latest .

smoke:
	sudo tests/smoke_e2e.sh

record:
	sudo ./scripts/record-fixtures.sh

stop:
	sudo deploy/stop.sh
