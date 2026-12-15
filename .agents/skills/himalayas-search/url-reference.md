# Himalayas: URL reference

Board hosts (a posting URL on any of these belongs to `himalayas-search`):
- `himalayas.app`

API source: Himalayas' public search API (`https://himalayas.app/jobs/api/search`), always called with `country=India` so it returns only jobs open to candidates in India.
Implementation: `tools/remote_boards.py`, class for `himalayas`.
