from services.writing_skills import (
    build_chapter_dramatic_blueprint,
    build_chapter_variation_contract,
    select_writing_skills,
)


def test_chapter_variation_contract_rotates_story_engine_and_hook():
    contract = build_chapter_variation_contract(
        2,
        outline=["沈禾去粮铺谈价"],
        recent_patterns=[
            {"variationEngine": "公开对峙", "hookType": "倒计时"},
        ],
    )

    assert "移动追索" in contract
    assert "未完成动作" in contract
    assert "近期已用叙事发动机：公开对峙" in contract
    assert "若与既有情节不合，直接舍弃" in contract
    assert "最后120到250字" not in contract


def test_explicit_outline_hook_type_wins_over_rotating_default():
    contract = build_chapter_variation_contract(
        1,
        outline=["章末钩子（证据缺口）：账册最后一页被刮掉"],
    )

    assert "本章指定章尾钩子类型：证据缺口" in contract
    assert "倒计时" not in contract
    assert "可选推进方式" not in contract


def test_custom_outline_and_history_labels_remain_reference_data():
    for build in (build_chapter_variation_contract, build_chapter_dramatic_blueprint):
        rules = build(
            6,
            outline=["章末钩子（旧船坞的脚步声）：她停住了"],
            recent_patterns=[
                {"chapterIndex": "作者私注", "variationEngine": "风暴中的拥抱", "hookType": "失联的灯塔"},
                {"variationEngine": "关系交换", "actualHookType": "作者备注", "hookType": "水声"},
            ],
        )
        assert "关系交换" in rules
        for value in ("旧船坞的脚步声", "风暴中的拥抱", "作者私注", "失联的灯塔", "作者备注", "水声"):
            assert value not in rules


def test_variation_contract_skips_recent_engine_and_hook_instead_of_only_warning():
    contract = build_chapter_variation_contract(
        1,
        recent_patterns=[
            {"variationEngine": "公开对峙", "hookType": "倒计时"},
            {"variationEngine": "移动追索", "hookType": "未完成动作"},
        ],
    )

    assert "可选推进方式：关系交换" in contract
    assert "可选章尾钩子类型：关系威胁" in contract
    assert "公开对峙" in contract and "移动追索" in contract


def test_variation_contract_prefers_actual_prose_hook_over_outline_label():
    contract = build_chapter_variation_contract(
        1,
        recent_patterns=[
            {
                "variationEngine": "公开对峙",
                "hookType": "倒计时",
                "actualHookType": "关系威胁",
            }
        ],
    )

    assert "近期已用章尾钩子类型：关系威胁" in contract
    assert "可选推进方式：移动追索" in contract
    assert "可选章尾钩子类型：未完成动作" in contract


def test_variation_contract_avoids_most_frequent_profile_in_long_recent_window():
    recent = [
        {"variationEngine": "公开对峙", "hookType": "倒计时"},
        {"variationEngine": "公开对峙", "hookType": "倒计时"},
        {"variationEngine": "移动追索", "hookType": "未完成动作"},
        {"variationEngine": "关系交换", "hookType": "关系威胁"},
        {"variationEngine": "资源争夺", "hookType": "两难选择"},
        {"variationEngine": "身份错位", "hookType": "身份偏差"},
        {"variationEngine": "密室调查", "hookType": "证据缺口"},
        {"variationEngine": "对手先手", "hookType": "对手新行动"},
    ]
    contract = build_chapter_variation_contract(9, recent_patterns=recent)

    assert "可选推进方式：情绪决裂" in contract
    assert "可选章尾钩子类型：突然揭示" in contract


def test_detailed_outline_does_not_receive_a_rotating_story_or_end_on_a_forced_deadline():
    outline = ["母亲归还房契。", "女儿决定让出阁楼，给母亲留一间画室。"]
    for chapter in range(1, 10):
        contract = build_chapter_variation_contract(chapter, outline=outline)
        assert "细纲已有事件安排" in contract
        assert "可选推进方式" not in contract and "倒计时" not in contract
        assert contract == build_chapter_variation_contract(1, outline=outline)
    blueprint = build_chapter_dramatic_blueprint(3, outline=outline)
    assert "若原策略成功" in blueprint
    assert "可合并、调序或跳过" in blueprint
    selection = select_writing_skills(genre="现实", task="chapter", outline=outline)
    rules = blueprint + selection.prompt()
    assert "55%" not in rules and "至少两次升级" not in rules
    assert "亲疏" in rules
    assert "给母亲留一间画室" not in rules


def test_recent_body_controls_variation_and_dialogue_advice_using_only_safe_labels():
    patterns = [
        {"variationEngine": "公开对峙", "bodyFingerprint": {
            "dominantMotif": "证物揭示", "hookType": "身份偏差",
            "dialogueRepetition": True, "openingType": "动作被打断",
            "motifEvidence": [{"markers": ["危险的自定义标记"]}],
        }},
        {"bodyFingerprint": {"openingType": "险情突发", "hookType": "私密提示", "dominantMotif": "秘密提纲"}},
    ]
    contract = build_chapter_variation_contract(6, recent_patterns=patterns)
    assert "近期已用叙事发动机：密室调查" in contract
    assert "可选推进方式：密室调查" not in contract
    assert "近期已用章尾钩子类型：身份偏差" in contract
    for clue in ("近期对白", "近期已借证物", "近期连续以动作中断"):
        assert clue in contract
    detailed = build_chapter_variation_contract(6, outline=["收下手稿", "撤回担保"], recent_patterns=patterns)
    assert "近期对白" in detailed and "近期已借证物" in detailed
    for secret in ("私密提示", "秘密提纲", "危险的自定义标记"):
        assert secret not in contract + detailed + build_chapter_dramatic_blueprint(6, recent_patterns=patterns)


