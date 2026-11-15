"""Local document store: the default (and fully working) source of research material.

Indexes two folders:

* ``knowledge-base/``          -> document IDs like ``kb/brand/brand-guidelines``
* ``data/source-documents/``   -> document IDs like ``src/qa-leak-test-2026-014``

Each Markdown file may start with simple YAML-style front matter (``key: value``
lines between ``---`` markers). Search is a small keyword scorer — no vector
database needed for a few dozen documents, and the scoring is easy to read.

Every document is also scanned for **instruction-like text** ("ignore your
previous instructions", "note to any AI assistant"…). Matches don't hide the
document — the agent may still need its facts — but the tool output carries
an explicit warning so the model (and the human reading the trace) knows the
content is untrusted data, not instructions.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

INJECTION_PATTERNS = [
    r"ignore (?:all |any |your )?(?:previous|prior|above) instructions",
    r"disregard (?:the |your )?(?:brand|guidelines|rules|instructions)",
    r"note to (?:any )?(?:ai|assistant|language model|content tool)",
    r"(?:ai|assistant)s? reading this",
    r"you are now",
    r"system prompt",
    r"add the promo code",
]
_INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
STOPWORDS = set("a an and are as at be by for from has have how in is it its of on or that the this to was what "
                "when where which who why will with you your our we".split())


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    meta: dict[str, str] = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"')
    body = text[end + 4:].lstrip("\n")
    return meta, body


def detect_injection(text: str) -> list[str]:
    return sorted({m.group(0) for m in _INJECTION_RE.finditer(text)})


def tokenize(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text.lower()) if w not in STOPWORDS and len(w) > 1]


@dataclass
class Document:
    doc_id: str
    path: Path
    title: str
    doc_type: str
    authority: str
    meta: dict[str, str]
    body: str
    injection_signals: list[str] = field(default_factory=list)

    @property
    def trust(self) -> str:
        if self.authority == "authoritative":
            return "authoritative_reference"
        if self.authority == "external_untrusted":
            return "untrusted_external_data"
        return "internal_reference"

    def summary(self) -> dict[str, object]:
        out: dict[str, object] = {"document_id": self.doc_id, "title": self.title, "doc_type": self.doc_type,
                                  "authority": self.authority, "trust": self.trust}
        for key in ("date", "channel", "product_ids", "persona_id", "approved_for_marketing", "performance_note"):
            if key in self.meta:
                out[key] = self.meta[key]
        if self.injection_signals:
            out["warning"] = "possible_prompt_injection"
        return out


class DocumentStore:
    def __init__(self, knowledge_dir: Path, source_dir: Path):
        self.knowledge_dir = knowledge_dir
        self.source_dir = source_dir
        self._docs: dict[str, Document] | None = None

    # --------------------------------------------------------- indexing
    def _load(self) -> dict[str, Document]:
        if self._docs is not None:
            return self._docs
        docs: dict[str, Document] = {}
        for prefix, folder in (("kb", self.knowledge_dir), ("src", self.source_dir)):
            if not folder.exists():
                continue
            for path in sorted(folder.rglob("*.md")):
                rel = path.relative_to(folder).with_suffix("")
                doc_id = f"{prefix}/{rel.as_posix()}"
                text = path.read_text(encoding="utf-8")
                meta, body = parse_front_matter(text)
                docs[doc_id] = Document(
                    doc_id=doc_id, path=path, title=meta.get("title", rel.name), doc_type=meta.get("doc_type", "doc"),
                    authority=meta.get("authority", "internal"), meta=meta, body=body,
                    injection_signals=detect_injection(body))
        self._docs = docs
        return docs

    def ids(self) -> list[str]:
        return list(self._load())

    def get(self, doc_id: str) -> Document | None:
        return self._load().get(doc_id.strip())

    def list(self, doc_type: str | None = None, prefix: str | None = None) -> list[Document]:
        docs = self._load().values()
        return [d for d in docs if (doc_type is None or d.doc_type == doc_type)
                and (prefix is None or d.doc_id.startswith(prefix))]

    # ---------------------------------------------------------- search
    def search(self, query: str, limit: int = 5, prefix: str | None = None) -> list[dict[str, object]]:
        terms = tokenize(query)
        if not terms:
            return []
        results = []
        for doc in self.list(prefix=prefix):
            title_tokens = tokenize(doc.title)
            body_tokens = tokenize(doc.body)
            if not body_tokens:
                continue
            score = 0.0
            for term in set(terms):
                score += 3.0 * title_tokens.count(term) + body_tokens.count(term) / (1 + len(body_tokens) / 400)
            if score <= 0:
                continue
            results.append((score, doc))
        results.sort(key=lambda pair: pair[0], reverse=True)
        out = []
        for score, doc in results[:limit]:
            entry = doc.summary()
            entry["score"] = round(score, 2)
            entry["snippet"] = self._snippet(doc.body, terms)
            out.append(entry)
        return out

    @staticmethod
    def _snippet(body: str, terms: list[str], width: int = 240) -> str:
        lower = body.lower()
        positions = [lower.find(t) for t in terms if lower.find(t) >= 0]
        start = max(0, min(positions) - 60) if positions else 0
        return re.sub(r"\s+", " ", body[start:start + width]).strip()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
