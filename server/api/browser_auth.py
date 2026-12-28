"""Cookie-backed refresh for the web client. API clients keep the JSON endpoints."""

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api import auth
from config import settings
from db.session import get_db

router = APIRouter()


class BrowserSession(BaseModel):
    session_id: str
    access_token: str
    token_type: str
    expires_in: int
    user: auth.UserOut


class SessionRef(BaseModel):
    session_id: str = Field(pattern=r"^as_[0-9a-f]{24}$")


@dataclass(frozen=True)
class CookiePolicy:
    path: str
    secure: bool

    def name(self, session_id: str) -> str:
        # An old tab or a different local installation must never replace the
        # refresh cookie for a newer login on the same browser host.
        prefix = "__Secure-" if self.secure else ""
        return f"{prefix}moshu-refresh-{session_id}"


def browser_policy(request: Request, response: Response) -> CookiePolicy:
    """Require both a trusted Origin and a non-simple, browser-only request."""
    path = request.headers.get("x-moshu-browser")
    origin = request.headers.get("origin", "")
    forbidden = HTTPException(403, detail={"code": "UNTRUSTED_BROWSER_ORIGIN"})
    if path not in {"/api/auth/browser", "/auth/browser"}:
        raise forbidden
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise forbidden
    try:
        parsed = urlsplit(origin)
        if parsed.path or parsed.query or parsed.fragment or parsed.username is not None or not parsed.hostname:
            raise forbidden
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
            raise forbidden
        same_host = request.headers.get("host", "").lower() == parsed.netloc.lower()
        trusted = {settings.public_app_url.rstrip("/"), *settings.cors_origins_list}
        if origin not in trusted and not (same_host and request.headers.get("sec-fetch-site") == "same-origin"):
            raise forbidden
    except ValueError:
        raise forbidden from None
    response.headers["Cache-Control"] = "private, no-store"
    return CookiePolicy(path=path, secure=parsed.scheme == "https")


def browser_response(tokens: auth.TokenResponse, response: Response, policy: CookiePolicy) -> BrowserSession:
    session_id = auth._decode_token(tokens.access_token, "access")["sid"]
    response.set_cookie(
        policy.name(session_id), tokens.refresh_token,
        max_age=settings.refresh_token_expire_days * 86400,
        path=policy.path, httponly=True, secure=policy.secure, samesite="strict",
    )
    return BrowserSession(
        session_id=session_id, access_token=tokens.access_token, token_type=tokens.token_type,
        expires_in=tokens.expires_in, user=tokens.user,
    )


def session_cookie(request: Request, ref: SessionRef, policy: CookiePolicy) -> str:
    value = request.cookies.get(policy.name(ref.session_id))
    if not value or auth._decode_token(value, "refresh")["sid"] != ref.session_id:
        raise auth._credentials_error()
    return value


@router.post("/register", status_code=201)
async def register(
    request: Request, response: Response, data: auth.RegisterRequest,
    policy: CookiePolicy = Depends(browser_policy), db: AsyncSession = Depends(get_db),
) -> BrowserSession:
    return browser_response(await auth.register(request, data, db), response, policy)


@router.post("/login")
async def login(
    request: Request, response: Response, data: auth.LoginRequest,
    policy: CookiePolicy = Depends(browser_policy), db: AsyncSession = Depends(get_db),
) -> BrowserSession:
    return browser_response(await auth.login(request, data, db), response, policy)


@router.post("/upgrade")
async def upgrade(
    response: Response, data: auth.RefreshRequest,
    policy: CookiePolicy = Depends(browser_policy), db: AsyncSession = Depends(get_db),
) -> BrowserSession:
    """Exchange a pre-upgrade credential once, using the usual atomic rotation."""
    return browser_response(await auth.refresh(data, db), response, policy)


@router.post("/refresh")
async def refresh(
    request: Request, response: Response, ref: SessionRef,
    policy: CookiePolicy = Depends(browser_policy), db: AsyncSession = Depends(get_db),
) -> BrowserSession:
    data = auth.RefreshRequest(refresh_token=session_cookie(request, ref, policy))
    return browser_response(await auth.refresh(data, db), response, policy)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, ref: SessionRef,
    policy: CookiePolicy = Depends(browser_policy), db: AsyncSession = Depends(get_db),
) -> None:
    # The user can log out even if their short-lived access token has expired.
    raw = session_cookie(request, ref, policy)
    await auth.revoke_refresh_session(auth._decode_token(raw, "refresh"), db)
    response.delete_cookie(
        policy.name(ref.session_id), path=policy.path, httponly=True, secure=policy.secure, samesite="strict",
    )
