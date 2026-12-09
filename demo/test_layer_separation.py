"""Layer 1 Django BFF AST architectural boundary certification.

Enforces the clean structural separation documented in
`enterprise_clinical_copilot/docs/architecture/01-client.md` using pure Python
`ast` inspection over source `.py` files (zero network calls, zero credentials):

1. Pure BFF isolation: production modules in `danielmherman/`, `content/`, and
   `demo/` do not import Layer 3-6 agent/MCP/ML/warehouse code or direct LLM/SDK
   packages (outside the documented local-dev fixture allowlist in `demo/fixtures.py`).
2. App-level separation: `content` (portfolio & docs) never imports `demo` or
   `danielmherman`, and `demo` touches `content` only through `demo/oauth.py`
   telemetry.
3. Internal `demo/` & `demo/ask/` layering: pure wire/intent/envelope modules do
   not import `django.http`, views, or `agent_client`; `demo/agent_client.py`
   does not import views, models, or `django.http`; `demo/ask/` does not import
   `demo.views`.
4. Subprocess & shell isolation: request-handling code forbids `pty`, `os.system`,
   `os.popen`, `shell=True`, and `subprocess` (outside the local developer ADC
   token fallback in `demo/agent_client.py`).
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parents[1]
APPS = ('danielmherman', 'content', 'demo')
EXCLUDED_DIRS = frozenset({'__pycache__', '.venv', 'staticfiles', 'node_modules'})

#: Packages belonging to Layers 3-6 (orchestration, MCP, direct LLM SDKs,
#: BigQuery, Vertex AI, ML training/serving) forbidden in Layer 1 BFF code.
FORBIDDEN_BACKEND_PACKAGES = frozenset({
    'langchain',
    'langchain_core',
    'langgraph',
    'mcp',
    'fastmcp',
    'vertexai',
    'google.genai',
    'google.generativeai',
    'openai',
    'anthropic',
    'google.cloud.aiplatform',
    'google.cloud.bigquery',
    'xgboost',
    'lightgbm',
    'sklearn',
    'langfuse',
    'services',
    'mlops',
})

#: Ratchet allowlist for local-only `DEMO_FIXTURE_MODE` scaffolding (Option 2A).
#: `demo/fixtures.py` lazily imports `services.agent.presentation.{a2ui,domain}`
#: from the sibling backend checkout so offline fixture mode renders identical
#: UI payloads without drifting. `settings.py` rejects `DEMO_FIXTURE_MODE` in
#: production, and deployed images contain neither package. No new `services`
#: or `mlops` imports are permitted anywhere in Layer 1.
DEV_FIXTURE_SERVICE_ALLOWLIST = frozenset({
    ('demo/fixtures.py', 'services.agent.presentation.a2ui'),
    ('demo/fixtures.py', 'services.agent.presentation.domain'),
})

#: Ratchet allowlist for `subprocess` in request-handling modules (Option 3A).
#: `demo/agent_client.py` imports `subprocess` solely for a fixed-argv local-dev
#: developer-ADC fallback (`['gcloud', 'auth', 'print-identity-token']`) when
#: running outside Cloud Run; production mints tokens in-process via the
#: metadata server. No new request-handling module may import `subprocess`.
SUBPROCESS_ALLOWLIST = frozenset({
    'demo/agent_client.py',
})

#: Standalone CLI / non-request files excluded from request-handler subprocess bans.
NON_REQUEST_EXCLUSIONS = frozenset({
    'demo/verify_live_citations.py',
})


def _iter_app_files(
    app: str,
    *,
    include_tests: bool = False,
    include_migrations: bool = False,
    include_commands: bool = False,
    exclude_files: frozenset[str] = frozenset(),
) -> list[Path]:
    """Return sorted `.py` paths under `app`, filtering non-runtime trees."""
    root = REPO_ROOT / app
    paths: list[Path] = []
    for path in sorted(root.rglob('*.py')):
        rel_parts = path.relative_to(REPO_ROOT).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts):
            continue
        if not include_tests and (path.name.startswith('test_') or path.name == 'tests.py'):
            continue
        if not include_migrations and 'migrations' in rel_parts:
            continue
        if not include_commands and ('management' in rel_parts and 'commands' in rel_parts):
            continue
        if path.relative_to(REPO_ROOT).as_posix() in exclude_files:
            continue
        paths.append(path)
    return paths


def _resolved_imports(path: Path) -> list[tuple[str, tuple[str, ...], int]]:
    """Return `(absolute_module, imported_names, lineno)` resolving relative imports."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    pkg = '.'.join(path.parent.relative_to(REPO_ROOT).parts)
    found: list[tuple[str, tuple[str, ...], int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, (), node.lineno))
        elif isinstance(node, ast.ImportFrom):
            names = tuple(alias.name for alias in node.names)
            if not node.level:
                if node.module:
                    found.append((node.module, names, node.lineno))
            else:
                base = pkg
                for _ in range(node.level - 1):
                    base = base.rsplit('.', 1)[0]
                if node.module:
                    found.append((f'{base}.{node.module}', names, node.lineno))
                else:
                    for alias in node.names:
                        found.append((f'{base}.{alias.name}', (alias.name,), node.lineno))
    return found


