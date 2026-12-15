# Pitch email format

The user's own format, generalised. `/pitch` drafts every pitch in this shape; `pitch-reviewer` checks it. The skeleton is fixed; the content is always specific to one company and backed by evidence.

The voice is first person ("I"), plain and direct. Follow `../job-application-assistant/03-writing-style.md` (no clichés, no em-dashes in body text, no hype). English unless the company works in another language that the profile declares.

## Variants

| Variant | When | Opener |
|---|---|---|
| **applied** | The company is in `job_search_tracker.csv` with a sent application (`applied_role` set in the outreach row) | Names the role applied for, then: rather than only following up, I looked at their site/product |
| **cold** | A new company from `/prospect` (`pitch_type` contract or job) | One line on why this company (from the research), then: I looked at their site/product |

When `applied_role` is `(role not stated)` (the confirmation email never named it), the opener says "I recently applied to <Company>" and the subject becomes "My application to <Company>: ideas for <domain>". When it lists several roles (`A / B`), name the one closest to the pitch, or "a couple of QA roles".

Both variants share the body. `pitch_type` only changes the close: **job** asks about a role on the team; **contract** offers to help on a contract basis.

## Email 1: the pitch (soft, no offer)

```
Subject: <applied> <Role> application: ideas for <domain>[ and <Product>]
         <cold>    Ideas for <domain>[ and <Product>] from a QA engineer

To: <decision maker(s) with published addresses, see contacts rules>
    (fallback: the company contact form, pasted as plain text)

Hi <First name>,            <- "Hi <Company> team," when no named person

<applied> I recently applied for the <Role> role. Rather than just following up,
I spent some time on <domain>[ and <Product>]. Here are a few quick fixes, and
some ideas for where <the product / your QA> could go next.
<cold> <One sentence: what they do and why it caught my eye, from the research.>
I spent some time on <domain>[ and <Product>]. Here are a few quick fixes, and
some ideas for where <the product / your QA> could go next.

QUICK FIXES

<Area heading, e.g. Customer portal (<Product>) / Performance / UI and UX /
 Google experience / Accessibility / Forms>
- <What I saw, where, with the number>. <Why it matters to them, in one clause>.
- ...

<next area>
- ...

WHAT I COULD ADD

- <Name>: <what I would build for them> <and what it gives them>.
- ...

LinkedIn: <profile URL>

<applied/job>      Happy to talk through any of this.
<cold/contract>    Happy to talk through any of this, or help with it on a contract basis.

Best regards,
<full name from CLAUDE.local.md>
<current job title from CLAUDE.local.md>
WhatsApp: <phone from CLAUDE.local.md>

<footer: compliance.md, e.g. postal address + "If you'd rather not hear from me,
 reply 'no thanks' and I won't write again.">
```

### Rules for QUICK FIXES

- **3 to 7 bullets in 2 to 4 areas.** Fewer, stronger items beat a long list.
- Every bullet is something **anyone could see as a visitor**: a public page, a public login screen, public docs, an app store listing. Never anything that needs an account, a submitted form, a guessed URL, a scan or a load test. (`docs/architecture.md`, Pitches: passive research only.)
- Every bullet carries **a concrete number or exact detail** (5.6 MB PNG shown at 150 px; no "Forgot password" link; 555-01xx number) and its **evidence URL** in the draft's evidence table (below), never in the email body.
- Every bullet was **checked in a browser** before it goes in: `site_audit.py` findings are leads only. Drop anything that does not reproduce.
- Lead with what helps their customers or revenue (a broken flow, a support dead end), then performance, then SEO and polish.
- Tone: helpful colleague, not auditor. No "your site is bad", no scores out of context. One clause on impact, then move on.
- Mark a guess as a guess ("555 numbers are usually placeholders, so it is worth checking...").

### Rules for WHAT I COULD ADD

- **3 to 5 items**, each from `improvement-catalogue.md` and each tied to something specific about this company (their product, their stack from public job ads or docs, a finding above).
- Each item is something the profile shows the candidate has done (the catalogue names the evidence). Interests that are not yet experience are phrased as such, or left out.
- Ideas for the product itself (like a feature) are allowed only when they come straight from a finding, and stay short. The emphasis is quality: tests, automation, release safety.

## Email 2: follow-up 1 (offer a free small fix)

Sent only if there was no reply, about 7 to 10 days after email 1. Same thread (reply to email 1), same recipients, no new subject.

```
Hi <First name>,

A quick follow-up on my note about <domain>. To make it concrete, I'd be glad to
<one small, free piece of work from improvement-catalogue.md "Free small fix",
tied to a finding in email 1>, at no cost, so you can judge the work directly.
It would take me about <N> days and needs nothing from your side except <X / nothing>.

Would that be useful?

Best regards,
<first name>
<footer>
```

- **One** offer, small enough to finish in 1 to 3 days, done entirely on public surfaces or on something they choose to share. Never offer to test their production systems without written permission.
- No new claims; it refers back to email 1.

## Email 3: follow-up 2 (last, soft close)

Only if still no reply, about 10 to 14 days after email 2. Two or three lines: leave the offer open, no pressure, then stop. `[outreach] max_followups` (2) is the hard cap: after it, record `no_response`.

## The draft file

`/pitch` saves each draft as `output/pitches/<company>/pitch-<n>.md` (gitignored):

1. The email exactly as it should be sent (subject, recipients, body, footer).
2. `## Evidence`: a table, one row per claim in the email: claim, evidence URL, how it was checked (browser, site_audit, page text), date.
3. `## Contact`: each recipient with its source URL and, when a key exists, the Hunter/Apollo verification result.
4. `## Review`: the pitch-reviewer's verdict and the fixes applied.
