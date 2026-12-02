.PHONY: install seed run test eval lint all
install:
	pip install -r requirements-dev.txt
seed:
	python -m app.seed
run: seed
	uvicorn app.main:app --reload --port 8000
test:
	pytest -q
eval:
	python -m evals.run_evals
lint:
	ruff check . && bandit -q -r app -ll
all: lint test eval