def _matches_prefix(module: str, prefix: str) -> bool:
    """True when `module` equals `prefix` or is a submodule beneath it."""
    return module == prefix or module.startswith(prefix + '.')


class CanaryTests(SimpleTestCase):
    """Guards on the guards: confirm the walker inspects real files and resolves edges."""

    def test_ast_walker_inspects_expected_app_files(self):
        demo_files = _iter_app_files('demo')
        content_files = _iter_app_files('content')
        project_files = _iter_app_files('danielmherman')

        self.assertGreater(len(demo_files), 10, f'only {len(demo_files)} files walked in demo/')
        self.assertGreater(len(content_files), 5, f'only {len(content_files)} files walked in content/')
        self.assertGreaterEqual(len(project_files), 4, f'only {len(project_files)} files walked in danielmherman/')

    def test_ast_walker_detects_known_absolute_and_relative_edges(self):
        views_edges = {mod for mod, _, _ in _resolved_imports(REPO_ROOT / 'demo' / 'views.py')}
        client_edges = {mod for mod, _, _ in _resolved_imports(REPO_ROOT / 'demo' / 'agent_client.py')}
        intent_edges = {mod for mod, _, _ in _resolved_imports(REPO_ROOT / 'demo' / 'ask' / 'intent.py')}

        self.assertIn('demo.ask.views', views_edges)
        self.assertIn('demo.agent_contract', client_edges)
        self.assertIn('demo.models', intent_edges)


class PureBffIsolationTests(SimpleTestCase):
    """Layer 1 never imports Layer 3-6 orchestration, ML, warehouse, or LLM SDKs."""

    def test_no_production_code_imports_layer3_to_layer6_or_sdk_packages(self):
        offenders: list[str] = []
        for app in APPS:
            for path in _iter_app_files(app, include_migrations=True, include_commands=True):
                rel = path.relative_to(REPO_ROOT).as_posix()
                for module, _, lineno in _resolved_imports(path):
                    if any(_matches_prefix(module, pkg) for pkg in FORBIDDEN_BACKEND_PACKAGES):
                        if (rel, module) in DEV_FIXTURE_SERVICE_ALLOWLIST:
                            continue
                        offenders.append(f'{rel}:{lineno} imports {module}')

        self.assertEqual(
            offenders,
            [],
            'Layer 1 production code must not import Layer 3-6 or LLM SDK packages: '
            + '; '.join(offenders),
        )

    def test_langfuse_scores_uses_http_not_sdk(self):
        imports = {mod for mod, _, _ in _resolved_imports(REPO_ROOT / 'demo' / 'langfuse_scores.py')}

        self.assertIn('requests', imports)
        self.assertFalse(
            any(_matches_prefix(mod, 'langfuse') for mod in imports),
            f'demo/langfuse_scores.py must use HTTP requests, not the langfuse SDK: {imports}',
        )


class AppSeparationTests(SimpleTestCase):
    """Directional separation between `content`, `demo`, and `danielmherman`."""

    def test_content_app_never_imports_demo_or_project_package(self):
        offenders = [
            f'{path.relative_to(REPO_ROOT).as_posix()}:{lineno} imports {module}'
            for path in _iter_app_files('content', include_migrations=True, include_commands=True)
            for module, _, lineno in _resolved_imports(path)
            if _matches_prefix(module, 'demo') or _matches_prefix(module, 'danielmherman')
        ]

        self.assertEqual(
            offenders,
            [],
            'content/ must stay independent of demo/ and danielmherman/: ' + '; '.join(offenders),
        )

    def test_demo_imports_from_content_are_confined_to_oauth_telemetry(self):
        allowed_content = frozenset({'content.models', 'content.telemetry'})
        offenders: list[str] = []
        for path in _iter_app_files('demo', include_migrations=True, include_commands=True):
            rel = path.relative_to(REPO_ROOT).as_posix()
            for module, _, lineno in _resolved_imports(path):
                if not _matches_prefix(module, 'content'):
                    continue
                if rel == 'demo/oauth.py' and module in allowed_content:
                    continue
                offenders.append(f'{rel}:{lineno} imports {module}')

        self.assertEqual(
            offenders,
            [],
            'unexpected demo/ -> content/ import outside demo/oauth.py telemetry: '
            + '; '.join(offenders),
        )


