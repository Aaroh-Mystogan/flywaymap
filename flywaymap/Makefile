.PHONY: install test demo serve clean
install:
	pip install -e ".[dev]"
test:
	python -m pytest -q
demo:
	python -m flywaymap demo
serve: demo
	cd web && python -m http.server 8000
clean:
	rm -rf data/processed/* web/data/flyway.json .pytest_cache build *.egg-info
