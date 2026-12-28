"""Deterministic runtime writing-skill selection for novel generation.

These skills are application prompt modules, not Codex ``SKILL.md`` files.  Keeping
them as versioned data makes selection auditable and lets tests detect accidental
prompt drift.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WritingSkill:
    id: str
    version: str
    category: str
    priority: int
    prompt: str


@dataclass(frozen=True)
class SkillSelection:
    skills: tuple[WritingSkill, ...]
    scene: str

    @property
    def ids(self) -> list[str]:
        return [skill.id for skill in self.skills]

    def prompt(self) -> str:
        return "\n\n".join(f"[{skill.category}:{skill.id}@{skill.version}]\n{skill.prompt}" for skill in self.skills)


# These are deliberately different story engines, rather than cosmetic scene
# labels.  A chapter can still use the author's explicit outline; the catalog
# only supplies a concrete default when a legacy/short outline has no dramatic
# contract of its own.
CHAPTER_VARIATION_CATALOG: tuple[dict[str, str], ...] = (
    {
        "engine": "公开对峙",
        "carrier": "名誉与围观者的判断",
        "hook": "倒计时",
        "hook_shape": "让一个有权力的人当众启动期限或处罚，章尾停在期限已经开始减少的瞬间。",
        "instruction": "让主角在众目睽睽下先占据主动，再被对手把时间压力压到现场；章尾让倒计时真实开始。",
    },
    {
        "engine": "移动追索",
        "carrier": "正在转移的人、物或路线",
        "hook": "未完成动作",
        "hook_shape": "让目标已经离开原位并进入一条未知路线，章尾停在追踪动作已经启动、去向尚未确认的瞬间。",
        "instruction": "让线索随着人物移动而改变，主角必须边追边舍弃一项资源；章尾停在一个已经启动、却无法收回的动作上。",
    },
    {
        "engine": "关系交换",
        "carrier": "盟友的援手与附带条件",
        "hook": "关系威胁",
        "hook_shape": "让盟友或亲近者当场撤回援手、提出交换或转向对手，章尾停在关系代价已经落下的动作上。",
        "instruction": "让双方都握有底线和筹码，关系变化由一次具体选择造成；章尾让援手撤回、变质或提出更高代价。",
    },
    {
        "engine": "资源争夺",
        "carrier": "正在减少的粮、钱、位置或时间",
        "hook": "两难选择",
        "hook_shape": "让两种损失同时变成眼前事实，章尾停在主角必须立刻舍弃其中一项的选择前。",
        "instruction": "让稀缺资源在场景中被看见并持续减少，主角只能保住一端；章尾明确呈现必须二选一的损失。",
    },
    {
        "engine": "身份错位",
        "carrier": "一件与身份或旧记录矛盾的证物",
        "hook": "身份偏差",
        "hook_shape": "让一件可触摸、可核对的证物与已知身份冲突，章尾停在证物被翻出或落入他人手中的瞬间。",
        "instruction": "先让主角依据既有身份行动，再用可见证物击穿判断；章尾留下一个身份矛盾，不能当场解释完。",
    },
    {
        "engine": "密室调查",
        "carrier": "受限空间里的证据缺口",
        "hook": "证据缺口",
        "hook_shape": "让关键证据被刮掉、转移或被别人先拿走，章尾停在缺口已经造成且无法立即补回的瞬间。",
        "instruction": "限制人物的进出和信息来源，按观察、假设、验证推进；章尾让关键证据被刮掉、转移或落入他人手中。",
    },
    {
        "engine": "对手先手",
        "carrier": "对手已经执行的不可逆行动",
        "hook": "对手新行动",
        "hook_shape": "让对手先完成一项不可逆行动并产生现场后果，章尾停在后果扩散到主角面前的瞬间。",
        "instruction": "不要等主角安排好再出事，先让对手完成一项改变局面的行动；章尾展示后果正在扩散。",
    },
    {
        "engine": "情绪决裂",
        "carrier": "亲密关系中的信任边界",
        "hook": "突然揭示",
        "hook_shape": "让一条会重写关系的事实通过动作、证物或一句话落地，章尾停在对方已经做出回应但真相未尽的瞬间。",
        "instruction": "用一次失信、隐瞒或越界推动情绪转向，避免靠旁白解释感情；章尾揭出一条会重新定义关系的新事实。",
    },
)


_ENGINES = frozenset(item["engine"] for item in CHAPTER_VARIATION_CATALOG)
_HOOKS = frozenset(item["hook"] for item in CHAPTER_VARIATION_CATALOG)
_MOTIF_ENGINE = {
    "公开对峙": "公开对峙", "追逐抓捕": "移动追索", "潜入转移": "移动追索",
    "故障营救": "移动追索", "利益谈判": "关系交换", "关系决裂": "情绪决裂",
    "账证核验": "密室调查", "证物揭示": "密室调查", "资源危机": "资源争夺",
}


def _outline_hook(outline: list[str] | None) -> str:
    """Only predefined labels can become instructions. Custom wording stays in the outline."""
    for node in outline or []:
        match = re.search(r"章末钩子[（(]([^）)]+)[）)]", str(node))
        if match:
            label = match.group(1).strip()
            return label if label in _HOOKS else "章纲指定的自定义悬念"
    return ""


def _structure_labels(patterns: list[dict[str, Any]] | None) -> list[tuple[str, str]]:
    """Chapter structure can originate in author text, including edits to previous chapters."""
    result: list[tuple[str, str]] = []
    for item in (patterns or [])[-8:]:
        if not isinstance(item, dict):
            continue
        body = item.get("bodyFingerprint")
        body = body if isinstance(body, dict) else {}
        engine = _MOTIF_ENGINE.get(str(body.get("dominantMotif"))) or str(item.get("variationEngine") or "").strip()
        hook = str(item.get("actualHookType") or body.get("hookType") or item.get("hookType") or "").strip()
        result.append((engine if engine in _ENGINES else "", hook if hook in _HOOKS else ""))
    return result


def _recent_prose_advice(patterns: list[dict[str, Any]] | None) -> str:
    """Only fixed advice may cross the reference-data boundary into the system prompt."""
    bodies = [
        row["bodyFingerprint"] for row in (patterns or [])[-5:]
        if isinstance(row, dict) and isinstance(row.get("bodyFingerprint"), dict)
    ]
    advice = []
    if any(body.get("dialogueRepetition") is True for body in bodies[-2:]):
        advice.append("近期对白称谓或起句集中。保留必要礼节，熟人之间可以省略称呼，按人物关系和说话目的区分语气。")
    if sum(body.get("openingType") in ("动作被打断", "险情突发") for body in bodies) >= 2:
        advice.append("近期连续以动作中断或突发险情开场。本章可直接写上次事件改变了谁的打算，避免再用意外打断动作。")
    if any(body.get("dominantMotif") == "证物揭示" for body in bodies[-2:]):
        advice.append("近期已借证物揭示信息。若章纲仍有线索，写谁利用或隐瞒它、因此改变哪项决定，避免再翻出同类印记。")
    if any(body.get("dominantMotif") == "故障营救" for body in bodies[-2:]):
        advice.append("近期写过故障和营救。沿用已有伤损与资源限制，避免换一件设备再演一次失灵、救人、逃生。")
    return "\n".join(advice)


def _has_detailed_outline(outline: list[str] | None) -> bool:
    nodes = [node.strip() for node in outline or [] if isinstance(node, str) and node.strip()]
    return len(nodes) > 1 or sum(map(len, nodes)) >= 40


def _select_variation_profile(
    chapter_index: int,
    *,
    recent_patterns: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Choose a least-recently-used story engine and hook pair.

    The profile supplies an optional fallback for otherwise sparse outlines.
    """
    start = max(0, chapter_index - 1) % len(CHAPTER_VARIATION_CATALOG)
    labels = _structure_labels(recent_patterns)
    recent_engines = [engine for engine, _ in labels if engine]
    recent_hooks = [hook for _, hook in labels if hook]
    engine_counts = {
        candidate["engine"].casefold(): sum(
            value.casefold() == candidate["engine"].casefold() for value in recent_engines
        )
        for candidate in CHAPTER_VARIATION_CATALOG
    }
    hook_counts = {
        candidate["hook"].casefold(): sum(
            value.casefold() == candidate["hook"].casefold() for value in recent_hooks
        )
        for candidate in CHAPTER_VARIATION_CATALOG
    }
    previous_engine = recent_engines[-1].casefold() if recent_engines else ""
    used_engine_keys = {value.casefold() for value in recent_engines}
    used_hook_keys = {value.casefold() for value in recent_hooks}
    ranked: list[tuple[tuple[int, int, int], dict[str, str]]] = []
    for offset in range(len(CHAPTER_VARIATION_CATALOG)):
        candidate = CHAPTER_VARIATION_CATALOG[(start + offset) % len(CHAPTER_VARIATION_CATALOG)]
        engine_key = candidate["engine"].casefold()
        hook_key = candidate["hook"].casefold()
        ranked.append(
            (
                (
                    int(engine_key in used_engine_keys)
                    + int(hook_key in used_hook_keys),
                    engine_counts[engine_key] + hook_counts[hook_key],
                    int(engine_key == previous_engine),
                ),
                candidate,
            )
        )
    ranked.sort(key=lambda item: item[0])
    return dict(ranked[0][1])


