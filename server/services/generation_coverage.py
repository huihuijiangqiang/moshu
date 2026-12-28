"""Explainable, non-blocking coverage checks for generation prompts and drafts.

The checks intentionally avoid claiming semantic certainty.  Prompt checks prove
that author-authored requirements reached the model package; draft checks only
surface lexical evidence and leave the final judgement to the author.
"""

import re
from collections import Counter, defaultdict
from typing import Any

_COMMON_BIGRAMS = {
    "一个",
    "一些",
    "以及",
    "之后",
    "他们",
    "她们",
    "这个",
    "那个",
    "什么",
    "如何",
    "开始",
    "继续",
    "需要",
    "本章",
    "场景",
    "人物",
    "主角",
}

_PROCEDURAL_TERMS = (
    "登记",
    "核验",
    "复称",
    "保管",
    "交接",
    "凭据",
    "责任",
    "封存",
    "时辰",
    "费用",
    "文书",
    "袋号",
    "阅卷",
    "副本",
    "条款",
    "编号",
    "写入",
    "复核",
    "见证",
)
_CHECKLIST_ENDING = re.compile(
    r"(?:^|[\n。；])\s*(?:一|二|三|四|五|六|七|八|九|十)[、，.]"
)
_TURN_MARKERS = (
    "却", "但", "没想到", "突然", "直到", "原本", "改口", "拒绝", "答应",
    "发现", "暴露", "扣住", "拦住", "失去", "转身", "反悔", "被截", "落空",
)
_HOOK_MARKERS = (
    "?", "？", "未完", "还没", "尚未", "却在", "突然", "门外", "脚步", "来人",
    "明日", "今晚", "必须", "等着", "不敢", "要么", "还是", "倒计时", "期限",
    "哪里", "哪儿", "何处", "去哪", "去向", "转移", "追踪", "盯梢",
)
_HOOK_ACTION_MARKERS = (
    "敲", "撞", "闯", "扣", "拔", "抬", "转", "递", "烧", "撕", "打开", "按住",
    "站起", "回头", "冲进", "落笔", "封", "带走", "逼问", "拔刀", "来信",
    "追上", "追踪", "跟上", "抓住", "围住", "喊叫", "点燃", "转移", "运往",
    "押走", "锁住", "封住", "掀开", "掏出", "撬开", "截住", "盯梢",
    "落锁", "锁死", "砸碎", "碎裂", "倒下", "塌落", "断裂", "割断", "点着",
    "熄灭", "亮起", "响起", "传来", "逼近", "追来", "失踪", "夺走", "撕开",
    "掐住", "拽住", "拦下", "封死", "烧着", "坠落", "翻倒", "冲出", "闯入",
)
_HOOK_PRESSURE_MARKERS = (
    "必须", "期限", "倒计时", "来不及", "之前", "之内", "否则", "要么", "代价",
    "拔刀", "封门", "追上", "抓住", "带走", "杀", "着火", "断粮", "失踪", "截住",
    "交出", "撕掉", "烧掉", "扣下", "不见了", "只给", "只剩", "香灭", "一刻钟",
    "门外", "脚步", "围住", "喊叫", "转移", "运往", "追踪", "盯梢", "去向",
)
_HOOK_INTENT_MARKERS = ("准备", "打算", "想要", "将要", "计划", "看看", "再去")
_DECISION_MARKERS = (
    "决定", "答应", "拒绝", "撕掉", "烧掉", "交出", "放弃", "押上", "签下",
    "闯入", "拔刀", "拍下", "按下", "砍断", "斩断", "切断", "割断", "剪断",
    "撕毁", "烧毁", "让出", "转让", "撤回", "抛下", "抛掉", "舍了", "丢下",
    "推开", "松开", "拉下", "关掉", "扳下", "拉断", "卖掉", "扔掉", "熄灭", "用掉",
)
_COST_MARKERS = (
    "代价是", "代价就", "失去", "舍弃", "损失", "暴露", "得罪", "受伤", "欠下",
    "没有退路", "断粮", "坐牢", "杀头", "被抓", "被扣", "被开除", "被撤职", "被除名",
    "撤销", "吊销", "作废", "没收", "耗尽", "赔上", "葬送", "赔掉", "不复存在", "无家可归",
)
_CHOICE = re.compile("|".join(_DECISION_MARKERS) + r"|选择了|选定了")
_LOSS = re.compile(
    "|".join(_COST_MARKERS)
    + r"|再也[^。！？]{0,6}(?:不回|不能|没有|不来|不了|不得|不成|没法)"
    + r"|(?:最后一|唯一的)[^。！？]{0,12}(?:没了|毁了|断了|烧了|碎了|耗光|断掉|烧光|用光)"
    + r"|(?:退路|资格|执照|身份|名额|机会|归途|去路|后路)[^。！？]{0,6}(?:断了|断绝|封死|没了|取消|丢了)"
)
_UNREALIZED = re.compile(r"如果|要是|一旦|假如|设想|设法避免|打算|可能|本想|准备|没有|并未|从未|不曾|没能|还没|别再|不肯|不会|不想|不必|未必|险些|差点")
_RECOGNITION_ONLY_HOOK = re.compile(
    r"(?:认出|认出了|看清|看到了|想起|是)\s*[^。！？!?]{0,36}"
    r"(?:怎么会|为何|为什么|怎么可能|竟然在|会在|是谁)\s*[？?]\s*$"
)
_ABSTRACT_ENDING = re.compile(
    r"(?:接下来|下一步|从此以后|新的篇章|才刚刚开始|局势(?:已经|将会)?改变|"
    r"命运(?:将|会)[^。！？!?]{0,32}|(?:知道|意识到|明白)[^。！？!?]{0,48}"
    r"(?:选择|决定|生死|命运|未来|一切|局势)[^。！？!?]{0,32})"
    r"[。！？!?]?\s*$",
    flags=re.S,
)
_EXPOSITION_LOOP_MARKERS = (
    "因为", "可是", "什么意思", "怎么办", "回去吧", "等通知", "按规矩", "不能接",
    "不行", "没办法", "证据确凿", "你知道", "我不知道",
)
_DRAMATIC_MOTIFS: dict[str, tuple[str, ...]] = {
    "求见受阻": ("求见", "通报", "递状", "等通知", "按规矩", "不能接", "进不了", "回去吧"),
    "账证核验": ("账册", "核验", "复核", "登记", "凭据", "文书", "副本", "签字"),
    "利益谈判": ("谈判", "开价", "开条件", "提条件", "筹码", "交换条件", "还价", "让步", "反悔"),
    "追逐抓捕": ("追上", "追来", "追兵", "抓走", "绑住", "堵住去路", "追捕", "逃走", "缉拿"),
    "潜入转移": ("混进", "潜入", "乔装", "偷渡", "暗道", "转移目标", "绕过守卫", "溜进"),
    "公开对峙": ("当众", "围观", "公堂", "对质", "质问", "公开指控", "作证", "当面揭穿"),
    "关系决裂": ("背叛", "决裂", "失信", "不再相信", "断绝", "出卖", "反目", "翻脸"),
    "资源危机": ("断粮", "被毁", "烧毁", "抢粮", "扣粮", "绝收", "银子用尽", "告罄", "耗尽"),
}
_MOTIF_CLUSTERS = {
    "证物揭示": (
        ("照片", "相片", "合影", "底片", "全家福", "信封", "手稿", "档案", "借据", "回执", "存根", "字条"),
        ("露出", "揭开", "翻过", "翻到", "摊开", "背面", "背后", "压住", "撕开", "抹掉", "刮开"),
        ("印章", "钢印", "私章", "印记", "签名", "名字", "姓名", "落款", "那行字", "笔迹", "人脸", "那张脸"),
    ),
    "故障营救": (
        ("断裂", "断了", "断开", "脱落", "卡死", "卡住", "失灵", "失效", "失控", "漏气", "断电", "断氧"),
        ("拽住", "拉住", "抱住", "拖出", "托住", "接住", "救生", "救援", "背起", "抢修", "抢救"),
        ("冲出", "逃出", "爬出", "脱险", "跳下", "跳出", "撤离", "逃走", "逃生", "离开", "带走"),
    ),
}
_ABSTRACT_CONTRACT_MARKERS = (
    "下一章", "下章", "具体决定", "必须回应", "留下后果", "推进收束", "完成阶段",
    "局势变化", "制造悬念", "埋下伏笔", "引出冲突",
)
_CONCRETE_HOOK_EVENT = re.compile(
    r"(?:已经|正在|刚(?:刚)?|忽然|猛地|突然|此刻|门外|身后|楼下|远处|夜色里)"
    r"[^。！？!?]{0,32}"
    r"(?:落锁|锁死|封死|砸碎|碎裂|倒下|塌落|断裂|割断|点燃|点着|熄灭|响起|传来|"
    r"逼近|追来|失踪|夺走|撕开|掐住|拽住|拦下|烧着|坠落|翻倒|冲出|闯入|截住)"
    r"[^。！？!?]{0,48}[。！？!?]?$"
)
_CHAPTER_REFERENCE = r"(?:第[零一二三四五六七八九十百千万\d]{1,8}章|前一章|上一章|上章|前章|本章)"
_NARRATIVE_META = re.compile(
    rf"(?:想起|回想起|记得|回忆起|承接|延续)(?:了|在)?{_CHAPTER_REFERENCE}(?:里|中|的|时|发生|提到)"
    rf"|{_CHAPTER_REFERENCE}(?:里|中)(?:曾经|已经|发生过|提到过)"
    r"|(?:以下|下面)是(?:本章|小说)?正文"
    r"|作为(?:一个|一名)?(?:AI|人工智能|语言模型)"
)


