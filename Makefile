PYTHON ?= python3

.PHONY: check embed install uninstall

check:
	$(PYTHON) -m unittest discover -s tests -v
	$(PYTHON) -m py_compile gokko-agent agent-status.py

embed:
	$(PYTHON) tools/embed_helper.py

install:
	install -Dm755 gokko-agent $(HOME)/.local/bin/gokko-agent
	$(HOME)/.local/bin/gokko-agent install

uninstall:
	$(HOME)/.local/bin/gokko-agent uninstall
