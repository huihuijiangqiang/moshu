from services.generation_coverage import (
    assess_draft_coverage,
    build_prompt_coverage,
    extract_dramatic_fingerprint,
)


def _report(text: str) -> dict:
    result = assess_draft_coverage(
        {"checks": []},
        text,
    )
    assert result is not None
    return result


def test_draft_summary_includes_character_handoff_conflict_without_returning_the_snapshot():
    from services.continuity_evidence import Passage, build_reference

    previous = Passage(("船员名册上写着，江岚。二十三岁。",), "body", "chapter-3", 3, 7)
    reference = build_reference([previous], [{"name": "江岚", "id": "sailor", "attrs": {}}])
    prompt = {"task": "chapter", "checks": [], "continuityReference": reference}
    report = assess_draft_coverage(prompt, "江岚还没满十六岁。")
    assert report["summary"]["attention"] == 1
    assert report["checks"][0]["id"].startswith("continuity.age.")
    assert [row["source"] for row in report["checks"][0]["sourceRefs"]] == ["body", "candidate"]
    assert "continuityReference" not in report
    assert assess_draft_coverage(prompt, "江岚今年二十三岁。")["summary"]["attention"] == 0


def test_draft_flags_chapter_numbers_leaking_into_character_memory():
    text = "她看着信号，想起第四章里伪装救援艇的姿态喷口。"
    report = _report(text)
    check = next(item for item in report["checks"] if item["id"] == "quality.narrative_meta")
    assert check["status"] == "author_review"
    assert text in check["evidence"][0]
    assert report["status"] == "needs_attention"


def test_draft_flags_generated_prefaces_and_previous_chapter_references():
    for text in ("以下是本章正文。", "她记得上一章中留下的伤口。", "作为一个语言模型，我会继续故事。"):
        assert any(item["id"] == "quality.narrative_meta" for item in _report(text)["checks"])


def test_draft_preserves_in_world_recollections_and_document_chapters():
    text = "她想起撤离时那艘假救援艇。维修手册第四章里记着电路图，她翻开第四章逐行查找。"
    assert not any(item["id"] == "quality.narrative_meta" for item in _report(text)["checks"])


def _dramatic_report(text: str) -> dict:
    result = assess_draft_coverage(
        {
            "checks": [
                {
                    "id": "scene.1.turn",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "turn",
                    "expected": ["原计划失效"],
                },
                {
                    "id": "scene.1.hook",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "hook",
                    "expected": ["明日必须回应谁会来】"],
                },
            ]
        },
        text,
    )
    assert result is not None
    return result


def test_draft_coverage_warns_when_procedure_replaces_drama():
    paragraph = (
        "沈砚秋登记袋号，核验时辰，再把复称结果、保管费用、交接责任和县衙文书逐项写入凭据。"
        "她说明送达不等于执行，复称不等于开袋，保管不等于货权。"
    )
    report = _report(paragraph * 40 + "\n一，明日继续核验费用；二，重新登记袋号。")

    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["quality.procedural_density"]["status"] == "author_review"
    assert by_id["quality.report_ending"]["status"] == "author_review"
    assert report["status"] == "needs_attention"


def test_draft_coverage_counts_document_workflow_terms():
    paragraph = (
        "沈砚秋继续阅卷，把副本编号写入条款，再请两名见证人复核。"
        "众人随后翻到下一份副本，重新核对编号与见证。"
    )
    report = _report(paragraph * 35)

    check = next(item for item in report["checks"] if item["id"] == "quality.procedural_density")
    assert check["status"] == "author_review"
    assert any(item.startswith("阅卷×") for item in check["evidence"])


def test_draft_coverage_does_not_warn_on_action_and_relationship_scene():
    paragraph = (
        "山火越过田埂时，沈禾把最后一桶水推给嫂子，自己转身去解牛绳。"
        "周万成挡在门口，要她拿祖宅换粮。她当众撕掉契纸，却把唯一的退路也烧了。"
        "嫂子没有道谢，只抓住她被烫伤的手，说今晚一起守田。"
    )
    report = _report(paragraph * 18)

    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["quality.procedural_density"]["status"] == "evidence_found"
    assert by_id["quality.report_ending"]["status"] == "evidence_found"
    assert report["status"] == "ready"


