# Hacker News 'Who is hiring?': URL reference

Board hosts (a posting URL on any of these belongs to `hn-hiring-search`):
- `news.ycombinator.com`
- `hn.algolia.com`

API source: the HN Algolia API (`https://hn.algolia.com/api/v1`), reading the latest monthly 'Ask HN: Who is hiring?' thread.
Implementation: `tools/remote_boards.py`, class for `hn-hiring`.
