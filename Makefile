.PHONY: test demo serve official
test:
	python3 -m unittest discover -s tests -v
demo:
	python3 -m engine ingest fixtures/01-issued.csv fixtures/02-amended.csv
	python3 -m engine assess fixtures/catalogue.json
serve:
	python3 -m engine serve
official:
	sh scripts/check-official-example.sh
