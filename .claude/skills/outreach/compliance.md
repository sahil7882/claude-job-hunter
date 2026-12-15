# Cold email compliance (first draft, not legal advice)

The **recipient's country** decides the rules (`docs/architecture.md`, Compliance). `/pitch` looks up the company's country here, records the rule it applied in the outreach row (`compliance_rule`), and adds the footer the rule needs. When in doubt, use the strict pattern.

## Every pitch, every country

- 1:1 and written for this company. No mail merge, no tracking pixels, no link shorteners.
- Honest subject and real identity: the candidate's name, role and phone in the signature.
- An opt-out line in every email, follow-ups included: `If you'd rather not hear from me, reply "no thanks" and I won't write again.`
- Opt-outs are permanent: `python tools/outreach.py suppress <address or domain>`. `outreach.py` refuses a suppressed contact.
- Record where each address was found (`contact_source_url`). No guessed or pattern-built addresses: an address goes in only if the company or the person published it, or Hunter/Apollo returns it **with a source** (see below).
- At most 2 follow-ups (`[outreach] max_followups`).
- Keep only the data the pitch needs (India's DPDP Act 2023 covers personal data processed here).

## By country

| Rule id | Recipient market | Allowed by email? | Footer / extra |
|---|---|---|---|
| `us-canspam` | United States | Yes, B2B | Postal address + opt-out line |
| `uk-pecr` | United Kingdom | Yes, to a corporate address, if relevant to the person's role | Opt-out line; a sole trader counts as a consumer: use the contact form |
| `eu-strict` | Germany, Austria, Poland, Italy, Denmark | **No cold email.** Use the company contact form or a LinkedIn message | n/a for email; the same text minus the footer goes in the form |
| `eu-standard` | Other EU / EEA countries | Yes, B2B, relevant to the role, corporate address | Opt-out line; a short "why you're receiving this" line is good practice |
| `ca-casl` | Canada | Only to an address **conspicuously published** by the company or person, with no "no unsolicited email" notice, and relevant to their role | Opt-out line + postal address; keep the source URL |
| `au-spam` | Australia, New Zealand | Same conspicuous-publication rule | Opt-out line + who you are |
| `strict-default` | Everywhere else | Published, relevant address only | Opt-out line + postal address |

**Hunter/Apollo results:** an address they *found on a public page* (they return the source) counts as published; an address they *predicted from a pattern* does not, and is never used for `ca-casl`, `au-spam` or `eu-strict`. For other rules a pattern address with a "valid" verification is allowed only as a fallback when no published address exists, and the draft's Contact section says so.

## Postal address

`us-canspam`, `ca-casl` and `strict-default` need a postal address in the footer. It comes from the setting `outreach.postal_address` (`python tools/config.py get outreach.postal_address`); `/pitch` refuses to draft those emails while it is empty and asks the user to set it in `config/settings.local.toml`. A city alone is not a postal address.
