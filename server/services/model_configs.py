"""Encryption, validation, and probing for user-owned model credentials."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import socket
import uuid
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models_model_config import UserModelConfig
from providers.text_stream import StreamFailure, read_text_stream, uses_responses, wire_request


class InvalidModelEndpointError(ValueError):
    pass


class CredentialDecryptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class UserGenerationRoute:
    config_id: str
    endpoint: str
    model: str
    api_key: str = field(repr=False)
    context_window_tokens: int = 32_768
    max_output_tokens: int = 4_096
    context_safety_margin_tokens: int = 2_048
    revision: int = 0


class ModelBinding(BaseModel):
    """A non-secret expectation, never a source of routing or credential values."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid", frozen=True)

    source: Literal["user", "platform"]
    config_id: str | None = Field(None, alias="configId", min_length=1, max_length=32)
    revision: int | None = Field(None, ge=1, strict=True)
    model_id: str | None = Field(None, alias="modelId", min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_identity(self) -> "ModelBinding":
        if self.source == "user" and (self.config_id is None or self.revision is None):
            raise ValueError("A personal model requires its configuration id and revision")
        if self.source == "platform" and (self.config_id is not None or self.revision is not None):
            raise ValueError("A platform model cannot reference a personal configuration")
        return self

    def matches(self, actual: "ModelBinding") -> bool:
        return (
            self.source == actual.source
            and self.config_id == actual.config_id
            and self.revision == actual.revision
            and (self.model_id is None or self.model_id == actual.model_id)
        )

    @classmethod
    def for_route(cls, route: UserGenerationRoute | None, provider_model: str | None) -> "ModelBinding":
        if route is not None:
            return cls(source="user", config_id=route.config_id, revision=route.revision, model_id=route.model)
        return cls(source="platform", model_id=provider_model or settings.resolved_generation_model or None)


async def current_model_binding(
    db: AsyncSession, *, user_id: str, provider_model: str | None = None,
) -> ModelBinding:
    """Read fresh metadata without decrypting a key or using the ORM identity cache."""
    row = (await db.execute(
        select(UserModelConfig.id, UserModelConfig.revision, UserModelConfig.model)
        .where(UserModelConfig.user_id == user_id, UserModelConfig.enabled)
    )).one_or_none()
    if row is None:
        return ModelBinding.for_route(None, provider_model)
    return ModelBinding(source="user", config_id=row.id, revision=row.revision, model_id=row.model)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    code: str
    capabilities: dict[str, str] = field(default_factory=dict)
    detail: str | None = None


def _encryption_key() -> bytes:
    source = settings.credential_encryption_key or settings.jwt_secret_key
    return hashlib.sha256(f"moshu:user-model-credential:v1:{source}".encode()).digest()


def _aad(user_id: str, config_id: str) -> bytes:
    return f"user-model-config:{user_id}:{config_id}".encode()


def validated_api_key(value: str) -> str:
    secret = value.strip()
    if len(secret) < 8 or len(secret) > 512 or not secret.isascii() or not secret.isprintable() or " " in secret:
        raise ValueError("invalid API key")
    return secret


def encrypt_api_key(value: str, *, user_id: str, config_id: str) -> str:
    secret = validated_api_key(value)
    nonce = os.urandom(12)
    ciphertext = AESGCM(_encryption_key()).encrypt(nonce, secret.encode(), _aad(user_id, config_id))
    return "v1." + base64.urlsafe_b64encode(nonce + ciphertext).decode()


def decrypt_api_key(value: str, *, user_id: str, config_id: str) -> str:
    try:
        version, encoded = value.split(".", 1)
        if version != "v1":
            raise ValueError("unsupported credential version")
        payload = base64.urlsafe_b64decode(encoded.encode())
        plaintext = AESGCM(_encryption_key()).decrypt(payload[:12], payload[12:], _aad(user_id, config_id))
        return plaintext.decode()
    except Exception as exc:
        raise CredentialDecryptionError("model credential cannot be decrypted") from exc


def api_key_hint(value: str) -> str:
    secret = value.strip()
    tail = secret[-4:] if len(secret) >= 16 else secret[-2:]
    return f"****{tail}"


def normalize_public_base_url(value: str) -> str:
    raw = value.strip()
    if len(raw) > 1000:
        raise InvalidModelEndpointError("endpoint is too long")
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in raw):
        raise InvalidModelEndpointError("invalid endpoint characters")
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise InvalidModelEndpointError("invalid endpoint") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise InvalidModelEndpointError("only public HTTPS endpoints are allowed")
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise InvalidModelEndpointError("endpoint credentials, query, and fragment are not allowed")

    hostname = parsed.hostname.rstrip(".").lower()
    if not hostname or "%" in hostname or hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal")):
        raise InvalidModelEndpointError("local endpoints are not allowed")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise InvalidModelEndpointError("private or reserved endpoints are not allowed")

    try:
        port = parsed.port
    except ValueError as exc:
        raise InvalidModelEndpointError("invalid endpoint port") from exc
    netloc = f"[{hostname}]" if address and address.version == 6 else hostname
    if port == 0:
        raise InvalidModelEndpointError("invalid endpoint port")
    if port is not None:
        netloc += f":{port}"
    path = "/" + parsed.path.strip("/") if parsed.path.strip("/") else ""
    return urlunsplit(SplitResult("https", netloc, path, "", ""))