def test_draft_coverage_surfaces_weak_turn_and_hook_structure():
    report = _dramatic_report("她把账册收好，说明明日继续核验。" * 80)

    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["quality.turning_point"]["status"] == "author_review"
    assert by_id["quality.chapter_hook"]["status"] == "author_review"
    assert report["method"] == "lexical_evidence_v2_dramatic_contract"


def test_draft_coverage_recognizes_action_backed_turn_and_opening_hook():
    text = (
        "她原本要把契纸送进县衙，却在门口发现印记是假的。"
        "沈禾转身撕掉旧路线，改从河埠头闯出去，身后的差役已经扣住了粮车。"
        "她按住门闩，门外脚步越来越近，明日谁会先拿出第二份契纸？"
    ) * 20
    report = _dramatic_report(text)

    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["quality.turning_point"]["status"] == "evidence_found"
    assert by_id["quality.chapter_hook"]["status"] == "evidence_found"


def test_prompt_coverage_warns_on_abstract_scene_contract():
    report = build_prompt_coverage(
        {
            "inputChecks": [],
            "requirements": [
                {
                    "id": "scene-1-turn",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "turn",
                    "sceneOrder": 1,
                    "label": "场景 1 · 转折",
                    "expected": ["本章推进收束，留下下一章必须回应的具体决定"],
                },
                {
                    "id": "scene-1-hook",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "hook",
                    "sceneOrder": 1,
                    "label": "场景 1 · 钩子",
                    "expected": ["章末留下后果"],
                },
            ],
        },
        included_content="本章推进收束，留下下一章必须回应的具体决定章末留下后果",
        task="chapter",
    )

    contract = next(item for item in report["checks"] if item["id"] == "scene.scene-1.dramatic_contract")
    assert contract["status"] == "author_review"
    assert contract["severity"] == "warning"


def test_prompt_coverage_accepts_concrete_scene_contract():
    report = build_prompt_coverage(
        {
            "inputChecks": [],
            "requirements": [
                {
                    "id": "scene-1-turn",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "turn",
                    "sceneOrder": 1,
                    "label": "场景 1 · 转折",
                    "expected": ["巡核使扣下田契，沈砚秋撕掉旧账并当众改押自己的名字"],
                },
                {
                    "id": "scene-1-hook",
                    "checkType": "requirement",
                    "sourceType": "scene",
                    "sourceId": "scene-1",
                    "semanticType": "hook",
                    "sceneOrder": 1,
                    "label": "场景 1 · 钩子",
                    "expected": ["巡核使点燃香：香灭前要账还是要人"],
                },
            ],
        },
        included_content="巡核使扣下田契，沈砚秋撕掉旧账并当众改押自己的名字巡核使点燃香：香灭前要账还是要人",
        task="chapter",
    )

    assert not any(item["id"] == "scene.scene-1.dramatic_contract" for item in report["checks"])


def test_prompt_coverage_audits_legacy_outline_drama_nodes():
    outline = [
        "开场压力：粮车在村口被扣",
        "主角策略：让见证人公开复述扣车经过",
        "策略失效：差役拿出伪造的县印，见证人当场改口",
        "两难选择：交出田契换粮车，或保住田契让全村断粮",
        "即时代价：沈禾撕掉唯一的通行凭据",
        "章末钩子（倒计时）：香灭前必须决定是否打开粮仓",
        "章末未决问题：粮仓里是谁提前藏进了官印",
    ]
    included = "\n".join(outline)
    report = build_prompt_coverage(
        {"inputChecks": [], "requirements": []},
        included_content=included,
        task="chapter",
        outline_nodes=outline,
        outline_source_id="chapter-legacy",
    )

    requirements = {
        check["id"]: check
        for check in report["checks"]
        if check["checkType"] == "requirement"
    }
    assert requirements["outline.chapter-legacy.turn"]["status"] == "included"
    assert requirements["outline.chapter-legacy.hook"]["status"] == "included"
    assert requirements["outline.chapter-legacy.unresolved_question"]["status"] == "included"


