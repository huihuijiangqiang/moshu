"""All excerpts here are synthetic, with no saved book or network dependencies."""

import json

import pytest

from services.continuity_evidence import (
    MAX_CHECKS,
    REFERENCE_BYTES,
    Passage,
    build_reference,
    continuity_checks,
    review_passage,
)


def _actor(name, **attrs):
    return {"id": "person-" + name, "name": name, "attrs": attrs}


def _book(i, *lines):
    return Passage(lines, "body", f"c{i}", i, 3)


def _get(rows, prefix):
    return next(row for row in rows if row["id"].startswith("continuity." + prefix + "."))


def test_every_name_hint_has_two_distinct_sources_and_never_merges_cards():
    cards = [_actor("秦姨")]
    old = _book(4, "风掠过河面。", "“秦秋棠！船到岸啦！”", "秦姨应了一声。")
    reference = build_reference([old], cards)
    replay = json.loads(json.dumps(reference))
    check = _get(continuity_checks(replay, "帘子掀开。\n\n齐秋棠把车停在院前。"), "name")
    assert "秦秋棠" in check["message"] and "齐秋棠" in check["message"]
    assert "第 4 章第 2 段" in check["message"] and "本次候选第 2 段" in check["message"]
    assert "P1" not in check["message"]
    assert check["status"] == "author_review" and check["checkType"] == "quality"
    a, b = check["sourceRefs"]
    assert (a["chapterId"], a["bodyRev"], a["sourceAnchor"]) == ("c4", 3, "P1")
    assert b["source"] == "candidate" and b["sourceAnchor"] == "P1"
    assert cards == [_actor("秦姨")] and reference == replay
    assert not continuity_checks(reference, "秦秋棠把车停在院前。")


def test_separate_names_or_deliberate_alias_do_not_trigger_name_change():
    old = _book(4, "田秋棠穿过庭院。")
    reference = build_reference([old], [_actor("田秋棠"), _actor("田秋菊"), _actor("何秋棠")])
    assert not continuity_checks(reference, "何秋棠推开病房的门。")
    aliases = [{**_actor("田秋棠"), "aliases": ["何秋棠"]}]
    assert not continuity_checks(build_reference([old], aliases), "何秋棠推开病房的门。")
    reference = build_reference([old], [_actor("田秋棠")])
    assert not continuity_checks(reference, "她化名何秋棠，拿起另一张通行证。")
    assert not continuity_checks(reference, "“何姨！”他朝窗口喊。")


def test_ambiguous_card_names_aliases_and_titles_do_not_link_people():
    cards = [_actor("秦姨"), _actor("秦叔")]
    old = _book(4, "秦叔陪秦姨到了渡口。", "“秦秋棠！船到岸啦！”")
    assert not continuity_checks(build_reference([old], cards), "齐秋棠把车停在院前。")
    duplicate = [_actor("祁岚", gender="female"), {**_actor("祁岚", gender="male"), "id": "other"}]
    assert not build_reference([], duplicate, "祁岚")
    aliases = [
        {**_actor(name, gender=gender), "aliases": ["小田"]} for name, gender in (("田钧", "男"), ("田芮", "女"))
    ]
    assert not build_reference([], aliases, "小田")


def test_later_male_pronoun_cannot_overwrite_two_independent_earlier_antecedents():
    chapters = [
        _book(1, "祁岚推开隔间的门。", "她手里握着封信。"),
        _book(2, "祁岚没回答。", "她低头看了一眼表。"),
    ]
    reference = build_reference(chapters, [_actor("祁岚"), _actor("申晓")])
    lapse = _book(5, "祁岚说：“申晓，你还有五分钟。”", "他把话停在这里。")
    check = _get(review_passage(reference, lapse), "pronoun")
    assert "她" in check["message"] and "他" in check["message"]
    assert check["sourceRefs"][1]["endAnchor"] == "P1"
    assert check["sourceRefs"][0]["chapterId"] == "c1"
    assert check["status"] == "attention"
    again = build_reference([*chapters, lapse], [_actor("祁岚"), _actor("申晓")])
    assert _get(continuity_checks(again, "祁岚打开仓门。我问过他，他一直没有回答。"), "pronoun")
    assert not continuity_checks(reference, "祁岚看向申晓。\n他转身离开。")
    assert not continuity_checks(reference, "祁岚问：“他是谁？”")
    assert not continuity_checks(reference, "祁岚把他的伞收了起来。")


