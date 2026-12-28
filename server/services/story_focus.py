"""Bounded, lexical checks for a recurring story element going quiet."""

import re

_LABEL = re.compile(r"[\u3400-\u9fff]{2,12}")
_MIN_GAP = 3


def focus_checks(
    *, genre: str | None, guidance: dict, resident: list[dict],
    history: list[tuple[int, str]], planned: str,
) -> list[dict]:
    """Use only words the author supplied and earlier saved chapters actually used.

    A short form must independently recur in two chapters. No inferred synonym
    becomes a story fact, and an empty chapter cannot count towards a gap.
    """
    if len(history) < _MIN_GAP + 2:
        return []
    promise = next((
        str(row["expected"][0])[:2000]
        for row in guidance.get("requirements", [])
        if row.get("id") == "positioning.selling_point" and row.get("expected")
    ), "")
    if not promise or not any(item.get("kind") == "positioning" for item in resident):
        return []
    rules = [str(item["name"]) for item in resident if item.get("kind") == "rule" and item.get("name")]
    genres = re.findall(r"[\u3400-\u9fff]+", genre or "")
    checks = []
    used = set()
    for kind, names in (("rule", rules[:8]), ("genre", genres[:8])):
        for name in names:
            if not _LABEL.fullmatch(name):
                continue
            variants = [name]
            if len(name) >= 4:
                variants.append(name[:2] if kind == "rule" else name[-2:])
            terms = [word for word in variants if word in promise]
            if not terms or any(word in planned for word in terms):
                continue
            # Keep the observations local. No paragraphs or unverified
            # background material are added to this prompt or the usage log.
            appearances = {word: [n for n, body in history if word in body] for word in terms}
            if any(hits and hits[-1] > history[-1][0] - _MIN_GAP for hits in appearances.values()):
                continue
            term = next((word for word in terms if len(appearances[word]) >= 2), None)
            if not term or term in used:
                continue
            last = appearances[term][-1]
            end = history[-1][0]
            if any(not body.strip() for n, body in history if n > last):
                continue
            used.update(terms)
            label = "核心机制" if kind == "rule" else "题材线索"
            checks.append({
                "id": f"focus.{kind}", "checkType": "input", "sourceType": "positioning",
                "sourceId": None, "label": label, "status": "attention", "severity": "warning",
                "message": (
                    f"{label}用词“{term}”上次出现在第 {last} 章，第 {last + 1}–{end} 章未直接提及。"
                    "别称或暗写可能未计入。可核对它是否仍影响人物的选择和代价，无需刻意补词。"
                ),
                "expected": [], "evidence": [f"第 {last} 章 · {term}"],
            })
            break
    return checks