class DemoInternalBoundaryTests(SimpleTestCase):
    """Internal BFF layering inside `demo/` and `demo/ask/`."""

    def test_pure_wire_intent_and_envelope_modules_forbid_http_views_and_client(self):
        pure_modules = (
            'demo/agent_contract.py',
            'demo/ask/intent.py',
            'demo/ask/envelope.py',
        )
        forbidden = ('django.http', 'demo.views', 'demo.ask.views', 'demo.agent_client')
        offenders = [
            f'{rel}:{lineno} imports {module}'
            for rel in pure_modules
            for module, _, lineno in _resolved_imports(REPO_ROOT / rel)
            if any(_matches_prefix(module, target) for target in forbidden)
        ]

        self.assertEqual(
            offenders,
            [],
            'pure wire/intent/envelope modules must not import HTTP, views, or agent_client: '
            + '; '.join(offenders),
        )

    def test_agent_client_never_imports_views_models_or_http(self):
        forbidden = ('django.http', 'demo.views', 'demo.ask', 'demo.models')
        offenders = [
            f'demo/agent_client.py:{lineno} imports {module}'
            for module, _, lineno in _resolved_imports(REPO_ROOT / 'demo' / 'agent_client.py')
            if any(_matches_prefix(module, target) for target in forbidden)
        ]

        self.assertEqual(
            offenders,
            [],
            'demo/agent_client.py must not depend on views, models, or django.http: '
            + '; '.join(offenders),
        )

    def test_demo_ask_subpackage_never_imports_demo_views(self):
        offenders: list[str] = []
        for path in sorted((REPO_ROOT / 'demo' / 'ask').rglob('*.py')):
            if '__pycache__' in path.parts:
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            for module, _, lineno in _resolved_imports(path):
                if _matches_prefix(module, 'demo.views'):
                    offenders.append(f'{rel}:{lineno} imports {module}')

        self.assertEqual(
            offenders,
            [],
            'demo/ask/ must not import demo.views at module or function scope: '
            + '; '.join(offenders),
        )

    def test_domain_support_modules_never_import_views_or_http(self):
        support_modules = (
            'demo/models.py',
            'demo/conversations.py',
            'demo/provisioning.py',
            'demo/langfuse_scores.py',
        )
        forbidden = ('django.http', 'demo.views', 'demo.ask', 'demo.agent_client')
        offenders = [
            f'{rel}:{lineno} imports {module}'
            for rel in support_modules
            for module, _, lineno in _resolved_imports(REPO_ROOT / rel)
            if any(_matches_prefix(module, target) for target in forbidden)
        ]

        self.assertEqual(
            offenders,
            [],
            'domain support modules must not depend on views, HTTP, or agent_client: '
            + '; '.join(offenders),
        )


class SubprocessIsolationTests(SimpleTestCase):
    """Request-handling code forbids shell invocation and unallowlisted subprocesses."""

    def test_request_handling_code_forbids_subprocess_and_pty(self):
        offenders: list[str] = []
        for app in APPS:
            for path in _iter_app_files(app, exclude_files=NON_REQUEST_EXCLUSIONS):
                rel = path.relative_to(REPO_ROOT).as_posix()
                for module, _, lineno in _resolved_imports(path):
                    if _matches_prefix(module, 'pty') or (
                        _matches_prefix(module, 'subprocess') and rel not in SUBPROCESS_ALLOWLIST
                    ):
                        offenders.append(f'{rel}:{lineno} imports {module}')

        self.assertEqual(
            offenders,
            [],
            'request-handling code must not import pty or unallowlisted subprocess: '
            + '; '.join(offenders),
        )

    def test_request_handling_code_forbids_os_system_popen_and_shell_true(self):
        offenders: list[str] = []
        for app in APPS:
            for path in _iter_app_files(app, exclude_files=NON_REQUEST_EXCLUSIONS):
                rel = path.relative_to(REPO_ROOT).as_posix()
                tree = ast.parse(path.read_text(encoding='utf-8'))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    if (
                        isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == 'os'
                        and node.func.attr in {'system', 'popen'}
                    ):
                        offenders.append(f'{rel}:{node.lineno} calls os.{node.func.attr}')
                    for kw in node.keywords:
                        if (
                            kw.arg == 'shell'
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                        ):
                            offenders.append(f'{rel}:{node.lineno} passes shell=True')

        self.assertEqual(
            offenders,
            [],
            'request-handling code must never call os.system/os.popen or pass shell=True: '
            + '; '.join(offenders),
        )
