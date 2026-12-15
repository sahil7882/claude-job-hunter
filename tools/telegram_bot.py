#!/usr/bin/env python3
"""Send jobflow alerts to one Telegram chat through the Bot API.

Setup, once:
  1. In Telegram, talk to @BotFather: /newbot, then copy the bot token.
  2. Put it in .env (gitignored) as TELEGRAM_BOT_TOKEN=...
  3. Send your new bot any message, then run:
       python tools/telegram_bot.py chat-id
     and put the printed id in .env as TELEGRAM_CHAT_ID=...
  4. python tools/telegram_bot.py test

Alerts go only to TELEGRAM_CHAT_ID (the allowlist): plain text, no Markdown/HTML
parsing, link previews off, so text quoted from an email cannot format or hide links.
Only api.telegram.org is contacted. The token never appears in output or errors.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
HOSTS = {"api.telegram.org"}
MAX_TEXT = 4096
TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{30,}")
CHAT_RE = re.compile(r"-?\d{1,20}")


class TelegramError(Exception):
    pass


def load_env(path: Path = ENV_FILE, environ=None) -> dict:
    """Environment variables, with KEY=VALUE lines from .env filling the gaps."""
    env = dict(os.environ if environ is None else environ)
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return env


class Bot:
    def __init__(self, token: str, chat_id: str | None, http=None):
        if not TOKEN_RE.fullmatch(token or ""):
            raise TelegramError("TELEGRAM_BOT_TOKEN is missing or not a bot token (see --help)")
        if chat_id is not None and not CHAT_RE.fullmatch(str(chat_id)):
            raise TelegramError("TELEGRAM_CHAT_ID must be a numeric chat id (see --help)")
        self._token, self.chat_id = token, chat_id
        self.http = http or (lambda m, u, **kw: net.request(m, u, allowed_hosts=HOSTS, **kw))

    @classmethod
    def from_env(cls, env: dict | None = None, http=None, need_chat=True) -> "Bot":
        env = load_env() if env is None else env
        chat = env.get("TELEGRAM_CHAT_ID")
        if need_chat and not chat:
            raise TelegramError("TELEGRAM_CHAT_ID is not set (run: python tools/telegram_bot.py chat-id)")
        return cls(env.get("TELEGRAM_BOT_TOKEN", ""), chat, http)

    def _call(self, method: str, payload: dict | None = None) -> dict:
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        try:
            if payload is None:
                status, body = self.http("GET", url)
            else:
                status, body = self.http("POST", url, data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            data = net.json_body(status, body, f"Telegram {method}")
        except net.NetError as exc:
            raise TelegramError(str(exc).replace(self._token, "<token>")) from None
        if not data.get("ok"):
            raise TelegramError(f"Telegram {method}: {data.get('description', 'not ok')}")
        return data

    def send(self, text: str) -> None:
        if not self.chat_id:
            raise TelegramError("no chat id configured")
        text = text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"
        self._call("sendMessage", {"chat_id": self.chat_id, "text": text,
                                   "disable_web_page_preview": True})

    def recent_chats(self) -> list[dict]:
        chats = {}
        for upd in self._call("getUpdates").get("result") or []:
            chat = (upd.get("message") or {}).get("chat") or {}
            if "id" in chat:
                chats[chat["id"]] = {"id": chat["id"], "type": chat.get("type"),
                                     "name": chat.get("username") or chat.get("title") or chat.get("first_name")}
        return list(chats.values())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("test", help="send a test message")
    sub.add_parser("chat-id", help="list chats that messaged the bot")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.cmd == "test":
            Bot.from_env().send("jobflow: Telegram alerts work.")
            print("sent")
        else:
            chats = Bot.from_env(need_chat=False).recent_chats()
            print(json.dumps(chats, indent=2) if chats else "no messages yet: send your bot a message first")
    except TelegramError as exc:
        print(f"telegram_bot: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
