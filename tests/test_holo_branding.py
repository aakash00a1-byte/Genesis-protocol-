"""The holo layer must not be branded with a year.

The user-facing shell, the holo docs and the renderer are named for what they
do, not for a decade. This guards against the old label creeping back in.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
FORBIDDEN = "2050"
SCANNED = [ROOT / "web", ROOT / "docs" / "holo"]


def _text_files():
    for base in SCANNED:
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in {".html", ".js", ".css", ".md", ".py"}:
                yield path


def test_no_year_branding_in_the_shell_or_holo_docs():
    offenders = []
    for path in _text_files():
        if FORBIDDEN in path.read_text(errors="ignore"):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, f"{FORBIDDEN} still appears in: {offenders}"


def test_knowledge_stats_count_a_map_or_a_number():
    """The endpoint returns nodes as a map and edges as a number; a bare
    `.length` made the page print NaN."""
    page = (ROOT / "web" / "templates" / "knowledge.html").read_text()
    assert "st.total_nodes" in page and "st.total_edges" in page
    assert "function size(" in page
    assert "nodes.length" not in page
