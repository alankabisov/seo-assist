.PHONY: up test test-db lint migrate smoke
up:
	docker compose up --build -d --wait

test:
	PYTHONPATH=apps/api python3 -m unittest discover -s docs/tests -p 'test_*.py'

test-db:
	docker compose run --rm -T -v "$(CURDIR)/docs/tests:/tests:ro" api sh -c 'TEST_DATABASE_URL="$$DATABASE_URL" PYTHONPATH=/app python -m unittest discover -s /tests -p "test_*postgres.py"'

lint:
	npm --prefix apps/web run lint
	python3 -m compileall -q apps/api docs/tests

migrate:
	docker compose run --rm api python main.py

smoke:
	python3 docs/tests/smoke.py
