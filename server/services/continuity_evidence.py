"""Local evidence for continuity checks. No generation, writes or automatic identity merges.

Only quotations from current body revisions and explicit character attributes can
become a reference. Plans, instructions and candidates can only be compared to it.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

REFERENCE_BYTES = 18_000
MAX_ACTORS = 64
MAX_ALIASES = 5
MAX_CHECKS = 6
MAX_QUOTE = 92

# Chinese family names are a filter on a possible *new* name, not evidence of identity.
_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章"
    "云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安"
    "常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴宋茅"
    "庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田胡"
    "凌霍虞万支柯管卢莫柯房裘缪解应宗丁邓郁单杭洪包左石崔吉龚程嵇邢裴陆荣翁甄封叶"
    "司黎薄印白怀蒲邰乔侯秋宫宁仇栾戎龙段武隋聂温慕宁庄曾简易任岳晏付萧楚冷温尉肖"
)
_HAN = r"[\u3400-\u9fff]"
_FULL = rf"[{_SURNAMES}]{_HAN}{{2}}"
_GIVEN = re.compile(rf"(?:姓名[：，:]?|本名|名叫|我叫|全名是)({_FULL})(?=[。，！？、”\s]|$)")
_CALL = re.compile(rf"(?:^|[“：:！])({_FULL})(?=[！？，])")
_TITLE = re.compile(r"^(.)(?:嫂|叔|婶|姨|哥|姐|伯|师傅|先生|女士|医生|队长|师父)$")
_CHANGE = re.compile(r"化名|改名|改姓|更名|冒充|假扮|乔装|易容|假名|伪装|男装|女装|代号|同名|另一个叫")
_HYPOTHETICAL = re.compile(r"假如|假设|倘若|如果|推演中|梦里|扮演|排练|打个比方|要是|模拟中")
_FLASHBACK = re.compile(
    r"当年|那年|那会儿|那时|小时候|多年前|前年|去年|明年|过去的|[年月日]前|[年月日]后|补发|补领|旧款"
)
_NUMBER = r"[一二三四五六七八九十两零〇\d]{1,3}"
_AGE = re.compile(
    rf"^(?:[。，、：:]|年龄[：:]?)?(?:今年|如今|现年|年仅|刚满|才|已经|已满|年满|现在|是)?({_NUMBER})(?:周)?岁(?=了|[，。！？、；;”\s]|$)"
)
_UNDER = re.compile(rf"^(?:今年|还|现在)?(?:尚未满|不满|不到|没满|未满|活不到|还差一点满)({_NUMBER})(?:岁|[。！？，])")
_DUE = re.compile(rf"(?:今[天儿日]|这回|现在)[^。！？]{{0,14}}?({_NUMBER})岁(?:以前|前|之前)(?:的)?最后一(?:笔|份|次)")
_PRONOUN = re.compile(
    r"^(?:[，、（(：:]|是|原是|是个|是一名|是一位|性别为|性别[：:])([男女])(?:性|人|孩|子|士|[）)]|军官|舰长|兵|队长|医生|老师|司机|飞行员|警察|[。，]|$)"
)
_SPEAKER = re.compile(r"^(?:轻声|低声|突然|笑着|开口)?(?:说|问|答|道|喊)[：:，]?“[^”]+”$")
_FOLLOW = re.compile(r"^([她他])(?=把话|继续说|又说|说完|补充|接着说|话音|顿了顿)")
_SUBJECT = re.compile(
    r"^([她他])(?=转身|伸手|低头|抬起|蹲下|站起|手里|的手|身后|眉|右边|左边|转过|走到|朝我|收起|点头|笑了|拿起|看着)"
)
_REPEATED = re.compile(r"^[^。！？他她]{1,30}。我(?:刚才|曾)?问过([他她])，\1")
_BODY_PART = r"(?:左|右)?(?:边|侧)?(?:锁骨(?:底下|下方|下)?|胸口|胸部|胸膛|胸|颈部|脖子|颈|咽喉|喉咙|肩膀|肩头|肩|腹部|小腹|腹|手腕|手臂|胳膊|腕|上臂|小腿|大腿|脚踝|腿|手|脚)"
_INJURY = re.compile(
    rf"^(?:的)?({_BODY_PART})(?:上|处|里|的)?(?:旧伤|刀伤|枪伤|创口|伤口|伤势|伤(?!心)|中弹|中刀|负伤|骨折|受伤|被(?:刺|扎|砍|割|击)伤)"
)
_PIERCE = re.compile(r"(?:扎进|刺进|刺入|砍中|洞穿|穿透|击中|贯穿|射中|打穿)(?:了)?$")
_SITE = re.compile(rf"^(?:的)?({_BODY_PART})")
_LABELS = {"name": "人物姓名", "pronoun": "人物称谓", "age": "年龄与时间", "injury": "受伤位置"}
_INSTRUCTION_NOTES = {
    "name": "请核对补充要求中的姓名，确认是否有意使用别名。",
    "pronoun": "请核对补充要求中的代词及其指代对象。",
    "age": "请核对补充要求涉及的实龄、证件和事件时间。",
    "injury": "请核对补充要求中的受伤位置，区分原伤、症状和新伤。",
}


@dataclass(frozen=True)
class Passage:
    lines: tuple[str, ...]
    source: str = "body"
    chapter_id: str | None = None
    idx: int | None = None
    rev: int | None = None

    def ref(self, pos: int, offset: int = 0, *, pair: bool = False) -> dict:
        result: dict = {"source": self.source, "sourceAnchor": f"P{pos}"}
        if self.chapter_id is not None:
            result.update(chapterId=self.chapter_id, chapterIndex=self.idx, bodyRev=self.rev)
        if self.source == "instruction":
            # Never persist the private author's input in a reusable report.
            return result
        line = self.lines[pos]
        if pair and pos + 1 < len(self.lines):
            result["endAnchor"] = f"P{pos + 1}"
            line = line[offset : offset + 42] + " / " + self.lines[pos + 1][:MAX_QUOTE]
            offset = 0
        start = max(0, min(offset - 20, len(line) - MAX_QUOTE))
        result["quote"] = ("…" if start else "") + line[start : start + MAX_QUOTE]
        if start + MAX_QUOTE < len(line):
            result["quote"] += "…"
        return result


def _number(text: str) -> int | None:
    if text.isdecimal():
        return int(text)
    raw = text.replace("两", "二").replace("〇", "零")
    digits = "零一二三四五六七八九"
    if len(raw) == 1 and raw in digits:
        return digits.index(raw)
    if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", raw):
        left, right = raw.split("十")
        return 10 * (digits.index(left) if left else 1) + (digits.index(right) if right else 0)
    return None


def _near_name(known: dict[str, str]) -> re.Pattern | None:
    if not known:
        return None
    return re.compile("|".join(re.escape(s) for s in sorted(known, key=lambda t: (-len(t), t))))


def _people(cards: list[dict]) -> dict[str, str]:
    owners: dict[str, set[int]] = defaultdict(set)
    for index, card in enumerate(cards):
        aliases = card.get("aliases")
        terms = aliases[:MAX_ALIASES] if isinstance(aliases, (list, tuple)) else []
        for term in [card["name"], *terms]:
            if isinstance(term, str) and 2 <= len(term) <= 24:
                owners[term].add(index)
    # Two cards may share a name as well as a nickname. Do not pool their facts.
    unambiguous = {}
    for term, indices in owners.items():
        if len(indices) == 1:
            name = cards[next(iter(indices))]["name"]
            if len(owners.get(name, ())) == 1:
                unambiguous[term] = name
    return unambiguous


def _observations(p: Passage, names: dict[str, str], pattern: re.Pattern | None, *, track=None):
    """Yield (person, property, value, source, strong). Omit ambiguous pronouns."""
    if pattern is None:
        return
    identified = set()
    for i, text in enumerate(p.lines):
        for match in pattern.finditer(text):
            name = names[match.group()]
            before = text[max(0, match.start() - 60) : match.start()]
            tail = text[match.end() : match.end() + 128]
            if _HYPOTHETICAL.search(before) or _CHANGE.search(text[max(0, match.start() - 16) : match.end() + 20]):
                continue
            if track is not None:
                track[name] = p.idx or 0
                if name not in identified and re.fullmatch(_FULL, match[0]):
                    identified.add(name)
                    yield name, "name", match[0], p.ref(i, match.start()), True
            if not _FLASHBACK.search(before[-30:]):
                age = _AGE.match(tail)
                if age and (years := _number(age[1])) is not None:
                    yield name, "age", str(years), p.ref(i, match.start()), True
                under = _UNDER.match(tail)
                if under and (years := _number(under[1])) is not None:
                    yield name, "under", str(years), p.ref(i, match.start()), False

            injury = _SITE.match(tail) if _PIERCE.search(before[-6:]) else _INJURY.match(tail)
            if injury and not re.search(r"没(?:有)?|未曾|未能|险些|差点|并未|并非", before[-12:] + tail[:2]):
                yield name, "injury", injury[1], p.ref(i, match.start()), True

            explicit = _PRONOUN.match(tail)
            if explicit:
                yield name, "pronoun", "她" if explicit[1] == "女" else "他", p.ref(i, match.start()), True
            elif (repeated := _REPEATED.match(tail)) and not pattern.search(tail[: repeated.end()]):
                yield name, "pronoun", repeated[1], p.ref(i, match.start()), True

            # Only follow an unambiguous subject or speaker across the sentence boundary.
            if match.start() > 0 and before[-1] not in "。！？":
                continue
            speech = match.end() + len(tail) == len(text) and _SPEAKER.match(tail)
            if speech:
                if i + 1 < len(p.lines) and (follow := _FOLLOW.match(p.lines[i + 1])):
                    yield name, "pronoun", follow[1], p.ref(i, match.start(), pair=True), True
            elif len(tail) <= 72 and "。" in tail:
                action, _, followup = tail.partition("。")
                if pattern.search(action) or re.search(r"[他她你我“”旁男女人]", action):
                    continue
                if not followup and i + 1 < len(p.lines):
                    followup = p.lines[i + 1]
                if cue := _SUBJECT.match(followup):
                    yield name, "pronoun", cue[1], p.ref(i, match.start(), pair=tail.endswith("。")), False


def _introduced_names(p: Passage, names: dict[str, str]):
    """A surname + title and nearby call are leads, never new Codex aliases."""
    titles: dict[str, list[str]] = defaultdict(list)
    for term in names:
        if _TITLE.fullmatch(term):
            titles[term[0]].append(term)
    for i, line in enumerate(p.lines):
        if _CHANGE.search(line) or _HYPOTHETICAL.search(line):
            continue
        for match in _GIVEN.finditer(line):
            term = match[1]
            if not re.search(r"[你我他她们来把去]", term[1:]):
                yield names.get(term, term), term, p.ref(i, match.start())
        if not titles:
            continue
        for match in _CALL.finditer(line):
            term = match[1]
            if term in names or term[0] not in titles:
                continue
            nearby = p.lines[max(0, i - 2) : i + 3]
            matches = {names[t] for t in titles[term[0]] if any(t in text for text in nearby)}
            if len(matches) == 1 and term[1:] not in {"师傅", "先生", "女士", "医生", "队长", "老师", "大夫"}:
                yield matches.pop(), term, p.ref(i, match.start())


def _fixed_attributes(card: dict):
    attrs = card.get("attrs") or {}
    if not isinstance(attrs, dict):
        return
    for key in ("gender", "sex", "pronoun", "性别", "代词"):
        raw = str(attrs.get(key, "")).strip().lower()
        if raw in {"男", "男性", "男生", "他", "male", "he", "女", "女性", "女生", "她", "female", "she"}:
            pronoun = "她" if raw in {"女", "女性", "女生", "她", "female", "she"} else "他"
            yield "pronoun", pronoun, {"source": "codex", "entryId": card["id"], "quote": card["name"] + " · " + raw}
            break
    for key in ("age", "年龄"):
        value = str(attrs.get(key, "")).removesuffix("岁")
        if re.fullmatch(_NUMBER, value) and (age := _number(value)) is not None:
            yield (
                "age",
                str(age),
                {"source": "codex", "entryId": card["id"], "quote": card["name"] + " · " + str(age) + " 岁"},
            )
            break


def build_reference(history: list[Passage], cards: list[dict], focus: str = "") -> dict:
    """Keep first identities and latest wounds. Input is chronological and version-filtered."""
    confirmed = _people(cards)
    names = confirmed.copy()
    facts: dict[str, dict] = defaultdict(dict)
    for p in history:
        for name, full, ref in _introduced_names(p, names):
            if len(names) >= MAX_ACTORS * MAX_ALIASES:
                break
            names.setdefault(full, name)
            facts[name].setdefault("name", {"value": full, "ref": ref})

    pattern = _near_name(names)
    observed = defaultdict(list)
    last_seen = {}
    for p in history:
        for name, key, value, ref, strong in _observations(p, names, pattern, track=last_seen):
            if key == "pronoun":
                observed[name].append((value, ref, strong))
            elif key == "injury":
                facts[name][key] = {"value": value, "ref": ref}
            elif key != "under":
                facts[name].setdefault(key, {"value": value, "ref": ref})
    for name, cues in observed.items():
        # A later lapse must not silently replace the established usage across chapters.
        # Only use a weak antecedent after independent support in another chapter.
        first = {}
        for value, ref, strong in cues:
            earlier = first.setdefault(value, ref)
            if strong or earlier.get("chapterId") != ref.get("chapterId"):
                facts[name]["pronoun"] = {"value": value, "ref": ref if strong else earlier}
                break
    for card in cards:
        name = card["name"]
        if name not in confirmed:
            continue
        if name not in last_seen and not any(alias in focus for alias, owner in names.items() if owner == name):
            continue
        for key, value, ref in _fixed_attributes(card):
            facts[name][key] = {"value": value, "ref": ref}
        if re.fullmatch(_FULL, name):
            facts[name].setdefault(
                "name", {"value": name, "ref": {"source": "codex", "entryId": card["id"], "quote": name}}
            )

    # Only store selected names/aliases, short quotations and anchors in the run report.
    # Duplicated given names already present in the author's cards cannot be resolved here.
    known_suffixes = Counter(term[1:] for term in confirmed if re.fullmatch(_FULL, term))
    focused = {owner for term, owner in names.items() if term in focus}
    order = sorted(facts, key=lambda n: (n not in focused, -last_seen.get(n, 0), n))
    actors = []
    remaining = REFERENCE_BYTES - 200
    for name in order:
        if len(actors) == MAX_ACTORS:
            break
        fields = facts[name].copy()
        if "name" in fields and known_suffixes[fields["name"]["value"][1:]] > 1:
            del fields["name"]
        if not fields:
            continue
        row = {
            "name": name,
            "aliases": sorted(t for t, v in names.items() if v == name and t != name)[:MAX_ALIASES],
            "facts": fields,
        }
        size = len(json.dumps(row, ensure_ascii=False).encode("utf-8")) + 2
        if size <= remaining:
            actors.append(row)
            remaining -= size
    return {"version": 1, "people": actors} if actors else {}


def describe(ref: dict) -> str:
    source = ref.get("source")
    if source == "codex":
        return "人物设定"
    if source == "body":
        position = f"第 {ref.get('chapterIndex')} 章"
    else:
        position = {"instruction": "本次补充要求", "candidate": "本次候选", "outline": "本章细纲"}.get(source, "参考")
    anchor = re.fullmatch(r"P([0-9]{1,9})", str(ref.get("sourceAnchor", "")))
    if not anchor:
        return position
    unit = "条" if source == "outline" else "段"
    return f"{position}第 {int(anchor[1]) + 1} {unit}"


def _name_conflicts(p: Passage, known: dict, names: dict[str, str]):
    given = {row["name"]["value"][1:]: name for name, row in known.items() if row.get("name")}
    if not given:
        return
    pattern = re.compile(rf"[{_SURNAMES}](" + "|".join(re.escape(k) for k in sorted(given)) + ")")
    for i, line in enumerate(p.lines):
        if _CHANGE.search(line) or _HYPOTHETICAL.search(line):
            continue
        for m in pattern.finditer(line):
            if m[0] in names or m[0] == known[given[m[1]]]["name"]["value"]:
                continue
            # Require the variant to occur as a name, not inside an arbitrary word.
            left = line[max(0, m.start() - 4) : m.start()]
            right = line[m.end() : m.end() + 1]
            if left and not re.search(
                r"(?:[。！？，“：、]|我叫|名叫|姓名|只见|这是|看见|望向|喊住|叫住|拉住|新来的)$", left
            ):
                continue
            if right and not re.match(
                r"[，。！？、：的把在拿抬说笑喊走站推看坐转低回伸弯听问来停起往扑望跟是叫正穿抓想点跑说答向提]", right
            ):
                continue
            yield given[m[1]], "name", m[0], p.ref(i, m.start()), True


def _age_dates(p: Passage, known: dict, names: dict[str, str]):
    for i, line in enumerate(p.lines):
        if not (match := _DUE.search(line)) or _FLASHBACK.search(line) or _HYPOTHETICAL.search(line):
            continue
        under = _number(match[1])
        if under is None:
            continue
        nearby = " ".join(p.lines[max(i - 5, 0) : i + 6])
        options = {
            person
            for term, person in names.items()
            if term in nearby and "age" in known[person] and int(known[person]["age"]["value"]) >= under
        }
        if len(options) == 1:
            yield options.pop(), "under", str(under), p.ref(i, match.start()), False


def _region(value: str) -> str:
    for tag, terms in (
        ("胸", "胸|锁骨"),
        ("颈", "颈|脖|喉"),
        ("上肢", "臂|腕|手|胳膊"),
        ("下肢", "腿|脚"),
        ("腹", "腹"),
        ("肩", "肩"),
    ):
        if re.search(terms, value):
            return tag
    return value


def _read_reference(reference: dict | None) -> list[dict]:
    """Ignore incomplete or incompatible rows in historical generation reports."""
    if not isinstance(reference, dict) or reference.get("version") != 1:
        return []
    people = reference.get("people")
    if not isinstance(people, list):
        return []
    rows = []
    for row in people[:MAX_ACTORS]:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not isinstance(row.get("facts"), dict):
            continue
        valid = {}
        for key in _LABELS:
            fact = row["facts"].get(key)
            if not isinstance(fact, dict):
                continue
            value, ref = fact.get("value"), fact.get("ref")
            if not isinstance(value, str) or not 1 <= len(value) <= 24 or not isinstance(ref, dict):
                continue
            if ref.get("source") not in ("body", "codex") or not isinstance(ref.get("quote"), str):
                continue
            if key == "age" and not re.fullmatch(r"[0-9]{1,3}", value):
                continue
            if key == "name" and not re.fullmatch(_FULL, value):
                continue
            valid[key] = fact
        if valid:
            rows.append({**row, "facts": valid})
    return rows


def review_passage(reference: dict | None, passage: Passage) -> list[dict]:
    """Evidence is advisory, including when a plan and a published event diverge."""
    people = _read_reference(reference)
    names = _people(people)
    known = {a["name"]: a["facts"] for a in people if a["name"] in names}
    if not known:
        return []
    seen: set[tuple[str, str]] = set()
    checks = []
    candidate = passage.source == "candidate"
    for observations in (
        _name_conflicts(passage, known, names),
        _observations(passage, names, _near_name(names)),
        _age_dates(passage, known, names),
    ):
        for name, field, value, source, strong in observations:
            key = "age" if field == "under" else field
            fact = known[name].get(key)
            if not fact or (name, key) in seen:
                continue
            old, ref = fact["value"], fact["ref"]
            if key == "age":
                if (field == "under" and int(old) < int(value)) or (field == "age" and int(old) <= int(value)):
                    continue
                note = f"原记录为 {old} 岁，此处涉及 {value} 岁。请核对实际年龄、证件信息和两处情节发生的时间。"
            elif old == value:
                continue
            elif key == "pronoun":
                if not strong and ref.get("source") != "codex":
                    continue
                note = f"前文或设定使用“{old}”，此处出现“{value}”。请核对指代对象和称谓。"
            elif key == "injury":
                side_changed = (old[0], value[0]) in (("左", "右"), ("右", "左"))
                if _region(old) == _region(value) and not side_changed:
                    continue
                if passage.source not in ("outline", "instruction") and not re.search(
                    r"旧伤|原来|先前|上次|原先|那道|此前", source["quote"]
                ):
                    continue
                note = f"原伤位于{old}，此处提到{value}。请区分原伤、症状和新伤。"
            elif key == "name":
                note = f"“{old}”与“{value}”名字相近而姓氏不同。请核对是否同一人或有意使用别名。"
            else:
                continue
            if passage.source == "instruction":
                note = _INSTRUCTION_NOTES[key]
            seen.add((name, key))
            refs = [ref, source]
            checks.append(
                {
                    "id": f"continuity.{key}.{passage.source}.{len(checks)}",
                    "checkType": "quality" if candidate else "input",
                    "sourceType": "quality" if candidate else "continuity",
                    "sourceId": ref.get("chapterId", ref.get("entryId")),
                    "label": _LABELS[key],
                    "status": "author_review" if candidate else "attention",
                    "severity": "warning",
                    "message": f"{name} · {describe(ref)} 与{describe(source)}。{note}",
                    "expected": [],
                    "evidence": [f"{describe(row)} {row.get('quote', '')}".strip() for row in refs],
                    "sourceRefs": refs,
                }
            )
            if len(checks) >= MAX_CHECKS:
                return checks
    return checks


def continuity_checks(reference: dict | None, content: str) -> list[dict]:
    """Review only the supplied candidate text, never the discarded draft segments."""
    lines = tuple(line.strip() for line in (content or "").splitlines() if line.strip())
    return review_passage(reference, Passage(lines, source="candidate"))
