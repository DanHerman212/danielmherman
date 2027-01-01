VENV ?= .venv
.DEFAULT_GOAL := help

.PHONY: help check-venv setup build collectstatic lint boundaries test-py test-js test check resume-pdf

help:
	@echo "danielmherman — Offline Verification Targets (VENV=$(VENV))"
	@echo "  make setup          Install hash-locked Python CI deps into $(VENV) and run npm ci"
	@echo "  make build          Build frontend A2UI/Lit console JS bundle (Vite)"
	@echo "  make collectstatic  Generate WhiteNoise staticfiles manifest"
	@echo "  make lint           Run Ruff, Bandit SAST, and ESLint"
	@echo "  make boundaries     Run Django AST layer-separation and frontend boundary tests"
	@echo "  make test           Run full offline Django and JS (jsdom) test suites"
	@echo "  make resume-pdf     Build static Dan_Herman_Resume.pdf from resume_data.json"
	@echo "  make check          Run build, collectstatic, lint, boundaries, and test sequentially"

check-venv:
	@test -x "$(VENV)/bin/python" || { echo "Error: $(VENV)/bin/python not found. Create/activate $(VENV) first (or override VENV=/path/to/venv)." >&2; exit 1; }

# requirements-ci.lock pins the same runtime versions as requirements.lock (used
# by Dockerfile) plus requirements-dev.txt; regenerate it whenever either changes.
setup: check-venv
	$(VENV)/bin/pip install --require-hashes --only-binary :all: -r requirements-ci.lock
	npm ci --ignore-scripts --no-audit --no-fund

build:
	npm run build

collectstatic: check-venv
	ENVIRONMENT=collectstatic $(VENV)/bin/python manage.py collectstatic --noinput

lint: check-venv
	$(VENV)/bin/ruff check .
	$(VENV)/bin/bandit -ll -q -r content/ demo/ danielmherman/ --exclude "*tests*,*test_*.py"
	npm run lint

boundaries: check-venv
	ENVIRONMENT=development $(VENV)/bin/python manage.py test demo.tests.test_layer_separation demo.tests.test_frontend_boundaries --verbosity 1

test-py: check-venv
	ENVIRONMENT=development $(VENV)/bin/python manage.py test --verbosity 1

test-js:
	npm test

test: test-py test-js

resume-pdf: check-venv
	$(VENV)/bin/python scripts/build_resume_pdf.py

check: build collectstatic lint boundaries test