def build_chapter_variation_contract(
    chapter_index: int,
    *,
    outline: list[str] | None = None,
    recent_patterns: list[dict[str, Any]] | None = None,
) -> str:
    """Suggest alternatives only when the author has left room for them."""
    labels = _structure_labels(recent_patterns)
    engines = [engine for engine, _ in labels if engine]
    hooks = [hook for _, hook in labels if hook]
    rules = [
        "本章章纲和已经发生的事实优先。逐条核对章纲中谁改变了什么、由谁承担后果。",
        "近期相似情节可以承接，不能仅替换人名、地点或道具，重演同一次受阻、救援或发现。",
    ]
    explicit = _outline_hook(outline)
    if explicit:
        rules.append(f"本章指定章尾钩子类型：{explicit}。按章纲中的具体对象和后果写，不另加第二个悬念。")
    elif _has_detailed_outline(outline):
        rules.append("细纲已有事件安排。沿着最后一个节点写出具体后果和读者还想知道的事，不额外插入危机。")
    else:
        profile = _select_variation_profile(chapter_index, recent_patterns=recent_patterns)
        rules.extend((
            "仅在短纲未限定推进方式时可参考以下方案。若与既有情节不合，直接舍弃。",
            f"可选推进方式：{profile['engine']}。可用冲突载体：{profile['carrier']}。",
            f"可选章尾钩子类型：{profile['hook']}。{profile['hook_shape']}",
        ))
    if engines:
        rules.append("近期已用叙事发动机：" + "、".join(engines))
    if hooks:
        rules.append("近期已用章尾钩子类型：" + "、".join(hooks))
    if advice := _recent_prose_advice(recent_patterns):
        rules.append(advice)
    return "\n".join(rules)


