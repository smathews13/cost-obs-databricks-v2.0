#!/usr/bin/env python3
"""Generate the customer-facing v2 architecture PDF from the docs/ source.

Uses installed WeasyPrint (Python module or ``weasyprint`` CLI) and, when
present, the ``markdown`` package. Falls back to a local CommonMark-subset
converter so the build stays offline and deterministic.

    python3 scripts/generate_architecture_pdf.py
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MD = REPO_ROOT / "docs" / "cost-obs-architecture-v2.md"
DEFAULT_CSS = REPO_ROOT / "docs" / "cost-obs-architecture-v2.css"
DEFAULT_PDF = REPO_ROOT / "app" / "frontend" / "public" / "reports" / "cost-obs-architecture-v2.pdf"
ASSETS_PDF = REPO_ROOT / "app" / "backend" / "assets" / "cost-obs-architecture-v2.pdf"
STATIC_PDF = REPO_ROOT / "app" / "static" / "reports" / "cost-obs-architecture-v2.pdf"
OUTPUTS = (DEFAULT_PDF, ASSETS_PDF, STATIC_PDF)

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>cost-obs architecture v2.1</title>
  <link rel="stylesheet" href="{css_href}">
</head>
<body>
{body}
</body>
</html>
"""


def _inline(text: str) -> str:
    """Escape HTML, then restore a small set of markdown inline marks."""
    out = escape(text)
    out = _replace_code(out)
    out = _replace_pairs(out, "**", "strong")
    out = _replace_pairs(out, "`", "code")
    out = _replace_pairs(out, "*", "em")
    return out


def _replace_code(text: str) -> str:
    parts: list[str] = []
    i = 0
    while True:
        start = text.find("`", i)
        if start < 0:
            parts.append(text[i:])
            break
        end = text.find("`", start + 1)
        if end < 0:
            parts.append(text[i:])
            break
        parts.append(text[i:start])
        parts.append("<code>")
        parts.append(text[start + 1 : end])
        parts.append("</code>")
        i = end + 1
    return "".join(parts)


def _replace_pairs(text: str, mark: str, tag: str) -> str:
    if mark == "`":
        return text
    parts: list[str] = []
    i = 0
    n = len(mark)
    while True:
        start = text.find(mark, i)
        if start < 0:
            parts.append(text[i:])
            break
        end = text.find(mark, start + n)
        if end < 0:
            parts.append(text[i:])
            break
        parts.append(text[i:start])
        parts.append(f"<{tag}>")
        parts.append(text[start + n : end])
        parts.append(f"</{tag}>")
        i = end + n
    return "".join(parts)


def markdown_to_html_local(md_text: str) -> str:
    """Deterministic converter for this architecture document's subset."""
    lines = md_text.replace("\r\n", "\n").split("\n")
    html: list[str] = []
    i = 0
    in_code = False
    code: list[str] = []
    para: list[str] = []
    list_kind: str | None = None

    def flush_para() -> None:
        nonlocal para
        if para:
            html.append("<p>" + _inline(" ".join(para)) + "</p>")
            para = []

    def flush_list() -> None:
        nonlocal list_kind
        if list_kind:
            html.append(f"</{list_kind}>")
            list_kind = None

    def start_list(kind: str) -> None:
        nonlocal list_kind
        if list_kind != kind:
            flush_para()
            flush_list()
            html.append(f"<{kind}>")
            list_kind = kind

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            flush_para()
            flush_list()
            if in_code:
                html.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
                code = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code.append(line)
            i += 1
            continue
        if (
            line.startswith("|")
            and i + 1 < len(lines)
            and set(lines[i + 1].replace("|", "").replace(":", "").replace("-", "").strip()) <= {""}
        ):
            flush_para()
            flush_list()
            rows: list[str] = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(lines[i])
                i += 1
            html.append(_table_html(rows))
            continue
        stripped = line.strip()
        if not stripped:
            flush_para()
            flush_list()
            i += 1
            continue
        if stripped.startswith("> "):
            flush_para()
            flush_list()
            quote: list[str] = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(lines[i].lstrip("> ").rstrip())
                i += 1
            html.append("<blockquote><p>" + _inline(" ".join(quote)) + "</p></blockquote>")
            continue
        if stripped == "---":
            flush_para()
            flush_list()
            html.append("<hr>")
            i += 1
            continue
        heading = None
        for n, prefix in ((1, "# "), (2, "## "), (3, "### "), (4, "#### ")):
            if stripped.startswith(prefix):
                heading = n, stripped[len(prefix) :]
                break
        if heading:
            flush_para()
            flush_list()
            n, title = heading
            html.append(f"<h{n}>{_inline(title)}</h{n}>")
            i += 1
            continue
        if stripped.startswith("- "):
            start_list("ul")
            html.append("<li>" + _inline(stripped[2:]) + "</li>")
            i += 1
            continue
        if len(stripped) > 2 and stripped[0].isdigit() and stripped[1:3] in (". ", ") "):
            start_list("ol")
            html.append("<li>" + _inline(stripped.split(" ", 1)[1]) + "</li>")
            i += 1
            continue
        flush_list()
        para.append(stripped)
        i += 1

    flush_para()
    flush_list()
    if in_code:
        html.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
    return "\n".join(html)


