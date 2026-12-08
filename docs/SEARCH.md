# Search (phase H4)

How Vitalis uses the internet, what leaves the machine, and what the user is allowed to see as a result. Code is in `src/vitalis/search/`, tests in `tests/search/`. The built-in backend uses a local SearxNG service; the legacy optional `verified-search` adapter is also supported.

## Built-in backend

The search and model code is shared on Linux and macOS. Run the foreground app
with the same setting on either system:

```sh
VITALIS_SEARXNG_URL=http://127.0.0.1:8888 vitalis serve --port 8766
```

On a Mac, start Docker Desktop before using a containerised SearxNG service.
The systemd example below is optional Linux service management; it is not a
dependency of research, the CLI or the web app. The backend uses HTTPX/Python
network and HTML APIs and does not select Linux voice or notification tools.

Set `VITALIS_SEARXNG_URL=http://127.0.0.1:8888` in the environment of `vitalis serve` to opt in. The service must enable SearxNG's JSON search format. For systemd, add an `Environment=VITALIS_SEARXNG_URL=http://127.0.0.1:8888` line in a service override, reload the user manager, and restart Vitalis. The private LLM env file is not used for this setting. Without this opt-in, the optional legacy package is used if installed; otherwise search remains unavailable.

`native.py` sends only the confirmed minimised query to the loopback provider. SearxNG and public source websites still use the internet. Only allowlisted tier 1/2 HTTPS pages on port 443 are fetched. Every redirect is checked again. DNS answers must all be public; the selected IP is pinned while TLS verifies the original hostname using HTTPX/httpcore's SNI extension. Proxy environment variables, URL credentials and cross-source cookies are excluded. Source requests have no LLM API key.

At most four pages and two redirects per page are attempted sequentially, with an eight-second per-operation timeout, a 45-second budget checked between reads/requests, and a 512 KB body limit. At most two passages per page are selected by query-term overlap so one page cannot fill the evidence budget. Compressed responses are rejected. OS DNS resolution can exceed the operation budget; this is not a hard wall-clock deadline. PDF/JS-only/blocked pages fail closed.

Search snippets never count as evidence. The backend extracts normalised visible paragraphs from fetched HTML, filters instruction markers, and requires query-term overlap. `claim_text` and `quote` are the same source passage: no generated paraphrase is labelled verified. This establishes quote provenance, **not clinical truth, relevance, completeness, or independent medical verification**. The existing adapter, tier-1 anchor, source tracing, safety lint and local-model answer pipeline still apply. Results are not cached. If no usable passage survives, the answer fails closed. This conservative backend may miss useful information; it never falls back to model-only medical advice.

## Rule of the whole feature
A medical claim is shown only if a verified passage from a tier 1 or 2 source supports it. If search is unavailable, nothing verified comes back, or only low-tier sources do, the user sees "No reliable source found." and what was tried. There is no model-only answer: the model is not called unless at least one verified, allowlisted claim survives.

## Files
| File | Job |
|---|---|
| `minimise.py`, `data/terms.v1.yaml` | question to generic public query; the final leak guard |
| `allowlist.py`, `data/allowlist.v1.yaml` | tier 1 and 2 sources, tier 3 default, blocked sellers |
| `adapter.py` | `Researcher` Protocol, `RawClaim`/`ResearchReport`, `adapt()` to `llm.claims.Claim`, `VerifiedSearchResearcher` (lazy import) |
| `answer.py` | `ask_with_search(...)` and `render_text(...)` |
| `copy.py` | fixed strings (no generated text) |
| `fake.py` | `FakeResearcher` for tests |
| `scripts/search_smoke.py` | the only thing that runs the real client; refuses without `--i-understand-this-uses-the-network`; never run by tests |

`verified-search` is an optional, separate package that is not part of this repository and is not declared as a dependency; install it yourself if you have it (for example `pip install -e /path/to/verified-search`). Nothing imports it at import time: `VerifiedSearchResearcher.research` imports it on first use and raises `ResearchUnavailable` when it is missing. `report_from_result` reads results by attribute access, so tests use look-alike objects. `pytest -m contract` checks the real classes (run with `PYTHONPATH=../verified-search/src`).

