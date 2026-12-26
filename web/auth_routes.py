"""FastAPI auth routes: opaque server-side sessions on top of auth_provider (Supabase).

Mount with ``app.include_router(router)``.

Contract
    GET  /api/session                -> {email: str|null, csrf: str, recovery: bool}
    POST /api/auth/{login,register,resend,forgot,reset,logout}   (JSON; X-CSRF-Token required)
                                     -> {message: str} or HTTPException {detail: str}
    GET  /auth/verify?token_hash=&type=  -> 303 redirect to / (the e-mail link target)
    Dependencies: require_owner(request) -> account id (401 if signed out)
                  require_csrf(request)  -> None (403 if the CSRF check fails)

Sessions
    The browser only holds a random opaque id (HttpOnly cookie). Everything else (account,
    provider token, CSRF secret, password-reset token) stays on the server. Only a SHA-256
    of the id is stored. Anonymous and signed-in sessions live in separate bounded LRU-style
    stores with absolute expiry; the id is rotated on login and logout (no fixation).

CSRF (every write, login included, is checked three ways)
    1. X-CSRF-Token header must equal the CSRF secret stored server-side for the session,
    2. and equal the double-submit cookie,
    3. and Origin (or Referer) must be same-origin when the browser sends one; a request
       the browser marks Sec-Fetch-Site: cross-site is refused.
"""
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

import auth_provider as provider
from auth_provider import AuthError

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"

MAX_ANON_SESSIONS = 5000
MAX_AUTH_SESSIONS = 5000
ANON_TTL = 60 * 60          # seconds
AUTH_TTL = 8 * 60 * 60      # also capped by the provider token expiry


# ---------------------------------------------------------------- session store

@dataclass
class _Session:
    csrf: str
    expires_at: float
    account_id: Optional[str] = None
    email: Optional[str] = None
    access_token: Optional[str] = None   # provider token, never sent to the browser
    reset_token: Optional[str] = None    # set by a recovery link, consumed by /reset


