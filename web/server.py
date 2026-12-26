"""Local, same-origin Notant website (no Streamlit dependency)."""
from html import escape
import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from study import answer_cards
from web import feedback_store
from web.auth_routes import is_feedback_admin, require_csrf, require_owner, router as auth_router

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
load_dotenv(ROOT / '.env')
feedback_store.backend()  # fail fast on a misconfigured feedback backend
app = FastAPI(title='Notant', docs_url=None, redoc_url=None)
app.include_router(auth_router)
app.mount('/static', StaticFiles(directory=WEB / 'static'), name='static')


@app.middleware('http')
async def preview_headers(request: Request, call_next):
    if request.method == 'POST':
        limit = 65536  # Only JSON; note files never enter this API.
        try:
            length = int(request.headers.get('content-length', '-1'))
        except ValueError:
            length = -1
        if length < 0:
            return JSONResponse({'detail': 'A content length is required.'}, status_code=411)
        if length > limit:
            return JSONResponse({'detail': 'Request too large.'}, status_code=413)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    return response


@app.get('/', include_in_schema=False)
def home(request: Request):
    if 'token_hash' in request.query_params:
        params = {key: request.query_params.get(key, '') for key in ('token_hash', 'type')}
        return RedirectResponse('/auth/verify?' + urlencode(params), status_code=303)
    return FileResponse(WEB / 'templates/index.html')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Passage(Input):
    name: str = Field(min_length=1, max_length=255)
    page: int | None = Field(default=None, ge=1)
    document_id: StrictInt = Field(gt=0)
    text: str = Field(min_length=1, max_length=2400)
    score: float = Field(gt=0, allow_inf_nan=False)


class Question(Input):
    question: str = Field(min_length=1, max_length=3000)
    passages: list[Passage] = Field(max_length=5)


class Feedback(Input):
    kind: Literal['Feedback', 'Feature request']
    message: str = Field(min_length=1, max_length=2000)


@app.post('/api/ask', dependencies=[Depends(require_csrf), Depends(require_owner)])
def ask(body: Question):
    # These are caller-supplied excerpts, not ids granting access to a server library.
    try:
        cards, evidence = answer_cards(body.question, [p.model_dump() for p in body.passages])
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {'cards': cards, 'sources': [{k: hit[k] for k in ('name', 'page', 'text')} for hit in evidence]}


@app.post('/api/feedback', status_code=201, dependencies=[Depends(require_csrf)])
def leave_feedback(body: Feedback, owner: Annotated[str, Depends(require_owner)]):
    try:
        feedback_store.add_feedback(owner, body.kind, body.message)
    except feedback_store.RateLimited:
        raise HTTPException(429, 'You’ve sent 10 suggestions today. Please try again tomorrow.') from None
    return {'message': 'Thanks for helping shape Notant. Your suggestion has been saved.'}


def require_feedback_admin(owner: Annotated[str, Depends(require_owner)]):
    if not is_feedback_admin(owner):
        raise HTTPException(403, 'Feedback administrator access required.')
    return owner


class Review(Input):
    reviewed: bool = Field(strict=True)


@app.post('/admin/feedback/{item_id}/review', dependencies=[Depends(require_feedback_admin), Depends(require_csrf)])
def review_feedback(item_id: int, body: Review):
    if not feedback_store.set_reviewed(item_id, body.reviewed):
        raise HTTPException(404, 'Submission not found.')
    return {'reviewed': body.reviewed}


@app.get('/admin/feedback', response_class=HTMLResponse, include_in_schema=False, dependencies=[Depends(require_feedback_admin)])
def feedback_admin(before: int | None = None, status: Literal['all', 'new', 'reviewed'] = 'all'):
    rows = feedback_store.list_feedback(before, status)
    items = ''.join(f'<article class="answer-card"><h2>{escape(kind)}</h2><small>{escape(stamp)} UTC · '
                    f'{"Reviewed" if reviewed else "New"}</small><p>{escape(message)}</p>'
                    f'<button type="button" class="btn" data-item="{key}" data-reviewed="{int(bool(reviewed))}">'
                    f'{"Reopen" if reviewed else "Mark reviewed"}</button></article>'
                    for key, stamp, kind, message, reviewed in rows[:50])
    filters = ''.join(f'<a class="btn" href="?status={key}" aria-current="{str(status == key).lower()}">{label}</a>'
                      for key, label in [('all','All'),('new','New'),('reviewed','Reviewed')])
    older = f'<a href="?status={status}&amp;before={rows[49][0]}">Older submissions</a>' if len(rows) > 50 else ''
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Feedback inbox | Notant</title><link rel="stylesheet" href="/static/app.css"><link rel="stylesheet" href="/static/shelf.css">'
            '<script defer src="/static/notice.js"></script><script defer src="/static/admin-feedback.js"></script><main class="feedback-inbox"><a href="/">Back to my shelf</a><h1>Feedback inbox</h1>'
            '<nav aria-label="Filter submissions">' + filters + '</nav>' +
            (items or '<p>No submissions in this view.</p>') + older + '</main><div role="status" class="notice" id="review-status"></div></html>')
