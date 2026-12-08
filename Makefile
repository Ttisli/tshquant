.PHONY: dev api web test lint build docker

dev:
	cd web && npm run dev

api:
	cd backend && uvicorn qlab.api:app --reload --port 8000

web:
	cd web && npm run dev

test:
	cd backend && python -m pytest -q

lint:
	cd backend && ruff check .

build:
	cd web && npm run build

docker:
	docker compose up --build
