from services.long_generation import (
    build_context_manifest,
    context_budget_for_segment,
    make_segment_plan,
    next_segment_index,
    prompt_hash,
    split_target_words,
    validate_segment_output,
)


def test_split_million_words_preserves_total_and_minimum_tail():
    parts = split_target_words(1_000_000)
    assert sum(parts) == 1_000_000
    assert min(parts) >= 800
    assert max(parts) <= 32_000


def test_plan_distributes_beats_and_keeps_scene_purpose():
    plan = make_segment_plan(
        5_000,
        scene_purposes=["设局", "反制"],
        required_beats=["粮账证据", "里正试探", "粮商现身"],
        segment_words=2_400,
    )
    assert [item.target_words for item in plan] == [2_400, 2_600]
    assert plan[0].purpose == "设局"
    assert sum(len(item.required_beats) for item in plan) == 3


def test_sparse_outline_spans_entire_long_plan_instead_of_only_the_opening():
    plan = make_segment_plan(
        16_000,
        scene_purposes=["进入补给环", "查清权限", "带队撤离", "公开证据"],
        required_beats=["发现名单", "夺回记录", "公布真相"],
        segment_words=2_000,
    )
    assert [item.purpose.split("；")[0] for item in plan] == [
        "进入补给环", "进入补给环", "查清权限", "查清权限",
        "带队撤离", "带队撤离", "公开证据", "公开证据",
    ]
    assert [index for index, item in enumerate(plan) if item.required_beats] == [0, 2, 5]
    assert len({item.purpose for item in plan}) == len(plan)
    assert "兑现本节点结果" in plan[-1].purpose


def test_single_segment_outline_group_must_complete_its_goal():
    plan = make_segment_plan(
        3_200,
        scene_purposes=["设局", "反制", "撤离"],
        segment_words=800,
    )
    assert "完成本节点目标" in plan[2].purpose
    assert "完成本节点目标" in plan[-1].purpose


def test_context_budget_is_elastic_but_has_tested_ceiling():
    small = context_budget_for_segment(model_window_tokens=256_000, segment_target_words=1_000)
    large = context_budget_for_segment(model_window_tokens=1_000_000, segment_target_words=20_000)
    assert large == 208_000
    assert small > 200_000


def test_manifest_carries_revisions_and_recovery_index():
    plan = make_segment_plan(2_400)[0]
    manifest = build_context_manifest(
        chapter_id="ch1", segment=plan, source_revisions={"bodyRev": 3}, context_layers={"resident": 100}, open_threads=["t1"]
    )
    assert manifest["sourceRevisions"]["bodyRev"] == 3
    assert manifest["qualityPolicy"] == {
        "minRatio": 0.55,
        "maxRatio": 1.40,
        "requiredTerms": [],
    }
    assert next_segment_index([
        {"segmentIndex": 0, "status": "accepted"},
        {"segmentIndex": 1, "status": "failed"},
    ]) == 1


def test_prompt_hash_distinguishes_segments():
    messages = [{"role": "user", "content": "same"}]
    assert prompt_hash(messages, segment_index=0) != prompt_hash(messages, segment_index=1)


def test_segment_gate_rejects_missing_fact_and_duplicate_boundary():
    check = validate_segment_output("新的正文", target_words=800, required_terms=["粮账"] , previous_tail="旧段落" * 40)
    assert check.blocking
    assert {item["id"] for item in check.checks} == {"non_empty", "length", "required_terms", "duplicate_boundary", "balanced_dialogue_quotes"}


def test_segment_gate_rejects_short_exact_boundary_overlap():
    for previous, current in [
        ("上一段在这里结束。五十九。", "五十九。下一幕开始。"),
        ("她刚要说，那就是你的", "那就是你的机甲。"),
    ]:
        check = validate_segment_output(current, target_words=1, previous_tail=previous, min_ratio=0, max_ratio=100)
        assert next(item for item in check.checks if item["id"] == "duplicate_boundary")["ok"] is False


def test_segment_gate_allows_short_nonoverlap_and_rejects_open_quote():
    valid = validate_segment_output("她回答：“我知道。”", target_words=1, previous_tail="“我知道。”她转身。", min_ratio=0, max_ratio=100)
    assert not valid.blocking

    incomplete = validate_segment_output("她回答：“我知道。", target_words=1, min_ratio=0, max_ratio=100)
    assert next(item for item in incomplete.checks if item["id"] == "balanced_dialogue_quotes")["ok"] is False