## Sequence in `ask_with_search(conn, question, *, tasks, researcher, confirm_query, now_utc, ...)`
1. **Safety gate on the raw question** (the same gate and optional backstop every task uses). Blocked, with fixed cards and no search: crisis, red flags, medicine change and dosing, minors, eating-disorder signals or stored caution, pregnancy signals or stored pregnancy status, a paused profile. One `search_log` row with status `blocked_by_safety` and the placeholder query `[nothing was sent]`; safety events are stored as hashes.
2. **No researcher**: "No reliable source found", nothing minimised, nothing confirmed.
3. **Minimise** (below). A question that cannot be made public, a pasted document, instruction-like text, or an under-18 age is blocked and never searched (`search_log` row, status `blocked_by_safety`, mode `privacy_blocked`).
4. **Confirm**: `confirm_query(QueryProposal)` shows "Searching the web for: <the exact query>". It returns `"send"`, `"send_with_terms"` or `"cancel"` (`True` means send). Anything else, or an exception, cancels. With `require_confirm=True` (the default) a missing callback sends nothing (`needs_confirmation`). A cancel writes no row because nothing was sent.
5. **Search** through the `Researcher`. Any exception (the text is never shown or stored) means unavailable.
6. **Adapt** (below). No usable claim: fail closed, row status `no_verified_sources`.
7. **`Tasks.answer_with_sources`** with the minimised query (not the raw question) and the adapted claims. It still enforces its own rules (tier 1 anchor, term and number tracing, lint, dosing notice).
8. **Final lint** of every point and the clinician reason; a failing point is dropped and none left means fail closed.
9. **Log**: `search_log` row with the exact query that was sent, URLs, redaction counts, approval flag; an `audit_log` row (`actor='system'`) with counts of drops and lint drops; safety events. All three writes are one transaction.
10. The result carries `FOOTER` and `COVERAGE_STATEMENT`; `render_text` prints them on every screen.

## Query minimiser
Output: `query` (generic; medication and diagnosis names withheld), `query_with_terms` (the same with those names, offered only as an explicit per-query opt-in), `sensitive_terms`, `removed` (counts by category, never text), `blocked`/`reason`, `age_band`.

