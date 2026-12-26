"""Email/password authentication for the Streamlit app, backed by Supabase Auth.

Public API
    require_user() -> (account_id, email)   draws the login UI and st.stop()s if signed out
    logout()                                clears all session state (call from your own button)

Configuration (environment only, see AUTH_SETUP.md):
    SUPABASE_URL, SUPABASE_ANON_KEY, APP_BASE_URL (optional)

The account id is the Supabase user UUID. It is only accepted after the access
token has been verified by Supabase (GET /auth/v1/user) and the email is
confirmed. It is returned in canonical lowercase form, so it is safe to use as
a directory name or storage key.
"""
import time
from typing import Optional, Tuple

import streamlit as st

import auth_provider
from auth_provider import (  # noqa: F401  (re-exported: the provider API used to live here)
    BAD_LOGIN, GENERIC_ERROR, AuthError, _config, normalize_email, parse_account_id,
    provider_logout, request_password_reset, resend_verification, sign_in, sign_up,
    update_password, validate_password, verify_access_token, verify_email_link,
)

_SESSION_KEY = "_auth_user"
_RESET_KEY = "_auth_reset_token"
_NOTICE_KEY = "_auth_notice"


# ---------------------------------------------------------------- session

def logout() -> None:
    """Revoke the provider session (best effort) and clear ALL Streamlit session state."""
    user = st.session_state.get(_SESSION_KEY) or {}
    token = user.get("access_token")
    st.session_state.clear()
    provider_logout(token)


def _current_user() -> Optional[Tuple[str, str]]:
    user = st.session_state.get(_SESSION_KEY)
    if not user:
        return None
    try:
        if time.time() >= float(user["expires_at"]):
            raise AuthError(BAD_LOGIN)
        return parse_account_id(user["account_id"]), user["email"]
    except (AuthError, KeyError, TypeError, ValueError):
        st.session_state.clear()
        return None


def _handle_email_link() -> None:
    """Process ?token_hash=...&type=... from verification / recovery emails."""
    params = st.query_params
    token_hash, link_type = params.get("token_hash"), params.get("type")
    if not token_hash:
        return
    try:
        st.query_params.clear()
    except Exception:  # pragma: no cover
        pass
    try:
        body = verify_email_link(token_hash, link_type or "")
        if link_type == "recovery":
            if not body.get("access_token"):
                raise AuthError("This link is invalid or has expired. Request a new one.")
            st.session_state[_RESET_KEY] = body["access_token"]
        else:
            provider_logout(body.get("access_token"))  # require an explicit login
            st.session_state[_NOTICE_KEY] = ("success", "Email verified. You can now log in.")
    except AuthError as e:
        st.session_state[_NOTICE_KEY] = ("error", str(e))


# ---------------------------------------------------------------- UI

def _notice() -> None:
    kind, msg = st.session_state.pop(_NOTICE_KEY, (None, None))
    if msg:
        getattr(st, kind)(msg)


def _reset_form() -> None:
    st.subheader("Choose a new password")
    with st.form("auth_reset"):
        p1 = st.text_input("New password", type="password")
        p2 = st.text_input("Confirm new password", type="password")
        ok = st.form_submit_button("Update password")
    if ok:
        try:
            if p1 != p2:
                raise AuthError("Passwords do not match.")
            token = st.session_state[_RESET_KEY]
            update_password(token, p1)
            provider_logout(token)
            st.session_state.pop(_RESET_KEY, None)
            st.session_state[_NOTICE_KEY] = ("success", "Password updated. Please log in.")
            st.rerun()
        except AuthError as e:
            st.error(str(e))


def _login_tab() -> None:
    with st.form("auth_login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        ok = st.form_submit_button("Log in", icon=":material/login:")
    if ok:
        try:
            st.session_state[_SESSION_KEY] = sign_in(email, password)
            st.rerun()
        except AuthError as e:
            st.error(str(e))
    with st.expander("Forgot password?"):
        r_email = st.text_input("Email for reset link", key="auth_reset_email")
        if st.button("Send reset link"):
            try:
                request_password_reset(r_email)
                st.success("If that email has an account, a reset link is on its way.")
            except AuthError as e:
                st.error(str(e))


def _register_tab() -> None:
    with st.form("auth_register"):
        email = st.text_input("Email", key="auth_reg_email")
        password = st.text_input("Password", type="password", key="auth_reg_pw")
        confirm = st.text_input("Confirm password", type="password", key="auth_reg_pw2")
        ok = st.form_submit_button("Create account")
    if ok:
        try:
            if password != confirm:
                raise AuthError("Passwords do not match.")
            sign_up(email, password)
            st.success("Check your email and click the verification link, then log in.")
        except AuthError as e:
            st.error(str(e))
    with st.expander("Did not get the verification email?"):
        v_email = st.text_input("Email to resend to", key="auth_resend_email")
        if st.button("Resend verification email"):
            try:
                resend_verification(v_email)
                st.success("If that account is waiting for verification, a new email is on its way.")
            except AuthError as e:
                st.error(str(e))


def require_user() -> Tuple[str, str]:
    """Return (account_id, email) for a verified signed-in user, else draw login UI and stop."""
    user = _current_user()
    if user:
        return user
    try:
        _config()
    except AuthError as e:
        st.error(str(e))
    _handle_email_link()
    st.title("Welcome")
    _notice()
    if st.session_state.get(_RESET_KEY):
        _reset_form()
    else:
        login, register = st.tabs(["Login", "Register"])
        with login:
            _login_tab()
        with register:
            _register_tab()
    st.stop()
    raise RuntimeError("unreachable")  # pragma: no cover (st.stop raises)
