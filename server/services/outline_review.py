"""Human decisions are tied to the full ordered outline and saved body revision."""

from __future__ import annotations

import hashlib
import json
from typing import Literal, get_args

OutlineDecision = Literal["fulfilled", "missing", "replanned"]
_DECISIONS = get_args(OutlineDecision)


def outline_review_basis(body_rev: int, outline_rev: int, nodes: list[str]) -> str:
    # Position is meaningful even for duplicate nodes. A few import paths
    # have no outline revision yet, so include the actual text as well.
    data = json.dumps([body_rev, outline_rev, nodes], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def validated_decisions(raw: object, nodes: list[str]) -> dict[str, OutlineDecision]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(i): raw[str(i)] for i, node in enumerate(nodes, 1)
        if isinstance(node, str) and node.strip() and raw.get(str(i)) in _DECISIONS
    }
