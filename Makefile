.PHONY: small daily build dev check

# Small, offline-friendly validation: fixture + mock summaries, no API key.
small:
	python scripts/pipeline.py --limit 20 --mock --fixture data/fixtures/sample.json
	cd site && npm ci && npm run build
	python scripts/check_links.py site/dist

# Full local run. Needs GITHUB_TOKEN for rate limits and ANTHROPIC_API_KEY for
# real Chinese summaries; without the key it falls back conservatively.
daily:
	python scripts/pipeline.py --limit 240
	cd site && npm ci && npm run build
	python scripts/check_links.py site/dist

build:
	cd site && npm run build

dev:
	python scripts/pipeline.py --limit 20 --mock --fixture data/fixtures/sample.json
	cd site && npm run dev

check:
	python scripts/check_links.py site/dist
