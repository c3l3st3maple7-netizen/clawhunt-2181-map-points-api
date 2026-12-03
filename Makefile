.PHONY: install install-dev migrate seed run test lint openapi pg-roundtrip up down

install:
	python3 -m pip install -r requirements.txt

install-dev:
	python3 -m pip install -r requirements-dev.txt

migrate:
	alembic upgrade head

seed:
	python -m app.seed

run:
	uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

test:
	python -m pytest -q

lint:
	ruff check app tests alembic scripts
	ruff format --check app tests alembic scripts
	mypy app

openapi:
	python scripts/export_openapi.py

pg-roundtrip:
	python scripts/pg_roundtrip.py

up:
	docker compose up -d db redis

down:
	docker compose down
