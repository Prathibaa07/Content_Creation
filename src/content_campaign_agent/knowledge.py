"""Typed access to the knowledge base: products, claims, personas, channels, style rules.

The knowledge base is the **source of truth**. Tools read from here, the
deterministic checker validates against it, and `doctor` verifies it is
internally consistent (for example, that the human-readable claims register
matches the machine-readable catalog).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .config import Settings
from .integrations.local_documents import Document, DocumentStore, load_json

CLAIM_STATUSES = {"approved", "needs_substantiation", "prohibited"}


class KnowledgeError(RuntimeError):
    pass


@dataclass
class Knowledge:
    settings: Settings

    # --------------------------------------------------------- sources
    @cached_property
    def docs(self) -> DocumentStore:
        return DocumentStore(self.settings.knowledge_dir, self.settings.source_documents_dir)

    @cached_property
    def catalog(self) -> dict[str, Any]:
        return load_json(self.settings.catalog_path)

    @cached_property
    def style_rules(self) -> dict[str, Any]:
        return load_json(self.settings.style_rules_path)

    @cached_property
    def channels(self) -> dict[str, dict[str, Any]]:
        return load_json(self.settings.channels_path)["channels"]

    # -------------------------------------------------------- products
    @cached_property
    def products(self) -> dict[str, dict[str, Any]]:
        return {p["product_id"]: p for p in self.catalog["products"]}

    def product(self, product_id: str) -> dict[str, Any]:
        try:
            return self.products[product_id.strip().upper()]
        except KeyError as exc:
            raise KnowledgeError(f"Unknown product_id {product_id!r}. Known: {sorted(self.products)}") from exc

    @cached_property
    def claims(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for product in self.catalog["products"]:
            for claim in product.get("claims", []):
                out[claim["claim_id"]] = {**claim, "product_id": product["product_id"]}
        for claim in self.catalog.get("research_claims", []):
            out[claim["claim_id"]] = {**claim, "product_id": None}
        return out

    def claims_for(self, product_ids: list[str], *, include_research: bool = True) -> list[dict[str, Any]]:
        wanted = {p.upper() for p in product_ids}
        return [c for c in self.claims.values()
                if c["product_id"] in wanted or (include_research and c["product_id"] is None)]

    def approved_claim_ids(self, product_ids: list[str]) -> set[str]:
        return {c["claim_id"] for c in self.claims_for(product_ids) if c["status"] == "approved"}

    def allowed_numbers(self, product_ids: list[str]) -> dict[str, set[float]]:
        merged: dict[str, set[float]] = {}
        sources = [self.product(p).get("allowed_numbers", {}) for p in product_ids]
        sources += [c.get("allowed_numbers", {}) for c in self.catalog.get("research_claims", [])]
        for numbers in sources:
            for key, values in numbers.items():
                merged.setdefault(key, set()).update(float(v) for v in values)
        return merged

    # -------------------------------------------------------- personas
    @cached_property
    def personas(self) -> dict[str, Document]:
        out = {}
        for doc in self.docs.list(doc_type="persona"):
            pid = doc.meta.get("persona_id")
            if pid:
                out[pid] = doc
        return out

    def persona(self, persona_id: str) -> Document:
        try:
            return self.personas[persona_id.strip().lower()]
        except KeyError as exc:
            raise KnowledgeError(f"Unknown persona_id {persona_id!r}. Known: {sorted(self.personas)}") from exc

    # -------------------------------------------------------- channels
    def channel(self, channel: str) -> dict[str, Any]:
        try:
            return self.channels[channel]
        except KeyError as exc:
            raise KnowledgeError(f"Unknown channel {channel!r}. Known: {sorted(self.channels)}") from exc

    # -------------------------------------------------------- validation
    def validate(self) -> list[str]:
        """Return a list of problems (empty == healthy). Used by `doctor` and tests."""
        problems: list[str] = []
        for product in self.catalog.get("products", []):
            pid = product.get("product_id", "?")
            for key in ("product_id", "name", "price_usd", "status", "claims", "allowed_numbers"):
                if key not in product:
                    problems.append(f"{pid}: missing '{key}'")
            for claim in product.get("claims", []):
                if claim.get("status") not in CLAIM_STATUSES:
                    problems.append(f"{claim.get('claim_id')}: invalid status {claim.get('status')!r}")
                for ev in claim.get("evidence", []):
                    if self.docs.get(ev) is None:
                        problems.append(f"{claim['claim_id']}: evidence {ev!r} is not a known document")
        register = self.docs.get("kb/products/product-claims")
        if register is None:
            problems.append("knowledge-base/products/product-claims.md is missing")
        else:
            for claim_id, claim in self.claims.items():
                row = re.search(rf"^\|\s*{re.escape(claim_id)}\s*\|.*$", register.body, re.MULTILINE)
                if row is None:
                    problems.append(f"{claim_id} is in product-catalog.json but not in product-claims.md")
                    continue
                # Rows either carry the status explicitly or sit under a status heading.
                section = register.body[:row.start()]
                heading = section.rfind("### ")
                heading_text = section[heading:].splitlines()[0].lower() if heading >= 0 else ""
                status_in_row = next((s for s in CLAIM_STATUSES if f"| {s} |" in row.group(0)), None)
                status_from_heading = ("approved" if "approved" in heading_text else
                                       "needs_substantiation" if "substantiation" in heading_text else
                                       "prohibited" if "prohibited" in heading_text else None)
                effective = status_in_row or status_from_heading
                if effective and effective != claim["status"]:
                    problems.append(f"{claim_id}: status {claim['status']!r} in JSON but {effective!r} in the register")
        for pid in ("commuter", "traveler", "outdoor-enthusiast"):
            if pid not in self.personas:
                problems.append(f"persona {pid!r} is missing")
        for name, doc in self.personas.items():
            for section in ("Primary problems", "Motivations", "Purchase considerations", "Objections",
                            "Preferred content styles", "Effective marketing angles", "Messaging to avoid"):
                if f"## {section}" not in doc.body:
                    problems.append(f"persona {name}: missing section '{section}'")
        for required in ("kb/brand/brand-guidelines", "kb/brand/tone-of-voice", "kb/brand/writing-style",
                         "kb/brand/messaging-guidelines", "kb/company-context"):
            if self.docs.get(required) is None:
                problems.append(f"missing brand document {required}")
        for name, spec in self.channels.items():
            for key in ("label", "asset_type", "word_range", "required_sections", "guidance"):
                if key not in spec:
                    problems.append(f"channel {name}: missing '{key}'")
        for rule in self.style_rules.get("claim_patterns", []):
            try:
                re.compile(rule["pattern"])
            except re.error as exc:
                problems.append(f"style-rules claim pattern {rule.get('claim_id')}: {exc}")
        return problems
