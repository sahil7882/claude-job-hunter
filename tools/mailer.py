#!/usr/bin/env python3
"""Provider-agnostic mail interface (docs/architecture.md, Sending).

The sending provider is still undecided, so commands and the reply watcher talk to
this module, never to a provider directly:

  provider = mailer.get_provider("gmail")      # [watcher] mail_provider
  provider.find_messages(query, max_results)   # -> list[Message], newest first

`draft()` and `send()` belong to Phase 5 and raise until a provider is chosen.
`FileProvider` reads messages from a JSON file, for dry runs and tests.
"""
from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Message:
    id: str
    thread_id: str
    from_addr: str          # bare address, lowercased
    from_name: str
    subject: str
    date: str               # YYYY-MM-DD (the provider's received date)
    body: str               # plain text, untrusted
    labels: tuple[str, ...] = field(default_factory=tuple)

    @property
    def from_domain(self) -> str:
        return self.from_addr.rpartition("@")[2]

    def to_dict(self) -> dict:
        return asdict(self)


class MailProvider(Protocol):
    # `skip`: message ids the caller already has. They are left out and do not count
    # towards max_results, so repeated calls work through a backlog.
    def find_messages(self, query: str, max_results: int,
                      skip: Collection[str] = frozenset()) -> list[Message]: ...


class SendingDeferred(NotImplementedError):
    pass


def draft(*_args, **_kwargs):
    raise SendingDeferred("sending is deferred (docs/architecture.md, Sending): no provider chosen yet")


def send(*_args, **_kwargs):
    raise SendingDeferred("sending is deferred (docs/architecture.md, Sending): no provider chosen yet")


class FileProvider:
    """Messages from a JSON list of Message fields. The query is ignored: the file
    stands for what the provider's search would have returned."""

    def __init__(self, path: Path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(f"{path}: expected a JSON list of messages")
        self.messages = [Message(**{**m, "labels": tuple(m.get("labels") or ())}) for m in data]

    def find_messages(self, query: str, max_results: int,
                      skip: Collection[str] = frozenset()) -> list[Message]:
        return [m for m in self.messages if m.id not in skip][:max_results]


def get_provider(name: str, **kwargs) -> MailProvider:
    if name == "gmail":
        import gmail_client
        return gmail_client.GmailProvider(**kwargs)
    if name == "file":
        return FileProvider(kwargs["path"])
    raise ValueError(f"unknown mail provider {name!r}")