def build_chapter_dramatic_blueprint(
    chapter_index: int,
    *,
    outline: list[str] | None = None,
    recent_patterns: list[dict[str, Any]] | None = None,
) -> str:
    """Offer planning questions, never five compulsory scenes or a new plot."""
    recent_summary = "、".join(
        engine or hook or "自定义结构"
        for engine, hook in _structure_labels(recent_patterns)[-4:]
    ) or "无"
    guidance = (
        "核对各节点是否真正改变人物处境，沿用细纲的顺序和结局。"
        if _has_detailed_outline(outline) or _outline_hook(outline)
        else "从当前人物最在意的事中选取推进方式，不引入未经铺垫的新设定。"
    )
    return (
        "【本章五拍戏剧蓝图｜写前核对问题，可合并、调序或跳过不适用的项】\n"
        f"以已注入的本章章纲为准。{guidance}\n"
        f"近期已用结构：{recent_summary}\n"
        "1. 入场压力：上次事件给谁留下了什么难题？允许从后果、静场或主动决定开篇。\n"
        "2. 对手升级：如果有人阻拦，他想保住什么？没有外敌时可写人物自身的误判。\n"
        "3. 策略失效：什么新事实改变了判断或做法？若原策略成功，写它改写了谁的预期。\n"
        "4. 选择与代价：谁做了哪项决定，此后能做或不能做的事有何变化？代价可延后兑现。\n"
        "5. 章尾：本章答复了什么，读者为何在意接下来的事？可以落在真相、关系、两难或正在发生的行动上。\n"
        "正文按人物行动的因果自然展开，不得输出‘开场压力、策略失效、钩子’等工程标签。"
    )


