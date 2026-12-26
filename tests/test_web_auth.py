"""Offline tests for web/auth_routes.py. The provider layer (auth_provider._request) is replaced."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    HAVE_WEB = True
except ImportError:  # pragma: no cover
    HAVE_WEB = False

if HAVE_WEB:
    import auth_provider
    from web import auth_routes as ar

UID = "123e4567-e89b-12d3-a456-426614174000"
H = {"Origin": "http://testserver"}


class FakeProvider:
    def __init__(self, **routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        return self.routes.get(path, (200, {}))


GOOD = dict(
    token=(200, {"access_token": "tok", "expires_in": 3600}),
    user=(200, {"id": UID, "email": "a@example.com", "email_confirmed_at": "2026-01-01"}),
)


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class WebAuthTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict("os.environ", {"SUPABASE_URL": "https://x.supabase.co",
                                             "SUPABASE_ANON_KEY": "anon", "APP_BASE_URL": ""})
        env.start()
        self.addCleanup(env.stop)
        st = mock.patch.object(ar, "store", ar.SessionStore())
        st.start()
        self.addCleanup(st.stop)
        app = FastAPI()
        app.include_router(ar.router)

        @app.get("/owner")
        def owner(uid: str = Depends(ar.require_owner)):
            return {"uid": uid}

        @app.post("/write", dependencies=[Depends(ar.require_csrf)])
        def write():
            return {"ok": True}

        self.c = TestClient(app)
        self.fake = None

    def provider(self, **routes):
        self.fake = FakeProvider(**routes)
        p = mock.patch.object(auth_provider, "_request", self.fake)
        p.start()
        self.addCleanup(p.stop)

    def session(self):
        r = self.c.get("/api/session")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def post(self, path, json=None, csrf=None, headers=None):
        h = dict(H)
        if csrf is not None:
            h["X-CSRF-Token"] = csrf
        h.update(headers or {})
        return self.c.post(path, json=json or {}, headers=h)

    def login(self):
        self.provider(**GOOD)
        s = self.session()
        r = self.post("/api/auth/login", {"email": "a@example.com", "password": "goodpass1"}, s["csrf"])
        self.assertEqual(r.status_code, 200, r.text)
        return s["csrf"]

    # session
    def test_session_shape_and_cookies(self):
        s = self.session()
        self.assertEqual(set(s), {"email", "csrf", "recovery", "account_id", "is_admin"})
        self.assertIsNone(s["email"])
        self.assertFalse(s["recovery"])
        self.assertIn("httponly", self.c.get("/api/session").headers.get("set-cookie", "httponly").lower())
        self.assertEqual(self.session()["csrf"], s["csrf"])  # same browser, same session

    def test_session_cookie_is_opaque(self):
        self.login()
        sid = self.c.cookies.get("session")
        self.assertNotIn(UID, sid)
        self.assertNotIn("tok", sid)
        self.assertNotIn(sid, ar.store._auth)  # only a hash is stored

    # csrf
    def test_writes_need_csrf_including_login(self):
        self.provider(**GOOD)
        s = self.session()
        body = {"email": "a@example.com", "password": "goodpass1"}
        for path in ("login", "register", "resend", "forgot", "reset", "logout"):
            self.assertEqual(self.post(f"/api/auth/{path}", body).status_code, 403, path)
            self.assertEqual(self.post(f"/api/auth/{path}", body, "wrong").status_code, 403, path)
        self.assertEqual(self.post("/write", {}, s["csrf"]).status_code, 200)
        self.assertEqual(self.post("/write", {}).status_code, 403)
        self.assertEqual(self.fake.calls, [])  # nothing reached the provider

    def test_csrf_needs_cookie_and_server_secret_to_agree(self):
        s = self.session()
        self.c.cookies.set("csrf_token", "forged")
        self.assertEqual(self.post("/write", {}, s["csrf"]).status_code, 403)
        self.assertEqual(self.post("/write", {}, "forged").status_code, 403)

    def test_csrf_without_session_cookie_fails(self):
        s = self.session()
        self.c.cookies.delete("session")
        self.assertEqual(self.post("/write", {}, s["csrf"]).status_code, 403)

    def test_cross_origin_rejected_even_with_valid_token(self):
        s = self.session()
        r = self.post("/write", {}, s["csrf"], {"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = self.post("/write", {}, s["csrf"], {"Sec-Fetch-Site": "cross-site", "Origin": "http://testserver"})
        self.assertEqual(r.status_code, 403)

    # login / owner
    def test_login_sets_owner_and_rotates_session_id(self):
        s = self.session()
        old = self.c.cookies.get("session")
        self.assertEqual(self.c.get("/owner").status_code, 401)
        self.provider(**GOOD)
        r = self.post("/api/auth/login", {"email": "A@Example.com", "password": "goodpass1"}, s["csrf"])
        self.assertEqual(r.json(), {"message": "Logged in."})
        self.assertNotEqual(self.c.cookies.get("session"), old)
        self.assertIsNone(ar.store.get(old))
        self.assertEqual(self.c.get("/owner").json(), {"uid": UID})
        info = self.session()
        self.assertEqual((info["email"], info["csrf"]), ("a@example.com", s["csrf"]))
        self.assertNotIn("tok", self.c.get("/api/session").text)

    def test_bad_login_is_401_and_stays_signed_out(self):
        self.provider(token=(400, {}))
        s = self.session()
        r = self.post("/api/auth/login", {"email": "a@example.com", "password": "x"}, s["csrf"])
        self.assertEqual(r.status_code, 401)
        self.assertIn("detail", r.json())
        self.assertEqual(self.c.get("/owner").status_code, 401)

    def test_expired_session_is_rejected(self):
        self.login()
        for s in ar.store._auth.values():
            s.expires_at = time.time() - 1
        self.assertEqual(self.c.get("/owner").status_code, 401)
        self.assertIsNone(self.session()["email"])

    def test_session_expiry_capped_by_provider_token(self):
        self.provider(token=(200, {"access_token": "tok", "expires_in": 60}), user=GOOD["user"])
        s = self.session()
        self.post("/api/auth/login", {"email": "a@example.com", "password": "goodpass1"}, s["csrf"])
        (rec,) = ar.store._auth.values()
        self.assertLessEqual(rec.expires_at, time.time() + 61)

    # register / resend / forgot
    def test_register_resend_forgot(self):
        self.provider()
        s = self.session()["csrf"]
        r = self.post("/api/auth/register", {"email": "a@example.com", "password": "goodpass1"}, s)
        self.assertEqual(r.status_code, 200)
        self.assertIn("message", r.json())
        self.assertEqual(self.post("/api/auth/register", {"email": "a@example.com", "password": "weak"}, s).status_code, 400)
        self.assertEqual(self.post("/api/auth/resend", {"email": "a@example.com"}, s).status_code, 200)
        self.assertEqual(self.post("/api/auth/forgot", {"email": "a@example.com"}, s).status_code, 200)
        self.assertEqual(self.post("/api/auth/forgot", {"email": "bad"}, s).status_code, 400)
        self.assertEqual([c[1] for c in self.fake.calls], ["signup", "resend", "recover"])

    # verify / recovery / reset
    def test_signup_verify_redirects_without_login(self):
        self.provider(verify=(200, {"access_token": "t"}), logout=(204, {}))
        r = self.c.get("/auth/verify?token_hash=h&type=signup", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/"))
        self.assertEqual(self.c.get("/owner").status_code, 401)
        self.assertIn("logout", [c[1] for c in self.fake.calls])

    def test_invalid_verify_link_redirects(self):
        self.provider(verify=(400, {}))
        r = self.c.get("/auth/verify?token_hash=h&type=signup", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/"))
        r = self.c.get("/auth/verify", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/")

    def test_recovery_flow_sets_recovery_and_resets_once(self):
        self.provider(verify=(200, {"access_token": "rtok"}))
        r = self.c.get("/auth/verify?token_hash=h&type=recovery", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/")
        s = self.session()
        self.assertTrue(s["recovery"])
        self.assertIsNone(s["email"])
        self.assertEqual(self.c.get("/owner").status_code, 401)  # recovery is not a login
        self.assertEqual(self.post("/api/auth/reset", {"password": "weak"}, s["csrf"]).status_code, 400)
        ok = self.post("/api/auth/reset", {"password": "newpass123"}, s["csrf"])
        self.assertEqual(ok.status_code, 200)
        put = [c for c in self.fake.calls if c[0] == "PUT"][0]
        self.assertEqual(put[2]["token"], "rtok")
        self.assertFalse(self.session()["recovery"])
        self.assertEqual(self.post("/api/auth/reset", {"password": "newpass123"}, s["csrf"]).status_code, 400)

    def test_reset_without_recovery_link_fails(self):
        self.provider()
        s = self.session()
        self.assertEqual(self.post("/api/auth/reset", {"password": "newpass123"}, s["csrf"]).status_code, 400)
        self.assertEqual(self.fake.calls, [])

    # logout
    def test_logout_revokes_and_ends_session(self):
        csrf = self.login()
        old = self.c.cookies.get("session")
        r = self.post("/api/auth/logout", {}, csrf)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(ar.store.get(old))
        self.assertEqual(self.c.get("/owner").status_code, 401)
        self.assertIsNone(self.session()["email"])
        lo = [c for c in self.fake.calls if c[1] == "logout"]
        self.assertEqual(lo[0][2]["token"], "tok")
        self.c.cookies.set("session", old)  # replaying the old cookie must not work
        self.assertEqual(self.c.get("/owner").status_code, 401)

    # bounded storage
    def test_store_is_bounded_and_evicts_anonymous_first(self):
        store = ar.SessionStore(max_anon=3, max_auth=2)
        auth_ids = [store.create(ar._Session("c", time.time() + 60, account_id=UID)) for _ in range(2)]
        for _ in range(10):
            store.create(ar._Session("c", time.time() + 60))
        self.assertLessEqual(len(store), 5)
        self.assertTrue(all(store.get(i) for i in auth_ids))
        store.create(ar._Session("c", time.time() + 60, account_id=UID))
        self.assertIsNone(store.get(auth_ids[0]))  # oldest signed-in evicted only at its own cap
        self.assertLessEqual(len(store._auth), 2)

    def test_store_drops_expired_and_garbage_ids(self):
        store = ar.SessionStore()
        sid = store.create(ar._Session("c", time.time() - 1))
        self.assertIsNone(store.get(sid))
        self.assertEqual(len(store), 0)
        for bad in (None, "", "x" * 500, "nope"):
            self.assertIsNone(store.get(bad))


if __name__ == "__main__":
    unittest.main()
