"""Google OAuth (installed-app flow). One token file per account name in config.yaml."""
import os
import sys
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from browser import LoginRequired

BASE = Path(__file__).parent
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")  # Google may return scope aliases
SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.student-submissions.me.readonly",  # Google's name for coursework.me.readonly
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",  # only for adding your own deadline events
]


def creds(account="main", interactive=False):
    tok = BASE / f"token_{account}.json"
    c = Credentials.from_authorized_user_file(tok, SCOPES) if tok.exists() else None
    if c and not c.valid and c.refresh_token:
        try:
            c.refresh(Request())
        except RefreshError:
            c = None
    if not c or not c.valid:
        if not (interactive or sys.stdin.isatty()):
            raise LoginRequired(f"Google account '{account}' (run: python main.py --google-login {account})")
        flow = InstalledAppFlow.from_client_secrets_file(BASE / os.environ.get("GOOGLE_CREDENTIALS", "credentials.json"), SCOPES)
        c = flow.run_local_server(port=0)
    tok.write_text(c.to_json())
    tok.chmod(0o600)
    return c


def service(name, version, account="main"):
    return build(name, version, credentials=creds(account), cache_discovery=False)