BASE = WritingSkill(
    id="base.novel.zh",
    version="1.1.0",
    category="base",
    priority=10,
    prompt=(
        "你是中文商业小说的协作作者。严格服从作者已确认的设定和本章章纲，不擅自改写事实、"
        "人物关系、时间线或力量规则。保持叙事视角稳定，情节以可见行动、对话和细节推进；"
        "不要写创作说明、标题、Markdown、总结或下一章预告，只输出可直接进入正文的小说文本。"
        "回忆前事时用故事内的时间、地点或事件作锚点，不得让人物想起‘第四章里’或‘上一章中’的经历。"
    ),
)

DRAMA = WritingSkill(
    id="craft.dramatic-motion",
    version="1.2.0",
    category="craft",
    priority=25,
    prompt=(
        "小说首先写人。本章谁最想得到什么，谁知道真相，谁会从误判中获益？"
        "用人物能看见的证据、做出的决定和随后的反应推动变化。允许成功、和解、隐瞒或关系变化成为转折，"
        "不必每次都让机器出故障、陌生人闯入或主角失去一件东西。"
        "禁止连续多段只做登记、核验、解释规则。若出现‘解释被拒、换人再解释’，"
        "请合并重复过程，保留真正改变条件的那一轮。"
        "对白按人物身份、职业、亲疏和当下目的区分用词、停顿与回避方式。称谓可以省略，"
        "保留有意的口头禅，不让所有人物共用同一种敬语或开场白。"
        "章末给本章一个具体结果，再让结果自然引出读者的疑问。熟人露面加一句识人问句、"
        "打算明天再查、罗列待办或抽象预告，都无法替代实际变化。"
    ),
)

GENRE_SKILLS = {
    "female_lead": WritingSkill(
        "genre.female-lead",
        "1.0.0",
        "genre",
        20,
        "保留女性角色自己的欲望、技艺和判断。让她主动选择并承担结果，其他人物有各自的利益。"
        "遵循既定叙事视角和关系进度，不因题材标签给人物强加恋爱线。",
    ),
    "farming": WritingSkill(
        "genre.farming",
        "1.0.0",
        "genre",
        20,
        "种田/经营叙事要让资源、成本、工序、交易与生活改善形成可追踪的因果链。数字只是压力和选择的"
        "证据，重点写饥饿、尊严、家庭、信任和利益怎样被一笔交易改变。避免凭空暴富，成果必须由人物"
        "能力、时代条件和前文积累共同支撑；不要把完整操作流程当成剧情本身。",
    ),
    "romance": WritingSkill(
        "genre.romance",
        "1.0.0",
        "genre",
        20,
        "感情推进依靠选择、边界、误解的澄清和共同经历，不用强行降智制造冲突。关系变化应与"
        "人物既有性格和阶段一致，保留女主的主体性。",
    ),
    "mystery": WritingSkill(
        "genre.mystery",
        "1.0.0",
        "genre",
        20,
        "悬疑信息遵守公平揭示：线索出现时可被读者观察，结论由证据链推出；控制答案揭示速度，"
        "不靠突然新增的关键事实解谜。",
    ),
    "fantasy": WritingSkill(
        "genre.fantasy",
        "1.0.0",
        "genre",
        20,
        "力量、术法和世界规则必须遵守设定库中的限制与代价。升级和胜负要有铺垫，不临时添加能力解决困境。",
    ),
    "historical": WritingSkill(
        "genre.historical",
        "1.0.0",
        "genre",
        20,
        "时代生活、身份礼法与生产条件保持一致；现代知识只能通过角色能获得的材料和验证过程落地，"
        "避免现代术语直接出现在人物语言中。",
    ),
    "science_fiction": WritingSkill(
        "genre.science-fiction",
        "1.0.0",
        "genre",
        20,
        "沿用已建立的技术边界。航程、通信延迟、能源、载重和伤损会限制下一步行动，"
        "已经耗尽或损坏的设备要有补给或修复过程才能再用。写清操作者能感受到的变化，"
        "让读者从一次操作及其代价理解技术，不用术语表、仪表读数或临时解锁的能力化解困境。",
    ),
}

