.PHONY: up test test-db test-backlinks-db lint migrate smoke
up:
	docker compose up --build -d --wait

test:
	PYTHONPATH=apps/api python3 -m unittest discover -s tests -p 'test_*.py'

test-db:
	docker compose run --rm -T -v "$(CURDIR)/tests:/tests:ro" api sh -c 'TEST_DATABASE_URL="$$DATABASE_URL" PYTHONPATH=/app python -m unittest discover -s /tests -p test_postgres.py'

test-backlinks-db:
	@set -eu; db=test_backlinks_$$(date +%s)_$$$$; \
	ch() { docker compose exec -T clickhouse sh -c 'clickhouse-client --user "$$CLICKHOUSE_USER" --password "$$CLICKHOUSE_PASSWORD" --query "$$1"' sh "$$1"; }; \
	ch "CREATE DATABASE $$db"; trap 'ch "DROP DATABASE $$db"' EXIT; \
	docker compose run --rm --no-deps -T -v "$(CURDIR)/tests:/tests:ro" -e PYTHONPATH=/app -e RUN_BACKLINK_INTEGRATION=true -e BACKLINK_CH_DATABASE=$$db api python /tests/test_backlink_integration.py -v

lint:
	npm --prefix apps/web run lint
	python3 -m compileall -q apps/api tests

migrate:
	docker compose run --rm api python main.py

smoke:
	python3 tests/smoke.py
