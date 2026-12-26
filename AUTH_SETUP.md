# Authentication setup (Supabase)

`auth.py` provides email/password sign-in with verified email. The account ID
is the Supabase user UUID, accepted only after Supabase confirms the access
token and the email is verified.

```python
from auth import require_user, logout
account_id, email = require_user()   # shows Login/Register and stops if signed out
if st.sidebar.button("Log out"):
    logout()
    st.rerun()
```

## Environment settings

| Variable | Required | Notes |
| --- | --- | --- |
| `SUPABASE_URL` | yes | `https://<project>.supabase.co` (must be https, or `http://localhost`) |
| `SUPABASE_ANON_KEY` | yes | The public anon key. Never use the `service_role` key here. |
| `APP_BASE_URL` | recommended | Public URL of this app, for example `https://campus.example.com`. Used as the email redirect target. |

Put them in `.env` (git-ignored) or the host's environment. No secrets are
stored in code.

## Supabase dashboard

1. Authentication > Providers > Email: enable, and turn **Confirm email** on.
2. Authentication > URL Configuration: set **Site URL** to `APP_BASE_URL` and add it to **Redirect URLs**.
3. Set minimum password length to 8 or more. Enable leaked-password protection if your plan allows.
4. Authentication > Email Templates: replace the links as below. Streamlit cannot read URL fragments, so links must carry a one-time `token_hash` in the query string, which the app exchanges server-side.
5. For production, configure custom SMTP (the built-in sender is heavily rate-limited).

### Confirm signup template

```html
<h2>Confirm your email</h2>
<p><a href="{{ .SiteURL }}?token_hash={{ .TokenHash }}&type=signup">Verify my email</a></p>
```

### Reset password template

```html
<h2>Reset your password</h2>
<p><a href="{{ .SiteURL }}?token_hash={{ .TokenHash }}&type=recovery">Choose a new password</a></p>
```

The same signup template is used by "Resend verification email". Links are
single use and expire (default 1 hour).

## Behaviour notes

- Login, register, resend and reset responses do not reveal whether an email has an account.
- Login fails for unverified emails.
- Sessions live in Streamlit session state only and end at token expiry (default 1 hour) or on `logout()`, which also revokes the token at Supabase and clears all session state, including any subject and file selections.
- A recovery link only opens the "choose a new password" form; it does not log the user in. After the change the user logs in normally.
- The account ID is a canonical lowercase UUID, safe to use as a folder name for per-user storage.

## Tests

```
python3 -m unittest tests.test_auth
```

Tests stub Streamlit and the provider call layer, so they need no network, keys or real email accounts.
