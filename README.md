# Notant

A private study library with a custom browser interface and a separate Streamlit pilot. Log in, choose or create a subject, upload a PDF or UTF-8 text file, then check the files to use for a question. On the custom website, file import and search run in the browser; asking sends the question and up to five matching excerpts (including source filenames) to **Groq `openai/gpt-oss-20b`**. No other model or extension is used. PDF sources include physical page numbers. Search matches words rather than embedding meanings; use terminology from the notes for the best results.

**CI and hosting:** See [Deploy with GitHub Actions and Render](docs/deploy.md) for the first-release checklist, required environment variables, free-tier limits and rollback. No public service is created by running the local preview.

## Custom website preview (no Streamlit)

Use Python 3.11–3.13. One-time setup: create a virtual environment with `python3 -m venv .venv` and install `requirements-web.txt` with `.venv/bin/python -m pip install -r requirements-web.txt` (or `uv pip install --python .venv/bin/python -r requirements-web.txt`). Launch from this directory:

```sh
APP_BASE_URL=http://127.0.0.1:18700 .venv/bin/python -m uvicorn web.server:app --host 127.0.0.1 --port 18700 --no-access-log
```

Open **http://127.0.0.1:18700**. `--no-access-log` keeps one-time email-link tokens out of request logs. Use the **same hostname** when opening confirmation emails. No Streamlit server, JavaScript build step, or public domain is needed.

**Where notes live:** The website keeps the study shelf (subjects, filenames, extracted text and page numbers) in IndexedDB in the student's browser profile, scoped to the verified Supabase account ID. Adding a file or searching the shelf does not upload the original. Asking sends the question and up to five matching excerpts to Notant and then Groq. The web server does not save this request as a note library. Supabase handles identity, not file sync.

Use the same account, browser profile and site address to return to a shelf. Clearing site data, using a private window, or changing device/domain can leave the shelf empty. Keep the original files; there is no sync or backup in this version. Account scoping is an app-level filter, not encryption against someone with access to the browser profile. For shared computers use separate browser profiles. Previous `.study-data/web-preview.sqlite3` data is left untouched but is **not loaded or migrated**; add original files again in the browser. The Streamlit fallback still uses its own server-side SQLite file.

**Feedback inbox:** Signed-in users can open *Feedback & feature requests* in the footer. Only the chosen category, message, account ID and timestamp are saved (not notes or email). The inbox at `/admin/feedback` is restricted to the verified Supabase UUID configured server-side as `NOTANT_ADMIN_USER_ID`; unset means no administrator. Restart after changing it. This grants no access to note libraries. For direct maintenance, the operator can review entries locally with `sqlite3 -readonly .study-data/feedback.sqlite3 'SELECT created_at, kind, message FROM feedback ORDER BY id DESC;'`. The database is created on the first submission. `NOTANT_FEEDBACK_DB` overrides the local SQLite path. On Render, use `NOTANT_FEEDBACK_DATABASE_URL` for private PostgreSQL feedback storage instead of the ephemeral disk. Restarting the single-process preview invalidates sign-in sessions, not browser shelves or saved feedback.

Login with an existing verified account doesn't require new email templates. For new registrations and password resets in a **development** Supabase project, allow-list the exact preview URL. The email link must target the preview with `?token_hash=...&type=signup` or `type=recovery`. If your templates use `{{ .SiteURL }}` pointing to the pilot, use `{{ .RedirectTo }}` on a dev project where each client passes its own approved `APP_BASE_URL`. Don't change a shared production Site URL to localhost.

## Streamlit fallback

Use Python 3.11–3.13 in this directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `APP_BASE_URL` and `GROQ_API_KEY` in the process environment or the ignored `.env`. Use the actual local URL/port as `APP_BASE_URL` when testing. Follow [the auth setup guide](AUTH_SETUP.md) for email verification and reset templates. Without auth configuration the welcome page can be previewed but sign-in is unavailable. Answer generation requires a Groq API key.

## Streamlit fallback storage

The SQLite library defaults to `.study-data/library.sqlite3`; override `STUDY_DB_PATH` to place it on a private persistent volume. Use a single Streamlit instance with filesystem permissions restricted to the service account, and back up the database using SQLite backup tooling. Do not deploy this configuration on ephemeral storage or share the live file across replicas. It stores extracted passages, searchable vectors, and filenames, not original upload binaries. A session expiry, browser reload, or logout may require another login; it does not delete the library. There is no automatic migration of legacy UID folders. Use HTTPS, a properly configured email sender and a server-side Groq API key in production.

## Verify

```sh
.venv/bin/python -m pip install -r requirements.txt -r requirements-web.txt pytest httpx
.venv/bin/python -m pytest -q
```

The suite exercises account and subject isolation, duplicates, selected-file retrieval, session handling and the Streamlit workspace. Provider calls are mocked. For a live acceptance check, use two **test** accounts and synthetic notes with conflicting facts: verify signup and recovery by email, select A then B and compare answers and source passages, then sign in as the second account and confirm their library is empty. Do not use private student documents for the demo.

For the optional custom-web browser checks install `playwright` and Chromium, then run `.venv/bin/python tools/check_web_preview.py` (or set `CHROME_BIN` to your existing Chrome executable). It uses an isolated browser profile, a temporary server and feedback inbox, simulated authentication, and synthetic notes. An explicit `--live-groq` sends only that synthetic question and selected passages to the configured provider.