def test_character_card_and_alias_are_used_when_available_without_claims():
    card = {**_actor("田秋棠", gender="female"), "aliases": ["小田"]}
    reference = build_reference([], [card], "小田看船。")
    check = _get(continuity_checks(reference, "小田走到岸边。\n他转身招手。"), "pronoun")
    assert check["sourceRefs"][0]["entryId"] == card["id"]
    assert check["sourceRefs"][0]["source"] == "codex"
    assert not continuity_checks(reference, "小田走到岸边。\n她转身招手。")
    assert not continuity_checks(reference, "小田捡起他的衣衫。")
    # Hidden or unrelated names must not enter a chapter just because their cards exist.
    assert not build_reference([], [card], "岸边。")


def test_ages_keep_past_events_distinct_from_current_or_recorded_ages():
    person = _actor("林江")
    reference = build_reference(
        [
            _book(2, "林江十三岁考进乐团。", "花名册上写着，林江。二十一岁。"),
        ],
        [person],
    )
    check = _get(continuity_checks(reference, "林江还没满十八岁。"), "age")
    assert "21 岁" in check["message"] and "18 岁" in check["message"]
    assert _get(continuity_checks(reference, "林江今天领到十八岁以前最后一笔补助。"), "age")
    assert not continuity_checks(reference, "林江今天补领十八岁以前最后一笔补助。")
    assert not continuity_checks(reference, "那时林江十七岁。")
    assert not continuity_checks(reference, "林江十八岁那年随船出海。")
    assert not continuity_checks(reference, "林江今年二十二岁。")
    assert not continuity_checks(reference, "如果林江只有十七岁。")


def test_wound_conflict_in_instruction_is_not_a_new_fact_or_a_published_quote():
    book = _book(5, "木刺扎进秦朗左侧锁骨下。", "秦朗颈窝有些发热。")
    reference = build_reference([book], [_actor("秦朗")])
    prompt = Passage(("只限作者掌握的信息。秦朗的颈伤影响抬头。",), "instruction")
    check = _get(review_passage(reference, prompt), "injury")
    assert check["sourceRefs"][0]["sourceAnchor"] == "P0"
    assert "只限作者" not in json.dumps(check, ensure_ascii=False)
    assert "颈" not in json.dumps(check, ensure_ascii=False)
    assert "quote" not in check["sourceRefs"][1]
    assert _get(continuity_checks(reference, "秦朗颈部的旧伤又发作。"), "injury")
    assert not continuity_checks(reference, "秦朗颈窝里沾了血。")
    assert not continuity_checks(reference, "飞刃刺进秦朗右腿。")
    assert not continuity_checks(reference, "秦朗胸口的旧伤又在疼。")
    assert not continuity_checks(reference, "如果秦朗颈部的旧伤没好……")
    assert not review_passage(reference, Passage(("秦朗左胸的刀伤还没好。",), "outline"))
    assert _get(continuity_checks(reference, "秦朗右侧锁骨下的旧伤又发作。"), "injury")


def test_instruction_conflicts_never_copy_new_name_or_age_to_reports():
    reference = build_reference([], [_actor("秦秋棠", age=26)], "秦秋棠")
    checks = review_passage(reference, Passage(("齐秋棠拿起笔。秦秋棠今年十九岁。",), "instruction"))
    assert len(checks) == 2
    raw = json.dumps(checks, ensure_ascii=False)
    assert "齐秋棠" not in raw and "十九" not in raw and "19 岁" not in raw


def test_repeated_signals_are_deduplicated_and_evidence_budget_is_bounded():
    names = ["沈" + chr(0x5200 + i) + "华" for i in range(64)]
    cards = [_actor(n, gender="女", age="三十") for n in names]
    lines = [n + "站住。" + "风声很大。" * 100 for n in names]
    old = _book(2, *lines)
    selected = build_reference([old], cards, names[-1])
    assert selected["people"][0]["name"] == names[-1]
    assert len(json.dumps(selected, ensure_ascii=False).encode()) <= REFERENCE_BYTES
    current = "\n".join(n + "今年二十岁。" for n in names)
    checks = continuity_checks(selected, current * 2)
    assert len(checks) == MAX_CHECKS
    assert len({row["id"] for row in checks}) == len(checks)
    assert selected == build_reference([old], cards, names[-1])


@pytest.mark.parametrize(
    "raw", [None, {}, {"version": 1}, {"version": 2, "people": []}, {"version": 1, "people": ["bad"]}]
)
def test_no_or_unsupported_reference_is_harmless(raw):
    assert not continuity_checks(raw, "山道空空。")


def test_malformed_nested_reference_in_an_old_report_is_ignored():
    row = {
        "name": "祁岚",
        "aliases": 13,
        "facts": {
            "age": {"value": "未知", "ref": {"source": "body", "quote": ""}},
            "name": {"value": None},
            "pronoun": ["她"],
            "injury": {"ref": "bad"},
        },
    }
    assert not continuity_checks({"version": 1, "people": [row]}, "祁岚今年十九岁。祁岚颈伤复发。")
