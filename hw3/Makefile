CONFIG ?= baseline
CONCURRENCY ?= 4
SPLIT ?= eval
REPEATS ?= 2
DC = docker compose

.PHONY: up health health-llm seed test eval load down clean export switch demo release-check
up:
	python3 tools/setup_env.py
	$(DC) up -d --build --wait
health:
	$(DC) exec -T app python -m tools.manage health
	$(DC) exec -T app python -m tools.manage health-llm
health-llm:
	$(DC) exec -T app python -m tools.manage health-llm
seed:
	$(DC) exec -T app python -m tools.manage seed
test:
	$(DC) exec -T app python -m tools.test
eval:
	$(DC) exec -T app python -m tools.evaluate --config $(CONFIG) --split $(SPLIT) --repeats $(REPEATS)
load:
	$(DC) exec -T app python -m tools.load --config $(CONFIG) --concurrency $(CONCURRENCY)
export:
	$(DC) exec -T app python -m tools.manage export
switch:
	$(DC) exec -T app python -m tools.manage switch --config $(CONFIG)
	$(DC) restart app
demo:
	$(DC) exec -T app python -m tools.demo
release-check: test
	$(DC) exec -T app python -m tools.release_gate --config $(CONFIG)
down:
	$(DC) down
clean:
	$(DC) down -v
