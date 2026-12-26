# Deploy Notant with GitHub Actions and Render

This publishes the FastAPI website, not the Streamlit fallback. CI needs no real credentials. Render builds and serves one process from `main`; GitHub does not receive a Render deploy token. Creating a Render Blueprint is a **public launch**, not just a local configuration step.

## 1. First green commit, then connect Render

1. Review the website and pipeline changes on the feature branch. Keep `.env`, `.study-data/`, local indexes, uploaded notes and credentials out of Git. Review older repository history before making any repository public; **you do not need to make the repo public**. Do not overwrite unrelated work on `main`.
2. Push the reviewed feature branch to GitHub and open a pull request into `main`. Look under **Actions → CI** for the Python tests and desktop/mobile browser smoke. Use only the disposable database in CI, never a Supabase production URL. Fix failures before merging. Where your GitHub plan allows, make the test job a required status check for `main`.
3. Merge the PR and wait for CI on the **actual `main` commit** to pass. **This is the point to connect Render.** Initial provisioning can start a deployment immediately; don't rely on auto-deploy gating to protect the first launch.

## 2. One-time account setup

- **Render:** Choose **New → Blueprint**, grant the GitHub integration access only to the intended repository, select `main` and its root `render.yaml`, and inspect the plan before applying. It defines one **Free** web service, no disk, no paid Render database. Choose a unique service name if needed. Enter secrets directly in the dashboard, not in a commit, GitHub Actions, a screenshot or chat.

| Render variable | Value to enter |
| --- | --- |
| `APP_BASE_URL` | The actual public `https://…onrender.com` origin. If Render assigns a different hostname than expected, correct the value and restart before testing email links. |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | Production Supabase project's URL and public anon key for auth. Do not substitute a service-role key. |
| `GROQ_API_KEY` | Server-only key for answering questions. |
| `NOTANT_ADMIN_USER_ID` | The verified Supabase user UUID allowed to review feedback. |
| `NOTANT_FEEDBACK_DATABASE_URL` | Private PostgreSQL URI from Supabase **Connect → Session pooler**. Use a database login/password, not an API key, URL-encode special characters in the password, and require TLS (`sslmode=require` or stronger). Do not enter this URL as `NOTANT_TEST_POSTGRES_URL`. |

- **Database permissions:** Use a server-only database role that owns the app’s `notant_private` schema and tables. On first use the app initializes the schema using [`web/sql/feedback_postgres.sql`](../web/sql/feedback_postgres.sql); the login needs permission to do so. Use a dedicated database role, not a Supabase project owner credential, where possible. Leave `notant_private` out of Supabase’s API-exposed schemas. Do not grant browser roles access to it.
- **Supabase Auth:** Allow the exact public origin under **Authentication → URL Configuration → Redirect URLs**. For a dedicated production project, use that origin as the Site URL as well. For a shared project, don't redirect unrelated apps; review the approved redirect targets and email templates in [Authentication setup](../AUTH_SETUP.md). Confirmation/recovery links must return to Notant with `token_hash` and `type`. Verify email delivery to an actual tester; Supabase's built-in sender is restricted, so inviting other people may require custom SMTP.
- **Costs:** Check the current free plan allowances for Render and Supabase and the Actions minutes available for your repository. Keep Groq on the intended usage tier. Free hosting does not imply unlimited AI calls. Consider an app-level question quota before opening sign-up broadly.

## 3. Verify the first release

1. Confirm Render's live deploy shows the same Git SHA as the passing `main` run. Open the HTTPS URL in a fresh browser profile and check sign-in, confirmation and password recovery with a test account.
2. Import a synthetic note, ask one question and open its citation (this uses the configured Groq account). The hosted domain starts with an empty browser shelf; it cannot read files saved at `localhost`.
3. Send synthetic feedback. Sign in as the designated admin, mark it reviewed, then deploy the next green commit and check it is **still reviewed** after signing back in. A regular user must not be able to read the inbox. Existing feedback in the local SQLite preview is **not** copied by this setup.

## Subsequent releases and rollback

A feature-branch push is for testing; only `main` is linked to the public instance. On a `main` push, Actions tests the commit and Render's **After CI Checks Pass** trigger builds that commit. If CI fails, fix it on a branch; don't bypass the check with manual deploys. If a released version is bad, revert the code with a new PR, merge after checks, and verify the resulting deployment. A code revert does not undo database writes or schema changes.

The free instance may sleep when idle. A fresh process invalidates sign-in sessions; this is why the start command uses a single worker. Restarts shouldn't clear the browser shelf or PostgreSQL feedback. The homepage health check verifies the web process, not Supabase email delivery, feedback storage, or Groq: perform the first-release checks separately. Never point test jobs at the live feedback database.