TASK_SKILLS = {
    "aftermath": WritingSkill(
        "task.aftermath",
        "1.0.0",
        "task",
        30,
        "本章写事件余波。给人物消化损失、庆祝或重新相处的时间，允许沉默、日常甚至幽默。"
        "让一个做法、一件日用品的去向或一句称呼的改变，显出前事改变了谁。"
        "用一个关系变化、决定或未尽的愿望牵引读者，不强行引入突袭、倒计时或第二场危机。",
    ),
    "finale": WritingSkill(
        "task.finale",
        "1.0.0",
        "task",
        30,
        "这是全书终章。用人物的最终选择回答开篇的核心问题，写出已付代价留下的真实生活。"
        "遵照作者的结局安排，兑现主要承诺，给关键关系一个可见的归宿。"
        "允许留下情感余韵，收在具体动作或意象上。不得凭空制造新威胁、续集悬念、未决倒计时或下章预告，"
        "不要用逐人交代去向的清单、创作感言或‘全书完’代替正文。",
    ),
    "resume_chapter": WritingSkill(
        "task.resume-chapter",
        "1.0.0",
        "task",
        30,
        "接写中断的章节，断点前的内容已经保留。辨清已经完成的行动、尚未完成的动作和剩余章纲。"
        "只写读者还没有读到的部分，承接最后位置、物件归属、伤势和承诺。"
        "若章纲已经完成，直接落到本章最后一个具体后果，不再添加新一轮冲突。",
    ),
    "segment": WritingSkill(
        "task.segment",
        "1.0.0",
        "task",
        30,
        "只写当前分段契约分配的场景或动作，不把整章结构压进本段。承接给定正文的实际人物位置、"
        "伤势、物品归属、已知信息和已付出的代价；已经发生的救援、身份揭示或物品毁坏不能再次上演。"
        "本段用具体行动和阻力改变局面，未分配的后续节点仅用于控制铺垫，不提前兑现。"
        "只有终段负责章尾收束；中间段保持因果衔接，不强制每段重开悬念或重复五拍结构。",
    ),
    "chapter": WritingSkill(
        "task.chapter",
        "1.2.0",
        "task",
        30,
        "沿用章纲已有的人物目标、行动顺序和结果。区分本章应兑现的内容、已经写过的内容和以后才可揭开的真相。"
        "先承接上章末尾的人物位置、伤势、物品去向与承诺，让前一项决定真正影响下一项行动。"
        "保留必要的观察、情绪停顿和人物反应。场景长短随在场人物的目标和冲突变化，不按固定比例切分。"
        "落笔后默查各条细纲，避免照抄或用旁白宣布已完成。不要为了制造钩子突然截断动作、推迟既定结果或另开一场灾难。",
    ),
    "continue": WritingSkill(
        "task.continue",
        "1.0.0",
        "task",
        30,
        "从给定正文最后一个动作、语气和视角自然续写，不复述前文，不另起无关场景。续写段至少完成一次"
        "目标、阻力或信息状态的可见变化；结尾落在未完成动作、具体发现、迫切决定或对手新行动上，留下一个"
        "能用一句话说清的未决问题，不用总结或空泛预告收尾。",
    ),
    "expand": WritingSkill(
        "task.expand",
        "1.0.0",
        "task",
        30,
        "保留原意和事件结果，通过动作反应、环境交互、对话潜台词补足过程；不要用同义反复凑字数。",
    ),
    "polish": WritingSkill(
        "task.polish",
        "1.0.0",
        "task",
        30,
        "不改变事实、情节顺序和人物意图，压缩空泛表述，修正病句，使节奏和意象更准确。",
    ),
    "rewrite_tone": WritingSkill(
        "task.rewrite-tone",
        "1.0.0",
        "task",
        30,
        "保持事实与信息量不变，重写表达和语气；不得借改写新增剧情或设定。",
    ),
    "author_style": WritingSkill(
        "task.author-style",
        "1.0.0",
        "task",
        30,
        "在不复制样本文句的前提下，优先匹配作者风格档中的句长、对白密度、意象与用词习惯。",
    ),
    "naturalize": WritingSkill(
        "task.naturalize",
        "1.0.0",
        "task",
        30,
        "只对作者选中的正文生成自然化候选。保留人物、时间、地点、数字、关系、资源、伏笔和事件结果，"
        "不得新增事实或替作者改变立场。优先删除模板化衔接、解释性重复和机械对仗；保留有意的口头禅、"
        "方言、断句和人物不完整表达。输出候选正文和修改理由，不输出创作说明。",
    ),
}

