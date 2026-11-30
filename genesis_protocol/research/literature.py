"""Literature retrieval with provenance, from free and keyless sources.

The research package used to ship only an offline library, so "literature
review" meant "the entries someone typed in". This module fetches real records
from two free APIs that need no key:

* **OpenAlex** (``api.openalex.org``) - primary, because every record carries a
  DOI or an OpenAlex id, a publication year and an author list;
* **arXiv** (``export.arxiv.org``) - fallback for preprints, because the Atom
  feed is public and keyless.

Rules this module keeps:

* **no record without an identifier** - a paper without a DOI/arXiv id cannot
  become a ``Source``, because a citation nobody can resolve is not evidence;
* **fail closed** - a network failure raises ``LiteratureError`` and the caller
  must say so; nothing here invents a title, an author or a year;
* **cache for reproducibility** - responses are written to a JSON cache keyed by
  the query, so a rerun reads the same records even with no network, and the
  report can name the exact query that produced them.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .sources import PAPER, Source, SourceSet

CACHE_DIR = "data/research/literature"
USER_AGENT = "genesis-research/1 (mailto:{mailto})"

JsonFn = Callable[[str], dict]
TextFn = Callable[[str], str]


class LiteratureError(RuntimeError):
    """The literature could not be retrieved. Never replaced by a guess."""


class CitationError(ValueError):
    """A record has no resolvable identifier, so it cannot be evidence."""


@dataclass(frozen=True)
class Paper:
    """One retrieved record. Every field came from the API, none was inferred."""

    paper_id: str          # "doi:10.1234/x" or "openalex:W123" or "arxiv:2401.00001"
    title: str
    year: int | None
    doi: str = ""
    url: str = ""
    authors: tuple[str, ...] = ()
    cited_by: int | None = None
    venue: str = ""
    abstract: str = ""
    api: str = ""
    retrieved_at: str = ""

    def citation(self) -> str:
        first = self.authors[0] if self.authors else "unknown author"
        year = self.year if self.year is not None else "n.d."
        tail = f" {self.venue}" if self.venue else ""
        return f"{first} et al. ({year}). {self.title}.{tail} {self.url}".strip()

    def to_source(self) -> Source:
        """A ``Source`` whose origin is the identifier, so copies are not independent."""
        if not self.paper_id.strip():
            raise CitationError("a paper without an identifier cannot be a source")
        return Source(
            id=self.paper_id,
            title=self.title,
            origin=self.doi or self.paper_id,
            kind=PAPER,
            citation=self.citation(),
            payload={
                "doi": self.doi,
                "year": self.year,
                "authors": list(self.authors),
                "cited_by": self.cited_by,
                "venue": self.venue,
                "url": self.url,
                "api": self.api,
                "retrieved_at": self.retrieved_at,
            },
        )

    def to_dict(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "year": self.year,
            "doi": self.doi,
            "url": self.url,
            "authors": list(self.authors),
            "cited_by": self.cited_by,
            "venue": self.venue,
            "api": self.api,
            "retrieved_at": self.retrieved_at,
        }


@dataclass
class LiteratureResult:
    """What a search found, and how. ``ok`` is false when nothing was retrieved."""

    query: str
    papers: list[Paper] = field(default_factory=list)
    api: str = ""
    cached: bool = False
    error: str = ""
    retrieved_at: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.papers) and not self.error

    def to_sources(self) -> SourceSet:
        sources = SourceSet()
        for paper in self.papers:
            try:
                sources.add(paper.to_source())
            except (CitationError, ValueError):
                continue
        return sources

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "ok": self.ok,
            "api": self.api,
            "cached": self.cached,
            "error": self.error,
            "retrieved_at": self.retrieved_at,
            "count": len(self.papers),
            "papers": [paper.to_dict() for paper in self.papers],
        }


def _default_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT.format(mailto="")})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LiteratureError(f"could not reach {urllib.parse.urlparse(url).netloc}: "
                              f"{exc.__class__.__name__}") from None
    except json.JSONDecodeError:
        raise LiteratureError("the API returned a non-JSON body") from None


def _default_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT.format(mailto="")})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            return response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LiteratureError(f"could not reach {urllib.parse.urlparse(url).netloc}: "
                              f"{exc.__class__.__name__}") from None


def _openalex(query: str, limit: int, json_fn: JsonFn, mailto: str) -> list[Paper]:
    params = {"search": query, "per-page": str(max(1, min(limit, 25)))}
    if mailto:
        params["mailto"] = mailto
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    payload = json_fn(url)
    papers: list[Paper] = []
    for work in payload.get("results") or []:
        doi = str(work.get("doi") or "").replace("https://doi.org/", "")
        work_id = str(work.get("id") or "").rsplit("/", 1)[-1]
        paper_id = f"doi:{doi}" if doi else (f"openalex:{work_id}" if work_id else "")
        if not paper_id:
            continue
        authors = tuple(
            str((auth.get("author") or {}).get("display_name") or "")
            for auth in work.get("authorships") or []
        )
        venue = ""
        primary = work.get("primary_location") or {}
        if isinstance(primary, dict):
            venue = str((primary.get("source") or {}).get("display_name") or "")
        papers.append(
            Paper(
                paper_id=paper_id,
                title=str(work.get("title") or "").strip(),
                year=work.get("publication_year"),
                doi=doi,
                url=work.get("doi") or work.get("id") or "",
                authors=tuple(a for a in authors if a),
                cited_by=work.get("cited_by_count"),
                venue=venue,
                api="openalex",
                retrieved_at=datetime.now(UTC).isoformat(),
            )
        )
    return papers


_ARXIV_NS = {"a": "http://www.w3.org/2005/Atom"}


def _arxiv(query: str, limit: int, text_fn: TextFn) -> list[Paper]:
    url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": f"all:{query}", "max_results": str(max(1, min(limit, 25)))}
    )
    try:
        root = ET.fromstring(text_fn(url))
    except ET.ParseError:
        raise LiteratureError("arXiv returned a body that is not an Atom feed") from None
    papers: list[Paper] = []
    for entry in root.findall("a:entry", _ARXIV_NS):
        raw_id = (entry.findtext("a:id", default="", namespaces=_ARXIV_NS) or "").strip()
        arxiv_id = raw_id.rsplit("/abs/", 1)[-1]
        if not arxiv_id:
            continue
        published = entry.findtext("a:published", default="", namespaces=_ARXIV_NS) or ""
        papers.append(
            Paper(
                paper_id=f"arxiv:{arxiv_id}",
                title=" ".join((entry.findtext("a:title", default="", namespaces=_ARXIV_NS) or "").split()),
                year=int(published[:4]) if published[:4].isdigit() else None,
                url=raw_id,
                authors=tuple(
                    (author.findtext("a:name", default="", namespaces=_ARXIV_NS) or "")
                    for author in entry.findall("a:author", _ARXIV_NS)
                ),
                abstract=" ".join(
                    (entry.findtext("a:summary", default="", namespaces=_ARXIV_NS) or "").split()
                ),
                api="arxiv",
                retrieved_at=datetime.now(UTC).isoformat(),
            )
        )
    return papers


def _cache_path(query: str, cache_dir: str | Path) -> Path:
    digest = hashlib.sha256(query.strip().lower().encode()).hexdigest()[:16]
    return Path(cache_dir) / f"{digest}.json"


def search(
    query: str,
    *,
    limit: int = 5,
    mailto: str = "",
    cache_dir: str | Path = CACHE_DIR,
    json_fn: JsonFn | None = None,
    text_fn: TextFn | None = None,
    use_cache: bool = True,
) -> LiteratureResult:
    """Fetch records for ``query``. OpenAlex first, arXiv as the fallback.

    A cached response is used when present, so a study reruns offline against
    exactly the records its first run saw.
    """
    if not query.strip():
        raise LiteratureError("a literature search needs a query")
    path = _cache_path(query, cache_dir)
    if use_cache and path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        return LiteratureResult(
            query=query,
            papers=[Paper(**paper) for paper in cached["papers"]],
            api=cached.get("api", ""),
            cached=True,
            retrieved_at=cached.get("retrieved_at", ""),
        )

    getter = json_fn or _default_json
    errors: list[str] = []
    papers: list[Paper] = []
    api = ""
    try:
        papers = _openalex(query, limit, getter, mailto)
        api = "openalex"
    except LiteratureError as exc:
        errors.append(str(exc))
    if not papers:
        try:
            papers = _arxiv(query, limit, text_fn or _default_text)
            api = "arxiv" if papers else ""
        except LiteratureError as exc:
            errors.append(str(exc))

    if not papers:
        return LiteratureResult(query=query, error="; ".join(errors) or "no records found")

    result = LiteratureResult(
        query=query, papers=papers, api=api,
        retrieved_at=datetime.now(UTC).isoformat(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"query": query, "api": api, "retrieved_at": result.retrieved_at,
             "papers": [paper.to_dict() for paper in papers]},
            indent=2,
        ),
        encoding="utf-8",
    )
    return result


def merge_sources(*groups: Iterable[Source]) -> SourceSet:
    """Union several source groups, refusing a duplicated identifier."""
    combined = SourceSet()
    for group in groups:
        for source in group:
            try:
                combined.add(source)
            except ValueError:
                # The same paper reachable twice is one source, not corroboration.
                continue
    return combined


__all__ = [
    "CACHE_DIR",
    "CitationError",
    "LiteratureError",
    "LiteratureResult",
    "Paper",
    "merge_sources",
    "search",
]