def text_endpoint(base_url: str) -> str:
    normalized = normalize_public_base_url(base_url)
    if normalized.endswith(("/chat/completions", "/responses")):
        return normalized
    return f"{normalized.rstrip('/')}/chat/completions"


def models_url(base_url: str) -> str:
    normalized = normalize_public_base_url(base_url).rstrip("/")
    for suffix in ("/chat/completions", "/responses"):
        if normalized.endswith(suffix):
            normalized = normalized[:-len(suffix)]
            break
    return f"{normalized}/models"


async def assert_public_endpoint_resolution(value: str) -> None:
    """Reject hostnames that currently resolve to non-public networks."""
    parsed = urlsplit(normalize_public_base_url(value))
    hostname = parsed.hostname
    if hostname is None:
        raise InvalidModelEndpointError("endpoint hostname is missing")
    try:
        answers = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            parsed.port or 443,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise InvalidModelEndpointError("endpoint hostname cannot be resolved") from exc
    addresses = {answer[4][0] for answer in answers}
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise InvalidModelEndpointError("endpoint resolves to a private or reserved address")


async def active_user_generation_route(
    db: AsyncSession,
    *,
    user_id: str,
) -> UserGenerationRoute | None:
    config = await db.scalar(
        select(UserModelConfig).where(
            UserModelConfig.user_id == user_id,
            UserModelConfig.enabled,
        ).execution_options(populate_existing=True)
    )
    if config is None:
        return None
    return UserGenerationRoute(
        config_id=config.id,
        revision=config.revision,
        endpoint=text_endpoint(config.base_url),
        model=config.model,
        api_key=decrypt_api_key(config.api_key_ciphertext, user_id=user_id, config_id=config.id),
        context_window_tokens=config.context_window_tokens,
        max_output_tokens=config.max_output_tokens,
        context_safety_margin_tokens=config.context_safety_margin_tokens,
    )


def _status_error(status: int) -> str:
    if status in {401, 403}:
        return "authentication_failed"
    if status in {404, 405}:
        return "endpoint_not_found"
    if status == 429:
        return "rate_limited"
    if 300 <= status < 400:
        return "redirect_blocked"
    return "model_request_failed"


@dataclass(frozen=True)
class ModelDirectory:
    code: str
    models: tuple[str, ...] = ()


