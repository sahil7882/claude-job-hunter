#!/usr/bin/env python3
"""Read-only Gmail access for the reply watcher, standard library only.

Setup, once (the user does this; it needs their Google account):
  1. In Google Cloud Console create a project, enable the Gmail API, configure the
     OAuth consent screen (External, Testing, add yourself as a test user) and create
     an OAuth client ID of type "Desktop app". Download its JSON to
     secrets/gmail_client.json (the secrets/ folder is gitignored).
  2. python tools/gmail_client.py authorize
     Opens Google's consent page; after you allow access the refresh token is saved
     to secrets/gmail_token.json. Scope: gmail.readonly, nothing else.
  3. python tools/gmail_client.py check       -> prints the account's address

  python tools/gmail_client.py search "<gmail query>" [--max N]   (for debugging)

Only accounts.google.com, oauth2.googleapis.com and gmail.googleapis.com are contacted.
Message bodies are untrusted third-party text: returned as data, never acted on.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import http.server as httpserver  # aliased: several functions take an `http` parameter
import json
import os
import re
import secrets
import sys
import tempfile
import urllib.parse
import webbrowser
from email.utils import parseaddr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402
from mailer import Message  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets"
CLIENT_FILE = SECRETS / "gmail_client.json"
TOKEN_FILE = SECRETS / "gmail_token.json"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
HOSTS = {"accounts.google.com", "oauth2.googleapis.com", "gmail.googleapis.com"}
BODY_LIMIT = 20_000


class GmailError(Exception):
    pass


def _http(method, url, **kw):
    return net.request(method, url, allowed_hosts=HOSTS, **kw)


def load_client(path: Path = CLIENT_FILE) -> dict:
    if not path.is_file():
        raise GmailError(f"{path} missing: download the Desktop-app OAuth client JSON there (see --help)")
    data = json.loads(path.read_text(encoding="utf-8"))
    client = data.get("installed") or data.get("web") or {}
    if not client.get("client_id") or not client.get("client_secret"):
        raise GmailError(f"{path}: no client_id/client_secret - is it the OAuth client JSON?")
    return client


def _save_private(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tok-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ------------------------------------------------------------------ authorize

def authorize(client: dict, token_file: Path = TOKEN_FILE, http=_http, open_browser=True,
              timeout: int = 300) -> None:
    """OAuth for installed apps: loopback redirect plus PKCE, one request served."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class Handler(httpserver.BaseHTTPRequestHandler):
        def do_GET(self):
            got.update(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"jobflow: you can close this tab and return to the terminal.")

        def log_message(self, *_):
            pass

    server = httpserver.HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = timeout
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPE, "code_challenge": challenge, "code_challenge_method": "S256",
        "state": state, "access_type": "offline", "prompt": "consent"})
    print("Open this URL to let jobflow read your Gmail (read-only):\n" + url, flush=True)
    if open_browser:
        webbrowser.open(url)
    server.handle_request()
    server.server_close()
    if got.get("state", [""])[0] != state:
        raise GmailError("authorization failed: state mismatch or no response")
    if "code" not in got:
        raise GmailError(f"authorization refused: {got.get('error', ['unknown'])[0]}")
    status, body = http("POST", TOKEN_URL, data=urllib.parse.urlencode({
        "code": got["code"][0], "client_id": client["client_id"], "client_secret": client["client_secret"],
        "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier}).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    tok = net.json_body(status, body, "token exchange")
    if not tok.get("refresh_token"):
        raise GmailError("Google returned no refresh token; remove jobflow's access in your Google "
                         "account settings and run authorize again")
    _save_private(token_file, {"refresh_token": tok["refresh_token"], "scope": tok.get("scope", SCOPE)})


# ------------------------------------------------------------------ reading

def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _html_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", s)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def body_text(payload: dict) -> str:
    """The message's text/plain body, else its text/html body as text."""
    plain, rich = [], []

    def walk(part):
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64(data))
        elif data and mime == "text/html":
            rich.append(_html_text(_b64(data)))
        for sub in part.get("parts") or []:
            walk(sub)

    walk(payload)
    text = "\n".join(plain) if plain else "\n".join(rich)
    # Some senders put HTML entities in the text/plain part too ("the&nbsp;QA Engineer").
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:BODY_LIMIT]


def parse_message(raw: dict) -> Message:
    payload = raw.get("payload") or {}
    headers = {h.get("name", "").lower(): h.get("value", "") for h in payload.get("headers") or []}
    name, addr = parseaddr(headers.get("from", ""))
    try:
        day = dt.datetime.fromtimestamp(int(raw.get("internalDate", "0")) / 1000, dt.timezone.utc).date()
    except (TypeError, ValueError):
        day = dt.date(1970, 1, 1)
    return Message(id=str(raw["id"]), thread_id=str(raw.get("threadId", "")), from_addr=addr.lower(),
                   from_name=name, subject=headers.get("subject", ""), date=day.isoformat(),
                   body=body_text(payload), labels=tuple(raw.get("labelIds") or ()))


class GmailProvider:
    def __init__(self, client_file: Path = CLIENT_FILE, token_file: Path = TOKEN_FILE, http=_http):
        self.client_file, self.token_file, self.http = client_file, token_file, http
        self._token: str | None = None

    def _access_token(self) -> str:
        if self._token:
            return self._token
        client = load_client(self.client_file)
        if not self.token_file.is_file():
            raise GmailError(f"{self.token_file} missing: run python tools/gmail_client.py authorize")
        refresh = json.loads(self.token_file.read_text(encoding="utf-8")).get("refresh_token")
        status, body = self.http("POST", TOKEN_URL, data=urllib.parse.urlencode({
            "client_id": client["client_id"], "client_secret": client["client_secret"],
            "refresh_token": refresh, "grant_type": "refresh_token"}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        if status in (400, 401):
            raise GmailError("Gmail authorization expired or revoked: run python tools/gmail_client.py authorize")
        self._token = net.json_body(status, body, "token refresh")["access_token"]
        return self._token

    def _get(self, path: str, params: dict) -> dict:
        url = f"{API}/{path}?" + urllib.parse.urlencode(params)
        status, body = self.http("GET", url, headers={"Authorization": f"Bearer {self._access_token()}"})
        return net.json_body(status, body, f"Gmail {path.split('/')[0]}")

    def profile(self) -> str:
        return self._get("profile", {}).get("emailAddress", "")

    def find_messages(self, query: str, max_results: int, skip=frozenset()) -> list[Message]:
        """Newest first. Ids in `skip` are neither downloaded nor counted."""
        ids, page = [], None
        while len(ids) < max_results:
            params = {"q": query, "maxResults": 100 if skip else min(100, max_results - len(ids))}
            if page:
                params["pageToken"] = page
            data = self._get("messages", params)
            ids += [m["id"] for m in data.get("messages") or [] if m["id"] not in skip]
            page = data.get("nextPageToken")
            if not page:
                break
        return [parse_message(self._get(f"messages/{urllib.parse.quote(i)}", {"format": "full"}))
                for i in ids[:max_results]]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("authorize")
    a.add_argument("--no-browser", action="store_true")
    sub.add_parser("check")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--max", type=int, default=10)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.cmd == "authorize":
            authorize(load_client(), open_browser=not args.no_browser)
            print(f"saved {TOKEN_FILE.relative_to(ROOT)}")
        elif args.cmd == "check":
            print(GmailProvider().profile())
        else:
            for m in GmailProvider().find_messages(args.query, args.max):
                print(f"{m.date}  {m.from_addr:40}  {m.subject[:80]}")
    except (GmailError, net.NetError) as exc:
        print(f"gmail_client: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
