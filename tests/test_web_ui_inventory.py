from pathlib import Path

from scripts.audit_web_ui import feature_pages, navigation_links, template_inventory


def test_feature_pages_reads_registered_template_pairs():
    source = """
_FEATURE_PAGES = [
    ('/skills', 'agents.html'),
    ('/memory', 'memory.html'),
]
"""
    assert feature_pages(source) == {
        "/skills": "agents.html",
        "/memory": "memory.html",
    }


def test_navigation_links_only_reads_primary_navigation():
    source = """
<nav>
  <a href="/chat" class="gx-nav__link">Chat</a>
  <a href="/skills" class="gx-nav__link is-active">Skills</a>
  <a href="/logout" class="gx-iconbtn">Sign out</a>
</nav>
"""
    assert navigation_links(source) == ["/chat", "/skills"]


def test_template_inventory_counts_controls(tmp_path: Path):
    template = tmp_path / "sample.html"
    template.write_text(
        '<form><input><select></select><button onclick="go()">Go</button>'
        '<canvas></canvas><a href="/x">x</a></form>',
        encoding="utf-8",
    )
    report = template_inventory(template)
    assert report["buttons"] == 1
    assert report["forms"] == 1
    assert report["inputs"] == 2
    assert report["canvases"] == 1
    assert report["inline_handlers"] == 1


def test_every_primary_navigation_link_has_a_registered_route():
    from scripts.audit_web_ui import build_report

    root = Path(__file__).resolve().parents[1]
    report = build_report(root)
    assert report["navigation"]["count"] >= 15
    assert report["navigation"]["unregistered"] == []
    assert report["templates"]["count"] >= 20
