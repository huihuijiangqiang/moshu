import json

import httpx
import pytest
from sqlalchemy import select

from api.projects import _initial_entry_name, get_wizard_planner
from db.models_codex import CodexEntry
from db.models_core import Chapter
from db.models_usage import UsageLog
from main import app
from services.provider_usage import provider_usage_event
from services.wizard_planning import (
    WizardPlanner,
    WizardPlanningError,
    WizardStoryPlan,
)

PLAN = {
    "title": "禾下新朝",
    "protagonist": "沈青禾，农学研究员，想让全村熬过荒年，却不愿信任任何合作者。",
    "coreHook": "随身种植实验室；每次调用都会消耗她在现代的一段记忆。",
    "synopsis": "沈青禾穿越荒年，从改良土壤开始组织村民自救，并逐步触碰旧有粮权。",
    "firstPayoff": "她用残种救活第一畦麦苗，却因此暴露了粮种来源。",
    "longTermArc": "从守住一亩薄田走向重建村庄粮权与互助秩序。",
    "volumes": [
        {"title": "第一卷 · 荒年落脚", "summary": "活下来并建立第一支互助队。"},
        {"title": "第二卷 · 水渠新约", "summary": "围绕水权建立新的村庄秩序。"},
    ],
    "chapters": [
        {"title": "第 1 章 · 醒在荒田", "outline": ["确认荒年处境", "用残种完成第一次试种", "招来里正质疑"]},
        {"title": "第 2 章 · 一碗种粮", "outline": ["保护最后的种粮", "说服寡妇结盟", "发现粮仓账目异常"]},
        {"title": "第 3 章 · 夜开旧仓", "outline": ["追查失粮", "与宗族管事交锋", "在旧仓发现现代包装袋"]},
    ],
}


class FakePlanner:
    def __init__(self):
        self.calls = []
        self.usage_events = [
            provider_usage_event(
                model="planner-model",
                usage={"prompt_tokens": 120, "completion_tokens": 240},
                prompt_text="prompt",
                completion_text="completion",
            )
        ]

    async def plan(self, **kwargs):
        self.calls.append(kwargs)
        return WizardStoryPlan.model_validate(PLAN)


async def test_wizard_planner_parses_strict_plan_and_tracks_usage():
    requests = []
    response = {
        "choices": [{"message": {"content": f"```json\n{json.dumps(PLAN, ensure_ascii=False)}\n```"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    }

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=response)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        planner = WizardPlanner(client)
        result = await planner.plan(
            inspiration="她带着种子穿越到荒年。",
            audience="女频",
            genre="穿越种田",
            tags=["经营"],
            template="群像经营",
        )

    assert result.title == "禾下新朝"
    assert len(result.chapters) == 3
    assert planner.usage_events[0]["prompt_tokens"] == 100
    assert requests[0]["stream"] is True
    assert requests[0]["stream_options"] == {"include_usage": True}


async def test_wizard_planner_rejects_incomplete_model_output():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    )
    async with httpx.AsyncClient(transport=transport) as client:
        try:
            await WizardPlanner(client).plan(
                inspiration="足够长的一句话灵感",
                audience="通用",
                genre="悬疑",
                tags=[],
                template="谜团追索",
            )
        except WizardPlanningError:
            pass
        else:
            raise AssertionError("incomplete model response was accepted")


@pytest.mark.parametrize("valid", [True, False])
async def test_optional_storyboard_does_not_invalidate_plan_or_bypass_required_fields(valid):
    generated = {**PLAN, "pilotStoryboard": {"scenes": ["extra content"]}}
    if not valid:
        del generated["chapters"]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(generated, ensure_ascii=False)}}],
    }))
    async with httpx.AsyncClient(transport=transport) as client:
        result = WizardPlanner(client).plan(inspiration="女主驾驶机甲救援并改编分镜", audience="女频",
                                           genre="科幻", tags=[], template="机甲成长")
        if valid:
            plan = await result
            assert len(plan.chapters) == 3
            assert "pilotStoryboard" not in plan.model_dump()
        else:
            with pytest.raises(WizardPlanningError):
                await result


def test_wizard_plan_flattens_structured_editable_fields():
    structured = {
        **PLAN,
        "protagonist": {
            "姓名": "沈青禾",
            "身份": "穿越后的农家长女",
            "目标": ["守住薄田", "养活家人"],
        },
        "coreHook": {"机制": "辨认土壤", "代价": "每次使用都会高烧"},
    }

    plan = WizardStoryPlan.model_validate(structured)

    assert plan.protagonist == "姓名：沈青禾；身份：穿越后的农家长女；目标：守住薄田、养活家人"
    assert plan.core_hook == "机制：辨认土壤；代价：每次使用都会高烧"


def test_wizard_keeps_platform_direction_and_character_knowledge_in_planning():
    messages = WizardPlanner.build_messages(
        inspiration="她驾驶机甲穿过废弃船坞。", audience="女频", genre="星际机甲",
        tags=["战争"], template="谜团追索", target_platform="qidian",
    )
    assert "起点读书" in messages[0]["content"]
    assert "人物不能预知" in messages[1]["content"]
    assert "不同的追读理由" in messages[1]["content"]
    assert "星际机甲" in messages[1]["content"]


def test_initial_codex_names_handle_structured_fields_and_long_paragraphs():
    assert _initial_entry_name("姓名：沈青禾；身份：农学研究员", "主角") == "沈青禾"
    assert _initial_entry_name("艾琳·诺瓦\n舰队指挥官", "主角") == "艾琳·诺瓦"
    assert _initial_entry_name("程霁 · 机甲打捞员", "主角") == "程霁"
    assert _initial_entry_name("无标点的长段文字" * 50, "核心规则") == "核心规则"


