"""Canonical 12-layer architecture metadata loaded from Markdown specs."""

import re
from pathlib import Path

ARCHITECTURE_DOCS_DIR = Path(__file__).resolve().parent / "architecture_docs"

_REQUIRED_FRONTMATTER_KEYS = (
    "id",
    "slug",
    "plane",
    "name",
    "beat_summary",
    "purpose",
    "boundary",
    "stack",
    "dd_from",
    "dd_to",
    "dd_gov",
)


def _extract_section(body: str, heading_prefix: str) -> str:
    """Extract content under a level-2 Markdown heading up to the next heading."""
    pattern = rf"^##\s+{re.escape(heading_prefix)}[^\n]*\n(.*?)(?=^##\s+|\Z)"
    match = re.search(pattern, body, flags=re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError(f"Missing section starting with '## {heading_prefix}'")
    return match.group(1).strip()


def _parse_terms_table(section_text: str) -> list[tuple[str, str]]:
    """Parse a 2-column Markdown table into (term, definition) tuples."""
    terms: list[tuple[str, str]] = []
    for raw_line in section_text.splitlines():
        line = raw_line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        inner = line[1:-1]
        cells = [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", inner)]
        if len(cells) < 2:
            continue
        col0, col1 = cells[0], cells[1]
        if col0.lower() == "term" or set(col0) <= {"-", " ", ":"}:
            continue
        clean_term = re.sub(r"^\*\*(.+)\*\*$", r"\1", col0).strip()
        if not clean_term or not col1:
            raise ValueError(f"Empty term or definition in row: {line}")
        terms.append((clean_term, col1))
    if not terms:
        raise ValueError("Section 3 table produced zero terms")
    return terms


_UL_RE = re.compile(r"^[-*][ \t]{1,8}(.{0,2000})$")
_OL_RE = re.compile(r"^\d{1,4}\.[ \t]{1,8}(.{0,2000})$")
_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_CALLOUT_TITLE_RE = re.compile(
    r"^\*\*([^*]{1,200})\*\*[ \t]{0,8}(?:[:\u2014\u2013-][ \t]{0,8})?(.{0,2000})$"
)


def _parse_context_blocks(section_text: str) -> list[dict]:
    """Parse Section 4 Markdown into ordered heading, paragraph, list, and callout blocks."""
    blocks: list[dict] = []
    mode: str | None = None
    buf: list[str] = []

    def flush():
        nonlocal mode, buf
        if not mode or not buf:
            mode = None
            buf = []
            return
        if mode == "paragraph":
            blocks.append({"type": "paragraph", "text": " ".join(buf)})
        elif mode == "ul":
            blocks.append({"type": "ul", "items": list(buf)})
        elif mode == "ol":
            blocks.append({"type": "ol", "items": list(buf)})
        elif mode == "callout":
            full = " ".join(part for part in buf if part)
            m = _CALLOUT_TITLE_RE.match(full)
            if m and m.group(2).strip():
                blocks.append({"type": "callout", "title": m.group(1).strip(), "text": m.group(2).strip()})
            else:
                blocks.append({"type": "callout", "title": "", "text": full})
        mode = None
        buf = []

    for raw_line in section_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            flush()
            continue

        if stripped.startswith("### "):
            flush()
            blocks.append({"type": "heading", "text": stripped[4:].strip()})
            continue

        ul_m = _UL_RE.match(stripped)
        if ul_m:
            if mode != "ul":
                flush()
                mode = "ul"
            buf.append(ul_m.group(1).strip())
            continue

        ol_m = _OL_RE.match(stripped)
        if ol_m:
            if mode != "ol":
                flush()
                mode = "ol"
            buf.append(ol_m.group(1).strip())
            continue

        q_m = _QUOTE_RE.match(stripped)
        if q_m:
            if mode != "callout":
                flush()
                mode = "callout"
            q_text = q_m.group(1).strip()
            if q_text:
                buf.append(q_text)
            continue

        if mode in {"ul", "ol"} and raw_line.startswith(("  ", "\t")):
            buf[-1] = f"{buf[-1]} {stripped}"
            continue

        if mode != "paragraph":
            flush()
            mode = "paragraph"
        buf.append(stripped)

    flush()
    if not blocks:
        raise ValueError("Section 4 produced zero context blocks")
    return blocks


def _parse_layer_markdown(path: Path) -> dict:
    """Parse a single canonical architecture layer Markdown file into a dict."""
    raw = path.read_text(encoding="utf-8")
    fm_match = re.match(r"^---\n(.*?)\n---\n(.*)\Z", raw, flags=re.DOTALL)
    if not fm_match:
        raise ValueError(f"{path.name}: missing YAML-style frontmatter block")

    meta: dict[str, str] = {}
    for fm_line in fm_match.group(1).splitlines():
        if not fm_line.strip():
            continue
        if ":" not in fm_line:
            raise ValueError(f"{path.name}: invalid frontmatter line '{fm_line}'")
        key, val = fm_line.split(":", 1)
        meta[key.strip()] = val.strip()

    for key in _REQUIRED_FRONTMATTER_KEYS:
        if not meta.get(key):
            raise ValueError(f"{path.name}: missing or empty frontmatter key '{key}'")

    body = fm_match.group(2)

    dd_intro = _extract_section(body, "1.")
    if not dd_intro:
        raise ValueError(f"{path.name}: empty Section 1 definition")

    sec2 = _extract_section(body, "2.")
    mermaid_match = re.search(r"```mermaid\n(.*?)\n```", sec2, flags=re.DOTALL)
    if not mermaid_match or not mermaid_match.group(1).strip():
        raise ValueError(f"{path.name}: missing fenced mermaid diagram in Section 2")
    mermaid_source = mermaid_match.group(1).strip("\n")

    dd_terms = _parse_terms_table(_extract_section(body, "3."))

    sec4 = _extract_section(body, "4.")
    dd_context_blocks = _parse_context_blocks(sec4)
    dd_context_paragraphs = [
        b["text"] for b in dd_context_blocks if b["type"] == "paragraph"
    ]

    return {
        **meta,
        "dd_intro": dd_intro,
        "mermaid_source": mermaid_source,
        "dd_terms": dd_terms,
        "dd_context_blocks": dd_context_blocks,
        "dd_context_paragraphs": dd_context_paragraphs,
    }


def _load_architecture_layers() -> list[dict]:
    """Load and validate all 12 numbered Markdown specs in layer order."""
    paths = sorted(ARCHITECTURE_DOCS_DIR.glob("[0-9][0-9]-*.md"))
    layers = [_parse_layer_markdown(p) for p in paths]
    expected_ids = [f"{i:02d}" for i in range(1, 13)]
    actual_ids = [layer["id"] for layer in layers]
    if actual_ids != expected_ids:
        raise ValueError(f"Expected layer IDs {expected_ids}, loaded {actual_ids}")
    return layers


ARCHITECTURE_LAYERS = _load_architecture_layers()

ARCHITECTURE_TRACE_STEPS = [
    {
        "layer": "01",
        "edges": [],
        "gov": ["10", "11"],
        "story": "A clinician enters a discharge question in the browser workspace. The Django BFF validates the session, enforces per-user quotas, and prepares an authenticated call.",
    },
    {
        "layer": "02",
        "edges": ["edge-01-02"],
        "gov": ["10", "11"],
        "story": "Public traffic crosses the Global External ALB and Cloud Armor WAF, enforcing path-scoped throttling and stamping a global trace ID ahead of app compute.",
    },
    {
        "layer": "03",
        "edges": ["edge-02-03"],
        "gov": ["09", "10", "11"],
        "story": "The stateless Starlette & LangGraph Orchestrator receives the request with an OIDC token and selects either a deterministic fast-path or a bounded reasoning loop.",
    },
    {
        "layer": "08",
        "edges": ["edge-03-08"],
        "gov": ["10", "11"],
        "story": "Before generating a response, the Orchestrator loads admission-pinned conversation history from Cloud SQL PostgreSQL and replays prior tool calls structurally.",
    },
    {
        "layer": "04",
        "edges": ["edge-03-04"],
        "gov": ["09", "10", "11"],
        "story": "Model inference routes through the Model Runtime & Gateway, applying the pinned Vertex AI Gemini revision, timeout deadline, thinking budget, and token accounting.",
    },
    {
        "layer": "05",
        "edges": ["edge-03-05"],
        "gov": ["10", "11"],
        "story": "When patient evidence or scoring is needed, the FastMCP Tools & Grounding server validates typed arguments and isolates queries to the pinned admission.",
    },
    {
        "layer": "06",
        "edges": ["edge-05-06"],
        "gov": ["09", "10", "12"],
        "story": "To assess readmission risk, Layer 05 invokes the Custom ML Models endpoint—returning calibrated XGBoost probabilities alongside exact per-patient TreeSHAP drivers.",
    },
    {
        "layer": "07",
        "edges": ["edge-05-07"],
        "gov": ["09", "10", "11"],
        "story": "Simultaneously, Layer 05 queries read-only BigQuery tables and the ScaNN Tree-AH vector index, returning grounded evidence for Layer 03 guardrails to stream back through Layer 01.",
    },
]

_LAYERS_BY_SLUG = {layer["slug"]: layer for layer in ARCHITECTURE_LAYERS}


def get_layer_by_slug(slug: str) -> dict | None:
    """Return a canonical architecture layer dictionary by its URL slug."""
    return _LAYERS_BY_SLUG.get(slug)


def get_adjacent_layers(slug: str) -> tuple[dict, dict] | None:
    """Return (prev_layer, next_layer) wrapping cleanly across the 12 layers."""
    for idx, layer in enumerate(ARCHITECTURE_LAYERS):
        if layer["slug"] == slug:
            prev_layer = ARCHITECTURE_LAYERS[(idx - 1) % len(ARCHITECTURE_LAYERS)]
            next_layer = ARCHITECTURE_LAYERS[(idx + 1) % len(ARCHITECTURE_LAYERS)]
            return prev_layer, next_layer
    return None


def build_hub_payload() -> dict:
    """Serialize minimal interactive map + beat payload for json_script."""
    return {
        "layers": {
            layer["id"]: {
                "id": layer["id"],
                "name": layer["name"],
                "beatSummary": layer["beat_summary"],
                "purpose": layer["purpose"],
                "boundary": layer["boundary"],
                "stack": layer["stack"],
            }
            for layer in ARCHITECTURE_LAYERS
        },
        "traceSteps": ARCHITECTURE_TRACE_STEPS,
    }
