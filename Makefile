.PHONY: setup test contracts integration kb-refresh

UV ?= uv
ROS_DISTRO ?= jazzy
PYTHON_SOURCE = packages/lens-core packages/lens-agent packages/lens-server packages/lens-cli packages/lens-workspace packages/lens-bags packages/lens-ci packages/lens-migrate fixtures tools/benchmarks tools/contracts tools/release tools/security

setup:
	$(UV) sync --locked
	npm ci --prefix packages/web --ignore-scripts --no-audit --no-fund
	npm ci --prefix packages/lens-vscode --ignore-scripts --no-audit --no-fund

test:
	$(UV) run --locked ruff check $(PYTHON_SOURCE)
	$(UV) run --locked ruff format --check $(PYTHON_SOURCE)
	$(UV) run --locked mypy
	$(UV) run --locked pytest
	$(UV) run --locked pytest tools/security
	$(UV) run --locked python fixtures/eval_copilot/evaluate.py
	$(UV) run --locked python tools/contracts/generate.py --check
	npm run lint --prefix packages/web
	npm run format:check --prefix packages/web
	npm run typecheck --prefix packages/web
	ROSLENS_TEST_EXECUTABLE="$(CURDIR)/.venv/bin/lens" npm test --prefix packages/lens-vscode

contracts:
	$(UV) run --locked python tools/contracts/generate.py

integration:
	bash docker/test-m0.sh "$(ROS_DISTRO)"

kb-refresh:
	$(UV) run --locked python -m lens_server.documentation

.PHONY: docs
docs:
	$(UV) run --no-project --with mkdocs-material==9.6.22 mkdocs build --strict
