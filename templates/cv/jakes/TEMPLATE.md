# Template: jakes (CV)

Single-column "Jake's Resume" layout, based on sb2nov/resume and Jake Gutierrez's version (MIT License). Chosen 2026-12-10 for international tech/QA applications.

- **Source extension:** `.tex`
- **Compile command:** `cd cv && pdflatex -interaction=nonstopmode <file>.tex`
  - pdflatex, not lualatex: `\pdfgentounicode=1` (with `glyphtounicode`) is pdfTeX-only and is what gives the ATS a clean text layer.
- **Page limit:** exactly 1 page
- **Fonts:** Latin Modern (`lmodern`, ships with MiKTeX/TeX Live); no bundled fonts
- **Master reference:** `cv/main_example.tex` (fully populated; start every tailored CV from it)

## Structure
Heading (name, title line, one contact line) → Summary → Experience → Technical Skills → Education → Additional (certifications, languages).

## Style rules
- **Commands:** `\resumeSubheading{Company}{Dates}{Title}{Location}` per role, `\resumeProject{Name}` for each project/client within a role, `\resumeItem{...}` for bullets, wrapped in `\resumeItemListStart`/`\resumeItemListEnd`.
- **Dates:** ASCII hyphen with spaces, `Dec 2023 - Present`, `2020 - 2024`. Never `--` (en-dash breaks ATS date parsing).
- **Bold:** at most one bolded phrase per bullet: the tool, metric or outcome the posting cares about.
- **Contact details** are printed as literal text: the email, phone and LinkedIn URL. GitHub is omitted at the candidate's request.
- **Summary:** 3-4 lines max.
- **Page budget (1 page):** about 12 bullets in total across all projects. Tailoring means choosing which bullets stay, by relevance to the posting (see "Relevance-weighted cutting" in `05-cv-templates.md`).

## Pitfalls
- **Ligatures:** `microtype`'s `\DisableLigatures[f]` keeps `fi/ff/fl` out of the text layer. Without it, pypdf reads "effort" as "eort" and ATS keyword matches fail. Keep it in every tailored CV.
- **Bullet symbol:** item lists sit one level deep inside the role list, so the bullet is set through `\labelitemii`, not `\labelitemi`.
- **moderncv-only advice does not apply:** `\cventry`, `\needspace` before entries, the banking colour overrides, lualatex.
- **Escape** `%`, `&`, `#`, `_` as in `05-cv-templates.md`; an unescaped `%` silently eats the rest of the line.
- **Overflow:** cut by relevance first, then shorten the summary. Do not shrink margins or font size below the template's values.