SCENE_SKILLS = {
    "political": WritingSkill(
        "scene.political",
        "1.0.0",
        "scene",
        40,
        "权谋不是比谁更懂手续，而是争夺人、资源、合法性与叙事权。各方都要主动落子并预判对方；每次"
        "胜负都带交换条件、隐性代价或阵营裂痕。证据可以成为武器，但不能让补齐文书自动解决危机。"
        "至少让一名盟友动摇、一个对手取得局部胜利，或迫使主角在两种损失之间选择。",
    ),
    "relationship": WritingSkill(
        "scene.relationship",
        "1.0.0",
        "scene",
        40,
        "关系场景用距离、停顿、回避、试探和具体选择表达变化，少用旁白直接宣布感情。",
    ),
    "negotiation": WritingSkill(
        "scene.negotiation",
        "1.0.0",
        "scene",
        40,
        "谈判双方都要有筹码、底线和信息差；每轮对话改变条件或判断，结果对应前文建立的利益结构。",
    ),
    "combat": WritingSkill(
        "scene.combat",
        "1.0.0",
        "scene",
        40,
        "战斗保持空间位置、体力、伤势和能力限制连续；动作产生结果，避免招式清单式描写。",
    ),
    "business": WritingSkill(
        "scene.business",
        "1.0.0",
        "scene",
        40,
        "经营场景明确商品、客群、成本、产能和风险，让决策通过实际反馈验证。",
    ),
    "investigation": WritingSkill(
        "scene.investigation",
        "1.0.0",
        "scene",
        40,
        "调查按观察、假设、验证推进，区分角色已知与读者已知，不让角色无依据猜中答案。",
    ),
    "general": WritingSkill(
        "scene.general",
        "1.0.0",
        "scene",
        40,
        "场景必须有人物目标、阻力和结果；描写服务于行动与情绪变化。",
    ),
}


def _genre_keys(genre: str) -> list[str]:
    value = genre.lower()
    matches: list[str] = []
    rules = (
        ("farming", ("种田", "经营", "经商", "美食")),
        ("female_lead", ("女频", "女主", "女性成长")),
        ("romance", ("言情", "爱情", "甜宠", "婚恋")),
        ("mystery", ("悬疑", "推理", "探案")),
        ("fantasy", ("玄幻", "仙侠", "修真", "奇幻")),
        ("historical", ("古代", "历史", "穿越", "架空")),
        ("science_fiction", ("科幻", "星际", "太空", "机甲", "赛博朋克", "星舰")),
    )
    for key, markers in rules:
        if any(marker in value for marker in markers):
            matches.append(key)
    return matches