def test_legacy_outline_weak_hook_is_reviewed_in_draft():
    outline = ["策略失效：局势变化", "章末钩子：制造悬念"]
    report = build_prompt_coverage(
        {"inputChecks": [], "requirements": []},
        included_content="\n".join(outline),
        task="chapter",
        outline_nodes=outline,
        outline_source_id="chapter-weak",
    )
    draft = assess_draft_coverage(report, "她收好账册，明日继续核验。" * 100)

    assert draft is not None
    by_id = {check["id"]: check for check in draft["checks"]}
    assert by_id["quality.turning_point"]["status"] == "author_review"
    assert by_id["quality.chapter_hook"]["status"] == "author_review"


def _outline_report(outline, task="chapter", included=None):
    return build_prompt_coverage(
        {}, included_content=included if included is not None else "\n".join(outline),
        task=task, outline_nodes=outline, outline_source_id="c",
    )


def test_plain_outline_keeps_original_order_and_legacy_ids_on_repeated_nodes():
    line = "唐露把钥匙交还木匠"
    turn = "策略失效：木匠已将锁换成了两个互不通用的铜芯"
    report = _outline_report(
        ["  ", line, turn, None, line, turn, "策略失效："], included=turn,
    )
    checks = [item for item in report["checks"] if item["checkType"] == "requirement"]
    assert [item["outlineOrder"] for item in checks] == [2, 3, 5, 6]
    assert [item["id"] for item in checks] == [
        "outline.c.event.2", "outline.c.turn", "outline.c.event.5", "outline.c.turn.6",
    ]
    assert [item["status"] for item in checks] == ["attention", "included", "attention", "included"]
    assert checks[0]["label"] == "细纲 2"
    assert report["blocking"] is False


def test_plain_outline_matches_local_action_alias_and_preserves_paragraph_locations():
    prompt = _outline_report(["唐露把钥匙归还木匠。木匠烧毁了旧图纸。", "黄鹂扑进窗户"])
    report = assess_draft_coverage(
        prompt, "院里落过雪。\n\n 唐露把钥匙还给木匠。 \r\n \n 木匠烧掉了旧图纸。\n",
    )
    matched, missing = report["checks"][:2]
    assert matched["status"] == "evidence_found"
    assert matched["matchLevel"] == "supported"
    assert matched["paragraphNumbers"] == [2, 3]
    assert matched["evidence"] == ["第 2 段 · 唐露把钥匙还给木匠。", "第 3 段 · 木匠烧掉了旧图纸。"]
    assert missing["matchLevel"] == "not_found"
    assert missing["paragraphNumbers"] == missing["evidence"] == []
    assert report["blocking"] is False
    assert prompt["checks"][0]["status"] == "included"


def test_plain_outline_distinguishes_partial_evidence_and_modality():
    for draft in (
        "唐露没有把钥匙交还木匠。",
        "唐露打算把钥匙交还木匠。",
        "唐露把钥匙交还木匠。",
    ):
        second_event = "" if "没有" in draft or "打算" in draft else "木匠烧掉了旧图纸。"
        prompt = _outline_report(["唐露把钥匙交还木匠。" + second_event])
        check = assess_draft_coverage(prompt, draft)["checks"][0]
        assert check["matchLevel"] == "partial"
        assert check["status"] == "author_review"
        assert check["severity"] == "info"
        assert check["paragraphNumbers"] == [1]


def test_plain_outline_does_not_pool_distant_matches_or_ubiquitous_names():
    prompt = _outline_report(["唐露到树林交还船票"])
    unrelated = "唐露来了。\n" * 80 + "树林里很静。\n" + "闻得到香气。\n" * 8 + "船票涨价。"
    assert assess_draft_coverage(prompt, unrelated)["checks"][0]["matchLevel"] == "not_found"