@pytest.mark.parametrize("invalid_plan", [True, False])
async def test_personal_model_plan_checks_selected_revision_and_bills_only_upstream(
    app_client, async_db_session, make_user, auth_headers, monkeypatch, invalid_plan,
):
    async_db_session.add(make_user("writer", quota_remaining=0, quota_total=0))
    await async_db_session.commit()
    headers = auth_headers("writer")
    saved = await app_client.put("/account/model-config", headers=headers, json={
        "providerName": "writer", "model": "personal", "baseUrl": "https://text.example/v1/responses",
        "apiKey": "sample-credential", "enabled": True, "revision": 0,
    })
    assert saved.status_code == 200
    choice = {"config_id": saved.json()["configId"], "revision": saved.json()["revision"]}
    body = {
        "personal_model": choice, "inspiration": "她带着种子穿越到荒年。", "audience": "女频",
        "genre": "穿越种田", "tags": ["经营"], "template": "群像经营",
    }
    called = []

    async def public(endpoint):
        assert endpoint == "https://text.example/v1/responses"

    def handler(request):
        called.append(request.url.path)
        assert request.headers["Authorization"] == "Bearer sample-credential"
        data = json.loads(request.content)
        assert data["model"] == "personal" and data["max_output_tokens"] == 4096
        text = json.dumps({} if invalid_plan else PLAN, ensure_ascii=False)
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
        ], "usage": {"input_tokens": 55, "output_tokens": 112}})

    monkeypatch.setattr("services.wizard_planning.assert_public_endpoint_resolution", public)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        app.dependency_overrides[get_wizard_planner] = lambda: WizardPlanner(client)
        try:
            for wrong in [{"revision": 2}, {"config_id": "other"}]:
                rejected = await app_client.post("/projects/wizard/plan", headers=headers,
                    json={**body, "personal_model": {**choice, **wrong}})
                assert rejected.status_code == 409 and not called
            response = await app_client.post("/projects/wizard/plan", headers=headers, json=body)
            assert response.status_code == (502 if invalid_plan else 200)
            assert called == ["/v1/responses"]
        finally:
            app.dependency_overrides.pop(get_wizard_planner, None)
    usage = (await async_db_session.execute(select(UsageLog))).scalar_one()
    assert usage.feature == "wizard_plan" and usage.credits == 0 and usage.platform_event_id is None
    assert usage.detail["billing_mode"] == "user_key" and usage.run_id is None
    assert usage.prompt_tokens == 55 and usage.completion_tokens == 112
    assert not usage.usage_estimated and usage.model == "personal"


async def test_wizard_plan_api_is_authenticated_and_records_platform_usage(
    app_client, async_db_session, make_user, auth_headers
):
    async_db_session.add(make_user("wizard_user"))
    await async_db_session.commit()
    fake = FakePlanner()
    app.dependency_overrides[get_wizard_planner] = lambda: fake
    try:
        unauthenticated = await app_client.post(
            "/projects/wizard/plan",
            json={
                "inspiration": "她带着种子穿越到荒年。",
                "audience": "女频",
                "genre": "穿越种田",
                "tags": ["经营"],
                "template": "群像经营",
            },
        )
        response = await app_client.post(
            "/projects/wizard/plan",
            headers=auth_headers("wizard_user"),
            json={
                "target_platform": "fanqie",
                "inspiration": "她带着种子穿越到荒年。",
                "audience": "女频",
                "genre": "穿越种田",
                "tags": ["经营"],
                "template": "群像经营",
            },
        )
    finally:
        app.dependency_overrides.pop(get_wizard_planner, None)

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    assert response.json()["coreHook"].startswith("随身种植实验室")
    assert fake.calls[0]["genre"] == "穿越种田"
    assert fake.calls[0]["target_platform"] == "fanqie"
    usage = (await async_db_session.execute(select(UsageLog))).scalar_one()
    assert usage.user_id == "wizard_user"
    assert usage.project_id is None
    assert usage.feature == "wizard_plan"
    assert usage.platform_event_id is not None
    assert usage.credits == 0


async def test_project_creation_persists_three_generated_chapter_plans(
    app_client, async_db_session, make_user, auth_headers
):
    async_db_session.add(make_user("wizard_creator"))
    await async_db_session.commit()
    response = await app_client.post(
        "/projects",
        headers=auth_headers("wizard_creator"),
        json={
            "title": PLAN["title"],
            "genre": "女频 · 穿越种田",
            "inspiration": "她带着种子穿越到荒年。",
            "synopsis": PLAN["synopsis"],
            "protagonist": PLAN["protagonist"],
            "core_hook": PLAN["coreHook"],
            "first_payoff": PLAN["firstPayoff"],
            "long_term_arc": PLAN["longTermArc"],
            "audience": "女频",
            "template": "群像经营",
            "tags": ["经营"],
            "volumes": PLAN["volumes"],
            "chapters": PLAN["chapters"],
        },
    )
    assert response.status_code == 201
    positioning = response.json()["positioning"]
    assert positioning["first_payoff"] == PLAN["firstPayoff"]
    assert positioning["long_term_arc"] == PLAN["longTermArc"]
    chapters = list(
        (
            await async_db_session.execute(
                select(Chapter).where(Chapter.project_id == response.json()["id"]).order_by(Chapter.idx)
            )
        ).scalars()
    )
    assert [chapter.title for chapter in chapters] == [item["title"] for item in PLAN["chapters"]]
    assert chapters[2].outline[-1] == "在旧仓发现现代包装袋"
    entries = (await async_db_session.scalars(
        select(CodexEntry).where(CodexEntry.project_id == response.json()["id"])
    )).all()
    assert {item.name for item in entries} == {"沈青禾", "随身种植实验室"}