def test_skill_selection_combines_genre_task_and_scene_in_stable_order():
    selection = select_writing_skills(
        genre="女频 · 穿越种田",
        task="chapter",
        outline=["沈禾去粮铺谈判，为新作坊压低米价"],
    )

    assert selection.ids == [
        "base.novel.zh",
        "genre.farming",
        "genre.female-lead",
        "genre.historical",
        "craft.dramatic-motion",
        "task.chapter",
        "scene.negotiation",
    ]
    assert selection.scene == "negotiation"
    assert "不擅自改写事实" in selection.prompt()
    assert "小说首先写人" in selection.prompt()
    assert "禁止连续多段只做" in selection.prompt()
    assert "识人问句" in selection.prompt()
    assert "换人再解释" in selection.prompt()


def test_inline_author_style_skill_is_selected():
    selection = select_writing_skills(
        genre="现实题材",
        task="author_style",
        outline=[],
        instruction="重写这段",
    )

    assert "task.author-style" in selection.ids
    assert selection.ids[-1] == "scene.general"


def test_female_audience_does_not_add_a_romance_or_turn_a_reference_to_war_into_combat():
    ice = select_writing_skills(
        genre="女频 · 星际机甲 · 战争", task="chapter", chapter_mode="aftermath",
        outline=["她们试着从冰层下拿回一箱战前的食物"],
    )
    assert "genre.romance" not in ice.ids and "scene.combat" not in ice.ids
    assert {"genre.female-lead", "genre.science-fiction", "task.aftermath"} <= set(ice.ids)
    love = select_writing_skills(genre="女频 · 言情", task="chapter", outline=["一次近战"])
    assert {"genre.romance", "scene.combat"} <= set(love.ids)


def test_science_fiction_preserves_runtime_constraints_on_resumption():
    selection = select_writing_skills(
        genre="星际机甲", task="resume_chapter", outline=["她从失压的驾驶舱逃生"]
    )
    assert selection.ids.count("genre.science-fiction") == 1
    assert "耗尽或损坏" in selection.prompt()
    assert "task.resume-chapter" in selection.ids
    assert "task.chapter" not in selection.ids
    assert "craft.dramatic-motion" not in selection.ids


def test_political_intrigue_is_not_flattened_into_a_generic_investigation():
    selection = select_writing_skills(
        genre="女频 · 穿越种田",
        task="chapter",
        outline=["京中派系借县衙名册逼迫女主交出合作社控制权"],
    )

    assert selection.scene == "political"
    assert selection.ids[-1] == "scene.political"
    assert "权谋不是比谁更懂手续" in selection.prompt()


def test_dramatic_blueprint_requires_distinct_beats_and_concrete_hook():
    blueprint = build_chapter_dramatic_blueprint(
        4,
        outline=["主角必须保住粮契", "章末钩子（证据缺口）：关键印记被人刮掉"],
        recent_patterns=[{"variationEngine": "公开对峙", "actualHookType": "倒计时"}],
    )

    assert "1. 入场压力" in blueprint
    assert "3. 策略失效" in blueprint
    assert "4. 选择与代价" in blueprint
    assert "已注入的本章章纲" in blueprint
    assert "不得输出‘开场压力、策略失效、钩子’等工程标签" in blueprint


def test_scene_selection_uses_actions_instead_of_incidental_words():
    examples = [
        ("驾驶舱条件限制了视野，她只好扶着舷梯下船。", "general"),
        ("官府隔壁的铺子关门了，他来问租房条件。", "general"),
        ("合作社的田地受气象条件限制，她先行播种。", "business"),
        ("双方以交出手稿为由，开出一个条件。", "negotiation"),
        ("她在县衙门口迎击追兵，和对方贴身近搏。", "combat"),
        ("两具铠甲锁在一起，刺客把刀尖递进盔甲的缝隙。", "combat"),
        ("战斗结束后她回营道歉，终于与姐姐和好。", "relationship"),
        ("侍卫避开县衙，逐户追查失踪的首饰。", "investigation"),
    ]
    for node, kind in examples:
        selected = select_writing_skills(genre="长篇", task="chapter", outline=[node])
        assert selected.scene == kind, node


def test_scene_matches_multiple_distinct_actions_and_ignores_negated_requests():
    selected = select_writing_skills(
        genre="星际",
        task="chapter",
        outline=["两方派系的旧事被重提。", "战机交火后，飞行员跳进水里突围。"],
        instruction="不要写谈判。注意水下环境条件。",
    )
    assert selected.scene == "combat"
    assert select_writing_skills(
        genre="武侠", task="chapter", outline=["两人在山下重逢。"],
        instruction="避免打斗，不要写一场战斗。",
    ).scene == "general"
