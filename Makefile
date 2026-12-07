.PHONY: install data test lint eval eval-hybrid eval-llm review demo clean

install:
	pip install -e ".[dev]"

data:
	lossrun generate --out data/eval --n 80 --seed 7

test:
	pytest -q

lint:
	ruff check src tests

eval:            ## rules only, offline, no API key
	lossrun eval --offline --data data/eval --out reports

eval-hybrid:     ## rules first, Claude when they fail (needs ANTHROPIC_API_KEY or Bedrock)
	lossrun eval --strategy hybrid --data data/eval --out reports

eval-llm:        ## Claude for every document
	lossrun eval --strategy llm --data data/eval --out reports

review:
	lossrun review serve --db review.db

demo:            ## load the evaluation run into a review queue and open the UI
	rm -f review.db
	lossrun eval --offline --data data/eval --out reports --db review.db
	lossrun review serve --db review.db

clean:
	rm -rf review.db traces reports-ci .pytest_cache .ruff_cache
