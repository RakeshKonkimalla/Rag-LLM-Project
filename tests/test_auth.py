"""Offline tests for auth.py (Streamlit UI) and auth_provider.py: the provider call layer
(auth_provider._request) is replaced, no network is used."""
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _Stop(Exception):
    pass


class _State(dict):
    __getattr__ = dict.get


def _fake_streamlit():
    st = types.ModuleType("streamlit")
    st.session_state = _State()
    st.query_params = {}
    st.calls = []

    def stop():
        raise _Stop()

    st.stop = stop
    for name in ("title", "error", "success", "subheader", "rerun"):
        setattr(st, name, lambda *a, _n=name, **k: st.calls.append(_n))
    st.tabs = lambda labels: [mock.MagicMock() for _ in labels]
    # widgets: forms/expanders are context managers; inputs return "" and buttons False
    st.form = st.expander = lambda *a, **k: mock.MagicMock()
    st.text_input = lambda *a, **k: ""
    st.button = st.form_submit_button = lambda *a, **k: False
    return st


_st = _fake_streamlit()
import auth
import auth_provider


UID = "123e4567-e89b-12d3-a456-426614174000"


def _user_body(**over):
    body = {"id": UID, "email": "A@Example.com", "email_confirmed_at": "2026-01-01T00:00:00Z"}
    body.update(over)
    return body