def _summary(checks: list[dict[str, Any]], *, stage: str) -> dict[str, int | str]:
    attention = sum(check["status"] in {"attention", "author_review"} for check in checks)
    confirmed = sum(check["status"] in {"included", "evidence_found"} for check in checks)
    if stage == "prompt":
        message = f"生成依据已核对：{confirmed} 项已进入提示词，{attention} 项需要留意。"
    else:
        message = f"候选覆盖已核对：{confirmed} 项找到字面证据，{attention} 项需要作者确认。"
    return {"total": len(checks), "confirmed": confirmed, "attention": attention, "message": message}


def build_prompt_coverage(
    guidance: dict[str, Any],
    *,
    included_content: str,
    task: str,
    outline_nodes: list[str] | None = None,
    outline_source_id: str | None = None,
) -> dict[str, Any]:
    """Report which planning requirements reached the exact prompt package."""
    checks = [dict(check) for check in guidance.get("inputChecks", [])]
    outline_requirements = _outline_dramatic_requirements(
        outline_nodes or [], outline_source_id, include_plain=task == "chapter",
    )
    all_requirements = [*guidance.get("requirements", []), *outline_requirements]
    applicability = "chapter" if task == "chapter" else "reference"
    for requirement in all_requirements:
        raw_expected = [str(value) for value in requirement.get("expected", []) if str(value).strip()]
        included = bool(raw_expected) and all(value in included_content for value in raw_expected)
        source_type = requirement.get("sourceType", "plan")
        expected = [
            value if len(value) <= 240 else
            (value[:120] + "..." + value[-117:] if source_type == "outline" else value[:237] + "...")
            for value in raw_expected
        ]
        checks.append(
            {
                "id": requirement["id"],
                "checkType": "requirement",
                "sourceType": source_type,
                "sourceId": requirement.get("sourceId"),
                **({"outlineOrder": requirement["outlineOrder"]} if "outlineOrder" in requirement else {}),
                "semanticType": requirement.get("semanticType"),
                "sceneOrder": requirement.get("sceneOrder"),
                "label": requirement["label"],
                "status": "included" if included else "attention",
                "severity": "info" if included or applicability == "reference" else "warning",
                "applicability": applicability,
                "message": (
                    "已进入本次生成提示词。"
                    if included
                    else "内容受上下文预算裁剪影响，未完整进入提示词，请缩短规划后重试。"
                ),
                "expected": expected,
                "expectedTruncated": any(len(value) > 240 for value in raw_expected),
                "evidence": expected if included else [],
            }
        )
    checks.extend(_scene_contract_specificity_checks(checks))
    return {
        "stage": "prompt",
        "task": task,
        "blocking": False,
        "status": "needs_attention"
        if any(check["status"] == "attention" and check["severity"] == "warning" for check in checks)
        else "ready",
        "summary": _summary(checks, stage="prompt"),
        "checks": checks,
    }


def _outline_dramatic_requirements(
    outline_nodes: list[str],
    source_id: str | None,
    *,
    include_plain: bool = True,
) -> list[dict[str, Any]]:
    """Keep positional identity even for repeated plain or structured lines."""
    if not source_id:
        return []
    labels: tuple[tuple[str, str, str], ...] = (
        ("开场压力：", "opening_pressure", "开场压力"),
        ("主角策略：", "strategy", "主角策略"),
        ("策略失效：", "turn", "策略失效"),
        ("两难选择：", "choice", "两难选择"),
        ("即时代价：", "cost", "即时代价"),
        ("章末钩子（", "hook", "章末钩子"),
        ("章末钩子：", "hook", "章末钩子"),
        ("章末未决问题：", "unresolved_question", "章末未决问题"),
    )
    requirements: list[dict[str, Any]] = []
    seen: set[str] = set()
    for order, raw_node in enumerate(outline_nodes, 1):
        node = raw_node.strip() if isinstance(raw_node, str) else ""
        if not node:
            continue
        semantic_type, label, value = "event", f"细纲 {order}", node
        for prefix, kind, title in labels:
            if node.startswith(prefix):
                suffix = node[len(prefix):].strip().rstrip("】")
                if prefix.endswith("（"):
                    suffix = re.sub(r"^[^）]+）[：:]?", "", suffix).strip()
                semantic_type, label, value = kind, title, suffix
                break
        if not value or (semantic_type == "event" and not include_plain):
            continue
        # Legacy named contracts keep their original public IDs.
        key = semantic_type if semantic_type != "event" and semantic_type not in seen else f"{semantic_type}.{order}"
        seen.add(semantic_type)
        requirements.append({
            "id": f"outline.{source_id}.{key}",
            "sourceType": "outline",
            "sourceId": source_id,
            "outlineOrder": order,
            "label": label,
            "expected": [value],
            "semanticType": semantic_type,
        })
    return requirements


_ACTION_ALIASES = {
    "归还": "交还", "还给": "交还", "回绝": "拒绝", "答允": "答应",
    "揭露": "揭穿", "摧毁": "毁掉", "烧毁": "烧掉", "救下": "救出",
    "找着": "找到", "逃离": "逃出", "签名": "签字", "同意": "答应",
}
_ACTION_WORD = re.compile("|".join(_ACTION_ALIASES))
_OUTLINE_WORD = re.compile(r"[\u3400-\u9fff]{2,}|[a-z0-9][a-z0-9_-]{1,}")
_DENIAL = re.compile(r"没有|并未|未曾|没能|未能|尚未|拒绝|不肯|不愿|拒不|不会|不曾")
_HYPOTHESIS = re.compile(r"如果|打算|准备|计划|假如|假设|推演|想象|想要")


def _outline_terms(text: str) -> set[str]:
    """Use whole Latin words and overlapping Han pairs, retaining only distinct terms."""
    words = set()
    normalized = _ACTION_WORD.sub(lambda match: _ACTION_ALIASES[match.group()], text.lower())
    for run in _OUTLINE_WORD.findall(normalized):
        if run.isascii():
            words.add(run)
        else:
            words.update(run[i:i + 2] for i in range(len(run) - 1))
    return words - _COMMON_BIGRAMS


