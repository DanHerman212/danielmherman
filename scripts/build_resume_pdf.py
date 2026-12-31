#!/usr/bin/env python3
"""Render content/resume_data.json through resume_pdf.html into a static PDF."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.template import Context, Engine

ROOT = Path(__file__).resolve().parent.parent
RESUME_JSON = ROOT / "content" / "resume_data.json"
PDF_TEMPLATE = ROOT / "content" / "templates" / "content" / "resume_pdf.html"
OUTPUT_PDF = ROOT / "content" / "static" / "resume" / "Dan_Herman_Resume.pdf"

_CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
)


def _find_chrome() -> str:
    env_bin = os.environ.get("CHROME_BIN", "").strip()
    if env_bin:
        return env_bin
    for candidate in _CHROME_CANDIDATES:
        if os.path.isabs(candidate):
            if os.path.isfile(candidate):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise FileNotFoundError(
        "Chrome/Chromium binary not found; set CHROME_BIN to generate the resume PDF."
    )


def _count_pdf_pages(pdf_bytes: bytes) -> int:
    # Each leaf page dictionary has `/Type /Page` (not `/Pages`).
    return len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))


def build_resume_pdf(output_path: Path = OUTPUT_PDF, phone: str | None = None) -> Path:
    resume_data = json.loads(RESUME_JSON.read_text(encoding="utf-8"))
    if phone:
        # Application copy only: the public PDF and resume_data.json never carry a phone number.
        resume_data["header"]["phone"] = phone
    engine = Engine(autoescape=True)
    template = engine.from_string(PDF_TEMPLATE.read_text(encoding="utf-8"))
    rendered_html = template.render(Context({"resume": resume_data}))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    chrome_bin = _find_chrome()

    with tempfile.TemporaryDirectory() as tmp_dir:
        html_path = Path(tmp_dir) / "resume_pdf.html"
        html_path.write_text(rendered_html, encoding="utf-8")

        subprocess.run(
            [
                chrome_bin,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={output_path}",
                html_path.as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    pdf_bytes = output_path.read_bytes()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise RuntimeError(f"Generated file {output_path} is not a valid PDF.")

    pages = _count_pdf_pages(pdf_bytes)
    print(f"Wrote {output_path} ({len(pdf_bytes):,} bytes, {pages} page(s))")
    return output_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phone", help="Add a phone number (application copy only).")
    parser.add_argument("--output", type=Path, default=OUTPUT_PDF, help="Output PDF path.")
    args = parser.parse_args()
    if args.phone and args.output.resolve() == OUTPUT_PDF.resolve():
        parser.error("--phone requires --output outside the public static path.")
    build_resume_pdf(args.output, phone=args.phone)