# An action beats a setting. For instance a pursuit outside a court is not
# automatically political, and "受天气条件限制" does not imply a negotiation.
_SCENE_SIGNALS = {
    "political": (
        r"权谋|派系|朝争|夺权|政变|罢免|拉拢|离间|结盟|倒戈|争权|弹劾",
        r"朝堂|京中|官府|县衙|保护伞|官场|控制权",
    ),
    "combat": (
        r"战斗|对战|开战|近战|作战|机战|交火|打斗|追杀|刺杀|交锋|近搏|搏杀|肉搏|厮杀|"
        r"格斗|开火|开炮|开枪|中枪|迎击|反击|伏击|突围|击落|还击|(?:争夺|攻防|阻击|巷|遭遇|信息)战|"
        r"刀(?:刃|尖|锋)?[^。！？\n]{0,4}(?:刺入|扎进|递进|劈向|砍向|捅进|抵住)",
        r"机甲|驾驶舱|武器|枪手|子弹|枪线|弹孔|火力|瞄准|掩体|近身|敌军|追兵",
    ),
    "investigation": (
        r"调查|查案|追查|排查|搜证|取证|验尸|审讯|推理|盘问|追凶|核实|辨认",
        r"线索|真相|嫌疑|证人|证物|凶器",
    ),
    "negotiation": (
        r"谈判|议价|讨价|还价|竞价|开价|报价|谈条件|(?:提出|交换|开出|附加|商量)(?:了)?(?:一个|几个)?条件|"
        r"(?:达成|商谈|拒绝|取消|终止)合作|(?:谈|协商)(?:停火|交易|赔偿|合同)",
        r"筹码|让步|合约|买方|卖方|底价",
    ),
    "business": (
        r"经营|种田|收购|开张|进货|卖货|播种|收割|开店|做生意|做买卖",
        r"生意|买卖|作坊|铺子|收成|商铺|农田|成本",
    ),
    "relationship": (
        r"误会|成亲|告白|决裂|表白|求婚|分手|和好|和解|道歉|原谅|断绝关系|重归于好",
        r"感情|心意|亲情|友情|爱意|恋人|婚约",
    ),
}
_NEGATED_SCENE = re.compile(r"(?:避免|不要|不必|并非|停止|取消|放弃|没有|拒绝|禁止|不再|别)(?:写|发生|描写|进行|一场){0,2}$")


def _scene_key(text: str) -> str:
    """Rank distinct actions across the entire outline; ties keep stable order."""
    selected, best = "general", 0
    for key, (actions, context) in _SCENE_SIGNALS.items():
        hits = {
            match.group()
            for match in re.finditer(actions, text)
            if not _NEGATED_SCENE.search(text[max(0, match.start() - 12):match.start()])
            and not text.startswith(("结束后", "之后", "过后", "遗址"), match.end())
        }
        if not hits:
            continue
        score = 3 * len(hits) + min(2, len(set(re.findall(context, text))))
        if score > best:
            selected, best = key, score
    return selected


def select_writing_skills(
    *, genre: str | None, task: str, outline: list[str], instruction: str = "",
    chapter_mode: str = "serial",
) -> SkillSelection:
    """Select a stable ordered skill set from explicit story inputs."""
    selected = [BASE]
    selected.extend(GENRE_SKILLS[key] for key in _genre_keys(genre or ""))
    if task in {"chapter", "resume_chapter"} and chapter_mode in {"aftermath", "finale"}:
        selected.append(TASK_SKILLS[chapter_mode])
        if task == "resume_chapter":
            selected.append(TASK_SKILLS[task])
    elif task == "chapter":
        selected.append(DRAMA)
        selected.append(TASK_SKILLS[task])
    else:
        selected.append(TASK_SKILLS.get(task, TASK_SKILLS["chapter"]))
    scene = _scene_key("\n".join(outline) + "\n" + instruction)
    selected.append(SCENE_SKILLS[scene])
    selected.sort(key=lambda skill: (skill.priority, skill.id))
    return SkillSelection(tuple(selected), scene)