def test_plain_outline_finds_late_evidence_in_single_line_and_bounds_long_nodes():
    action = "唐露把钥匙归还木匠"
    long_line = action + "一" * 260 + "火盆旁有一对灰手套"
    prompt = _outline_report([action, long_line])
    report = assess_draft_coverage(prompt, "雨。" * 400 + action + "，火盆旁有一对灰手套。")
    plain, clipped = report["checks"][:2]
    assert action in plain["evidence"][0]
    assert len(plain["evidence"][0]) < 160
    assert clipped["expectedTruncated"] is True
    assert len(clipped["expected"][0]) == 240
    assert clipped["expected"][0].endswith("火盆旁有一对灰手套")
    assert clipped["matchLevel"] == "partial"


def test_plain_outline_does_not_require_entire_chapter_in_inline_tasks():
    report = build_prompt_coverage(
        {"inputChecks": [], "requirements": []},
        included_content="沈禾去粮铺谈青谷收购价",
        task="continue",
        outline_nodes=["沈禾去粮铺谈青谷收购价"],
        outline_source_id="chapter-plain",
    )

    assert not any(
        check["id"].startswith("outline.chapter-plain.") for check in report["checks"]
    )


def test_legacy_chapter_without_hook_contract_is_flagged_at_ending():
    report = assess_draft_coverage(
        {
            "checks": [
                {
                    "id": "positioning.selling_point",
                    "checkType": "requirement",
                    "applicability": "chapter",
                    "expected": ["靠种田救村"],
                }
            ]
        },
        "她把账册收好，明日继续核验。" * 100,
    )

    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"
    assert report["status"] == "needs_attention"


def test_chapter_without_any_planning_requirements_still_gets_hook_check():
    report = assess_draft_coverage(
        {"task": "chapter", "checks": []},
        "她把账册收好，明日继续核验。" * 100,
    )

    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"
    assert "具体动作" in check["message"]


def test_hook_action_must_land_in_final_part_of_draft():
    report = assess_draft_coverage(
        {"task": "chapter", "checks": []},
        ("她突然推开门，门外有人吗？" + "她继续解释账册。" * 60),
    )

    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"


def test_recognition_question_is_not_counted_as_a_real_chapter_hook():
    text = (
        "沈禾在府城门外等了一上午，递状子后只得到等通知的答复。"
        "她回头离开，街上有人撞了她一下。她仔细看了看，忽然认出了那张脸。\n"
        "是林谨言。\n"
        "他怎么会在府城？"
    )
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text * 8)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"
    assert "识人问句：是" in check["evidence"]


def test_chapter_without_choice_and_cost_is_flagged_even_when_it_has_questions():
    text = (
        "她赶到府城，守卫不让她进去。她解释账册，守卫让她按规矩等通知。"
        "她又去找另一位大人，得到同样的答复。她站在街上想自己该怎么办？"
    ) * 12
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
    checks = {item["id"]: item for item in report["checks"]}
    assert checks["quality.irreversible_choice"]["status"] == "author_review"
    assert checks["quality.exposition_loop"]["status"] == "author_review"


def test_started_threat_is_a_hook_without_forcing_a_question_mark():
    text = "沈禾撕掉通行证，跟着林谨言走出茶馆。" * 50
    text += "两名衙役已经围住门口，其中一人拔刀扣住车轴：张侍郎只给他们一刻钟。"
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "evidence_found"
    assert "未决问题：否" in check["evidence"]


def test_action_before_an_abstract_final_summary_is_not_a_hook():
    text = "沈禾被官差追进巷子，林谨言拔刀拦住来人。" * 50
    text += "林谨言盯着沈禾，眼神里的挣扎越来越明显。沈禾知道，接下来他的选择将决定她的生死。"
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"
    assert "总结式收尾：是" in check["evidence"]


def test_concrete_countdown_after_a_character_realization_remains_a_hook():
    text = "沈禾沿着粮车留下的辙印追到仓门。" * 50
    text += "门外的差役已经点燃一炷香。她知道仓门会在香灭时被撞开，只剩一刻钟。"
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "evidence_found"
    assert "总结式收尾：否" in check["evidence"]