def _outline_evidence(checks: list[dict], content: str) -> dict[str, dict]:
    """Index a candidate once. Rank nearby evidence rather than collecting
    unrelated names across an entire chapter. A match is not a semantic verdict.
    """
    nodes = [
        check for check in checks
        if check.get("sourceType") == "outline" and check.get("checkType") == "requirement"
        and check.get("applicability") != "reference"
    ]
    if not nodes:
        return {}
    clauses = {
        node["id"]: [
            (part, terms)
            for value in node.get("expected", [])
            for part in re.split(r"[。！？；!?\n]+|\.{3}", str(value))
            if (terms := _outline_terms(part))
        ]
        for node in nodes
    }
    vocabulary = {word for parts in clauses.values() for _, terms in parts for word in terms}
    excerpts: list[tuple[int, str]] = []
    postings: dict[str, list[int]] = defaultdict(list)
    paragraphs = (line.strip() for line in content.splitlines() if line.strip())
    for number, paragraph in enumerate(paragraphs, 1):
        # An imported draft may have no line breaks. Don't cite its opening
        # sentence for a match thousands of characters later.
        for start in range(0, len(paragraph), 120):
            part = paragraph[start:start + 144]
            for word in _outline_terms(part) & vocabulary:
                if len(postings[word]) <= 64:
                    postings[word].append(len(excerpts))
            excerpts.append((number, part))
            if start + 144 >= len(paragraph):
                break

    results = {}
    for node in nodes:
        parts = clauses[node["id"]]
        found: dict[int, str] = {}
        anchors: list[int] = []
        complete = bool(parts) and not node.get("expectedTruncated")
        for phrase, words in parts:
            # Ignore ubiquitous names and speech patterns as independent proof.
            # A short exchange often spans several adjacent paragraphs. Build
            # clusters only around indexed matches; repeated words count once.
            candidates: dict[int, set[str]] = defaultdict(set)
            for word in words:
                indexes = postings.get(word, ())
                if len(indexes) <= 64:
                    for index in indexes:
                        candidates[index].add(word)
            if not candidates:
                complete = False
                continue
            best_rank = (0, 0, 0, 0)
            for start in candidates:
                matched: set[str] = set()
                length = 0
                for end in range(start, min(start + 4, len(excerpts))):
                    length += len(excerpts[end][1])
                    if length > 144:
                        break
                    if end not in candidates:
                        continue
                    matched.update(candidates[end])
                    rarity = sum(64 // len(postings[word]) for word in matched)
                    rank = (len(matched), rarity, -length, -start)
                    if rank > best_rank:
                        best_rank = rank
                        first, last = start, end
            hits = best_rank[0]
            excerpt = "".join(part for _, part in excerpts[first:last + 1])
            if hits >= 2 or (len(words) == 1 and len(phrase.strip()) <= 4):
                matches = [i for i in range(first, last + 1) if i in candidates]
                anchor = max(matches, key=lambda i: len(candidates[i]))
                anchors.append(excerpts[anchor][0])
                for index in matches:
                    number, part = excerpts[index]
                    found.setdefault(number, part)
            # A shared character's name, intention or denial is insufficient.
            # Short promises need a close match. Long sentences usually span
            # several paragraphs; require a cluster for each separate sentence.
            if (
                hits < 3 or (hits * 2 < len(words) if len(words) <= 9 else hits * 6 < len(words))
                or any(bool(pattern.search(phrase)) != bool(pattern.search(excerpt))
                       for pattern in (_DENIAL, _HYPOTHESIS))
            ):
                complete = False
        level = "supported" if complete else "partial" if found else "not_found"
        message = {
            "supported": "找到与细纲相符的局部措辞。请对照人物、行动和实际结果。",
            "partial": "只有部分字面证据，或行动仍是计划、否定和推演。请核对是否已兑现。",
            "not_found": "未找到明确字面证据。可能换了说法或主动改纲，请核对后决定是否补写。",
        }[level]
        if node.get("expectedTruncated"):
            message = "长节点仅核对首尾节选，请查看完整细纲。" + message
        # Show evidence from separate clauses before filling the remaining
        # slots with more lines of a single exchange.
        numbers = sorted(list(dict.fromkeys([*anchors, *found]))[:3])
        results[node["id"]] = {
            "matchLevel": level,
            "status": "evidence_found" if complete else "author_review",
            "severity": "warning" if level == "not_found" else "info",
            "message": message,
            "paragraphNumbers": numbers,
            "evidence": [f"第 {number} 段 · {found[number]}" for number in numbers],
        }
    return results


def _salient_terms(values: list[str]) -> list[str]:
    terms: list[str] = []
    for value in values:
        for latin in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}", value):
            terms.append(latin.lower())
        for run in re.findall(r"[\u3400-\u9fff]+", value):
            if len(run) <= 4:
                terms.append(run)
            width = 2
            terms.extend(run[index : index + width] for index in range(len(run) - width + 1))
    unique: list[str] = []
    for term in terms:
        if term in _COMMON_BIGRAMS or term in unique:
            continue
        unique.append(term)
        if len(unique) >= 24:
            break
    return unique


