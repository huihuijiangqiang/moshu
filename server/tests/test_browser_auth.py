"""Exercise the web renew/exit flow without returning a refresh token to script."""

import secrets
from http.cookies import SimpleCookie

import pytest

from api import auth

BASE = "https://testserver/auth/browser"
HEADERS = {"Origin": "https://testserver", "X-Moshu-Browser": "/auth/browser", "Sec-Fetch-Site": "same-origin"}


@pytest.fixture(autouse=True)
def isolate_rate_limits(monkeypatch):
    # The session suite must not read or reset a developer's Redis counters.
    monkeypatch.setattr(auth, "redis", None)
    monkeypatch.setattr(auth.settings, "auth_rate_limit_fail_closed", False)


def account():
    return {"name": "Writer", "email": f"{secrets.token_hex(8)}@example.com", "password": secrets.token_urlsafe(24)}


async def test_browser_session_is_httponly_rotated_and_revoked(app_client):
    first = await app_client.post(BASE + "/register", headers=HEADERS, json=account())
    assert first.status_code == 201
    assert first.headers["cache-control"] == "private, no-store"
    initial = first.json()
    assert "refresh_token" not in initial and initial["access_token"]
    ref = {"session_id": initial["session_id"]}
    cookie = SimpleCookie(first.headers["set-cookie"])
    morsel = next(iter(cookie.values()))
    assert morsel["httponly"] and morsel["secure"] and morsel["samesite"].lower() == "strict"
    assert morsel["path"] == "/auth/browser" and not morsel["domain"]
    assert morsel.key.startswith("__Secure-") and int(morsel["max-age"]) > 0
    assert morsel.value not in first.text
    refreshed = await app_client.post(BASE + "/refresh", headers=HEADERS, json=ref)
    assert refreshed.status_code == 200 and "refresh_token" not in refreshed.json()
    assert refreshed.json()["session_id"] == ref["session_id"]
    assert SimpleCookie(refreshed.headers["set-cookie"])[morsel.key].value != morsel.value
    auth = {"Authorization": "Bearer " + refreshed.json()["access_token"]}
    assert (await app_client.get("/auth/me", headers=auth)).status_code == 200
    assert (await app_client.get("/auth/me")).status_code == 401
    result = await app_client.post(BASE + "/logout", headers=HEADERS, json=ref)
    assert result.status_code == 204 and "Max-Age=0" in result.headers["set-cookie"]
    assert (await app_client.get("/auth/me", headers=auth)).status_code == 401
    assert (await app_client.post(BASE + "/refresh", headers=HEADERS, json=ref)).status_code == 401


@pytest.mark.parametrize("headers", [
    {}, {"Origin": "https://testserver", "Sec-Fetch-Site": "same-origin"},
    {**HEADERS, "Origin": "null"},
    {**HEADERS, "Origin": "https://unrelated.invalid", "Sec-Fetch-Site": "same-site"},
    {**HEADERS, "Origin": "http://testserver"},
    {**HEADERS, "Sec-Fetch-Site": "cross-site"},
    {**HEADERS, "X-Moshu-Browser": "/"},
])
async def test_browser_requires_trusted_origin_before_creating_account(app_client, headers):
    user = account()
    refused = await app_client.post(BASE + "/register", headers=headers, json=user)
    assert refused.status_code == 403 and "set-cookie" not in refused.headers
    assert (await app_client.post(BASE + "/register", headers=HEADERS, json=user)).status_code == 201


async def test_old_browser_migrates_once_without_changing_json_clients(app_client):
    legacy = (await app_client.post("/auth/register", json=account())).json()
    upgrade = {"refresh_token": legacy["refresh_token"]}
    upgraded = await app_client.post(BASE + "/upgrade", headers=HEADERS, json=upgrade)
    assert upgraded.status_code == 200 and "refresh_token" not in upgraded.json()
    assert upgraded.json()["user"]["id"] == legacy["user"]["id"]
    assert (await app_client.post(BASE + "/upgrade", headers=HEADERS, json=upgrade)).status_code == 401
    assert (await app_client.post("/auth/refresh", json=upgrade)).status_code == 401


async def test_two_local_logins_do_not_displace_each_others_cookies(app_client):
    local = "http://127.0.0.1:8081/auth/browser"
    headers = {**HEADERS, "Origin": "http://127.0.0.1:8081"}
    data = account()
    first = await app_client.post(local + "/register", headers=headers, json=data)
    assert first.status_code == 201
    cookie = next(iter(SimpleCookie(first.headers["set-cookie"]).values()))
    assert cookie["httponly"] and not cookie["secure"]
    second = await app_client.post(local + "/login", headers=headers, json=data)
    assert second.status_code == 200
    first_ref = {"session_id": first.json()["session_id"]}
    second_ref = {"session_id": second.json()["session_id"]}
    assert first_ref != second_ref
    assert (await app_client.post(local + "/logout", headers=headers, json=first_ref)).status_code == 204
    assert (await app_client.post(local + "/refresh", headers=headers, json=second_ref)).status_code == 200
