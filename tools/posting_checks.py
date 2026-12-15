#!/usr/bin/env python3
"""Content checks on scraped postings, used by tools/scrape_state.py.

Two scraper bugs found in the 2026-12-11 test run motivate this module:

1. **Wrong company.** freehire served one posting's text (one publisher's "QA
   Engineer") under two unrelated employers. Dedup compared only company + title,
   so all three survived. `signature()` gives each description a MinHash text
   fingerprint; postings whose text matches under *different* companies are
   resolved by `company_in_text()`: the one whose company the text names is kept.

2. **Employers headquartered in India** are out of scope (Remote Location Gate in
   04-job-evaluation.md), while a foreign company hiring through its Indian
   subsidiary or partner is in scope. A name like "Acme India Pvt Ltd" fits both,
   so nothing is dropped here: `india_hq_hints()` returns quoted evidence for
   /rank to verify against the employer's own site.

Pure functions, standard library only, no network.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

NUM_HASHES = 32
SHINGLE = 5
MIN_WORDS = 40          # shorter texts are too generic to fingerprint
SAME_TEXT = 0.7         # estimated Jaccard similarity at or above which two texts match
_PRIME = (1 << 61) - 1
# Fixed (a, b) pairs: the signature must be stable across runs because it is stored.
_COEFFS = [(int.from_bytes(hashlib.blake2b(f"a{i}".encode(), digest_size=8).digest(), "big") % _PRIME | 1,
            int.from_bytes(hashlib.blake2b(f"b{i}".encode(), digest_size=8).digest(), "big") % _PRIME)
           for i in range(NUM_HASHES)]

_LEGAL = {"inc", "incorporated", "ltd", "limited", "llc", "llp", "plc", "gmbh", "ag", "sa", "sas", "bv",
          "nv", "oy", "ab", "as", "aps", "corp", "corporation", "co", "company", "pvt", "private",
          "pte", "pty", "srl", "spa", "kg", "group", "holdings", "the"}
_GENERIC = {"global", "digital", "tech", "technologies", "technology", "labs", "software", "systems",
            "solutions", "services", "consulting", "international", "data", "cloud", "health", "media",
            "security", "network", "networks", "remote", "online", "partners", "studio", "studios",
            "ventures", "capital", "india", "first", "smart", "united", "american", "national"}

INDIAN_CITIES = (r"bengaluru|bangalore|mumbai|pune|hyderabad|chennai|gurgaon|gurugram|noida|"
                 r"new\s+delhi|delhi|ahmedabad|kolkata|jaipur|kochi|cochin|surat|chandigarh|indore|"
                 r"coimbatore|thiruvananthapuram|trivandrum|mohali|vadodara|nagpur|bhubaneswar")
_HQ_TEXT = re.compile(
    r"(?:head\s*quartered|headquarters?\s+(?:is\s+|are\s+)?(?:located\s+)?|head\s+office\s+(?:is\s+)?|\bhq\b\s*(?:is\s+)?)"
    r"\s*(?:in|at|out\s+of)\s+(?:[\w\s,]{0,30}?)\b(india|" + INDIAN_CITIES + r")\b",
    re.I)
_INDIAN_COMPANY_TEXT = re.compile(r"\b(?:an?\s+)?(?:india[\s-]based|indian)\s+(?:company|startup|firm|"
                                  r"organi[sz]ation|it\s+company|mnc|product\s+company)\b", re.I)
_INDIAN_SUFFIX = re.compile(r"\b(?:pvt\.?|private)\s*(?:ltd\.?|limited)\b|\bLLP\b", re.I)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _fold(text))


def signature(text: str | None) -> str | None:
    """MinHash signature of a description as a hex string, or None when too short."""
    toks = words(text or "")
    if len(toks) < MIN_WORDS:
        return None
    shingles = {" ".join(toks[i:i + SHINGLE]) for i in range(len(toks) - SHINGLE + 1)}
    hashed = [int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big") for s in shingles]
    mins = [min((a * h + b) % _PRIME for h in hashed) & 0xFFFFFFFF for a, b in _COEFFS]
    return "".join(f"{m:08x}" for m in mins)


def similarity(sig_a: str | None, sig_b: str | None) -> float:
    """Estimated Jaccard similarity of two signatures; 0.0 when either is missing or malformed."""
    if not sig_a or not sig_b or len(sig_a) != len(sig_b) or len(sig_a) != 8 * NUM_HASHES:
        return 0.0
    same = sum(sig_a[i:i + 8] == sig_b[i:i + 8] for i in range(0, len(sig_a), 8))
    return same / NUM_HASHES


def company_tokens(company: str | None) -> list[str]:
    return [w for w in words(company or "") if w not in _LEGAL]


def company_in_text(company: str | None, text: str | None) -> bool | None:
    """Whether the text names the company. None when there is no company or no text.

    Matches the company name without legal suffixes ("Northwind Media Inc." -> "northwind media"),
    or its first word when that word is distinctive (4+ letters, not a generic word
    such as "Global" or "Digital"): "Contoso Security Group" matches "Contoso".
    """
    toks = company_tokens(company)
    body = " " + " ".join(words(text or "")) + " "
    if not toks or body.strip() == "":
        return None
    if f" {' '.join(toks)} " in body:
        return True
    first = toks[0]
    return len(first) >= 4 and first not in _GENERIC and f" {first} " in body


def india_hq_hints(company: str | None, text: str | None) -> list[str]:
    """Evidence that the employer may be headquartered in India, for /rank to verify.

    Never a verdict: a foreign company's Indian subsidiary ("Acme India Pvt Ltd") is
    in scope, so each hint says what to check.
    """
    hints = []
    if company and _INDIAN_SUFFIX.search(company):
        hints.append(f"company name {company!r} is an Indian legal entity (Pvt Ltd / LLP): "
                     "check whether its parent is headquartered outside India")
    for pattern in (_HQ_TEXT, _INDIAN_COMPANY_TEXT):
        m = pattern.search(text or "")
        if m:
            quote = " ".join(m.group(0).split())
            hints.append(f"posting text says {quote!r}")
    return hints
