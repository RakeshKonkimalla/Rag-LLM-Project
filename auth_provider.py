"""Supabase Auth provider API, free of any UI framework (used by auth.py and web/auth_routes.py).

Every network call goes through _request, the single choke point patched in tests.
Configuration (environment only, see AUTH_SETUP.md): SUPABASE_URL, SUPABASE_ANON_KEY,
APP_BASE_URL (optional).

The account id is the Supabase user UUID. It is only accepted after the access
token has been verified by Supabase (GET /auth/v1/user) and the email is
confirmed. It is returned in canonical lowercase form, so it is safe to use as
a directory name or storage key.
"""
import os
import re
import time
import uuid
from typing import Any, Dict, Optional, Tuple

try:  # local .env support
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

_TIMEOUT = 10
_MIN_PASSWORD = 8
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}$")

GENERIC_ERROR = "Something went wrong. Please try again."
BAD_LOGIN = "Incorrect email or password, or the email is not verified yet."


class AuthError(Exception):
    """Raised with a message that is safe to show to the user."""


# ---------------------------------------------------------------- config / http

def _config() -> Tuple[str, str]:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    if not url.startswith("https://") and not url.startswith("http://localhost"):
        raise AuthError("Authentication is not configured (SUPABASE_URL).")
    if not key:
        raise AuthError("Authentication is not configured (SUPABASE_ANON_KEY).")
    return url, key


def _request(method: str, path: str, *, json: Optional[dict] = None, params: Optional[dict] = None,
             token: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
    """Single choke point for network access (patched in tests)."""
    import requests  # imported lazily so the module loads without network libs

    url, key = _config()
    headers = {"apikey": key, "Authorization": f"Bearer {token or key}"}
    try:
        r = requests.request(method, f"{url}/auth/v1/{path}", json=json, params=params,
                             headers=headers, timeout=_TIMEOUT)
    except requests.RequestException:
        raise AuthError("Could not reach the sign-in service. Please try again.")
    try:
        body = r.json() if r.content else {}
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def _redirect_params() -> Optional[dict]:
    base = os.getenv("APP_BASE_URL", "").strip()
    return {"redirect_to": base} if base else None


# ---------------------------------------------------------------- validation

def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise AuthError("Enter a valid email address.")
    return email


def validate_password(password: str) -> str:
    password = password or ""
    if len(password) < _MIN_PASSWORD or len(password) > 72:
        raise AuthError(f"Password must be {_MIN_PASSWORD}-72 characters.")
    if password.isalpha() or password.isdigit():
        raise AuthError("Password must mix letters with numbers or symbols.")
    return password


def parse_account_id(value: Any) -> str:
    """Return the canonical UUID string or raise; guards against path tricks."""
    try:
        parsed = uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise AuthError(GENERIC_ERROR)
    return str(parsed)


# ---------------------------------------------------------------- provider calls

def verify_access_token(access_token: str) -> Tuple[str, str]:
    """Ask Supabase who owns the token. Returns (account_id, email) only if confirmed."""
    status, body = _request("GET", "user", token=access_token)
    if status != 200:
        raise AuthError(BAD_LOGIN)
    if not body.get("email_confirmed_at"):
        raise AuthError(BAD_LOGIN)
    email = normalize_email(body.get("email", ""))
    return parse_account_id(body.get("id")), email


def _session_from_tokens(body: Dict[str, Any]) -> Dict[str, Any]:
    token = body.get("access_token")
    if not token:
        raise AuthError(BAD_LOGIN)
    account_id, email = verify_access_token(token)
    expires_at = body.get("expires_at") or (time.time() + int(body.get("expires_in", 3600)))
    return {"account_id": account_id, "email": email, "access_token": token,
            "expires_at": float(expires_at)}


def sign_in(email: str, password: str) -> Dict[str, Any]:
    email = normalize_email(email)
    status, body = _request("POST", "token", params={"grant_type": "password"},
                            json={"email": email, "password": password or ""})
    if status != 200:
        raise AuthError(BAD_LOGIN)  # same message for wrong password/unverified/unknown
    return _session_from_tokens(body)


def sign_up(email: str, password: str) -> None:
    email = normalize_email(email)
    validate_password(password)
    status, _ = _request("POST", "signup", params=_redirect_params(),
                         json={"email": email, "password": password})
    if status >= 400:
        if status == 429:
            raise AuthError("Too many attempts. Please wait a minute and try again.")
        if status == 422:
            raise AuthError("That password or email was rejected. Try a stronger password.")
        raise AuthError(GENERIC_ERROR)
    # Success is reported identically whether or not the email already existed.


def resend_verification(email: str) -> None:
    email = normalize_email(email)
    status, _ = _request("POST", "resend", params=_redirect_params(),
                         json={"type": "signup", "email": email})
    if status == 429:
        raise AuthError("Please wait a minute before requesting another email.")


def request_password_reset(email: str) -> None:
    email = normalize_email(email)
    status, _ = _request("POST", "recover", params=_redirect_params(), json={"email": email})
    if status == 429:
        raise AuthError("Please wait a minute before requesting another email.")


def verify_email_link(token_hash: str, link_type: str) -> Dict[str, Any]:
    """Exchange a one-time token_hash from an email link; returns the provider body."""
    if link_type not in ("signup", "email", "recovery"):
        raise AuthError("This link is not valid.")
    status, body = _request("POST", "verify", json={"type": link_type, "token_hash": token_hash})
    if status != 200:
        raise AuthError("This link is invalid or has expired. Request a new one.")
    return body


def update_password(access_token: str, new_password: str) -> None:
    validate_password(new_password)
    status, _ = _request("PUT", "user", json={"password": new_password}, token=access_token)
    if status != 200:
        raise AuthError("Could not update the password. Request a new reset link.")


def provider_logout(access_token: Optional[str]) -> None:
    if not access_token:
        return
    try:
        _request("POST", "logout", token=access_token)
    except AuthError:
        pass  # local state is cleared regardless
