.PHONY: test dry-run sync install-bin

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

dry-run:
	PYTHONPATH=src python3 -m zotero_koreader_sync.cli --dry-run --verbose

sync:
	PYTHONPATH=src python3 -m zotero_koreader_sync.cli --verbose

install-bin:
	chmod +x bin/zotero-koreader-sync
	mkdir -p $(HOME)/.local/bin
	ln -sf $(CURDIR)/bin/zotero-koreader-sync $(HOME)/.local/bin/zotero-koreader-sync
