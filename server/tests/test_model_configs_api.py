from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from api.model_configs import get_model_config_probe
from config import Settings
from db.models_core import User
from db.models_model_config import UserModelConfig
from main import app
from services.model_configs import (
    CredentialDecryptionError,
    InvalidModelEndpointError,
    ModelConfigProbe,
    ProbeResult,
    assert_public_endpoint_resolution,
    decrypt_api_key,
    encrypt_api_key,
    normalize_public_base_url,
)


class SuccessfulProbe:
    async def test(self, config):
        assert decrypt_api_key(
            config.api_key_ciphertext, user_id=config.user_id, config_id=config.id
        ) == "sk-personal-secret"
        return ProbeResult(
            True,
            "ok",
            {
                "modelsEndpoint": "unsupported",
                "chatCompletions": "supported",
                "systemMessage": "supported",
            },
        )


async def _users(async_db_session):
    async_db_session.add_all(
        [
            User(
                id="model_owner",
                name="Model Owner",
                email="model-owner@example.test",
                quota_remaining=100,
                quota_total=100,
            ),
            User(
                id="model_other",
                name="Other User",
                email="model-other@example.test",
                quota_remaining=100,
                quota_total=100,
            ),
        ]
    )
    await async_db_session.commit()


async def test_validation_responses_omit_secrets_even_for_whole_form_errors(
    app_client, async_db_session, auth_headers
):
    await _users(async_db_session)
    for extra in [
        {"apiKey": "secret!"},
        {"apiKey": "a-private-test-marker", "maxOutputTokens": 32768, "contextWindowTokens": 32768},
    ]:
        response = await app_client.put(
            "/account/model-config",
            headers=auth_headers("model_owner"),
            json={"providerName": "test", "baseUrl": "https://example.org/v1", "model": "demo", **extra},
        )
        assert response.status_code == 422
        assert extra["apiKey"] not in response.text
        assert all(set(item) == {"type", "loc", "msg"} for item in response.json()["detail"])


