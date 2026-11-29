.PHONY: install test lint typecheck run compare app serve benchmark
install:
	pip install -e ".[dev,app]"
test:
	pytest -q
lint:
	ruff check src tests
format:
	ruff format src tests
typecheck:
	mypy src
run:
	extracteval run tasks/invoices.yaml
compare:
	extracteval compare tasks/invoices.yaml --providers mock
app:
	streamlit run src/extracteval/app.py
serve:
	uvicorn extracteval.api.main:app --host 127.0.0.1 --port 8000
benchmark:
	python evals/run_benchmark.py
