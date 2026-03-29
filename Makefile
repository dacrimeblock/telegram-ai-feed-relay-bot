.PHONY: staging-up staging-down staging-logs lint test open-source-audit

staging-up:
	@test -f .env.staging || (echo "Missing .env.staging (copy from .env.staging.example)"; exit 1)
	docker compose -f docker-compose.staging.yml --env-file .env.staging --profile staging up -d --build

staging-down:
	docker compose -f docker-compose.staging.yml --env-file .env.staging --profile staging down

staging-logs:
	docker compose -f docker-compose.staging.yml --env-file .env.staging --profile staging logs -f --tail=200

lint:
	ruff check .

test:
	pytest tests/ -x -q

open-source-audit:
	python3 scripts/open_source_audit.py
