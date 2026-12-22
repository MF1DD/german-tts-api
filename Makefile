.DEFAULT_GOAL := help
SHELL := /bin/bash
COMPOSE := docker compose
API := http://localhost:$${API_PORT:-8300}

.PHONY: help build up up-cpu down stop restart logs ps health models smoke client longform voicetest

help: ## Zeigt diese Hilfe
	@echo "TTS-API"
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo
	@echo "Beispiel: make smoke"
	@echo "          make client TEXT='Hallo Welt' MODEL=fish-s2"
	@echo "          make client TEXT='Hallo Welt' MODEL=higgs"

build: ## API-Image bauen
	$(COMPOSE) build api

up: ## Stack starten (Images muessen vorhanden sein)
	$(COMPOSE) up -d --no-build

up-cpu: ## CPU-Stack ohne GPU starten (baut bei Bedarf)
	$(COMPOSE) -f docker-compose.yml -f docker-compose.cpu.yml up -d --build

down: ## Stack stoppen
	$(COMPOSE) down

stop: ## Stack stoppen, Container behalten
	$(COMPOSE) stop

restart: ## .env-Aenderungen anwenden (Container neu erzeugen)
	$(COMPOSE) up -d --no-build

logs: ## API-Logs verfolgen
	$(COMPOSE) logs -f api

ps: ## Status der Container
	$(COMPOSE) ps

health: ## Health inkl. Backends anzeigen
	@curl -fsS $(API)/health | python3 -m json.tool

models: ## Konfigurierte Modelle anzeigen
	@curl -fsS $(API)/v1/models | python3 -m json.tool

smoke: ## Kurzer End-to-End-Test (higgs, 2 Chunks, concat)
	@python3 scripts/smoke.py

client: ## Client-Beispiel: make client TEXT="..." MODEL=higgs
	@python3 client/tts_client.py "$(TEXT)" --model "$(or $(MODEL),higgs)" --server $(API) $(if $(OUT),--out $(OUT),)

longform: ## Langformtest gegen alle Modelle (sequenziell, lange Laufzeit)
	@python3 scripts/longform_test.py

voicetest: ## Voice-Test: make voicetest MODEL=omnivoice TEXT="..."
	@python3 scripts/voice_test.py --model "$(or $(MODEL),omnivoice)" --new-only --text "$(TEXT)"
