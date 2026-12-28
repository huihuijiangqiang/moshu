"""Chapter goals count Han characters and Latin words, not punctuation or tokens."""

import re
from dataclasses import dataclass, field

# Keep in sync with app/src/editor/prose-length.ts. A hyphenated model number
# or a contraction is one word. The ideographic zero is outside the Han blocks.
_WORD = re.compile(
    r"[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ee5f"
    r"\U0002f800-\U0002fa1f\U00030000-\U0003347f]|[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*"
)
_CLOSERS = "”’」』）》】〕〉\"')]}"


def count_generated_words(text: str) -> int:
    return sum(1 for _ in _WORD.finditer(text))


def _complete(line: str) -> bool:
    return line.rstrip().rstrip(_CLOSERS).endswith(("。", "！", "？", "…", ".", "!", "?"))


@dataclass
class ParagraphStop:
    """Stop requesting deltas at a complete paragraph, never split a network packet."""

    target: int
    pending: list[str] = field(default_factory=list)
    words: int = 0
    stopped: bool = False

    def feed(self, delta: str) -> bool:
        if self.stopped:
            return True
        if not delta:
            return False
        if "\n" not in delta and "\r" not in delta:
            self.pending.append(delta)
            return False
        lines = delta.replace("\r", "\n").split("\n")
        lines[0] = "".join(self.pending) + lines[0]
        self.pending = [lines.pop()]
        for line in lines:
            self.words += count_generated_words(line)
            if self.words >= self.target and _complete(line):
                self.stopped = True
                return True
        return False


def chapter_length_report(
    segments: list[dict], target: int, *, stopped: bool = False,
) -> dict:
    """Find a reversible split, never deleting content or overriding author decisions."""
    low, high = (9 * target + 9) // 10, 11 * target // 10
    kept = 0
    last_accepted = -1
    choices = []
    visible = [(i, row) for i, row in enumerate(segments) if row["decision"] != "rejected"]
    for i, row in visible:
        kept += count_generated_words(row["text"])
        if row["decision"] == "accepted":
            last_accepted = i
        if low <= kept <= high and _complete(row["text"]):
            choices.append((abs(kept - target), i, kept))
    report = {
        "target": target, "words": kept, "lower": low, "upper": high,
        "state": "short" if kept < low else "long" if kept > high else "within",
        "paragraphStop": stopped,
    }
    # For a deliberately stopped stream, the last packet may include half of
    # the next paragraph even when the total is within the tolerance.
    unfinished = stopped and visible and not _complete(visible[-1][1]["text"])
    if kept > high or unfinished:
        candidates = [c for c in choices if last_accepted <= c[1] < visible[-1][0]]
        if candidates:
            _, i, words = min(candidates)
            report["suggestion"] = {
                "throughId": segments[i]["id"], "throughParagraph": i + 1, "words": words,
                "ending": segments[i]["text"][-95:],
                "remaining": sum(1 for j, _ in visible if j > i),
            }
    return report