async def test_model_config_is_encrypted_masked_isolated_and_versioned(
    app_client, async_db_session, auth_headers
):
    await _users(async_db_session)
    empty = await app_client.get("/account/model-config", headers=auth_headers("model_owner"))
    assert empty.status_code == 200
    assert empty.json()["configured"] is False

    created = await app_client.put(
        "/account/model-config",
        headers=auth_headers("model_owner"),
        json={
            "providerName": "我的中转站",
            "baseUrl": "https://gateway.example.com/v1/",
            "model": "novel-model",
            "apiKey": "sk-personal-secret",
            "enabled": True,
            "revision": 0,
        },
    )
    assert created.status_code == 200
    payload = created.json()
    assert payload["baseUrl"] == "https://gateway.example.com/v1"
    assert payload["keyHint"] == "****cret"
    assert payload["revision"] == 1
    assert payload["contextWindowTokens"] == 32_768
    assert payload["maxOutputTokens"] == 4_096
    assert payload["contextSafetyMarginTokens"] == 2_048
    assert "sk-personal-secret" not in created.text

    stored = (await async_db_session.execute(select(UserModelConfig))).scalar_one()
    assert stored.api_key_ciphertext != "sk-personal-secret"
    assert "sk-personal-secret" not in stored.api_key_ciphertext
    assert decrypt_api_key(
        stored.api_key_ciphertext, user_id="model_owner", config_id=stored.id
    ) == "sk-personal-secret"

    isolated = await app_client.get("/account/model-config", headers=auth_headers("model_other"))
    assert isolated.json()["configured"] is False

    updated = await app_client.put(
        "/account/model-config",
        headers=auth_headers("model_owner"),
        json={
            "providerName": "我的中转站",
            "baseUrl": "https://gateway.example.com/v1",
            "model": "novel-model-v2",
            "contextWindowTokens": 128_000,
            "maxOutputTokens": 16_000,
            "contextSafetyMarginTokens": 8_000,
            "enabled": False,
            "revision": 1,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert updated.json()["contextWindowTokens"] == 128_000
    assert updated.json()["maxOutputTokens"] == 16_000
    assert updated.json()["contextSafetyMarginTokens"] == 8_000
    assert updated.json()["keyHint"] == "****cret"
    await async_db_session.refresh(stored)
    assert stored.context_window_tokens == 128_000
    assert stored.max_output_tokens == 16_000
    assert stored.context_safety_margin_tokens == 8_000
    assert decrypt_api_key(
        stored.api_key_ciphertext, user_id="model_owner", config_id=stored.id
    ) == "sk-personal-secret"

    conflict = await app_client.put(
        "/account/model-config",
        headers=auth_headers("model_owner"),
        json={
            "providerName": "stale",
            "baseUrl": "https://gateway.example.com/v1",
            "model": "stale-model",
            "revision": 1,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["currentRevision"] == 2


@pytest.mark.parametrize(
    ("budget", "invalid_value"),
    [
        ({"contextWindowTokens": 4095}, 4095),
        ({"contextWindowTokens": 2_000_001}, 2_000_001),
        ({"maxOutputTokens": 255}, 255),
        ({"maxOutputTokens": 131_073}, 131_073),
        ({"contextSafetyMarginTokens": 255}, 255),
        ({"contextSafetyMarginTokens": 262_145}, 262_145),
        ({"contextWindowTokens": "32768"}, "32768"),
        (
            {
                "contextWindowTokens": 4096,
                "maxOutputTokens": 3072,
                "contextSafetyMarginTokens": 256,
            },
            4096,
        ),
    ],
)
async def test_model_config_rejects_invalid_context_budgets(
    app_client, async_db_session, auth_headers, budget, invalid_value
):
    await _users(async_db_session)
    response = await app_client.put(
        "/account/model-config",
        headers=auth_headers("model_owner"),
        json={
            "providerName": "provider",
            "baseUrl": "https://gateway.example.com/v1",
            "model": "unknown-custom-model",
            "apiKey": "sk-personal-secret",
            "revision": 0,
            **budget,
        },
    )
    assert response.status_code == 422, invalid_value


def test_platform_generation_context_budget_defaults_and_relation():
    platform = Settings(_env_file=None)
    assert platform.generation_context_window_tokens == 256_000
    assert platform.generation_max_output_tokens == 32_000
    assert platform.generation_context_safety_margin_tokens == 16_000

    with pytest.raises(ValidationError, match="reserve at least 1024 tokens"):
        Settings(
            _env_file=None,
            generation_context_window_tokens=4096,
            generation_max_output_tokens=3072,
            generation_context_safety_margin_tokens=256,
        )


async def test_model_config_rejects_non_public_or_credentialed_endpoints(
    app_client, async_db_session, auth_headers
):
    await _users(async_db_session)
    for endpoint in (
        "http://gateway.example.com/v1",
        "https://127.0.0.1/v1",
        "https://10.0.0.2/v1",
        "https://user:pass@gateway.example.com/v1",
        "https://gateway.example.com/v1?key=secret",
    ):
        response = await app_client.put(
            "/account/model-config",
            headers=auth_headers("model_owner"),
            json={
                "providerName": "unsafe",
                "baseUrl": endpoint,
                "model": "model",
                "apiKey": "12345678",
                "revision": 0,
            },
        )
        assert response.status_code == 422, endpoint
        assert response.json()["detail"]["code"] == "MODEL_ENDPOINT_NOT_ALLOWED"


async def test_endpoint_change_requires_a_fresh_key_and_resets_the_probe(
    app_client, async_db_session, auth_headers
):
    await _users(async_db_session)
    headers = auth_headers("model_owner")
    path = "/account/model-config"
    base = {"baseUrl": "https://example.org/v1", "providerName": "writer", "model": "novel"}
    created = await app_client.put(path, headers=headers, json={**base, "apiKey": "sk-personal-secret"})
    assert created.status_code == 200
    app.dependency_overrides[get_model_config_probe] = lambda: SuccessfulProbe()
    try:
        tested = await app_client.post(path + "/test", headers=headers, json={"revision": 1})
        assert tested.json()["capabilities"]
    finally:
        app.dependency_overrides.pop(get_model_config_probe, None)
    update = {**base, "baseUrl": "https://second.example.org/v1", "revision": 1}
    denied = await app_client.put(path, headers=headers, json=update)
    assert denied.status_code == 422
    assert denied.json()["detail"]["code"] == "MODEL_NEW_ENDPOINT_KEY_REQUIRED"
    assert (await app_client.get(path, headers=headers)).json() == tested.json()
    changed = await app_client.put(path, headers=headers, json={**update, "apiKey": "secret42"})
    assert changed.status_code == 200
    assert changed.json()["keyHint"] == "****42"
    assert changed.json()["lastTestStatus"] == "untested"
    assert changed.json()["capabilities"] == {}
    assert changed.json()["lastTestedAt"] is None
    assert changed.json()["revision"] == 2


async def test_model_config_probe_and_delete_use_current_revision(
    app_client, async_db_session, auth_headers
):
    await _users(async_db_session)
    created = await app_client.put(
        "/account/model-config",
        headers=auth_headers("model_owner"),
        json={
            "providerName": "provider",
            "baseUrl": "https://gateway.example.com/v1",
            "model": "model",
            "apiKey": "sk-personal-secret",
            "revision": 0,
        },
    )
    app.dependency_overrides[get_model_config_probe] = lambda: SuccessfulProbe()
    try:
        tested = await app_client.post(
            "/account/model-config/test",
            headers=auth_headers("model_owner"),
            json={"revision": created.json()["revision"]},
        )
    finally:
        app.dependency_overrides.pop(get_model_config_probe, None)
    assert tested.status_code == 200
    assert tested.json()["lastTestStatus"] == "ok"
    assert tested.json()["lastErrorCode"] is None
    assert tested.json()["capabilities"]["chatCompletions"] == "supported"
    assert "sk-personal-secret" not in tested.text

    stale = await app_client.delete(
        "/account/model-config?revision=99", headers=auth_headers("model_owner")
    )
    assert stale.status_code == 409
    deleted = await app_client.delete(
        f"/account/model-config?revision={created.json()['revision']}",
        headers=auth_headers("model_owner"),
    )
    assert deleted.status_code == 204
    assert (await async_db_session.execute(select(UserModelConfig))).scalars().all() == []


def test_credential_cipher_binds_secret_to_owner_and_config():
    encrypted = encrypt_api_key("sk-secret-value", user_id="owner", config_id="config")
    assert decrypt_api_key(encrypted, user_id="owner", config_id="config") == "sk-secret-value"
    try:
        decrypt_api_key(encrypted, user_id="other", config_id="config")
    except CredentialDecryptionError:
        pass
    else:
        raise AssertionError("credential decrypted for the wrong owner")


def test_public_endpoint_normalization_keeps_path_and_removes_trailing_slash():
    assert normalize_public_base_url(" https://API.Example.com:8443/openai/v1/ ") == (
        "https://api.example.com:8443/openai/v1"
    )


async def test_endpoint_resolution_rejects_dns_answers_in_private_networks(monkeypatch):
    monkeypatch.setattr(
        "services.model_configs.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("10.20.30.40", 443))],
    )
    try:
        await assert_public_endpoint_resolution("https://gateway.example.com/v1")
    except InvalidModelEndpointError:
        pass
    else:
        raise AssertionError("private DNS answer was accepted")


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["", "/chat/completions", "/responses"])
async def test_probe_requires_an_actual_stream_without_requiring_a_model_index(monkeypatch, suffix):
    import json

    calls = []

    async def allowed(_value):
        pass

    async def handler(request):
        calls.append((request.method, request.url.path))
        payload = json.loads(request.content)
        assert payload["model"] == "novel-model" and payload["stream"]
        if suffix == "/responses":
            assert not payload["store"] and "input" in payload
            return httpx.Response(200, text=(
                'data: {"type":"response.output_text.delta","delta":"好"}\n\n'
                'data: {"type":"response.completed","response":{"status":"completed",'
                '"usage":{"input_tokens":20,"output_tokens":4}}}\n\n'
            ))
        assert "messages" in payload
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"好"}}]}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr("services.model_configs.assert_public_endpoint_resolution", allowed)
    config = SimpleNamespace(
        base_url="https://gateway.example.com/v1" + suffix, model="novel-model", user_id="owner", id="config",
        api_key_ciphertext=encrypt_api_key("test-token", user_id="owner", config_id="config"),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await ModelConfigProbe(client).test(config)
    assert result.ok and result.code == "ok"
    assert result.capabilities["streaming"] == "supported"
    protocol = "responses" if suffix == "/responses" else "chatCompletions"
    assert result.capabilities[protocol] == "supported"
    assert calls == [("POST", "/v1" + (suffix or "/chat/completions"))]


@pytest.mark.parametrize("status,data,code", [
    (200, "data: [DONE]\n\n", "empty"),
    (200, "data: {bad-json}\n\n", "invalid_json"),
    (200, 'data: {"choices":[{"delta":{"content":"好"}}]}\n\n', "interrupted"),
    (200, 'data: {"error":{"message":"private text"}}\n\n', "rejected"),
    (200, "<html>private text</html>", "interrupted"),
    (403, "private text", "authentication_failed"),
    (429, "private text", "rate_limited"),
    (302, "private text", "redirect_blocked"),
])
async def test_probe_never_accepts_an_invalid_or_unauthorized_stream(monkeypatch, status, data, code):
    async def allowed(_value):
        pass

    monkeypatch.setattr("services.model_configs.assert_public_endpoint_resolution", allowed)
    config = SimpleNamespace(
        base_url="https://gateway.example.com/v1", model="test", user_id="owner", id="config",
        api_key_ciphertext=encrypt_api_key("test-token", user_id="owner", config_id="config"),
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(status, text=data))
    async with httpx.AsyncClient(transport=transport) as client:
        result = await ModelConfigProbe(client).test(config)
    assert not result.ok and result.code == code
    assert "private text" not in repr(result)


async def test_model_listing_does_not_save_or_retarget_keys(
    app_client, async_db_session, auth_headers, monkeypatch,
):
    await _users(async_db_session)
    seen = []

    async def allowed(_value):
        pass

    async def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"data": [
            {"id": "novel-a"}, {"id": "test-token"}, {"id": "novel-a"},
            {"id": "novel-b", "owned_by": "hidden"}, {}, {"id": "bad\nline"},
        ]})

    monkeypatch.setattr("services.model_configs.assert_public_endpoint_resolution", allowed)
    headers = auth_headers("model_owner")
    config = "/account/model-config"
    path = config + "/models"
    base = "https://gateway.example.com/v1/responses"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        app.dependency_overrides[get_model_config_probe] = lambda: ModelConfigProbe(client)
        try:
            form = {"baseUrl": base, "apiKey": "test-token"}
            directory = await app_client.post(path, headers=headers, json=form)
            assert directory.status_code == 200 and directory.json() == {"code": "ok", "models": ["novel-a", "novel-b"]}
            assert "no-store" in directory.headers["cache-control"]
            assert not (await app_client.get(config, headers=headers)).json()["configured"]
            saved = await app_client.put(config, headers=headers, json={**form, "providerName": "service", "model": "novel-a"})
            assert saved.status_code == 200
            same = {"baseUrl": base, "revision": 1}
            assert (await app_client.post(path, headers=headers, json=same)).json() == directory.json()
            assert (await app_client.post(path, headers=auth_headers("model_other"), json=same)).status_code == 422
            changed = await app_client.post(path, headers=headers, json={**same, "baseUrl": "https://other.example/v1"})
            assert changed.status_code == 422
            assert changed.json()["detail"]["code"] == "MODEL_NEW_ENDPOINT_KEY_REQUIRED"
            assert (await app_client.post(path, headers=headers, json={**same, "revision": 0})).status_code == 409
            assert seen == ["/v1/models", "/v1/models"]
        finally:
            app.dependency_overrides.pop(get_model_config_probe, None)