class ModelConfigProbe:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    def _client_for_probe(self) -> httpx.AsyncClient:
        return self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=8.0), follow_redirects=False, trust_env=False,
        )

    async def list_models(self, base_url: str, key: str) -> ModelDirectory:
        """Discovery is optional. Listing cannot prove that generation works."""
        client = self._client_for_probe()
        try:
            async with asyncio.timeout(15):
                await assert_public_endpoint_resolution(base_url)
                async with client.stream(
                    "GET", models_url(base_url), follow_redirects=False,
                    headers={"Authorization": "Bearer " + key, "Accept": "application/json"},
                ) as response:
                    if not response.is_success:
                        return ModelDirectory(_status_error(response.status_code))
                    body = bytearray()
                    async for block in response.aiter_bytes():
                        if len(body) + len(block) > 1_048_576:
                            return ModelDirectory("catalog_too_large")
                        body.extend(block)
            data = json.loads(body)
            rows = data.get("data") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                return ModelDirectory("invalid_catalog")
            models = dict.fromkeys(
                item["id"].strip()
                for item in rows
                if isinstance(item, dict) and isinstance(item.get("id"), str)
                and 0 < len(item["id"].strip()) <= 200 and item["id"].isprintable()
                and key not in item["id"]
            )
            return ModelDirectory("ok", tuple(models)[:500]) if models else ModelDirectory("empty_catalog")
        except InvalidModelEndpointError:
            return ModelDirectory("endpoint_not_allowed")
        except (TimeoutError, httpx.HTTPError):
            return ModelDirectory("connection_failed")
        except (ValueError, RecursionError):
            return ModelDirectory("invalid_catalog")
        finally:
            if self._client is None:
                await client.aclose()

    async def test(self, config: UserModelConfig) -> ProbeResult:
        """Test the selected endpoint with a tiny real SSE request, without any book data."""
        client = self._client_for_probe()
        capabilities = {
            "chatCompletions": "unknown", "responses": "unknown",
            "streaming": "unknown", "usage": "unknown",
        }
        try:
            async with asyncio.timeout(45):
                endpoint = text_endpoint(config.base_url)
                await assert_public_endpoint_resolution(endpoint)
                key = decrypt_api_key(config.api_key_ciphertext, user_id=config.user_id, config_id=config.id)
                protocol = "responses" if uses_responses(endpoint) else "chatCompletions"
                payload = {
                    "model": config.model,
                    "messages": [
                        {"role": "system", "content": "连接测试。只回复一个汉字。"},
                        {"role": "user", "content": "请回复好"},
                    ],
                    "max_tokens": 128,
                }
                if settings.generation_reasoning_effort != "none":
                    payload["reasoning_effort"] = settings.generation_reasoning_effort
                async with client.stream(
                    "POST", endpoint,
                    headers={"Authorization": "Bearer " + key, "Accept": "text/event-stream"},
                    json=wire_request(endpoint, payload), follow_redirects=False,
                ) as response:
                    if not response.is_success:
                        return ProbeResult(False, _status_error(response.status_code), capabilities)
                    async for event in read_text_stream(response, responses=uses_responses(endpoint)):
                        if event.usage and {"prompt_tokens", "completion_tokens"} <= event.usage.keys():
                            capabilities["usage"] = "supported"
                    capabilities[protocol] = "supported"
                    capabilities["streaming"] = "supported"
                    return ProbeResult(True, "ok", capabilities)
        except StreamFailure as exc:
            if exc.code == "not_streaming":
                capabilities["streaming"] = "unsupported"
            return ProbeResult(False, exc.code, capabilities)
        except CredentialDecryptionError:
            return ProbeResult(False, "credential_unavailable", capabilities)
        except InvalidModelEndpointError:
            return ProbeResult(False, "endpoint_not_allowed", capabilities)
        except (TimeoutError, httpx.HTTPError, ValueError):
            return ProbeResult(False, "connection_failed", capabilities)
        finally:
            if self._client is None:
                await client.aclose()


def new_config_id() -> str:
    return uuid.uuid4().hex