def _scene_contract_specificity_checks(
    requirements: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Warn when a scene card describes drama as an abstract writing task."""
    by_scene: dict[str, dict[str, dict[str, Any]]] = {}
    for item in requirements:
        if item.get("checkType") != "requirement" or item.get("semanticType") not in {"turn", "hook"}:
            continue
        source_id = str(item.get("sourceId") or "")
        if source_id:
            by_scene.setdefault(source_id, {})[str(item["semanticType"])] = item

    checks: list[dict[str, Any]] = []
    for source_id, fields in by_scene.items():
        weak_fields: list[str] = []
        evidence: list[str] = []
        for semantic_type, item in fields.items():
            value = " ".join(str(part) for part in item.get("expected", [])).strip()
            abstract = [marker for marker in _ABSTRACT_CONTRACT_MARKERS if marker in value]
            has_action = any(marker in value for marker in _HOOK_ACTION_MARKERS)
            if len(value) < 12 or (abstract and not has_action):
                weak_fields.append("转折" if semantic_type == "turn" else "钩子")
                if abstract:
                    evidence.append(f"{semantic_type}: " + "、".join(abstract[:3]))
                elif value:
                    evidence.append(f"{semantic_type}: 内容过短")
                else:
                    evidence.append(f"{semantic_type}: 未填写")
        if weak_fields:
            order = next((item.get("sceneOrder") for item in fields.values() if item.get("sceneOrder") is not None), None)
            checks.append(
                {
                    "id": f"scene.{source_id}.dramatic_contract",
                    "checkType": "quality",
                    "sourceType": "scene",
                    "sourceId": source_id,
                    "semanticType": "dramatic_contract",
                    "sceneOrder": order,
                    "label": f"场景 {order or '?'} · 戏剧契约具体度",
                    "status": "author_review",
                    "severity": "warning",
                    "applicability": "chapter",
                    "message": (
                        "场景卡的" + "、".join(dict.fromkeys(weak_fields)) +
                        "仍是抽象写作要求；请补成具体人物、动作、阻力和代价，再生成正文。"
                    ),
                    "expected": [],
                    "evidence": evidence,
                }
            )
    return checks


def _narrative_vitality_checks(content: str) -> list[dict[str, Any]]:
    """Surface deterministic symptoms of report-like, low-drama prose.

    This is deliberately a review signal rather than an automatic rejection:
    procedural language can be valid in courtroom or investigation scenes, but
    a dense cluster gives the author a concrete reason to inspect the draft.
    """
    cjk_count = len(re.findall(r"[\u3400-\u9fff]", content or ""))
    if cjk_count < 600:
        return []

    term_counts = {term: content.count(term) for term in _PROCEDURAL_TERMS}
    hits = sum(term_counts.values())
    density = hits * 1000 / max(cjk_count, 1)
    used = [term for term, count in term_counts.items() if count]
    report_like = density >= 18 and len(used) >= 5
    checks: list[dict[str, Any]] = [
        {
            "id": "quality.procedural_density",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "戏剧张力",
            "status": "author_review" if report_like else "evidence_found",
            "severity": "warning" if report_like else "info",
            "message": (
                "候选中过多篇幅用于登记、核验、责任或费用说明，可能读成办事记录；请确认是否有主动对手、"
                "升级压力、不可逆选择和情绪兑现。"
                if report_like
                else "未发现流程词汇明显挤占故事篇幅。"
            ),
            "expected": [],
            "evidence": [
                f"每千字流程词约 {density:.1f} 次",
                *[f"{term}×{term_counts[term]}" for term in used[:8]],
            ],
        }
    ]

    thesis_count = content.count("不等于")
    ending = content[-1600:]
    checklist_ending = bool(_CHECKLIST_ENDING.search(ending)) and any(
        term in ending for term in _PROCEDURAL_TERMS
    )
    summary_ending = thesis_count >= 3 or checklist_ending
    checks.append(
        {
            "id": "quality.report_ending",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "章末钩子",
            "status": "author_review" if summary_ending else "evidence_found",
            "severity": "warning" if summary_ending else "info",
            "message": (
                "章末出现规则复述、待办清单或反复使用“不等于”，可能没有落在人物选择或对手行动上。"
                if summary_ending
                else "未发现明显的报告式章末。"
            ),
            "expected": [],
            "evidence": [
                f"全文“不等于”×{thesis_count}",
                f"章末待办清单：{'是' if checklist_ending else '否'}",
            ],
        }
    )
    return checks


_COUNTDOWN_CLOCK = re.compile(r"(?<!\d)(?<!\d[:：])(?:\d{1,2}[:：])?[0-5]\d[:：][0-5]\d(?!\d|[:：]\d)")
_COUNTDOWN_STAKES = re.compile(
    r"停航|封港|封锁|冻结|吊销|作废|驱逐|断电|断氧|耗尽|归零|坠毁|爆炸|引爆|自毁|"
    r"处决|行刑|失效|清除|销毁|崩塌|关闭|关掉|淹没|撤离|轰炸|开火|发射|撞击|窒息|死亡|拘捕|处刑"
)
_INACTIVE_CLOCK = re.compile(
    r"准备|计划|打算|假如|如果|模拟|演示|演练|回放|录像|录屏|未启动|暂停|取消|停止|解除|"
    r"时间戳|时钟|假设|预览"
)
_DURATION_NUMBER = r"(?:\d{1,3}|[一二三四五六七八九两]?十[一二三四五六七八九]?|[零〇]?[一二三四五六七八九两]|[零〇])"
_DURATION = re.compile(
    rf"(?<![\d百千万零〇一二三四五六七八九十两])(?:(?P<minutes>{_DURATION_NUMBER})分钟?)?"
    rf"(?P<seconds>{_DURATION_NUMBER})秒"
)


def _read_number(value: str) -> int:
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        tens, ones = value.split("十")
        return (digits.index(tens) if tens else 1) * 10 + (digits.index(ones) if ones else 0)
    return digits.index(value[-1])


_PARALLEL_CLOCKS = re.compile(
    r"(?:两|双)[^。！？]{0,8}(?:数字|读数|计时|钟面)[^。！？]{0,8}(?:同时|一起|同步)"
    r"[^。！？]{0,8}(?:往下跳|往下一跳|递减|减少|倒数|减了|跳小)"
)
_SET_DEADLINE = re.compile(rf"(?:只给|给你|给他|给她|限时|还剩|只有)(?:们)?({_DURATION_NUMBER})分钟")


def _spoken_countdown(beat: str) -> str | None:
    """识别中文读秒。并排计时器须有明确的同步递减动作，两个读数本身不能互比。"""
    readings = list(_DURATION.finditer(beat))
    if len(readings) == 1:
        reading = readings[0]
        context = beat[max(0, reading.start() - 120):reading.start()]
        deadline = _SET_DEADLINE.search(context)
        stakes = _COUNTDOWN_STAKES.search(context)
        if (
            deadline and stakes and not _INACTIVE_CLOCK.search(context)
            and re.search(r"倒数|倒计时|计时|按下.{0,8}钟|数字.{0,6}跳", context)
            and not re.search(r"\w", beat[reading.end():])
        ):
            elapsed = 60 * (_read_number(deadline[1]) - _read_number(reading["minutes"] or "0"))
            if elapsed == 60 and 55 <= _read_number(reading["seconds"]) <= 59:
                return f"{stakes.group()}倒计时 {deadline[1]}分钟 → {reading.group()}"
    if len(readings) < 2:
        return None
    left, right = readings[-2:]
    if right.start() - left.end() > 20 or re.search(r"\w", beat[right.end():]):
        return None
    context = beat[max(0, left.start() - 130):left.start()]
    stakes = _COUNTDOWN_STAKES.findall(context)
    if not stakes or _INACTIVE_CLOCK.search(beat[-150:]):
        return None
    values = []
    for match in (left, right):
        seconds = _read_number(match["seconds"])
        if match["minutes"] and seconds > 59:
            return None
        values.append(seconds + 60 * _read_number(match["minutes"] or "0"))
    if min(values) <= 0:
        return None
    if _PARALLEL_CLOCKS.search(context):
        return f"{stakes[-1]}双倒计时 {left.group()} / {right.group()}"
    if not re.search(r"倒计时|倒数|距(?:离)?|还剩|只剩|剩余|限时|剩下", context):
        return None
    if not 0 < values[0] - values[1] <= 5:
        return None
    return f"{stakes[-1]}倒计时 {left.group()} → {right.group()}"


def _running_countdown(ending: str) -> str | None:
    """要求末拍同时有具体后果和递减的读数，普通时钟、回放及静态期限均不作数。"""
    beat = re.sub(r"\s+", "", ending)[-200:]
    clocks = list(_COUNTDOWN_CLOCK.finditer(beat))
    if len(clocks) < 2:
        return _spoken_countdown(beat)
    before, after = clocks[-2:]
    if after.start() - before.end() > 28:
        return None
    if re.search(r"\w", beat[after.end():]):
        return None
    context = beat[max(0, before.start() - 76):before.start()]
    consequences = _COUNTDOWN_STAKES.findall(context)
    if not consequences or _INACTIVE_CLOCK.search(beat[-150:]):
        return None

    def seconds(value: str) -> int:
        parts = [int(part) for part in re.split("[:：]", value)]
        return sum(n * scale for n, scale in zip(reversed(parts), (1, 60, 3600)))

    first, second = before.group(), after.group()
    remaining = seconds(second)
    if _PARALLEL_CLOCKS.search(context) and min(seconds(first), remaining) > 0:
        return f"{consequences[-1]}双倒计时 {first} / {second}"
    if not re.search(r"倒计时|倒数|距(?:离)?|还剩|只剩|剩余|限时|剩下", context):
        return None
    if len(first) != len(second) or not (0 < remaining < seconds(first) <= remaining + 60):
        return None
    return f"{consequences[-1]}倒计时 {first} → {second}"


_DANGER_IN_MOTION = re.compile(
    r"(?:水|浪|潮|沙|雪|泥|火)[^。！？]{0,12}(?:没过|漫过|吞没|淹没)[^。！？]{0,8}(?:头顶|口鼻|脖子|胸口|头脸)"
    r"|(?:桥|墙|地面|走廊|脚下|楼板|甲板|头顶|山体)[^。！？]{0,20}(?:裂开|崩塌|垮塌|塌陷|砸下|坍塌|断开)"
    r"|(?:连人带|猛地|忽然|突然|失控|悬崖|窗口|桥下|急流)[^。！？]{0,28}(?:拽|甩|拖|卷|抛|扯)了?(?:出去|下去|入|进|下了)"
    r"|(?:越滑越快|失控|刹不住|来不及刹|再也收不回|收不住)[^。！？]{0,32}(?:冲|撞|栽|钻|扎|滑)进"
)
_DOCUMENT = re.compile(r"印章|私印|私章|印记|钢印|笔迹|签字|签名|署名|落款|照片|底片|相片|合影|记录|名册|字迹|铅笔字|证词|证物|密信|档案")
_RESOLVED = re.compile(r"虚惊一场|有惊无险|解除(?:了)?警报|危险(?:已|已经)?解除|平安无事|安然无恙|误会(?:已|已经)?解开|原来只是|一切恢复正常")


def _ending_development(context: str, beat: str, last: str) -> tuple[str, str]:
    """Look for a change of information, allegiance or options in the final beat.

    A clue in an earlier scene is not enough. For each type pair an object or
    constraint with what changes now. Return only fixed labels for reuse.
    """
    if re.search(r"(?:另一个|第二个|两道|两个|两处|两边|另一头|另一端)", context) and (
        re.search(r"(?:同一个|相同的|同样的)(?:名字|姓名|身份|代号|编号)", beat)
        or re.search(r"另一个([\u3400-\u9fff]{2,5})也(?:答|回|应|开口).{0,35}\1", beat)
        or re.search(r"(?:我是|我叫)([\u3400-\u9fff]{2,5})[。！”，].{0,64}(?:我是|我叫)\1", context)
    ):
        return "身份偏差", "不同来源指向同一身份"
    if re.search(
        r"(?:死去|去世|已故|阵亡|下葬|注销)[^。！？]{0,24}(?:本人|亲自|回话|接起|接通|答应|活生生|发来|开口)"
        r"|(?:电话|耳机|电台|门外|听筒|对讲机)[^。！？]{0,24}(?:死去|去世|已故|阵亡|下葬)[^。！？]{0,12}(?:嗓音|声音)", beat,
    ):
        return "身份偏差", "既有身份记录与眼前回应冲突"
    if _DOCUMENT.search(context):
        if re.search(r"陌生(?:的)?(?:印章|私印|笔迹|签名|印记)|假印|缺页|被篡改", beat) and re.search(
            r"谁|来历|哪儿|何处|哪里|为何|为什么", last,
        ):
            return "证据缺口", "异常证物留下具体的来源疑问"
        if re.search(r"(?:被|叫|让|已经|只剩|只留|空出).{0,28}(?:夺走|撕走|刮掉|抹去|剪去|销毁|拿走|缺口|空白|白槽|空洞|收进)", beat):
            return "证据缺口", "证物被移走或留下缺口"
        owner = re.search(r"亲笔|自己写的|本人签|同一枚|同一只|原主|竟是|竟然是|居然是|分明是", beat)
        link = re.search(r"当年|年前|多年前|过去|早已|今早|刚才|分钟前|背面|露出|重叠|失踪|假印|亲手销毁", context)
        if owner and link:
            return "突然揭示", "证物的来历或时间出现新线索"
    if re.search(r"要么.{1,42}要么|往上.{1,42}往下|往下.{1,42}往上|只能(?:选|救|保)一", beat) and re.search(
        r"失去|放弃|得罪|只好|就得|也得|断|死|被抓|舍弃|毁|赔|牺牲|丢掉", beat,
    ):
        return "两难选择", "两种选项均牵涉损失"
    if re.search(r"(?:撤回|撤掉|撕毁|取消|断绝|解除|断了|作废).{0,8}(?:援助|担保|保护|婚约|盟约|关系|契约|合作|同盟|支援)", last):
        return "关系威胁", "担保、同盟或亲密关系被撤销"
    if re.search(r"调令|密令|军令|口供|遗嘱|名单|密电|坐标|暗号|密码|证词", last) and re.search(
        r"(?:当众|原样|一字不漏|一字不落|从头到尾|照着原文|不许漏).{0,18}(?:念|读|交出|公布|说出)", beat,
    ):
        return "对手新行动", "对方要求完整披露敏感信息"
    if _DANGER_IN_MOTION.search(last):
        return "未完成动作", "未解除的现场险情"
    return "", ""


def _ending_hook_evidence(text: str) -> dict[str, Any]:
    """Measure whether the final beat is an actionable story debt.

    A final question is not enough: a character can recognize somebody and ask
    "how could they be here?" without creating any pressure for the next
    chapter. Keep this lexical and explainable, but require either an external
    pressure/decision or a concrete contradiction before calling it strong.
    """
    tail = text[-1200:]
    # Closing quotation marks are not a new sentence. Use the same boundaries
    # for a multiline draft and the compact form used for fingerprints.
    ending = re.sub(r"\s+", "", tail)[-420:].rstrip("”’」』\"")
    ending_sentences = [item for item in re.findall(r"[^。！？!?]+[。！？!?]?", ending) if item.strip("”’」』\"")]
    final_sentence = ending_sentences[-1] if ending_sentences else ending
    final_beat = "".join(ending_sentences[-2:])[-240:] if ending_sentences else ending[-240:]
    context = "".join(ending_sentences[-5:])[-180:]
    unresolved = [marker for marker in _HOOK_MARKERS if marker in final_beat]
    actions = [marker for marker in _HOOK_ACTION_MARKERS if marker in final_beat]
    pressure = [marker for marker in _HOOK_PRESSURE_MARKERS if marker in final_sentence]
    weak_recognition = bool(_RECOGNITION_ONLY_HOOK.search(ending)) or bool(
        re.search(
            r"(?:认出|认出了|看清|想起)[^！？?]{0,80}(?:是[^。！？!?]{0,24}[。！？!?])?"
            r"(?:他|她|这人|那人)?[^。！？!?]{0,18}(?:怎么会在|为何在|为什么在)[^。！？!?]{0,18}[？?]$",
            ending,
            flags=re.S,
        )
    )
    abstract_ending = bool(_ABSTRACT_ENDING.search(final_beat))
    concrete_contradiction = bool(
        re.search(
            r"(?:陌生(?:私)?印|假印|缺页|血迹|尸体|被篡改|名字被抹|内容被撕)",
            final_beat,
        )
    )
    question = bool(re.search(r"[？?]", final_sentence)) or bool(
        re.search(r"(?:谁会|为何|为什么|怎么(?:办|做)|是否|还没|尚未|来不及|必须在|哪里|哪儿|何处|去哪)", final_sentence)
    )
    # Distinguish an action already in motion from a plan.  This is the key
    # failure mode in otherwise polished chapters: "跟上去看看" describes an
    # intention, while "马车已经转向" creates an immediate story debt.
    final_actions = [marker for marker in _HOOK_ACTION_MARKERS if marker in final_sentence]
    intent_in_final = any(marker in final_sentence for marker in _HOOK_INTENT_MARKERS)
    intent_before_action = bool(
        re.search(
            r"(?:准备|打算|想要|将要|计划|想看看|再去)[^。！？!?]{0,24}"
            r"(?:跟上|追踪|转移|运往|追上|截住|盯梢|打开|闯入)",
            final_sentence,
        )
    )
    concrete_event = bool(_CONCRETE_HOOK_EVENT.search(final_sentence))
    started_action = bool(actions) and (
        (
            bool(final_actions)
            and any(marker in final_sentence for marker in ("已经", "正在", "刚", "冲", "跟上", "追", "转移", "运往", "截住"))
        )
        or any(marker in final_sentence for marker in _HOOK_PRESSURE_MARKERS)
        # A preceding sentence may launch the action, but the last sentence
        # must then carry the unresolved pressure and cannot be plan-only.
        or (not intent_in_final and any(marker in final_beat for marker in ("已经", "正在", "刚", "冲", "跟上", "追", "转移", "运往", "截住")))
        or concrete_event
    )
    plan_only = intent_before_action or (
        intent_in_final
        and not final_actions
        and not any(marker in final_sentence for marker in _HOOK_PRESSURE_MARKERS)
    )
    if intent_before_action and not any(marker in final_sentence for marker in _HOOK_PRESSURE_MARKERS):
        started_action = False
    countdown = _running_countdown(ending)
    kind, detail = _ending_development(context, final_beat, final_sentence)
    inactive = bool(_RESOLVED.search(final_sentence) or re.search(
        r"(?:准备|打算|假如|假设|想象|如果|并未|没有|未曾|尚未|并不|未能)[^，。！？]{0,32}"
        r"(?:撤回|撤掉|取消|断绝|撕毁|当众|公开|接通|答应|裂开|拖进|拽出|坍塌|没过|销毁|拿走|刮掉|冲进|扣下|围住|拔刀)",
        final_sentence,
    ))
    if countdown:
        started_action = concrete_event = True
        plan_only = False
        actions.insert(0, "倒计时递减")
        pressure.insert(0, countdown)
        unresolved.insert(0, "时限逼近")
    elif kind:
        unresolved.insert(0, detail)
        if kind in {"未完成动作", "关系威胁", "对手新行动"}:
            started_action = concrete_event = True
            actions.insert(0, detail)
        if kind in {"身份偏差", "证据缺口", "突然揭示"}:
            concrete_contradiction = True
    actionable_question = question and bool(re.search(
        r"谁|何处|哪里|哪儿|去哪|为什么|为何|能否|来不及|怎么办|怎么做|必须在|去向|谁的", final_sentence,
    ))
    strong = (
        (bool(kind) or (started_action and (bool(pressure) or concrete_contradiction or actionable_question)))
        and not plan_only
        and not inactive
        and not weak_recognition
        and not abstract_ending
    )
    return {
        "unresolved": unresolved,
        "actions": actions,
        "pressure": pressure,
        "question": question,
        "weakRecognition": weak_recognition,
        "abstractEnding": abstract_ending,
        "concreteContradiction": concrete_contradiction,
        "startedAction": started_action,
        "concreteEvent": concrete_event,
        "runningCountdown": countdown,
        "development": kind if strong else "",
        "excerpt": final_beat[-120:],
        "planOnly": plan_only,
        "strong": strong,
    }


_DIALOGUE = re.compile(r'“[^“”\n]{1,512}”|「[^「」\n]{1,512}」|"[^"\n]{1,512}"')
_ADDRESS = re.compile(r"您|阁下|殿下|大人|陛下|长官|师父|师傅|老师|老板|公子|小姐")


def _dialogue_repetition(text: str) -> list[str]:
    """Flag concentration within quoted speech only. No speaker attribution is inferred."""
    lines = [match.group()[1:-1].strip() for match in _DIALOGUE.finditer(text)]
    letters = sum(len(line) for line in lines)
    if len(lines) < 16 or letters < 220:
        return []
    counts: Counter[str] = Counter()
    openers: Counter[str] = Counter()
    for line in lines:
        counts.update(sorted(set(_ADDRESS.findall(line))))
        if len(line) >= 6 and re.fullmatch(r"[\u3400-\u9fff]{3}", line[:3]):
            openers[line[:3]] += 1
    evidence = []
    for word, n in counts.most_common(1):
        if n >= 12 and n * 10 >= 3 * len(lines):
            uses = sum(line.count(word) for line in lines)
            if uses * 1000 >= 18 * letters:
                evidence.append(f"称谓“{word}”共 {uses} 次，涉及 {n}/{len(lines)} 段对白")
    for phrase, n in openers.most_common(1):
        if n >= 8 and n * 4 >= len(lines):
            evidence.append(f"有 {n}/{len(lines)} 段对白以“{phrase}”开头")
    return evidence


def _clustered_motifs(visible: str) -> list[tuple[str, int, list[str]]]:
    result = []
    # A photo, an imprint and an action in unrelated scenes do not form a
    # discovery. Use bounded overlapping windows, never a chapter-wide union.
    for name, groups in _MOTIF_CLUSTERS.items():
        if not all(any(word in visible for word in group) for group in groups):
            continue
        for start in range(0, len(visible), 120):
            window = visible[start:start + 240]
            hits = [next((word for word in group if word in window), "") for group in groups]
            if all(hits):
                result.append((name, len(hits) * 2, hits))
                break
    return result


_OPENING_DANGER = re.compile(
    r"(?<![没未不])(?:开了炮|遭到炮击|炸开了|(?:砸|塌|压|合|咬)了?下来|撞了上来|扑了上来|中了一枪|倒在血泊|"
    r"被[^。！？]{0,12}(?:压住|扼住|击中|拖走|卷走)|(?:勒住|套住|扣住|卡住|夹住|揪住)[^。！？]{0,12}(?:手|脚|腿|脖|颈|领|喉)|"
    r"一脚踹|眼前一黑|一头撞|断成两截|刀尖[^。！？]{0,6}抵|猛地[^。！？]{0,8}(?:一沉|一翻|一歪|一滑)|"
    r"迎面(?:飞|砸|撞)|(?:贴着|擦过)[^。！？]{0,6}(?:头顶|耳边|后脑勺))"
)
_INTERRUPTION = re.compile(
    r"(?:刚(?!才)|正要|正打算|还没|话音刚落)[^。！？]{1,28}[，。]"
    r"[^。！？]{0,25}(?:就(?:拦|被|塌|合|叫|套|扑|勒|响)|猛地|忽然|突然|一声|迎面|咔嚓|轰然|砰)"
)


def _opening_type(visible: str) -> str:
    first = visible[:100]
    if _INTERRUPTION.search(first):
        return "动作被打断"
    if _OPENING_DANGER.search(first) or _DANGER_IN_MOTION.search(first):
        return "险情突发"
    return ""


def extract_dramatic_fingerprint(text: str) -> dict[str, Any]:
    """Extract bounded structure signals from accepted prose.

    Imported and older chapters often have no scene-card contract. Looking at
    their prose prevents a rotating catalog label from hiding that several
    chapters replay the same access, verification, or capture scene.
    """
    visible = re.sub(r"\s+", "", text or "")
    scored = _clustered_motifs(visible)
    for name, markers in _DRAMATIC_MOTIFS.items():
        hits = [marker for marker in markers if marker in visible]
        if len(hits) < 2:
            continue
        score = sum(min(3, visible.count(marker)) for marker in hits)
        scored.append((name, score, hits[:6]))
    scored.sort(key=lambda item: (-item[1], item[0]))
    hook = _ending_hook_evidence(visible)
    if hook["abstractEnding"]:
        hook_type = "抽象总结"
    elif hook["weakRecognition"]:
        hook_type = "识人问句"
    elif hook["strong"] and any(
        marker in visible[-240:]
        for marker in ("追骑", "追兵", "截住", "交出保村", "保护公函")
    ):
        hook_type = "关系威胁"
    elif hook["runningCountdown"] or (hook["strong"] and any(
        marker in visible[-240:] for marker in ("倒计时", "期限", "一刻钟", "香灭", "之前", "之内")
    )):
        hook_type = "倒计时"
    elif hook["development"]:
        hook_type = hook["development"]
    elif hook["strong"] and hook["concreteContradiction"]:
        hook_type = "证据或身份矛盾"
    elif hook["strong"]:
        hook_type = "已启动威胁"
    elif hook["question"]:
        hook_type = "单独问句"
    else:
        hook_type = "无有效钩子"
    return {
        "dominantMotif": scored[0][0] if scored else "",
        "motifs": [name for name, _, _ in scored[:3]],
        "motifEvidence": [
            {"motif": name, "score": score, "markers": hits}
            for name, score, hits in scored[:3]
        ],
        "hookType": hook_type,
        "openingType": _opening_type(visible),
        "dialogueRepetition": bool(_dialogue_repetition(text or "")),
    }


def _recent_chapter_similarity_checks(
    text: str,
    prompt_coverage: dict[str, Any],
) -> list[dict[str, Any]]:
    recent = prompt_coverage.get("recentDramaticPatterns")
    if prompt_coverage.get("task") != "chapter" or not isinstance(recent, list) or not recent:
        return []
    current = extract_dramatic_fingerprint(text)
    comparable = [
        item
        for item in recent
        if isinstance(item, dict) and isinstance(item.get("bodyFingerprint"), dict)
    ]
    if not comparable:
        return []
    checks: list[dict[str, Any]] = []
    opening = current.get("openingType")
    nearby = [
        item for item in comparable[-5:] if item["bodyFingerprint"].get("openingType") == opening
    ]
    if opening and len(nearby) >= 2:
        checks.append({
            "id": "quality.recent_opening_repetition",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "开场方式重复",
            "status": "author_review",
            "severity": "info",
            "message": "近期多章用同一方式起笔。可从上次冲突留下的决定、误解或损失切入，避免每章重开险情。",
            "expected": [],
            "evidence": [
                f"开场方式：{opening}",
                "近期同类：" + "、".join(f"第{item.get('chapterIndex')}章" for item in nearby),
                "本章开头：" + text.strip()[:100],
            ],
        })
    dominant = str(current.get("dominantMotif") or "")
    current_motifs = set(current.get("motifs") or [])
    repeated = [
        item
        for item in comparable
        if item["bodyFingerprint"].get("dominantMotif") == dominant
    ]
    previous = comparable[-1]
    previous_motifs = set(previous["bodyFingerprint"].get("motifs") or [])
    adjacent_overlap = len(current_motifs & previous_motifs)
    same_adjacent_engine = bool(dominant) and previous["bodyFingerprint"].get("dominantMotif") == dominant
    if dominant and (
        len(repeated) >= 2 or (same_adjacent_engine and (adjacent_overlap >= 2 or dominant in _MOTIF_CLUSTERS))
    ):
        chapter_labels = [
            f"第{item.get('chapterIndex')}章《{item.get('chapterTitle', '')}》"
            for item in repeated[-3:]
        ]
        checks.append(
            {
                "id": "quality.recent_chapter_repetition",
                "checkType": "quality",
                "sourceType": "quality",
                "sourceId": None,
                "label": "近期章节结构重复",
                "status": "author_review",
                "severity": "warning",
                "message": "近期正文多次出现相似的行动组合，请核对此处有无新的因果或人物选择。承接上章时可保留必要的重复。",
                "expected": [],
                "evidence": [
                    f"本章主要机制：{dominant}",
                    "本章线索：" + "、".join(current["motifEvidence"][0]["markers"]),
                    "近期同类：" + "、".join(chapter_labels),
                ],
            }
        )

    # A rotating outline label can hide that the prose repeatedly lands on the
    # same kind of story debt. Use the accepted body fingerprint as the source
    # of truth and make adjacent reuse reviewable even when the surrounding
    # scene motif changed.
    weak_hook_types = {"", "无有效钩子", "单独问句", "识人问句", "抽象总结"}
    current_hook = str(current.get("hookType") or "")
    if current_hook not in weak_hook_types and prompt_coverage.get("chapterMode") not in ("aftermath", "finale"):
        same_hook = [
            item
            for item in comparable
            if str(item["bodyFingerprint"].get("hookType") or "") == current_hook
        ]
        previous_hook = str(previous["bodyFingerprint"].get("hookType") or "")
        if previous_hook == current_hook or len(same_hook) >= 2:
            hook_labels = [
                f"第{item.get('chapterIndex')}章《{item.get('chapterTitle', '')}》"
                for item in same_hook[-3:]
            ]
            checks.append(
                {
                    "id": "quality.recent_hook_repetition",
                    "checkType": "quality",
                    "sourceType": "quality",
                    "sourceId": None,
                    "label": "近期章尾钩子重复",
                    "status": "author_review",
                    "severity": "warning",
                    "message": "候选稿与近期正文形成了同一种章尾追读债；请改换由不同人物选择、对手行动或损失触发的钩子。",
                    "expected": [],
                    "evidence": [
                        f"本章实际钩子：{current_hook}",
                        "近期同类：" + "、".join(hook_labels),
                    ],
                }
            )
    return checks


def _choice_with_consequence(visible: str) -> tuple[str, str, str]:
    """Find one bounded action/consequence pair. Do not combine distant hits."""
    sentences = [part.strip("“”’‘「」") for part in re.split(r"[。！？!?；]", visible) if part.strip("“”’‘「」")]
    fallback = ""
    for i, sentence in enumerate(sentences):
        for action in _CHOICE.finditer(sentence):
            before = sentence[max(0, action.start() - 12):action.start()].rsplit("，", 1)[-1]
            if _UNREALIZED.search(before):
                continue
            fallback = action.group()
            rest = sentence[action.end():action.end() + 100]
            next_part = sentences[i + 1][:80] if i + 1 < len(sentences) else ""
            if next_part and len(sentence) - action.end() < 80:
                rest += "。" + next_part
            match = _LOSS.search(rest[:120])
            if not match or _UNREALIZED.search(rest[max(0, match.start() - 16):match.start()]):
                continue
            prefix = rest[:match.start()]
            if "。" in prefix:
                following = prefix.split("。", 1)[1]
                connected = re.search(r"因此|就此|从此|随之|同时|当场|这下|这让|这一|为此|作为交换", following)
                same_actor = before[:1] in {"她", "他", "我"} and following.startswith(before[0])
                if not connected and not same_actor and not match.group().startswith(("代价", "再也", "最后一", "唯一的")):
                    continue
            excerpt = sentence[max(0, action.start() - 14):action.end()] + rest[:match.end() + 16]
            return action.group(), match.group(), excerpt
    return fallback, "", ""


def _structural_quality_checks(text: str, *, is_chapter: bool, choice_planned: bool) -> list[dict[str, Any]]:
    """Check the minimum dramatic beats that lexical coverage cannot prove."""
    if not is_chapter or len(text) < 300:
        return []
    visible = re.sub(r"\s+", "", text)
    opening = visible[:300]
    danger = _OPENING_DANGER.search(opening) or _DANGER_IN_MOTION.search(opening)
    opening_pressure = bool(danger or _INTERRUPTION.search(opening)) or any(
        marker in opening for marker in (*_HOOK_PRESSURE_MARKERS, *_TURN_MARKERS)
    )
    decision, cost, excerpt = _choice_with_consequence(visible)
    loop_hits = [marker for marker in _EXPOSITION_LOOP_MARKERS if visible.count(marker) >= 2]
    checks = [
        {
            "id": "quality.opening_pressure",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "开场压力",
            "status": "evidence_found" if opening_pressure else "author_review",
            "severity": "info" if opening_pressure else "warning",
            "message": (
                "前300字出现了行动或压力信号。"
                if opening_pressure
                else "前300字缺少可见压力或行动，开场可能在复述背景。"
            ),
            "expected": [],
            "evidence": ["开场压力：" + ("是" if opening_pressure else "否")]
            + (["危险动作：" + danger.group()] if danger else []),
        },
        {
            "id": "quality.irreversible_choice",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "不可逆选择",
            "status": "evidence_found" if decision and cost else "author_review",
            "severity": "warning" if choice_planned and not cost else "info",
            "message": (
                "相邻语句中找到行动和可能的代价，请核对因果。"
                if decision and cost
                else "请核对人物做了什么决定，又实际失去了什么。若本章重在关系或信息变化，无需硬加损失。"
            ),
            "expected": [],
            "evidence": [
                "选择信号：" + (decision or "未找到"),
                "代价信号：" + (cost or "未找到"),
                *([f"相邻原文：{excerpt}"] if excerpt else []),
            ],
        },
    ]
    if len(loop_hits) >= 3:
        checks.append(
            {
                "id": "quality.exposition_loop",
                "checkType": "quality",
                "sourceType": "quality",
                "sourceId": None,
                "label": "解释循环",
                "status": "author_review",
                "severity": "warning",
                "message": "多组拒绝、解释和追问反复出现，可能把一次冲突拆成了几轮同质化说明；请确认每轮是否改变了条件。",
                "expected": [],
                "evidence": [f"{marker}×{visible.count(marker)}" for marker in loop_hits],
            }
        )
    return checks


def _dramatic_contract_checks(content: str, prompt_coverage: dict[str, Any]) -> list[dict[str, Any]]:
    """Surface weak turn/hook evidence without pretending to judge semantics.

    A model can repeat a scene-card sentence verbatim while keeping the story's
    state unchanged. These checks therefore inspect *where* evidence appears:
    a turn should have a late transition plus an action/choice, and a hook should
    leave a concrete unresolved pressure in the final part of the draft. They
    remain author-review warnings, never automatic acceptance decisions.
    """
    text = content or ""
    if len(text) < 300:
        return []
    if prompt_coverage.get("task") not in (None, "chapter"):
        return []
    if prompt_coverage.get("chapterMode") in ("aftermath", "finale"):
        # A quiet consequence or a final resolution need not launch another crisis.
        # Keep the author's explicit requirements and the prose checks in the report.
        return []
    checks: list[dict[str, Any]] = []
    requirements = [
        item for item in prompt_coverage.get("checks", [])
        if isinstance(item, dict) and item.get("checkType") == "requirement"
    ]
    turn_requirements = [item for item in requirements if item.get("semanticType") == "turn"]
    hook_requirements = [item for item in requirements if item.get("semanticType") == "hook"]

    if turn_requirements:
        midpoint = max(1, len(text) // 2)
        late = text[midpoint:]
        transitions = [marker for marker in _TURN_MARKERS if marker in late]
        actions = [marker for marker in _HOOK_ACTION_MARKERS if marker in late]
        checks.append(
            {
                "id": "quality.turning_point",
                "checkType": "quality",
                "sourceType": "scene",
                "sourceId": turn_requirements[0].get("sourceId"),
                "label": "中段转折落地",
                "status": "evidence_found" if transitions and actions else "author_review",
                "severity": "info" if transitions and actions else "warning",
                "message": (
                    "后半段同时出现了状态转向和行动证据；仍需确认原策略是否真的失效。"
                    if transitions and actions
                    else "后半段缺少成对的状态转向与行动证据；转折可能只是新增信息或旁白宣告。"
                ),
                "expected": [],
                "evidence": [
                    "转向词：" + "、".join(transitions[:6]) if transitions else "未找到明显转向词",
                    "行动词：" + "、".join(actions[:6]) if actions else "未找到明显选择/后果行动",
                ],
            }
        )

    if hook_requirements or prompt_coverage.get("task") == "chapter" or (
        "task" not in prompt_coverage
        and any(item.get("applicability") in {None, "chapter"} for item in requirements)
    ):
        evidence = _ending_hook_evidence(text)
        strong = evidence["strong"]
        detail = evidence["development"]
        actions = evidence["actions"]
        unresolved = evidence["unresolved"]
        checks.append({
            "id": "quality.chapter_hook" if hook_requirements else "quality.chapter_hook_presence",
            "checkType": "quality",
            "sourceType": "scene" if hook_requirements else "quality",
            "sourceId": hook_requirements[-1].get("sourceId") if hook_requirements else None,
            "label": "章尾具体追读问题" if hook_requirements else "章尾钩子存在性",
            "status": "evidence_found" if strong else "author_review",
            "severity": "info" if strong else "warning",
            "message": (
                "章尾有具体悬念信号，请确认它改变了谁的处境，结果是否仍然未决。"
                if strong else
                "未识别出明确的章尾悬念，请核对具体动作、新发现、关系变化或尚未化解的两难。"
            ),
            "expected": [],
            "evidence": [
                *([f"悬念类型：{detail}"] if detail else []),
                "章尾原文：" + evidence["excerpt"],
                "未决问题：" + ("是" if evidence["question"] else "否"),
                "未决信号：" + "、".join(unresolved[:8]) if unresolved else "未找到未决信号",
                "动作信号：" + "、".join(actions[:8]) if actions else "未找到章尾动作信号",
                "外部压力：" + "、".join(evidence["pressure"][:8]) if evidence["pressure"] else "未找到",
                "识人问句：" + ("是" if evidence["weakRecognition"] else "否"),
                "总结式收尾：" + ("是" if evidence["abstractEnding"] else "否"),
                "具体矛盾证据：" + ("是" if evidence["concreteContradiction"] else "否"),
                "动作已启动：" + ("是" if evidence["startedAction"] else "否"),
                "仅计划表达：" + ("是" if evidence["planOnly"] else "否"),
            ],
        })
    checks.extend(
        _structural_quality_checks(
            text,
            is_chapter=prompt_coverage.get("task") == "chapter",
            choice_planned=any(item.get("semanticType") in {"choice", "cost"} for item in requirements),
        )
    )
    return checks


def assess_draft_coverage(prompt_coverage: dict[str, Any] | None, content: str) -> dict[str, Any] | None:
    """Turn a stored prompt report into a conservative draft-review report."""
    if not prompt_coverage:
        return None
    normalized_content = (content or "").lower()
    checks: list[dict[str, Any]] = []
    outline = _outline_evidence(prompt_coverage.get("checks", []), content or "")
    for original in prompt_coverage.get("checks", []):
        if original.get("checkType") != "requirement":
            checks.append(dict(original))
            continue

        check = dict(original)
        if check.get("sourceType") == "outline" and check["id"] in outline:
            check.update(outline[check["id"]])
            checks.append(check)
            continue
        expected = [str(value) for value in check.get("expected", []) if str(value).strip()]
        terms = _salient_terms(expected)
        matches = [term for term in terms if term.lower() in normalized_content]
        is_reference = check.get("applicability") == "reference"
        # Two separate terms reduce false positives from common two-character words.
        evidence_found = len(matches) >= 2 or (len(matches) == 1 and len(matches[0]) >= 4)
        if evidence_found:
            check.update(
                status="evidence_found",
                severity="info",
                message="候选中找到相关字面证据；仍建议结合上下文确认语义是否真正兑现。",
                evidence=matches[:8],
            )
        else:
            check.update(
                status="author_review",
                severity="info" if check.get("sourceType") == "positioning" or is_reference else "warning",
                message=(
                    "行内任务不要求覆盖整章规划，此项仅作为一致性参考。"
                    if is_reference
                    else "未找到足够字面证据；可能使用了同义改写，请作者确认后再采纳。"
                ),
                evidence=[],
            )
        checks.append(check)

    meta_matches = list(_NARRATIVE_META.finditer(content or ""))
    if meta_matches:
        checks.append({
            "id": "quality.narrative_meta",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "叙述穿帮与生成说明",
            "status": "author_review",
            "severity": "warning",
            "message": "疑似把章节编号或生成说明写进了故事。请改为故事内的事件锚点；若是人物讨论书籍或有意打破第四面墙，请结合语境确认。",
            "expected": [],
            "evidence": [content[max(0, match.start() - 16):match.end() + 40] for match in meta_matches[:3]],
        })
    checks.extend(_narrative_vitality_checks(content))
    if prompt_coverage.get("task") == "chapter" and (dialogue := _dialogue_repetition(content or "")):
        checks.append({
            "id": "quality.dialogue_repetition",
            "checkType": "quality",
            "sourceType": "quality",
            "sourceId": None,
            "label": "对白称谓与起句",
            "status": "author_review",
            "severity": "info",
            "message": "请核对不同人物是否共用一种称呼和开场白。可按身份、亲疏和当下目的调整，有意的口头禅可保留。",
            "expected": [],
            "evidence": dialogue,
        })
    checks.extend(_dramatic_contract_checks(content, prompt_coverage))
    checks.extend(_recent_chapter_similarity_checks(content, prompt_coverage))
    if prompt_coverage.get("continuityReference"):
        # Legacy/offline reports need no ORM imports. New candidates are
        # checked against the exact handoff snapshot used for this prompt.
        from services.continuity_handoff import continuity_checks

        checks.extend(continuity_checks(prompt_coverage.get("continuityReference"), content or ""))
    return {
        "stage": "draft",
        "blocking": False,
        "status": "needs_attention"
        if any(check["status"] in {"attention", "author_review"} and check["severity"] == "warning" for check in checks)
        else "ready",
        "summary": _summary(checks, stage="draft"),
        "checks": checks,
        "method": "lexical_evidence_v2_dramatic_contract",
        "disclaimer": "字面证据只能辅助复核，不能替代作者对情节兑现和语义一致性的判断。",
    }