class FakeProvider:
    """Records calls and returns canned (status, body) per path."""

    def __init__(self, **routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        return self.routes.get(path, (200, {}))


class AuthTests(unittest.TestCase):
    def setUp(self):
        stub = mock.patch.object(auth, "st", _st)
        stub.start()
        self.addCleanup(stub.stop)
        _st.session_state.clear()
        _st.query_params = {}
        _st.calls.clear()
        self.env = mock.patch.dict("os.environ", {"SUPABASE_URL": "https://x.supabase.co",
                                                  "SUPABASE_ANON_KEY": "anon"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def patch(self, **routes):
        p = FakeProvider(**routes)
        patcher = mock.patch.object(auth_provider, "_request", p)
        patcher.start()
        self.addCleanup(patcher.stop)
        return p

    # validation
    def test_email_and_password_validation(self):
        self.assertEqual(auth.normalize_email("  A@Example.COM "), "a@example.com")
        for bad in ("", "nope", "a@b", "a b@c.com"):
            with self.assertRaises(auth.AuthError):
                auth.normalize_email(bad)
        for bad in ("short1", "onlyletters", "12345678", "x" * 73):
            with self.assertRaises(auth.AuthError):
                auth.validate_password(bad)
        auth.validate_password("goodpass1")

    def test_account_id_must_be_uuid(self):
        self.assertEqual(auth.parse_account_id(UID.upper()), UID)
        for bad in ("../etc", "", None, "123"):
            with self.assertRaises(auth.AuthError):
                auth.parse_account_id(bad)

    def test_config_required(self):
        with mock.patch.dict("os.environ", {"SUPABASE_URL": "http://evil.example"}):
            with self.assertRaises(auth.AuthError):
                auth._config()
        with mock.patch.dict("os.environ", {"SUPABASE_ANON_KEY": ""}):
            with self.assertRaises(auth.AuthError):
                auth._config()

    # sign in
    def test_sign_in_verifies_token_with_provider(self):
        p = self.patch(token=(200, {"access_token": "tok", "expires_in": 3600}),
                       user=(200, _user_body()))
        s = auth.sign_in("a@example.com", "pw")
        self.assertEqual((s["account_id"], s["email"]), (UID, "a@example.com"))
        self.assertEqual([c[1] for c in p.calls], ["token", "user"])
        self.assertEqual(p.calls[1][2]["token"], "tok")

    def test_sign_in_rejects_unverified_or_bad_credentials(self):
        self.patch(token=(400, {"error": "invalid_grant"}))
        with self.assertRaises(auth.AuthError):
            auth.sign_in("a@example.com", "pw")
        self.patch(token=(200, {"access_token": "t"}), user=(200, _user_body(email_confirmed_at=None)))
        with self.assertRaises(auth.AuthError):
            auth.sign_in("a@example.com", "pw")
        self.patch(token=(200, {"access_token": "t"}), user=(200, _user_body(id="../../x")))
        with self.assertRaises(auth.AuthError):
            auth.sign_in("a@example.com", "pw")

    # register / resend / recovery
    def test_sign_up_is_same_for_new_and_existing_and_validates_first(self):
        p = self.patch(signup=(200, {}))
        auth.sign_up("a@example.com", "goodpass1")
        self.assertEqual(p.calls[0][2]["json"], {"email": "a@example.com", "password": "goodpass1"})
        with self.assertRaises(auth.AuthError):
            auth.sign_up("a@example.com", "weak")
        self.assertEqual(len(p.calls), 1)

    def test_resend_and_recover_hit_correct_endpoints(self):
        p = self.patch()
        auth.resend_verification("a@example.com")
        auth.request_password_reset("a@example.com")
        self.assertEqual(p.calls[0][2]["json"], {"type": "signup", "email": "a@example.com"})
        self.assertEqual(p.calls[1][1], "recover")
        self.patch(recover=(429, {}))
        with self.assertRaises(auth.AuthError):
            auth.request_password_reset("a@example.com")

    def test_recovery_link_stores_reset_token_but_does_not_log_in(self):
        self.patch(verify=(200, {"access_token": "rtok"}))
        _st.query_params = _QP({"token_hash": "h", "type": "recovery"})
        auth._handle_email_link()
        self.assertEqual(_st.session_state[auth._RESET_KEY], "rtok")
        self.assertIsNone(auth._current_user())
        self.assertTrue(_st.query_params.cleared)

    def test_bad_link_type_rejected(self):
        self.patch()
        with self.assertRaises(auth.AuthError):
            auth.verify_email_link("h", "magiclink")

    def test_update_password_validates_and_uses_reset_token(self):
        p = self.patch()
        with self.assertRaises(auth.AuthError):
            auth.update_password("rtok", "weak")
        auth.update_password("rtok", "goodpass1")
        self.assertEqual(p.calls[0][:2], ("PUT", "user"))
        self.assertEqual(p.calls[0][2]["token"], "rtok")

    # session / logout
    def test_require_user_returns_signed_in_user(self):
        _st.session_state[auth._SESSION_KEY] = {"account_id": UID, "email": "a@example.com",
                                                "access_token": "t", "expires_at": time.time() + 60}
        self.assertEqual(auth.require_user(), (UID, "a@example.com"))

    def test_require_user_stops_when_signed_out_and_draws_ui(self):
        with self.assertRaises(_Stop):
            auth.require_user()
        self.assertIn("title", _st.calls)

    def test_require_user_stops_when_unconfigured(self):
        with mock.patch.dict("os.environ", {"SUPABASE_ANON_KEY": ""}):
            with self.assertRaises(_Stop):
                auth.require_user()
        self.assertIn("error", _st.calls)

    def test_expired_session_is_dropped(self):
        _st.session_state[auth._SESSION_KEY] = {"account_id": UID, "email": "a@example.com",
                                                "access_token": "t", "expires_at": time.time() - 1}
        self.assertIsNone(auth._current_user())
        self.assertNotIn(auth._SESSION_KEY, _st.session_state)

    def test_logout_clears_everything_and_revokes_token(self):
        p = self.patch()
        _st.session_state.update({auth._SESSION_KEY: {"access_token": "t"}, "subject": "math",
                                  "chat": ["secret"]})
        auth.logout()
        self.assertEqual(dict(_st.session_state), {})
        self.assertEqual(p.calls[0][:2], ("POST", "logout"))
        self.assertEqual(p.calls[0][2]["token"], "t")

    def test_logout_without_session_makes_no_call(self):
        p = self.patch()
        auth.logout()
        self.assertEqual(p.calls, [])


class _QP(dict):
    cleared = False

    def clear(self):
        self.cleared = True
        super().clear()


if __name__ == "__main__":
    unittest.main()
