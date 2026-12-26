"""Notant: verified sign-in and a private, subject-based library."""
import hashlib
import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from auth import logout, require_user
from library_store import Library
from study import answer_question, passages_for, search_vector

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
st.set_page_config(page_title='Notant', page_icon='🐜', layout='wide')
with st.container(horizontal=True, vertical_alignment='center', key='masthead'):
    with st.container():
        st.html((ROOT / 'study_header.html').read_text().replace('<!-- brand icon -->', (ROOT / 'web/static/notant.svg').read_text()))
    account_actions = st.container(horizontal=True, horizontal_alignment='right', width=112)
st.html("""<div class="study-hero">
  <h1>Ask your study notes.</h1>
  <p>Choose your notes, ask a question, and read the passages behind the answer.</p>
</div>""")
owner, email = require_user()
if account_actions.button('Log out', icon=':material/logout:', help=f'Signed in as {email}'):
    logout()
    st.rerun()

path = Path(os.environ.get('STUDY_DB_PATH', ROOT / '.study-data' / 'library.sqlite3'))
path.parent.mkdir(parents=True, exist_ok=True)
library = Library(path, owner)


def reset_workspace():
    for key in list(st.session_state):
        if key.startswith('work:'):
            del st.session_state[key]


# An integer action cannot collide with a student-created subject name.
CREATE_SUBJECT = 0
if 'next_subject' in st.session_state:
    st.session_state.subject = st.session_state.pop('next_subject')
    reset_workspace()
subject = st.selectbox('Subject', [*library.subjects(), CREATE_SUBJECT], key='subject',
                       format_func=lambda s: 'Create subject…' if s == CREATE_SUBJECT else s,
                       on_change=reset_workspace)
if subject == CREATE_SUBJECT:
    with st.form('new_subject'):
        name = st.text_input('New subject name', max_chars=60)
        if st.form_submit_button('Create subject'):
            try:
                st.session_state.next_subject = library.create_subject(name)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    st.stop()

materials, questions = st.columns([4, 7], gap='medium')
with materials, st.container(key='materials'):
    st.header('Study materials', anchor=False)
    uploaded = st.file_uploader('Upload PDF or TXT', type=['pdf', 'txt'], key='work:upload')
    if st.button('Add to my files', disabled=uploaded is None):
        try:
            with st.status('Reading your file…') as status:
                data = uploaded.getvalue()
                passages = passages_for(uploaded.name, data)
                status.update(label='Preparing passages for search…')
                added = library.add(subject, uploaded.name, hashlib.sha256(data).hexdigest(), passages,
                                    [search_vector(p['text']) for p in passages])
                status.update(label='Ready to select.' if added else 'This file is already in this subject.', state='complete')
        except ValueError as exc:
            st.error(str(exc))
    st.subheader(f'My files in {subject}', anchor=False)
    files = library.files(subject)
    if not files:
        st.caption('Upload your first file to start asking questions.')
    else:
        left, right = st.columns(2)
        select = left.button('Select all')
        clear = right.button('Clear')
        if select or clear:
            for doc in files:
                st.session_state[f"work:file:{doc['id']}"] = select
    selected = [doc['id'] for doc in files if st.checkbox(doc['name'], key=f"work:file:{doc['id']}", help='Ready to search')]

with questions, st.container(key='questions'):
    st.header('Ask a question', anchor=False)
    st.caption('Only relevant passages from your checked files and your question are sent to Groq when you ask.')
    question = st.text_area('What would you like to know?', max_chars=3000, key='work:question').strip()
    signature = (subject, tuple(selected), question)
    if st.session_state.get('work:scope') != signature:
        st.session_state.pop('work:answer', None)
        st.session_state['work:scope'] = signature
    if st.button(f"Ask about {len(selected)} {'file' if len(selected) == 1 else 'files'}",
                 type='primary', disabled=not (selected and question)):
        st.session_state.pop('work:answer', None)
        try:
            with st.spinner('Searching the selected files…'):
                hits = library.search(subject, selected, search_vector(question), 5)
                st.session_state['work:answer'] = answer_question(question, hits)
        except ValueError as exc:
            st.error(str(exc))
    if 'work:answer' in st.session_state:
        answer, hits = st.session_state['work:answer']
        st.subheader('Answer', anchor=False)
        st.text(answer)
        for number, hit in enumerate(hits, 1):
            page = f", page {hit['page']}" if hit['name'].lower().endswith('.pdf') else ''
            with st.expander(f"[{number}] {hit['name']}{page}"):
                st.text(hit['text'])