def test_decreasing_clock_with_an_unresolved_consequence_is_a_live_hook():
    for ending in [
        "限制令已生效。\n【距封港：01:00:00】\n【00:59:59】",
        "【距氧气耗尽 02：30】\n【02：29】",
    ]:
        text = "她把探针放回盒里。" * 42 + ending
        for checks, expected in [
            ([], "quality.chapter_hook_presence"),
            ([{"id": "scene.hook", "checkType": "requirement", "semanticType": "hook", "expected": ["时限"]}], "quality.chapter_hook"),
        ]:
            report = assess_draft_coverage({"task": "chapter", "checks": checks}, text)
            check = next(item for item in report["checks"] if item["id"] == expected)
            assert check["status"] == "evidence_found"
            assert any("倒计时" in item and "→" in item for item in check["evidence"])
        assert extract_dramatic_fingerprint(text)["hookType"] == "倒计时"


def test_active_danger_and_spoken_countdowns_are_visible_without_question_marks():
    for ending in [
        "距封港还剩一分钟。六十秒。五十九秒。",
        "舱内断氧倒计时。两分零一秒。两分零秒。",
        "紧急拘捕令已经生效。两行数字同时往下一跳。三分五十九秒。八十九秒。",
    ]:
        text = "门口的装卸架朝她砸了下来。" + "耳机里一片杂音。" * 67 + ending
        report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
        checks = {item["id"]: item for item in report["checks"]}
        assert checks["quality.opening_pressure"]["status"] == "evidence_found"
        assert "危险动作：砸了下来" in checks["quality.opening_pressure"]["evidence"]
        assert checks["quality.chapter_hook_presence"]["status"] == "evidence_found", ending
        assert extract_dramatic_fingerprint(text)["hookType"] == "倒计时"


def test_neutral_or_inactive_clocks_do_not_dismiss_a_hook_warning():
    for ending in [
        "演练里播放自毁倒计时。五秒。四秒。",
        "临时封港。两行数字同时出现。三十秒。二十九秒。",
        "距停航还剩二十秒。二十一秒。",
        "距停航还剩二十秒。十九秒。舱门正常打开了。",
        "自毁倒数。一秒。零秒。",
        "距封港三分钟。三分六十秒。三分五十九秒。",
        "日出倒计时。五十九秒。五十八秒。",
        "墙上挂着两只钟。14:00:00，13:59:59。",
        "下一次日出倒计时。03:50，03:49。",
        "计划模拟自毁倒计时。00:08，00:07。",
        "距离断电还有两分钟，机房的两只钟同时亮了。04:00，01:59。",
        "她说限时三分钟，逾期作废。广播报时，一分五十九秒。",
        "距停航 03:00:00。",
        "距停航 03:00:00，03:00:01。",
        "距停航 03:00:00，03:00:00。",
        "距停航 03:00:00，02:59:59。她平安回家了。",
        "距停航 03:00:00，01:59:59。",
        "距停航 00:00:01，00:00:00。",
    ]:
        text = "她把探针放回盒里。" * 42 + ending
        report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
        check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
        assert check["status"] == "author_review", ending
        assert extract_dramatic_fingerprint(text)["hookType"] != "倒计时", ending


def test_countdown_handles_parallel_timers_and_an_explicitly_started_short_deadline():
    for ending in [
        "空袭撤离令生效。两排读数一起递减。04:19，01:23。",
        "“给你三分钟，到点我就引爆。”他按下秒钟。两分五十九秒。",
    ]:
        assert extract_dramatic_fingerprint(ending)["hookType"] == "倒计时"


def _chapter_checks(ending, **extra):
    text = "一层细盐结在窗棂上。" * 40 + ending
    prompt = {"task": "chapter", "checks": [], **extra}
    return {item["id"]: item for item in assess_draft_coverage(prompt, text)["checks"]}


