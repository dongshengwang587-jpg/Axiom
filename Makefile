.PHONY: install run test test-integration demo-data

install:
	python -m pip install -e ".[dev]"

run:
	python scripts/run_tui.py

test:
	python -m pytest -q

test-integration:
	python -m pytest -o addopts= -m integration -q

demo-data:
    python scripts/gen_demo_metrics.py