def _key(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()


class SessionStore:
    """Thread-safe, bounded, expiring. Anonymous sessions are evicted before signed-in ones."""

    def __init__(self, max_anon: int = MAX_ANON_SESSIONS, max_auth: int = MAX_AUTH_SESSIONS):
        self._lock = threading.Lock()
        self._anon: "OrderedDict[str, _Session]" = OrderedDict()
        self._auth: "OrderedDict[str, _Session]" = OrderedDict()
        self._max_anon, self._max_auth = max_anon, max_auth

    def _bucket(self, s: _Session) -> "OrderedDict[str, _Session]":
        return self._auth if s.account_id else self._anon

    def _prune(self, bucket: "OrderedDict[str, _Session]", limit: int, now: float) -> None:
        for k in [k for k, v in bucket.items() if v.expires_at <= now]:
            del bucket[k]
        while len(bucket) >= limit:
            bucket.popitem(last=False)  # oldest first

    def create(self, session: _Session) -> str:
        """Store the session under a fresh random id and return that id."""
        sid = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            bucket = self._bucket(session)
            self._prune(bucket, self._max_auth if session.account_id else self._max_anon, now)
            bucket[_key(sid)] = session
        return sid

    def get(self, sid: Optional[str]) -> Optional[_Session]:
        if not sid or len(sid) > 128:
            return None
        k, now = _key(sid), time.time()
        with self._lock:
            for bucket in (self._auth, self._anon):
                s = bucket.get(k)
                if s is not None:
                    if s.expires_at <= now:
                        del bucket[k]
                        return None
                    return s
        return None

    def delete(self, sid: Optional[str]) -> Optional[_Session]:
        if not sid:
            return None
        k = _key(sid)
        with self._lock:
            return self._auth.pop(k, None) or self._anon.pop(k, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._anon) + len(self._auth)


store = SessionStore()


# ---------------------------------------------------------------- cookies / helpers

def _secure(request: Request) -> bool:
    base = os.getenv("APP_BASE_URL", "").strip().lower()
    return base.startswith("https://") or request.url.scheme == "https"


def _set_cookies(request: Request, response: Response, sid: str, session: _Session) -> None:
    max_age = max(1, int(session.expires_at - time.time()))
    common = dict(max_age=max_age, samesite="lax", secure=_secure(request), path="/")
    response.set_cookie(SESSION_COOKIE, sid, httponly=True, **common)
    response.set_cookie(CSRF_COOKIE, session.csrf, httponly=False, **common)


def _clear_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _new_anonymous(csrf: Optional[str] = None) -> "tuple[str, _Session]":
    s = _Session(csrf=csrf or secrets.token_urlsafe(32), expires_at=time.time() + ANON_TTL)
    return store.create(s), s


def _current(request: Request) -> Optional[_Session]:
    return store.get(request.cookies.get(SESSION_COOKIE))


def _origin_ok(request: Request) -> bool:
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return False
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    if origin == "null":
        return False
    netloc = urlsplit(origin).netloc.lower()
    allowed = {request.headers.get("host", "").lower(), request.url.netloc.lower()}
    base = os.getenv("APP_BASE_URL", "").strip()
    if base:
        allowed.add(urlsplit(base).netloc.lower())
    allowed.discard("")
    return netloc in allowed


# ---------------------------------------------------------------- dependencies

def require_csrf(request: Request) -> None:
    """Dependency for every state-changing route."""
    session = _current(request)
    header = request.headers.get(CSRF_HEADER, "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    ok = (
        session is not None
        and bool(header)
        and hmac.compare_digest(header.encode(), session.csrf.encode())
        and hmac.compare_digest(header.encode(), cookie.encode())
        and _origin_ok(request)
    )
    if not ok:
        raise HTTPException(status_code=403, detail="Security check failed. Reload the page and try again.")


def is_feedback_admin(account_id):
    configured = os.getenv('NOTANT_ADMIN_USER_ID', '').strip().lower()
    return bool(account_id and configured and account_id == configured)


def require_owner(request: Request) -> str:
    """Dependency returning the signed-in account id (a canonical UUID), else 401."""
    session = _current(request)
    if session is None or not session.account_id:
        raise HTTPException(status_code=401, detail="Please log in.")
    return session.account_id


# ---------------------------------------------------------------- models

class Credentials(BaseModel):
    email: str = Field(default="", max_length=320)
    password: str = Field(default="", max_length=256)


router = APIRouter()


def _fail(e: AuthError, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(e))


# ---------------------------------------------------------------- routes

@router.get("/api/session")
def get_session(request: Request, response: Response) -> Dict[str, object]:
    session = _current(request)
    if session is None:
        sid, session = _new_anonymous()
        _set_cookies(request, response, sid, session)
    response.headers["Cache-Control"] = "no-store"
    return {"is_admin": is_feedback_admin(session.account_id), "account_id": session.account_id, "email": session.email, "csrf": session.csrf, "recovery": bool(session.reset_token)}


@router.post("/api/auth/login", dependencies=[Depends(require_csrf)])
def login(body: Credentials, request: Request, response: Response) -> Dict[str, str]:
    old_sid = request.cookies.get(SESSION_COOKIE)
    old = _current(request)
    try:
        user = provider.sign_in(body.email, body.password)
    except AuthError as e:
        raise _fail(e, 401 if str(e) == provider.BAD_LOGIN else 400)
    session = _Session(
        csrf=old.csrf,  # same secret, new session id: the open page keeps working
        expires_at=min(time.time() + AUTH_TTL, float(user["expires_at"])),
        account_id=user["account_id"], email=user["email"], access_token=user["access_token"],
    )
    store.delete(old_sid)
    _set_cookies(request, response, store.create(session), session)
    return {"message": "Logged in."}


@router.post("/api/auth/register", dependencies=[Depends(require_csrf)])
def register(body: Credentials) -> Dict[str, str]:
    try:
        provider.sign_up(body.email, body.password)
    except AuthError as e:
        raise _fail(e)
    return {"message": "Check your email and click the verification link, then log in."}


@router.post("/api/auth/resend", dependencies=[Depends(require_csrf)])
def resend(body: Credentials) -> Dict[str, str]:
    try:
        provider.resend_verification(body.email)
    except AuthError as e:
        raise _fail(e)
    return {"message": "If that account is waiting for verification, a new email is on its way."}


@router.post("/api/auth/forgot", dependencies=[Depends(require_csrf)])
def forgot(body: Credentials) -> Dict[str, str]:
    try:
        provider.request_password_reset(body.email)
    except AuthError as e:
        raise _fail(e)
    return {"message": "If that email has an account, a reset link is on its way."}


@router.post("/api/auth/reset", dependencies=[Depends(require_csrf)])
def reset(body: Credentials, request: Request, response: Response) -> Dict[str, str]:
    """Set a new password using the reset token held server-side (from the recovery link)."""
    session = _current(request)
    token = session.reset_token if session else None
    if not token:
        raise HTTPException(status_code=400, detail="This reset link is invalid or has expired. Request a new one.")
    try:
        provider.update_password(token, body.password)
    except AuthError as e:
        raise _fail(e)
    session.reset_token = None  # single use
    provider.provider_logout(token)
    return {"message": "Password updated. Please log in."}


@router.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request, response: Response) -> Dict[str, str]:
    sid = request.cookies.get(SESSION_COOKIE)
    old = store.delete(sid)
    if old:
        provider.provider_logout(old.access_token)
        provider.provider_logout(old.reset_token)
    new_sid, fresh = _new_anonymous(old.csrf if old else None)
    _set_cookies(request, response, new_sid, fresh)
    return {"message": "Logged out."}


@router.get("/auth/verify")
def verify(request: Request, token_hash: str = "", type: str = "") -> RedirectResponse:
    """Target of the e-mail links. Consumes the one-time token, then redirects to /."""
    target = "/"
    redirect = RedirectResponse(target, status_code=303)
    redirect.headers["Cache-Control"] = "no-store"
    redirect.headers["Referrer-Policy"] = "no-referrer"
    if not token_hash or len(token_hash) > 512:
        return redirect
    try:
        body = provider.verify_email_link(token_hash, type)
        if type == "recovery":
            if not body.get("access_token"):
                raise AuthError("invalid")
            session = _current(request)
            if session is None or session.account_id:
                if session is not None:  # a signed-in browser opening a reset link: start clean
                    store.delete(request.cookies.get(SESSION_COOKIE))
                sid, session = _new_anonymous()
                _set_cookies(request, redirect, sid, session)
            session.reset_token = body["access_token"]
        else:
            provider.provider_logout(body.get("access_token"))  # require an explicit login
    except AuthError:
        redirect.headers["Location"] = "/?auth=invalid"
    return redirect