def test_hook_checks_recognize_consequential_disclosures_choices_and_live_danger():
    endings = {
        "身份偏差": "左耳机传来一句：“我叫林南。”右边又响起另一个人的声音。\n“我叫林南。”",
        "突然揭示": "羊皮卷上有一行密密的笔迹。落款竟是她自己写的。后面还盖着早已销毁的印章。",
        "两难选择": "“要么交出证人，要么赔上你全家的命。”",
        "关系威胁": "审判长将卷宗推了回去。“从现在起，我撤回对你的担保。”",
        "证据缺口": "那是最后一张底片。最该看清的人脸已经被刮掉了。",
        "对手新行动": "她把话筒塞给台上的人。“现在，当众念出那份名单。”",
        "未完成动作": "她刚踩上中间的一块石板，脚下的桥面就裂开了。",
    }
    for kind, ending in endings.items():
        assert extract_dramatic_fingerprint(ending)["hookType"] == kind
        for hook in (
            _chapter_checks(ending)["quality.chapter_hook_presence"],
            next(c for c in _dramatic_report("雪花钻进了衣领。" * 50 + ending)["checks"] if c["id"] == "quality.chapter_hook"),
        ):
            assert hook["status"] == "evidence_found", ending
            assert f"悬念类型：{kind}" in hook["evidence"]
            assert any(line.startswith("章尾原文：") for line in hook["evidence"])


def test_hook_checks_reject_neutral_objects_intentions_negatives_and_resolved_endings():
    for ending in (
        "他把旧照片装进木盒，合上了盖子。",
        "两个同学各自回答。“我叫胡桃。”“我叫青木。”",
        "他把旧箱子拖进仓库。",
        "他准备当众念出名单。",
        "她没有撤回担保。",
        "结尾他当众念出名单。误会已经解开。",
        "她已经打开天窗。“今天过得好吗？”",
        "要么喝茶，要么喝咖啡。",
        "大桥没有裂开。",
    ):
        hook = _chapter_checks(ending)["quality.chapter_hook_presence"]
        assert hook["status"] == "author_review", ending


def test_specific_question_about_unfamiliar_physical_evidence_is_distinct_from_a_generic_question():
    clue = "石碑上只留了一道陌生的签名。"
    assert extract_dramatic_fingerprint(clue + "这是谁刻的？")["hookType"] == "证据缺口"
    assert extract_dramatic_fingerprint(clue + "天亮了吗？")["hookType"] == "单独问句"


def test_choice_and_specific_loss_can_cross_a_sentence_even_before_midpoint():
    cases = [
        "她签下供词。\n她的行医执照被吊销。",
        "为了送走伤员，他割断登山绳。最后一条退路断了。",
        "我拒绝了邻里的提议，代价是失去祖屋。",
    ]
    for text in cases:
        check = _chapter_checks(text + "庭院里飘着花。" * 120)["quality.irreversible_choice"]
        assert check["status"] == "evidence_found", text
        assert check["evidence"][-1].startswith("相邻原文：")


def test_choice_does_not_pair_hypothesis_or_unrelated_losses_and_respects_explicit_contract():
    for ending in (
        "他打算交出账本，因此失去了宅子。",
        "他签下名字。隔壁的木匠失去了妻子。",
        "他拒绝报名。庭院里飘着花。此后他失去名额。",
        "他签下协议，可能失去资格。",
        "他没有交出账本，因此失去了宅子。",
    ):
        check = _chapter_checks(ending)["quality.irreversible_choice"]
        assert check["status"] == "author_review", ending
        assert check["severity"] == "info"
        planned = _chapter_checks(ending, checks=[{
            "id": "scene.choice", "checkType": "requirement", "semanticType": "choice", "expected": ["选择"],
        }])["quality.irreversible_choice"]
        assert planned["severity"] == "warning"


def test_quiet_chapters_and_inline_edits_do_not_force_new_crises_or_rotating_hooks():
    ending = "他当众撤回担保。"
    recent = [{"chapterIndex": 4, "bodyFingerprint": extract_dramatic_fingerprint(ending)}]
    for options in ({"chapterMode": "aftermath"}, {"chapterMode": "finale"}, {"task": "rewrite"}):
        checks = _chapter_checks(ending, recentDramaticPatterns=recent, **options)
        assert not {
            "quality.irreversible_choice", "quality.recent_hook_repetition", "quality.chapter_hook_presence",
        } & checks.keys()


def test_a_stare_without_consequence_is_not_a_hook():
    text = "沈禾撕掉旧契，放弃退路，代价是祖宅被扣。" * 50
    text += "林谨言站在门边，盯着她。"

    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)

    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"


