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


def test_knowledge_stats_come_from_the_live_graph():
    """The page used to read /api/knowledge, whose nodes were a map and edges a
    number, and a bare `.length` printed NaN. It now reads the graph the work
    loop writes, where both are plain numbers - so a `.length` on them would be
    NaN again, and the legacy endpoint must not be read at all."""
    page = (ROOT / "web" / "templates" / "knowledge.html").read_text()
    assert "/api/knowledge/graph" in page
    assert "/api/knowledge/search" not in page
    assert "d.nodes" in page and "d.edges" in page
    # the counts are numbers; a `.length` on them is the NaN bug returning
    assert "d.nodes.length" not in page and "d.edges.length" not in page
    assert "nodes.length" not in page
