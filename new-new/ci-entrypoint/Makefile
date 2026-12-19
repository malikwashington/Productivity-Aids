# Makefile - thin shim; every target delegates to ci.py so make, CI and a bare `python ci.py` agree.
# Usage: make test    make ci EVENT=pull_request    make plan EVENT=release
PYTHON ?= python3
CONFIG ?= ci.json
CI = $(PYTHON) ci.py --config $(CONFIG)
EVENT ?= local
VERBS = setup lint test build scan package deploy smoke clean doctor

.PHONY: $(VERBS) ci plan list

$(VERBS):
	$(CI) --stage $@

ci:
	$(CI) --event $(EVENT)

plan:
	$(CI) --event $(EVENT) --dry-run

list:
	$(CI) --list