def test_old_threat_before_a_neutral_ending_does_not_count_as_hook():
    text = "差役拔刀围住院门，要她一刻钟内交出账册。" * 45
    text += "沈禾回到房里，把白日听见的每句话重新想了一遍。她吹灭灯，躺下睡了。"

    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)

    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"


def test_started_route_action_with_unresolved_destination_counts_as_hook():
    text = (
        "沈禾盯着北仓后墙，发现护院已经把赈粮装上马车。"
        "刘崇正压低声音：不能在庄门动手。差役翻身上马，四个人跟上运粮车，"
        "马车拐进夜色，看不出要把粮食运到哪里。"
    )
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text * 8)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "evidence_found"
    assert "动作已启动：是" in check["evidence"]


def test_plan_only_route_does_not_count_as_hook():
    text = (
        "沈禾收好证据，准备跟上运粮车，想看看他们会把粮食运到哪里。"
        "她打算明日再查清楚。"
    )
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text * 8)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"
    assert "仅计划表达：是" in check["evidence"]


def test_intent_before_action_does_not_count_as_started_hook():
    text = "她准备跟上运粮车，想看看他们会把粮食运到哪里。" * 16
    report = assess_draft_coverage({"task": "chapter", "checks": []}, text)
    check = next(item for item in report["checks"] if item["id"] == "quality.chapter_hook_presence")
    assert check["status"] == "author_review"


def test_dramatic_fingerprint_reads_actual_access_denial_from_body():
    text = (
        "沈禾到衙门求见刘大人，守卫拒绝通报。她改去递状，"
        "小吏仍让她按规矩回去等通知。"
    ) * 8

    fingerprint = extract_dramatic_fingerprint(text)

    assert fingerprint["dominantMotif"] == "求见受阻"
    assert "账证核验" not in fingerprint["motifs"]


def test_draft_warns_when_actual_recent_chapters_repeat_same_engine():
    recent_fingerprint = {
        "dominantMotif": "求见受阻",
        "motifs": ["求见受阻", "账证核验"],
        "hookType": "单独问句",
    }
    prompt = {
        "task": "chapter",
        "checks": [],
        "recentDramaticPatterns": [
            {"chapterIndex": 14, "chapterTitle": "县衙碰壁", "bodyFingerprint": recent_fingerprint},
            {"chapterIndex": 15, "chapterTitle": "府城递状", "bodyFingerprint": recent_fingerprint},
        ],
    }
    text = (
        "沈禾抱着账册到衙门求见主官，门房不肯通报。她转去递状，"
        "小吏翻了翻文书，让她按规矩回去等通知。"
    ) * 10

    report = assess_draft_coverage(prompt, text)

    assert report is not None
    check = next(item for item in report["checks"] if item["id"] == "quality.recent_chapter_repetition")
    assert check["status"] == "author_review"
    assert "求见受阻" in check["evidence"][0]


def test_draft_does_not_warn_when_new_chapter_changes_dramatic_engine():
    prompt = {
        "task": "chapter",
        "checks": [],
        "recentDramaticPatterns": [
            {
                "chapterIndex": 15,
                "chapterTitle": "府城递状",
                "bodyFingerprint": {
                    "dominantMotif": "求见受阻",
                    "motifs": ["求见受阻", "账证核验"],
                    "hookType": "单独问句",
                },
            }
        ],
    }
    text = (
        "仓门外的人点火烧毁最后一袋麦种，沈禾冲过去抢粮。"
        "她放弃田契换下半车种子，代价是全家再无祖宅可回。"
    ) * 12

    report = assess_draft_coverage(prompt, text)

    assert report is not None
    assert not any(item["id"] == "quality.recent_chapter_repetition" for item in report["checks"])