def _table_html(rows: list[str]) -> str:
    def cells(row: str) -> list[str]:
        parts = [c.strip() for c in row.strip().strip("|").split("|")]
        return parts

    body_rows = [r for j, r in enumerate(rows) if j != 1]
    out = ["<table>", "<thead><tr>"]
    for c in cells(body_rows[0]):
        out.append(f"<th>{_inline(c)}</th>")
    out.append("</tr></thead><tbody>")
    for row in body_rows[1:]:
        out.append("<tr>")
        for c in cells(row):
            out.append(f"<td>{_inline(c)}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def render_body(md_text: str) -> str:
    try:
        import markdown

        return markdown.markdown(
            md_text,
            extensions=["tables", "fenced_code", "sane_lists"],
            output_format="html5",
        )
    except ImportError:
        return markdown_to_html_local(md_text)


def _find_weasyprint_cli() -> str | None:
    current_bin = (Path(sys.prefix) / "bin").resolve()
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory) / "weasyprint"
        if candidate.is_file() and candidate.parent.resolve() != current_bin:
            return str(candidate)
    return shutil.which("weasyprint")


def _load_homebrew_libraries() -> None:
    if sys.platform != "darwin" or os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"):
        return
    brew = shutil.which("brew")
    if not brew:
        return
    prefix = subprocess.run([brew, "--prefix"], capture_output=True, text=True, check=False)
    if prefix.returncode or not prefix.stdout.strip():
        return
    opt = Path(prefix.stdout.strip()) / "opt"
    libraries = [opt / package / "lib" for package in ("glib", "pango", "harfbuzz", "fontconfig")]
    if all(path.is_dir() for path in libraries):
        # macOS reads the loader path at process startup. Restart the pinned Python
        # instead of silently falling back to Homebrew's potentially older CLI.
        env = {**os.environ, "DYLD_FALLBACK_LIBRARY_PATH": os.pathsep.join(map(str, libraries))}
        os.execve(sys.executable, [sys.executable, *sys.argv], env)


def write_pdf(html: str, css_path: Path, pdf_path: Path, base_dir: Path) -> None:
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from weasyprint import HTML

        HTML(string=html, base_url=str(base_dir)).write_pdf(str(pdf_path))
        return
    except (ImportError, OSError):
        pass
    cli = _find_weasyprint_cli()
    if not cli:
        raise SystemExit(
            "WeasyPrint is required. Install the Python package or the weasyprint CLI."
        )
    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "architecture.html"
        html_path.write_text(html, encoding="utf-8")
        subprocess.check_call(
            [cli, "--stylesheet", str(css_path), str(html_path), str(pdf_path)],
        )


def render_pdf(md_path: Path, css_path: Path, pdf_path: Path) -> Path:
    md_text = md_path.read_text(encoding="utf-8")
    body = render_body(md_text)
    html = HTML_TEMPLATE.format(
        css_href=css_path.resolve().as_uri(),
        body=body,
    )
    write_pdf(html, css_path, pdf_path, md_path.parent.resolve())
    return pdf_path.resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_MD)
    parser.add_argument("--css", type=Path, default=DEFAULT_CSS)
    parser.add_argument("--output", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.input.is_file():
        print(f"Input not found: {args.input}", file=sys.stderr)
        return 1
    if not args.css.is_file():
        print(f"CSS not found: {args.css}", file=sys.stderr)
        return 1
    _load_homebrew_libraries()
    os.environ.setdefault("WEASYPRINT_FETCH", "0")
    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            generated = Path(tmp) / "cost-obs-architecture-v2.pdf"
            render_pdf(args.input, args.css, generated)
            expected = generated.read_bytes()
        stale = [
            str(path)
            for path in OUTPUTS
            if not path.is_file() or path.read_bytes() != expected
        ]
        if stale:
            raise SystemExit(f"{', '.join(stale)} is stale; run {Path(__file__).name}")
        return 0
    out = render_pdf(args.input, args.css, args.output)
    payload = out.read_bytes()
    for path in OUTPUTS:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.resolve() != out.resolve():
            path.write_bytes(payload)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
