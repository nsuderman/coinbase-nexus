"""Authentication and strict single-owner access gate for natesuderman@gmail.com."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from google.auth import transport as google_transport
from google.oauth2 import id_token as google_id_token
from jose import JWTError, jwt
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "nexus_quant_session"
OAUTH_STATE_COOKIE = "nexus_google_oauth"
JWT_ALGORITHM = "HS256"
SESSION_TTL_SECONDS = 14 * 24 * 3600  # 14 days

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}

# Server-side PKCE state store so chained OAuth redirects never fail on strict browser cookie rules
_oauth_pending_states: dict[str, tuple[str, float]] = {}


@dataclass(frozen=True)
class AuthenticatedUser:
    email: str
    name: str
    picture: str
    auth_method: str


class _HttpxResponse(google_transport.Response):
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    @property
    def status(self) -> int:
        return self._response.status_code

    @property
    def headers(self):
        return self._response.headers

    @property
    def data(self) -> bytes:
        return self._response.content


class _HttpxRequest(google_transport.Request):
    def __call__(
        self, url, method="GET", body=None, headers=None, timeout=10.0, **kwargs
    ):
        with httpx.Client(timeout=timeout or 10.0) as client:
            resp = client.request(method, url, content=body, headers=headers)
        return _HttpxResponse(resp)


def create_session_jwt(user: AuthenticatedUser) -> str:
    now = int(time.time())
    payload = {
        "sub": user.email.lower(),
        "email": user.email.lower(),
        "name": user.name,
        "picture": user.picture,
        "auth_method": user.auth_method,
        "iat": now,
        "exp": now + SESSION_TTL_SECONDS,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)


def verify_session_jwt(token: str) -> AuthenticatedUser | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[JWT_ALGORITHM])
        email = (payload.get("email") or "").strip().lower()
        if email != settings.allowed_email:
            return None
        return AuthenticatedUser(
            email=email,
            name=payload.get("name") or "Nate Suderman",
            picture=payload.get("picture") or "",
            auth_method=payload.get("auth_method") or "google",
        )
    except JWTError:
        return None


def get_current_user(request: Request) -> AuthenticatedUser:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.removeprefix("Bearer ").strip()
    user = verify_session_jwt(token or "")
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication required ({settings.allowed_email} only).",
        )
    return user


def _set_session_cookie(response: Response, jwt_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=jwt_token,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
        max_age=SESSION_TTL_SECONDS,
    )


def _verify_google_id_token_sync(credential: str) -> dict:
    return google_id_token.verify_oauth2_token(
        credential,
        _HttpxRequest(),
        settings.google_client_id,
    )


async def verify_google_token(credential: str) -> AuthenticatedUser:
    try:
        claims = await run_in_threadpool(_verify_google_id_token_sync, credential)
    except ValueError as exc:
        logger.warning("Google ID token rejected: %s", exc)
        raise HTTPException(status_code=401, detail="Invalid Google ID token") from exc

    if claims.get("iss") not in _ISSUERS:
        raise HTTPException(status_code=401, detail="Invalid Google token issuer")

    if claims.get("email_verified") is not True:
        raise HTTPException(status_code=401, detail="Google email is not verified")

    email = (claims.get("email") or "").strip().lower()
    if email != settings.allowed_email:
        logger.warning("Blocked unauthorized Google login attempt from %s", email)
        raise HTTPException(
            status_code=403,
            detail=f"Access Denied: '{email}' is not authorized. Only {settings.allowed_email} is permitted.",
        )

    return AuthenticatedUser(
        email=email,
        name=(claims.get("name") or "Nate Suderman").strip(),
        picture=(claims.get("picture") or "").strip(),
        auth_method="google_oauth",
    )


@router.get("/me")
async def auth_me(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    user = verify_session_jwt(token or "")
    return {
        "authenticated": user is not None,
        "user": (
            {
                "email": user.email,
                "name": user.name,
                "picture": user.picture,
                "auth_method": user.auth_method,
            }
            if user
            else None
        ),
        "allowed_email": settings.allowed_email,
        "google_client_id": settings.google_client_id,
        "google_redirect_uri": settings.google_redirect_uri,
        "telegram_2fa_available": False,
    }


@router.get("/google/start")
async def google_start():
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(status_code=500, detail="Google OAuth is not configured")

    state = f"crypto_{secrets.token_urlsafe(28)}"
    verifier = secrets.token_urlsafe(64)
    now = time.time()
    for k in list(_oauth_pending_states.keys()):
        if _oauth_pending_states[k][1] < now:
            _oauth_pending_states.pop(k, None)
    _oauth_pending_states[state] = (verifier, now + 600.0)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )

    query = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "online",
            "prompt": "select_account",
            "login_hint": settings.allowed_email,
        }
    )
    resp = RedirectResponse(
        f"{AUTH_ENDPOINT}?{query}",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE,
        value=f"{state}.{verifier}",
        httponly=True,
        secure=True,
        samesite="lax",
        path="/api/auth/google",
        max_age=600,
    )
    return resp


@router.get("/google/callback")
async def google_callback(
    request: Request,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
):
    def bounce(reason: str, detail: str = "") -> RedirectResponse:
        q = urlencode({"auth_error": reason, "detail": detail}) if detail else urlencode({"auth_error": reason})
        out = RedirectResponse(f"/?{q}", status_code=status.HTTP_303_SEE_OTHER)
        out.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
        return out

    if error:
        return bounce(error, "Google sign-in was cancelled or denied.")
    if not code or not state:
        return bounce("missing_params", "Missing OAuth code or state.")

    stored = request.cookies.get(OAUTH_STATE_COOKIE)
    if stored and "." in stored:
        expected_state, verifier = stored.split(".", 1)
        if not secrets.compare_digest(state, expected_state):
            return bounce("csrf_mismatch", "OAuth state mismatch.")
        _oauth_pending_states.pop(state, None)
    else:
        pending = _oauth_pending_states.pop(state, None)
        if not pending or pending[1] < time.time():
            return bounce("expired", "OAuth session expired. Please click Sign in with Google again.")
        verifier = pending[0]

    async with httpx.AsyncClient(timeout=12.0) as client:
        token_resp = await client.post(
            TOKEN_ENDPOINT,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": settings.google_redirect_uri,
            },
        )

    if token_resp.status_code != 200:
        logger.warning(
            "Google token exchange failed: %s %s",
            token_resp.status_code,
            token_resp.text[:300],
        )
        return bounce("token_exchange_failed", "Could not exchange Google authorization code.")

    raw_id_token = token_resp.json().get("id_token")
    if not raw_id_token:
        return bounce("no_id_token", "Google did not return an ID token.")

    try:
        user = await verify_google_token(raw_id_token)
    except HTTPException as exc:
        return bounce("unauthorized_email", str(exc.detail))

    jwt_token = create_session_jwt(user)
    out = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    out.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
    _set_session_cookie(out, jwt_token)
    return out


class GoogleCredentialBody(BaseModel):
    credential: str


@router.post("/google/credential")
async def google_credential_login(body: GoogleCredentialBody, response: Response):
    """Verify a Google Identity Services (GIS) ID token directly."""
    user = await verify_google_token(body.credential)
    jwt_token = create_session_jwt(user)
    _set_session_cookie(response, jwt_token)
    return {
        "ok": True,
        "user": {
            "email": user.email,
            "name": user.name,
            "picture": user.picture,
            "auth_method": user.auth_method,
        },
    }


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}