def test_draft_warns_when_actual_hook_repeats_despite_different_scene_engine():
    prompt = {
        "task": "chapter",
        "checks": [],
        "recentDramaticPatterns": [
            {
                "chapterIndex": 15,
                "chapterTitle": "断粮",
                "bodyFingerprint": {
                    "dominantMotif": "资源危机",
                    "motifs": ["资源危机"],
                    "hookType": "倒计时",
                },
            }
        ],
    }
    text = (
        "沈禾在公堂上逼粮商交出私契，围观村民齐声作证。" * 40
        + "差役已经点燃一炷香，香灭前她必须交出田契，只剩一刻钟。"
    )

    report = assess_draft_coverage(prompt, text)

    assert report is not None
    check = next(item for item in report["checks"] if item["id"] == "quality.recent_hook_repetition")
    assert check["status"] == "author_review"
    assert "倒计时" in check["evidence"][0]


def test_hook_fingerprint_prefers_relationship_threat_over_incidental_countdown():
    text = (
        "张府追骑已经冲进巷口，为首之人拔刀截住唯一出口，"
        "只给他一刻钟交出保村公函。"
    ) * 8

    fingerprint = extract_dramatic_fingerprint(text)

    assert fingerprint["hookType"] == "关系威胁"


def test_dialogue_reports_measured_honorifics_and_openings_without_attributing_speakers():
    line = "“您明天回来的时候能带一点树苗吗？”"
    text = line * 25
    fingerprint = extract_dramatic_fingerprint(text)
    assert fingerprint["dialogueRepetition"] is True
    check = _chapter_checks(text)["quality.dialogue_repetition"]
    assert check["severity"] == "info"
    assert "25/25" in check["evidence"][0]
    assert "您明天" in check["evidence"][1]
    for fragment in (line * 4, line[1:-1] * 40):
        assert "quality.dialogue_repetition" not in _chapter_checks(fragment)
    assert "quality.dialogue_repetition" not in _chapter_checks(text, task="polish")
    varied = "".join(f"「{i}号船，我听见你们的声音了。」" for i in range(50))
    assert "quality.dialogue_repetition" not in _chapter_checks(varied)


def test_repeated_background_terms_do_not_label_the_chapter_as_a_chase_or_negotiation():
    text = "根据天气条件，他答应只抓住扶手。车上只剩两个人。" * 48
    fingerprint = extract_dramatic_fingerprint(text)
    assert not {"追逐抓捕", "利益谈判", "资源危机"} & set(fingerprint["motifs"])


def test_similar_discovery_or_rescue_mechanisms_keep_evidence_and_trigger_adjacent_review():
    for first, second, motif in (
        ("她翻过合影，读到背面的签名。", "他撕开信封，露出陌生的印章。", "证物揭示"),
        ("车轮卡住，男人抱住小狗跳出车厢。", "缆绳断裂，她拉住妹妹逃出木屋。", "故障营救"),
    ):
        fingerprint = extract_dramatic_fingerprint(first)
        assert fingerprint["dominantMotif"] == motif
        assert len(fingerprint["motifEvidence"][0]["markers"]) == 3
        recent = [{"chapterIndex": 3, "bodyFingerprint": fingerprint}]
        check = _chapter_checks(second, recentDramaticPatterns=recent)["quality.recent_chapter_repetition"]
        assert motif in check["evidence"][0] and "本章线索" in check["evidence"][1]
    disjoint = "她看着一张相片。" + "雨越下越紧。" * 60 + "她翻过陶碗，露出母亲的名字。"
    assert "证物揭示" not in extract_dramatic_fingerprint(disjoint)["motifs"]


def test_two_recent_interrupted_openings_signal_a_pattern_without_making_calm_transitions_a_threat():
    text = "他刚捧起水壶，突然一声巨响。" + "落雪停在他肩上。" * 42
    fingerprint = extract_dramatic_fingerprint(text)
    assert fingerprint["openingType"] == "动作被打断"
    assert extract_dramatic_fingerprint("他刚放下碗，就去洗衣服了。")["openingType"] == ""
    recent = [{"chapterIndex": i, "bodyFingerprint": fingerprint} for i in (2, 4)]
    for sample, expected in ((recent[:1], False), (recent, True)):
        prompt = {"task": "chapter", "checks": [], "recentDramaticPatterns": sample}
        report = assess_draft_coverage(prompt, text)
        assert any(check["id"] == "quality.recent_opening_repetition" for check in report["checks"]) == expected
