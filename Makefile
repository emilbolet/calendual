PY      ?= /usr/bin/python3
VERSION := $(shell $(PY) -c "import re;print(re.search(r'__version__ = \"(.+?)\"', open('calendula/__init__.py').read()).group(1))")
DEB     := build/calendula_$(VERSION)_all.deb
MOCKDIR := build/mock-home

.PHONY: help test run run-mock ui-check lint deb install clean dev-deps

help:
	@echo "make test | run | run-mock | ui-check | lint | deb | install | clean | dev-deps"

test:
	$(PY) -m unittest discover -s tests -t . -v

run:
	$(PY) -m calendula

# The app against the fake server, with its own HOME so real data and token are untouched.
run-mock:
	@mkdir -p $(MOCKDIR)
	@$(PY) tests/mock_server.py 8765 & echo $$! > build/mock.pid; sleep 1; \
	HOME=$(CURDIR)/$(MOCKDIR) XDG_CONFIG_HOME=$(CURDIR)/$(MOCKDIR)/.config XDG_DATA_HOME=$(CURDIR)/$(MOCKDIR)/.local/share \
	CALENDULA_API_BASE=http://127.0.0.1:8765 CALENDULA_TOKEN=test-token \
	$(PY) -m calendula; kill `cat build/mock.pid` 2>/dev/null; rm -f build/mock.pid

# Qt's offscreen platform: no display or Xvfb needed. CALENDULA_QT=pyside6 tests the other binding.
ui-check:
	@rm -rf build/shots && mkdir -p build/shots
	QT_QPA_PLATFORM=offscreen $(PY) tests/ui_driver.py build/shots
	@ls build/shots

lint:
	@command -v ruff >/dev/null && ruff check calendula tests || echo "ruff not installed (pipx install ruff)"

deb:
	sh packaging/build_deb.sh

install: deb
	sudo apt install ./$(DEB)

clean:
	rm -rf build
	find . -name __pycache__ -prune -exec rm -rf {} +

dev-deps:
	sudo apt install python3-pyqt6 libqt6svg6 qt6-gtk-platformtheme python3-gi gir1.2-notify-0.7 gir1.2-secret-1 \
		python3-dateutil