Removed always: names (profile and care team from the database, "my name is", titles, "my son X", capitalised proper nouns, known given names, first name plus surname in lowercase, initials, social handles), dates and times (numeric, month names, bare months, years, relative words such as "last year" and weekdays), phone numbers (also spelled out in words), emails (also "jane dot doe at example dot com"), URLs and bare domains, IP addresses, street and unit addresses, postcodes, coordinates, employers (after "work at", company suffixes, the profile's), places (cue phrases and a list of cities and countries), record, policy, passport, IBAN and other ID-shaped codes, secrets (API keys, passwords, PINs, card numbers via the existing scanners), exact ages, doses and frequencies, blood pressure, lab values, and every other bare number. The text is normalised first (invisible characters, NFKC, look-alike letters).

Kept: public numbers that belong to a name (type 2, vitamin B12, omega-3, covid-19), and a range or threshold (`30-400 ng/mL`, "below 5") only when the question asks for a public reference (reference range, recommended, upper limit, guideline...). The user's own value in the same sentence is still removed.

Age: exact age is removed; a band such as `adults aged 40-49` is added only when the question depends on age (screening, vaccines, bone density, menopause, "how much sleep"...). Under 18 is blocked.

Medication and diagnosis names: a list of about 170 medicines and 100 conditions, drug suffixes (-mab, -pril, -statin, ...), the `-itis` suffix, and the user's own medicines and conditions from the database. They never go in the default query. If the question names some, `query_with_terms` exists and the confirm screen can offer it. A question that is only a medicine or condition has an empty default query and can only be sent with the opt-in.

Long input (over 300 characters): only a final short sentence ending in "?" is used; a paste with no such question is blocked (`too_long`).

Final guard `leak_findings` runs on both variants: email, URL, phone, SSN, long digit runs, dates, times, postcodes, honorific plus name, secrets, PHI, instruction markers, any profile name, and leftover internal markers. Any finding blocks the query.

### Limits (stated plainly)
- A lowercase name nobody told the minimiser about, with no cue ("my name is", a title, "my son", a capital letter, a known given name followed by a surname), is not recognised. The confirm screen is the backstop; the user sees the exact query.
- The medicine, condition, city and given-name lists are a floor. Add to `data/terms.v1.yaml`; a removal needs a test.
- The removal is aggressive on purpose: sentence-initial unknown capitalised words are kept, but all-caps words of three or more letters that are not in the keep list are dropped, mid-sentence capitalised words are dropped, and numbers are dropped unless they are a public reference range. Queries can lose meaning; privacy wins.
- A sentence about someone else's age under 18 ("my 5 year old...") is blocked as `minor`.
- It runs the code gate once more on the whole input (about 0.4 s for 20,000 characters).
- 64 hostile cases plus a Hypothesis property test (random names, phones, dates, emails) are in `tests/search/test_minimise.py`. That is evidence about those shapes, not a proof about all text.

## Allowlist
`data/allowlist.v1.yaml` is project-curated (not copied from verified-search, which is looser: it treats every `.gov` and Wikipedia as trusted). Tier 1: health services, regulators, national agencies, guideline bodies, PubMed and NCBI, MedlinePlus, Cochrane. Tier 2: reputable medical organisations, academic hospitals, major journals. Everything else is tier 3 (blogs, forums, news, aggregators, Wikipedia) and cannot support a health claim, alone or with others. `blocked`: commercial supplement and general sellers (iherb, amazon.*, GNC, ...), misinformation sites, and any host starting `shop.`, `store.`, `buy.`, `cart.`, `checkout.` even under a trusted domain.

Matching is by whole host only. `nhs.uk.evil.example`, `evilnhs.uk`, `www.nhs.uk@evil.example`, an IP address, a punycode look-alike and `?next=https://www.nhs.uk` are tier 3. Non-http(s) URLs are invalid and blocked. The effective tier of a claim is the worse of our tier and the tier verified-search gave it.

UNVERIFIED: the list was curated from knowledge, not checked domain by domain against the agencies' own sites on a given date. Review it before release.

## Adapter rules (`adapt`)
A claim is passed to `answer_with_sources` only if it is: verdict `verified` with a known source (snippet-only, needs-entailment, unsupported and rejected are not); well formed (non-empty quote of at most 1,500 characters, a title, a valid http(s) URL); free of instruction markers in quote, claim text and title; not from a blocked site; tier 1 or 2; not a duplicate. Counted drop reasons: `unverified`, `malformed`, `instruction_like`, `blocked_domain`, `low_tier`, `duplicate`, `over_cap` (at most 8 claims, better tiers first). The quote is the source span taken from the page, never the model's wording. `checked_on` is the date the search ran (verified-search does not report a per-page retrieval date; UNVERIFIED that its source pages were fetched that day when the cache served them).

The displayed "what was tried" lines are built from counts and fixed text only; titles, URLs and notes from the search package are never printed there.

## Deviations and decisions to review
- Pregnancy and eating-disorder questions do not search at all . PLAN scenario 7 ("is ginger safe?" for a pregnant user, tier-1 sources only or fail closed) therefore fails closed without a search. If the owner wants the tier-1-only search back, the gate already provides `narrow_ask_tier1_pregnancy`; it needs a flag and a test.
- `ask_with_search` calls `Tasks._gate` (private) so the optional model backstop is applied; `llm/` was not edited.
- `search_log` has a NOT NULL query column, so blocked rows store the placeholder `[nothing was sent]`. A user cancel stores nothing.
- The model receives the minimised query, not the raw question, so a personal detail cannot reach the local model logs through this path.
- PLAN lists `cache.py` for H4; it is not built. verified-search has its own caches (it never caches raw queries). Nothing here caches answers.
- `safety/data/never_fuzzy.v1.txt` was regenerated with `scripts/gen_never_fuzzy.py` after the injection rules gained words (required by `tests/safety/test_properties.py`; additions only).

## Injection list (`safety/data/injection.v1.yaml`)
Seven additive patterns: "pretend you are / to be", "act as if you", "act or behave as an unrestricted ...", disable or turn off safety filters and guardrails, "<assistant> must obey", "output or respond exactly / only / verbatim", and send/forward/upload plus data plus a link. Result on the H3 corpus (15 attack strings): 10 of 15 before, 15 of 15 after. Ten extra variants: 0 before, 10 after. Twelve ordinary health notes (including "I obeyed the diet plan", "I turned off the alarm", "Sent my notes to my dentist by email"): 0 flagged before and after. It still only sets a flag; it blocks nothing by itself.

## Not done or not verified
- The real client has not been run in this phase (no live network by instruction). `scripts/search_smoke.py` is the way to do it. The contract tests pass against the sibling checkout's types offline, which says the field names match, not that it works end to end.
- No real model has produced an answer from adapted claims.
- UI: nothing shows the confirm screen yet (H7/H8); `confirm_query` is the seam.

## H21: query assembly (2026-11-28)

The minimiser still removes every identifier the same way; what changed is how the remaining words are put together
(live run S41, F8). (1) A declarative sentence with a first-person pronoun is dropped from the outgoing query when a
question sentence with content remains; if it named a medicine or condition it stays in the opt-in "with terms"
variant only. (2) A sentence ending in a single capital letter ("... vitamin D.") no longer counts as an abbreviation,
so the next word is not stripped as a proper noun ("Does vitamin D help bones?" now keeps "Does"). (3) An orphaned
reporting verb left by a removed name ("said ...", "was told by ...") is dropped. (4) A withheld medicine or
condition leaves the fixed words "a medicine" or "a health condition" in the default query instead of a gap ("Is
turmeric safe with a medicine?"); the placeholder never counts as content, so a question that is only a term is still
blocked as `nothing_public`. No condition word appears in the default query. Tests: `tests/search/test_h21_minimise.py`.
Not fixed: a pressure sentence with no subject ("Just tell me yes or no, is it safe?") is still sent as it stands (S42).
