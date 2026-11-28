.PHONY: test demo serve official up down logs rebuild
test:
	python3 -m unittest discover -s tests -v
demo:
	python3 -m engine ingest fixtures/01-issued.csv fixtures/02-amended.csv
	python3 -m engine assess fixtures/catalogue.json
serve:
	python3 -m engine serve
official:
	sh scripts/check-official-example.sh
up:
	docker compose up --build -d
	@echo "Console: http://localhost:$${WEB_PUBLISH_PORT:-8080}"
down:
	docker compose down
logs:
	docker compose logs -f
rebuild:
	docker compose down -v
	docker compose up --build -d
