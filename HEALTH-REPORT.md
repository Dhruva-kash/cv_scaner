# Local ATS — health report

**9 December 2026** · measured against the exe inside `dist\CV.zip`, not the source tree.

| | |
|---|---|
| `dist\LocalATS.exe` | 91,553,880 bytes · 9 Dec 15:17 · `sha256 7986463d…f3ab` |
| `dist\CV.zip` | 90,868,135 bytes · 9 Dec 15:22 · `sha256 a2b061e6…97e27` |
| Automated tests | **1,018 pass** |
| Tesseract, carried inside the exe | **13 / 13** — in the archive, resolved, and reading a scan |
| Known vulnerabilities | **0** (`pip-audit -r requirements.txt`) |
| Smoke checks on the frozen bundle | **23 / 23** |
| The fixes, checked inside the bundle | **28 / 28** — search 14, Ollama consent 8, repair work 6 |
| The refactor, checked inside the bundle | **see §7** — modules, view files, page, row controls, Excel |
| Launcher window test | **passes on this binary** — page in 23 s, survives the window closing, stops clean |
| Health checks | **25 / 25** |
| End-to-end CV read | **37 / 37** · 29m02s · on this binary |
| End-to-end scanned read | **17 / 17** · 26m02s · on this binary, with nothing installed reachable |
| The first run on a clean PC | **every check passed** — on a second PC that had neither Ollama nor Tesseract |

The exe inside `CV.zip` is byte-identical to `dist\LocalATS.exe`, so the rows
above measure what actually ships — and both end-to-end reads have now been
taken on this binary rather than inherited from a predecessor. The 37-check
`.docx` read: 9 December 16:15, 29m02s, with the same 8.0 years, the same twelve
skills and the same 91.3 as the two builds before it (§4). The scanned read: 10
December 11:14, 26m02s, a page of pure pixels turned into a candidate whose
every checkable fact matches the document (§9).

> **Rebuilt on 9 December at 15:17**, from a tree whose 1,018 tests pass, to
> carry Tesseract inside the exe (§9) so a scanned CV can be read on a PC where
> nothing was installed. It grew from 55.2 MB to 91.6 MB, which is what those
> 34 files cost. The 12:35 build it replaces is kept at `dist\previous\` with
> its checksum, and so is the zip that went with it, so either can be put back.
>
> **The 12:35 build** carried the three structural refactors of §7. It behaved
> exactly as the 1 December build did — that is what doing them as moves was
> for — and the §7 checks were re-run against it rather than only against the
> source. Those checks have been run again on this binary: the twelve modules,
> the seven view files, the page and its twelve scripts, the row controls, and
> an Excel export in the house style.
>
> The 1 December build, which these measurements were taken on, carried the
> two search fixes and the page fix of §5 and the Ollama consent, signature
> check and once-only repair passes of §6, each checked in the bundle itself.

---

## 1. Health check

Run on a clean folder so no half-finished job was resumed and no model call was
started. This measures whether the application and its connections are sound,
not how fast a CV reads.

### The application

| Check | Result |
|---|---|
| Starts and answers | **OK** — 16 s |
| Health endpoint | **OK** — HTTP 200, 5 ms |
| The page is served | **OK** — HTTP 200, 164 ms |
| `app.js`, `candidate.js`, `app.css` | **OK** — all HTTP 200 |
| No traceback on startup | **OK** |

### The model connection

| Check | Result |
|---|---|
| Ollama reachable | **OK** — "Connected.", 124 ms |
| `qwen3:14b` installed | **OK** — also `qwen2.5:3b` present |
| Structured output supported | **OK** — the extraction depends on it |
| Handshake latency | **OK** — 60 ms |

### Document handling

| Check | Result |
|---|---|
| Text recognition | **OK** — Tesseract carried inside the exe (§9), Windows built-in available too, Paddle not installed (not needed) |

This matters because Pillow jumped three major versions (10.4 → 13.0) in the
November upgrade. The recognition subsystem still reports healthy. It has not
yet been asked to read an actual scan.

### Data endpoints

Dashboard, candidate search, job descriptions, processing history, exports and
settings all answer **HTTP 200**, between 5 and 25 ms. On an empty database,
which is where an endpoint that assumes data will fail.

### Security

| Check | Result |
|---|---|
| Foreign `Host` header refused | **OK** — HTTP 400 |
| Candidate data refused to a foreign `Host` | **OK** — HTTP 400 |
| Content security policy | **OK** — `default-src 'self'; script-src 'self'; …` |
| `X-Content-Type-Options` | **OK** — `nosniff` |
| `X-Frame-Options` | **OK** — `DENY` |
| No development CORS origin | **OK** — none allowed in the packaged build |

### The machine it ran on

Intel i5-10310U, 4 physical cores, 15.8 GB RAM, no discrete GPU. At the time of
the run the machine was at ~96% CPU from other applications, and 3.0 GB of RAM
was free. That does not affect the results above, but see §4.

---

## 2. What was asked for, and what was delivered

| # | Request | Status |
|---|---|---|
| 1 | Hold off sleep during a long run | ✅ Done — verified against the OS, held and released in the frozen build |
| 2 | Rebuild the exe | ✅ Done |
| 3 | Read one real CV through the exe | ✅ Done — 34m04s, 30/30 checks, matched the October baseline |
| 4 | Fix the skills recall gap | ✅ Done — tools named only in prose are found; reaches stored profiles on launch |
| 5 | A readme with tech stack and user manual, as a Word doc | ✅ Done |
| 6 | Merge them into one document | ✅ Done |
| 7 | Regenerate the readme from the merged content | ✅ Done — README is the single source, `scripts/build_guide.py` builds the guide |
| 8 | Fix the defects, cut duplicates to pointers | ✅ Done |
| 9 | Run the scanner as a user and find gaps | ✅ Done — found a release blocker |
| 10 | Fix the launcher bug | ✅ Done — proven on the shipping build |
| 11 | Batch 1 — security and correctness | ✅ Done — 8 fixes |
| 12 | Batch 2 — scoring honesty | ✅ Done |
| 13 | Batch 3 — dependency upgrades | ✅ Done — 97 vulnerabilities to 0 |
| 14 | Rebuild and run the verification | ✅ Done |
| 15 | Run the smoke test | ✅ Done — 23/23 |
| 16 | Run the launcher test, repackage the zip | ✅ Done — extracted exe byte-identical |
| 17 | Read one CV through the **new** exe | ✅ Done — 1 Dec, 26m02s, 37/37 checks |
| 18 | Launch, retest the connection, health report | ✅ Done — this document |
| 19 | Test a scanned CV through OCR | ✅ Done — 13m45s, every fact recovered |
| 20 | Fix R-016 and R-017 | ✅ Done — see §5 |
| 21 | Rebuild the exe | ✅ Done — 1 Dec 15:15, 975 tests green first, 23/23 + 14/14 after |
| 22 | Fix what the health report still listed as open | ✅ Done — see §6; the refactors left by choice |
| 23 | Rebuild the exe again, with those fixes | ✅ Done — 1 Dec 17:02, 1,000 tests green first, 6 verification passes after |
| 24 | Read one CV through the new exe | ✅ Done — 1 Dec 17:15, 30m01s, 37/37, identical results to the earlier build |
| 25 | The three structural refactors | ✅ Done — see §7; 1,007 tests, every definition accounted for as a move |
| 26 | Rebuild the exe with them | ✅ Done — 9 Dec 12:35, 1,007 tests green first, then checked in the bundle: §7 |
| 27 | Read one CV through the new exe | ✅ Done — 9 Dec 12:53, 28m33s, 37/37, identical figures to 1 December |
| 28 | Put Tesseract in the bundle | ✅ Done — see §9; 34 files, 13/13 checks in the artefact, 1,018 tests |
| 29 | Read one CV through the new exe | ✅ Done — 9 Dec 16:15, 29m02s, 37/37 on the shipping binary, same figures again |
| 30 | Read a scanned CV through the new exe | ✅ Done — 10 Dec 11:14, 26m02s, 17/17, recognition from the bundle with nothing installed reachable |
| 31 | Check the first run on a PC that never had it | ✅ Done — 10 Dec, a clean second PC, every check passed and none skipped: §9 |

---

## 3. Review findings addressed

| ID | Finding | Status |
|---|---|---|
| R-001 | Known-vulnerable bundled libraries | ✅ 97 → 0; Pillow, python-multipart, starlette, fastapi, uvicorn upgraded |
| R-002 | No Host validation — DNS rebinding | ✅ Host allowlist; foreign host gets 400 |
| R-004 | Development CORS origins in the release | ✅ None allowed once packaged |
| R-005 | No CSP or security headers | ✅ Added |
| R-010 | Unspecified dimensions scored 100% | ✅ Excluded and renormalised |
| R-012 | No working-life cap | ✅ 55 years per role; "1905 – present" no longer counted |
| R-014 | `relevant or total` read 0.0 as unknown | ✅ Fixed |
| R-015 | Scoring weights not validated | ✅ `ge=0`, at least one above zero |
| R-019 | Formula guard, reserved filenames | ✅ Both halves fixed |
| — | Launcher destroyed its own UI on exit | ✅ Found here, fixed, verified |
| R-016 | `LIKE` wildcards not escaped | ✅ Escaped; a search for `%` now finds a percentage, not everyone |
| R-017 | Keyword fallback uses the whole sentence | ✅ Split into terms; "senior engineer" went from 0 results to 5 |
| — | The security policy had silently disabled three controls | ✅ Found here, fixed, tripwire added |
| R-003 | Silent Ollama download and install | ✅ Asks first, and refuses to run a download Windows will not vouch for |
| R-030 | No repository, no tests, no spec in the delivery | ✅ Git repository with the source, the tests and the guide; no candidate data in it |
| — | CI | ✅ `.github/workflows/tests.yml` — the suite and `pip-audit` on every push |
| R-031–36 (startup passes) | Repair work repeated on every launch | ✅ Run once per rules change: 3.6 s → 0.8 ms, and moved out of `main.py` |
| — | A flaky test | ✅ A race in the test, not in the product; it waits on the job, not on a global |
| R-031–36 (structure) | 96 KB god module, 77 KB views.js, two Excel style stacks | ✅ Split into one module per stage and one file per view; one styling stack, with a tripwire against a second |
| R-011 | Reversed dates counted | ⚠️ Deliberate — flagged on the profile, guide corrected to match |
| R-031–36 (routes persisting) | Route handlers commit, and three write a row themselves | ⚠️ Left — the route is the transaction boundary, which is where a commit belongs |
| — | README, USER_GUIDE, CLAUDE.md, handoff, sales deck as separate pillars | ⚠️ Deliberate — one guide was asked for and built; the house layout is not wanted here |

---

## 4. What was measured on a real CV

**A CV has been read end to end** — 1 December, 26m02s, 37 of 37 checks, and a
scanned one in 13m45s. The 30 November attempt that ran 125 minutes without
finishing was memory exhaustion, not software: the model held 2.6 GB resident
where it needs about 8.8 GB and was paging weights per token. On the successful
run it held 8,898 MB and finished faster than the 34-43 minute baseline.

**The same CV has now been read on the shipping exe** — 1 December, 17:15,
**30m01s**, 37 of 37 again, with the model holding 8,805 MB throughout. Every
figure came back identical to the earlier run: the same 8.0 years, the same
twelve skills, the same 91.3. That is what it should do, since this build
changed the search, the page, the launcher and the startup and nothing in the
path a CV travels — but it is now measured rather than reasoned.

**And read a third time, on the 9 December 12:35 build** — 28m33s, 37 of 37,
with the same 8.0 years, the same twelve skills and the same 91.3. That build
carries the structural refactors of §7, which were done as moves; this is the
measurement that says so on the binary itself rather than in the source.

**And a fourth time, on the binary that ships** — the 15:17 build with Tesseract
inside it: 29m02s, 37 of 37, the same three figures again. Four reads now, on
four binaries, across the search fixes, the refactors and the OCR bundling, and
the extracted facts have not moved once.

The scanned CV, 13m45s, was measured on the 30 November binary. The recognition
step has changed since: it no longer runs whatever Tesseract the machine has but
the copy inside the exe, which is measured on its own in §9. The model work
after it is untouched.

**The flaky test is fixed.** `test_removal.py::test_uploading_a_removed_cv_again_brings_it_back`
failed about once in six full runs. The fault was in the test: it waited for
the batch runner's list of working jobs to empty, and that list is global to
the process and empty in the moment between the upload returning and the worker
registering — so the wait could end before the work began, and a job left by
another test could occupy it with something else. It now waits for its own
job's status in the database, which cannot be satisfied early.


### End-to-end read on the shipping exe, 1 December 17:15

A new install: the exe copied into an empty folder with nothing beside it, then
a job description, a CV, scoring, the profile, search, filtering and an export —
the whole of what a recruiter does on their first day with it.

| What it proves | Result |
|---|---|
| A .docx CV is read | **30m01s**, 37/37 checks (36m23s including the job description) |
| Contact details | Freya Lindholm · freya.lindholm@example.no · +47 412 88 907 · Oslo |
| Current role and seniority | Senior Data Engineer at Nordic Freight AS · **Senior** |
| Overlapping roles merged, not added | **8.0 years** — merged ≈7.8, double-counted would be ≈8.4 |
| Tools named only in experience bullets | Kubernetes, PostgreSQL, Terraform all found |
| Education ranked | MSc Computer Science first, BSc Informatics second |
| Certification | AWS Certified Data Engineer – Associate |
| Scoring leaves out what the job never asked | industry and certifications **not scored**; the other four scaled to carry the whole 100 |
| The score itself | **91.3, Strong Match** |
| Search, filter, Excel export | all pass · workbook 24,396 bytes with her score in it |

The model listed five skills; the profile ended with twelve. The extra seven came
from the CV's own text, which is the recall fix working on a real document.

```
skills          78.8% x 41.2 = 32.44
experience     100.0% x 29.4 = 29.41
seniority      100.0% x 17.6 = 17.65
education      100.0% x 11.8 = 11.76
industry       100.0% x  0.0 =  0.00   (the job asked nothing)
certifications 100.0% x  0.0 =  0.00   (the job asked nothing)
```


### The same read on both 9 December exes

Both 9 December builds were put through the identical walk: the exe copied alone
into an empty folder, the same `.docx`, the same job description, the model
warmed first each time so the clock measures reading and not loading. The second
of them is the binary in `CV.zip`.

| | 1 Dec 17:15 | 9 Dec 12:53 | 9 Dec 16:15 — **ships** |
|---|---|---|---|
| Checks | 37 / 37 | 37 / 37 | **37 / 37** |
| The CV read | 30m01s | 28m33s | **29m02s** |
| The job description read | 6m22s | 3m53s | 5m28s |
| Years of experience | 8.0 | 8.0 | **8.0** |
| Skills on the profile | 12, model listed 5 | 12, model listed 5 | **12, model listed 5** |
| Score | 91.3, Strong Match | 91.3, Strong Match | **91.3, Strong Match** |
| Dimensions left unscored | industry, certifications | industry, certifications | **industry, certifications** |
| Workbook | 24,396 bytes | 24,397 bytes | 24,392 bytes |

Every fact came back the same: `Freya Lindholm`, `freya.lindholm@example.no`,
`+47 412 88 907`, Oslo; Senior Data Engineer at Nordic Freight AS; the MSc
ranked above the BSc; the AWS certification; and Kubernetes, PostgreSQL and
Terraform recovered from experience bullets that never list them as skills. The
six component percentages are identical to the digit — 78.8, 100, 100, 100, 100,
100 — and so is the weight redistribution that leaves industry and
certifications out because the job asked for neither.

Only two kinds of number differ across the three runs, and neither is one the
software computed. **The clock**: the reads sit within 1m28s of each other on
the CV and 2m29s on the job description, which is machine load, not code — a CV
read has ranged from 26m02s to 34m04s across builds on this hardware. **The
workbook size**: 24,396, then 24,397, then 24,392 bytes. The earlier files were
not kept, so what differs inside them cannot be shown, and a handful of bytes in
a deflate stream is not evidence of anything; the checks that read the
workbook's contents — the candidate in it, her score in it — pass on all three.

What this is worth saying about: the facts the program extracts did not move
once, across four binaries and three sets of changes — the search fixes, the
twelve-module refactor, and Tesseract going into the bundle. Each of those was
argued to be behaviour-preserving on the path a CV travels, and each time that
argument has been checked against a real document rather than left standing.

### A scanned CV, 1 December

A CV rendered to an image at 200 dpi and saved as an image-only PDF. PyMuPDF
extracts **0 characters** from it, so recognition is the only way in.

| What it proves | Result |
|---|---|
| Text recognition after the Pillow 13 upgrade | **999 characters in 2.7 s**, Tesseract 5.5.3 |
| The same, inside the shipping exe | **999 characters**, logged as "Scanned PDF read with tesseract OCR." |
| A candidate built from a picture | **Marit Solberg** — name, email, phone, location, employer, degree and five skills all correct |
| Time | **13m45s**, the fastest read measured |

Every fact survived the scan, including the spaced phone number and the
certification code `NS-EN ISO 9606-1`.

**Read again on the shipping exe, 10 December 11:14** — 26m02s, 17 of 17 checks,
with recognition coming from inside the exe and nothing installed reachable. The
full result is in §9; the short of it is that a page of pure pixels became a
candidate whose every checkable fact matches the document. The original 30
November document is gone with the scratchpad it lived in, so this was rebuilt
from the facts recorded above — which means the 999-character figure is not
comparable (this page carries more text, and recognised 1,222) while every fact
it had to recover is.

---

## 5. The two search defects, and what fixing them turned up

**R-016 — a typed `%` matched everybody.** SQL's LIKE reads `%` as "anything"
and `_` as "any one character", and whatever was typed went to the database as
written. On the 14 CVs in the working database a search for `%` returned all
14; it now returns the 5 whose text actually contains a percent sign, which is
the same 5 an independent count of the file finds. `C_` no longer matches
"Chen". Every filter that matches on a fragment — location, company, job title,
institution, degree — had the same hole and is fixed with it.

**R-017 — a typed phrase was searched as one string.** "senior engineer" was
looked for as those fifteen characters in a single field, so it found nobody.
The phrase is now split into terms, each one required: the same search returns
the five senior engineers in the database. Filler is dropped ("show me someone
who"), a `"quoted phrase"` is kept whole, and when the model is unreachable the
natural-language box reports which terms it fell back to instead of silently
finding nothing.

**What the verification turned up.** Driving the page in a browser — rather
than the API, as every earlier check had done — showed 132 content security
policy violations. The policy added in batch 1 blocks a handler written as an
attribute, and three had survived it: the row checkbox, the remove button and
the contact links each stopped their click reaching the row that way. Without
them, ticking a candidate to compare or shortlist also opened that candidate's
profile. It was in the shipped exe. The handlers are gone, the row declines
clicks on its own controls instead, and a test over the frontend source now
fails if an attribute handler is ever written again — the check that would have
caught this when the policy went in.

---

## 6. The open items, closed

**R-003 — Ollama was installed silently.** The first time anyone opened Local
ATS it downloaded `OllamaSetup.exe` from the internet into the temp folder and
ran it with `/VERYSILENT`: third-party software put on someone's machine
without a word to them, from a file nothing had checked. It now says what it is
about to fetch, how large it is and what it will do with it, and waits for a
yes — pressing Enter is a no. What arrives is checked against Windows' own
signature verification and deleted unread if that does not come back `Valid`,
so a hijacked download is never run. A signature that is valid but belongs to
someone other than Ollama asks a second time. Downloading a model is asked
about too, with its size, since that is several gigabytes over somebody's own
connection.

The check was run against three real files rather than only against a stand-in:
`notepad.exe` comes back `Valid, CN=Microsoft Windows`, an unsigned binary
comes back `NotSigned`, and a path that does not exist comes back `NotChecked`.
Only the first would be allowed to run.

The shipping exe was then made to believe Ollama was missing — `PATH` scrubbed,
`LOCALAPPDATA` pointed at an empty folder, which is what a first run on a new
machine looks like — and started with its input closed, which is what a
launcher started by anything other than a person gets. It printed the offer,
named the 1.8 GB download and the signature check, asked, took the silence as a
no, pointed at the manual route and carried on starting. **Nothing was
fetched.** That is the fix working in the artefact an end user actually runs,
not in a test double.

**The repair passes ran on every launch.** Re-deriving relevant
experience, re-reading skills out of every stored CV and re-filing every skill
are repairs for data written by an earlier release. They are idempotent, so
after the first run they can only produce what they produced before — yet they
ran over the whole database every time the program opened, before the page
would load. The database now records which version of the rules it has been
through, and they are skipped while it is current. On this database of 14
candidates: **3.6 seconds on the launch after an upgrade, 0.8 ms on every
launch after that.** That is about a quarter of a second per candidate saved on
each launch, so a recruiter with a thousand CVs no longer waits minutes for a
program they have already opened a hundred times. The passes moved out of
`backend/main.py` into `backend/services/maintenance.py` on the way, which
takes sixty lines of business logic out of the startup sequence.

Checked in the bundle as well: the shipping exe was started twice against the
same copy of the working database. The first launch did the repair work and
wrote `1.1.1.465` into the table that remembers it; the second did not repeat
it, and came up in 16 seconds against the first one's 27.

**R-030 — nothing was in version control.** `C:\cv_scaner` is now a git
repository: 127 files — the source, the tests, the README the Word guide is
built from, and the CI workflow. The database, the CVs, the exports, the logs,
the built exe, the generated .docx and `.env` are excluded, because a
candidate's data does not belong in version control and a 55 MB binary that is
rebuilt from this source does not either. The project is not in OneDrive and
was not — that half of the finding was wrong.

**CI.** `.github/workflows/tests.yml` runs the suite and `pip-audit` on every
push, on Windows, which is what this ships on. It takes effect as soon as the
repository is pushed anywhere; nothing is needed from a model server, because
the tests answer every model call themselves.

**What was deliberately left until after the release.** Splitting the 96 KB
reading pipeline and the 77 KB page script, and merging the two Excel styling
stacks, are maintainability work with no effect a user could ever see. They
touch everything, and doing them in the same breath as shipping a verified
binary would have traded a real risk for no visible gain. They were worth doing
with their own verification behind them, which is what §7 is.

---

## 7. The three structural refactors

All three are done. None of them changes what the application computes: the
work was carried out as **moves**, and that claim is checked rather than
asserted — a script compared every definition before and after and found all 87
of the pipeline's present, each in exactly one new module, character for
character identical, and every one of the seven view files byte-identical to
the lines it came from.

### The 96 KB god module

`backend/services/extraction/pipeline.py` was 2,268 lines and did everything
from opening the file to writing the AI summary. It had six stages marked with
banner comments, which is how a file that long stays readable at all, and they
were the seams it has now been cut along:

| Before | After |
|---|---|
| `pipeline.py` — 2,268 lines, 96,541 bytes | `pipeline.py` — 269 lines: the orchestration alone |
| | `persistence.py` 618 · `employment_rows.py` 533 · `profile_fields.py` 220 |
| | `education_rows.py` 186 · `summaries.py` 164 · `skill_rows.py` 129 |
| | `evidence.py` 120 · `llm_extraction.py` 93 · `source_text.py` 48 |
| | `documents.py` 44 · `outcomes.py` 31 |

The import graph is the part that matters. Nothing reaches a row builder or a
repair pass "through the pipeline" any more: `pipeline` is imported for
`process_cv_file` and for nothing else, by one module and the tests. Four
helpers that genuinely are shared between stages — flattening a line,
recognising "present", and the two date-sanity checks — stopped being private
and moved to `source_text.py`, so a sibling importing one is reading an
intentional interface rather than reaching into another module's internals.

One behaviour had to survive exactly: 27 tests replace the summary writer by
patching `pipeline.generate_summary_from_extraction`. `process_cv_file` still
resolves that name through its own module, so those tests needed no change and
still prove what they proved.

### The 77 KB page script

`frontend/js/views.js` was 1,598 lines holding seven unrelated tabs. The
sections were already marked, and the cross-references between them turned out
to be two: the candidate toolbar calls `doExport`, and the comparison view
calls `updateSelectionInfo`. So it is now one file per tab —
`view-candidates.js` 553, `view-settings.js` 508, `view-jobs.js` 196,
`view-compare.js` 135, `view-duplicates.js` 91, `view-exports.js` 87,
`view-analytics.js` 34.

The page loads plain scripts sharing one global scope, with no build step, and
that has not changed: a view may still call another view's function, and
nothing runs while a file is merely being loaded. The split did create one new
way to get it wrong — write the file, forget the script tag, and the tab throws
when somebody clicks it — so **a test now fails if a file in `frontend/js` is
not loaded by `index.html`, or if the page asks for one that is not there.**
The escaping harness no longer has a file list to keep up to date either: it
finds the view files itself, so a view added later is exercised without anyone
remembering.

### The two Excel styling stacks

The candidate database and the comparison report each declared their own
palette, and they had drifted: three different blues for a heading, two greys
for the same cell border, and `C6EFCE` meaning "excellent" in one workbook and
"strongest candidate" in the other. Neither was wrong, which is exactly how
duplicated style goes unnoticed — the disagreement is only visible to a
recruiter who opens both downloads on the same afternoon.

|  | Before | After |
|---|---|---|
| Style objects built outside `styles.py` | 63 | **1** (an alignment that varies per column) |
| Colour literals outside `styles.py` | 59 | **0** |
| Distinct colours, and times written | 25, written 59 times | 23, each written **once** |

`backend/services/excel/styles.py` now holds the house style, with each colour
named for what it *says* rather than for what it is, and the four things both
workbooks do — write a cell with formula injection neutralised, style a header
row, style a data cell, size the columns — written once instead of twice. The
duplicated three-colour score scale, which appeared in full twice in the same
file, is a function that returns a fresh rule, because one rule object attached
to two sheets is a bug openpyxl does not warn about.

**The one visible consequence, stated plainly:** the comparison workbook now
uses the candidate database's blue, grey and title size instead of its own. Its
semantic colours were kept apart on purpose — a requirement met and a
requirement missing are still different shades, and a test asserts it — but a
recruiter who knows the old comparison file will see a different blue in it.
That is the point of merging them: the two files now read as one product.

A tripwire holds the merge in place, in the style this codebase already uses
for the escaping and the security policy: **a `Font`, `PatternFill`, `Border`,
`Side` or `ColorScaleRule` built anywhere but `styles.py`, or a bare six-digit
colour written outside it, fails the suite.** That is how the second stack would
come back, so that is what is watched.

### What was not done, and why

`routes_candidates.py` and its neighbours still call `db.commit()`, and three
route handlers still write a row themselves. Committing at the route is the
transaction boundary, and that is where a transaction boundary belongs; moving
it would be a different design, not a tidier version of this one. It is listed
in §3 as left rather than closed.

### What this was checked against

**1,018 tests pass, nothing fails, nothing is skipped on this machine** — the
1,000 that held the behaviour before, which went untouched, plus seven new ones
that hold the new structure: the six styling tests and the one that fails if a
file in `frontend/js` is not loaded by the page.

The suite only drives the page's string builders, so the page itself was
loaded as well, against a throwaway database so the real one was not opened.
All twelve scripts load, every renderer and both cross-file callers are
defined, each of the seven tabs draws its own content, and **the console is
empty** — no error, no warning, nothing blocked by the security policy.

### Checked inside the exe that ships

Rebuilt 9 December 12:35 and then put through the same questions, because a
refactor that is only right in the source is not yet right.

**What is in the bundle.** The onefile archive was opened and read rather than
assumed. All twelve new Python modules are in it, including `persistence` and
`summaries`, which are imported inside a function rather than at the top of a
file and so are the two PyInstaller could in principle have missed. All seven
view files are in it. **`views.js` is not**, and the running exe answers 404
for it. Nothing of anyone's is: no database, no `.env`, no CV, no name.

**What it does when run.** A copy in an empty folder, so the live database was
never opened — and it was not: `data\ats.db` still carries its 2 November
timestamp. The server came up, served the page and all twelve scripts with the
right byte counts, and every one of the seven tabs drew its own content with
**an empty console**.

**The row controls still behave**, which is the CSP regression this project
has been bitten by once: ticking a candidate selected them and did *not* open
the drawer, clicking the row did open it, and the rendered markup carries no
event-handler attribute at all.

**The Excel writer, in the frozen build.** One synthetic candidate, exported
through the running exe: a nine-sheet workbook whose header fill is `1F3864`
and whose borders are `D0D0D0` — `styles.INK` and `styles.RULE`, the merged
stack, in the binary.

**And a whole CV, through this binary.** The 37-check read of §4 was repeated
on this exe rather than inferred from the source: 28m33s, 37 of 37, the same
8.0 years, the same twelve skills, the same 91.3. A refactor done as a move
should produce identical output on a real document, and it does.

**The way a person actually starts it.** The checks above drive the server
directly, with `--server`, which is not what a user does. So the exe was also
started the ordinary way, with no arguments and nothing on its input, which is
what a double-click gives it: the window came up, found Ollama, spawned the
server, opened the page and reported ready in **23 s**. The starter then
exited — and the page kept serving, which is the launcher defect this project
shipped once and must not ship again: `/` answered 200, the dashboard, the
search and the profile all answered with the candidate the read had just
produced. `Settings > Stop` then **ended it cleanly**, both processes gone and
the port silent.

| | |
|---|---|
| `LocalATS.exe` | 91,553,880 bytes · `7986463d…f3ab` |
| `CV.zip` | 90,868,135 bytes · `a2b061e6…97e27` |
| The 12:35 build these checks first ran on, kept | `dist\previous\` · `4850acd6…fa84` |

The zip holds one entry, `LocalATS.exe`, and extracting it gives back a file
byte-identical to the one above.

---

## 8. What a tester needs before they start

The program is ready to be tested. Three things decide whether a tester's first
hour goes well. Two of them the program now handles itself; the third it cannot,
and it is the one to warn them about.

**Ollama, which the program handles itself.** If it is missing, the launcher
says what it wants to download, names the size, checks the installer's
signature and asks — and takes silence for a no. It then picks the model sized
for that PC, checks the free space and pulls it with the same consent step. A
tester with Ollama already installed, as the machine above had, sees none of
this: the launcher found it and moved on.

**Memory, which it cannot.** The model wants about **8.8 GB resident**. The
one run that failed in this whole project failed here: it held 2.6 GB, paged
weights per token and was still going at 125 minutes. On a PC with 16 GB it
works; on 8 GB it will look broken while being merely starved. This is worth
saying to a tester before they start, not after.

**Tesseract, which used to be a prerequisite and is not one any more.** It is
now carried inside the exe (§9), so a scanned CV can be read on a PC where
nothing was installed. `GET /api/system/ocr` reports which copy is in use, and
on this build it answers `"tesseract_source": "bundled"` with nothing on `PATH`
at all. Anyone who wants their own build instead can still name it in
`TESSERACT_CMD`, which wins over the bundled one.

**The expectation to set, before anything else: a CV takes about half an hour.**
Every read measured here has fallen between 26 and 34 minutes on this hardware,
on the processor, with a 14.8B model. Nothing on the page is broken while that
happens. A tester who expects seconds will report a hang on their first file.

**What has not been tested, stated plainly.** Every measurement in this report
was taken on one machine — the one in §1 — with Ollama already installed and the
model already pulled. The first-run path was *simulated* here faithfully (`PATH`
scrubbed, `LOCALAPPDATA` pointed at an empty folder, input closed, and nothing
was fetched), and it has since been carried out for real on a second PC that had
neither: every check passed, and none came back not applicable (§9).

What that run deliberately stops short of is reading a real CV on that machine,
which needs Ollama, a model and about half an hour. So the half-hour figure and
the 16 GB above are still measured on one machine only — the first-run path is
not.

---

## 9. Tesseract, carried inside the exe

Scanned CVs were read through whatever Tesseract the machine happened to have.
On a PC without it, a scan could not be read at all: ordinary PDFs and `.docx`
files were unaffected, the failure was logged plainly and the OCR status
reported it — but the CV was still unread, and the fix was a separate 100 MB
installer the tester had to find for themselves. It is now inside the exe.

### What went in, and how it was chosen

Tesseract's folder holds 55 DLLs and 658 MB of language data, nearly all of it
for the training tools and for languages nobody here reads. Listing the needed
files by hand would be a guess that goes stale on the next Tesseract release,
so the build **reads `tesseract.exe`'s import tables** and follows them
outwards, keeping only what it actually loads from its own folder and nothing
it takes from Windows.

| | |
|---|---|
| `tesseract.exe` | 1,867,784 bytes · v5.5.3.20260724 |
| Libraries it loads | **33 of the 55** in that folder · 46.8 MB |
| `eng.traineddata` | 4,113,088 bytes |
| `LICENSE`, `AUTHORS` | Apache 2.0 requires them to travel with a redistributed copy |
| In the exe | 52.8 MB of files · **55.2 MB → 91.6 MB**, so they compressed to 36.4 MB |

The largest single file is `libstdc++-6.dll` at 26.4 MB: Tesseract is built
against the MinGW runtime, and half the weight is that. Left out are the 22
DLLs only the training and page-rendering tools use — Cairo, Pango, HarfBuzz,
FreeType, GLib and the rest.

Before a minute was spent on a build, **those exact 34 files were copied into
an empty folder** and run with a PATH holding nothing but Windows. They read
the test image back correctly, which is what made the file list trustworthy
rather than hopeful.

### Where the layout is decided

[`backend/services/ocr/bundle.py`](backend/services/ocr/bundle.py) holds both
halves on purpose: the build asks it what to carry and where to put it, and the
resolver asks it where to look. A folder of its own inside the bundle, so none
of those 33 library names can collide with one the application already carries.
If either side ever moved, the other would move with it.

The resolution order is **configured → bundled → `PATH` → Program Files**. An
explicit `TESSERACT_CMD` still wins, because someone who names a binary means
it. The bundled copy keeps its language data where no stock Tesseract would
look, so it is pointed at it through `TESSDATA_PREFIX` — and never over a value
already set, which would be someone pointing at their own languages on purpose.

`GET /api/system/ocr` now reports `tesseract_source`, so "OCR works" can be
told apart from "OCR works because this machine happens to have Tesseract
installed" — a distinction that is invisible on the build machine and decides
everything on a tester's.

### Checked three ways in the artefact

Reading the archive proves the files shipped; the status endpoint proves the
exe chose them; neither proves recognition works. So the copy the running exe
unpacked was taken and made to read a scan.

| What it proves | Result |
|---|---|
| The files are in the onefile archive | **38 entries** — the exe, 34 DLLs, the language data, the licence |
| The server starts with a PATH holding only Windows | **passes** |
| Which copy it chose | `"tesseract_source": "bundled"` |
| The path it ran | `…\_MEI000046bc2\tesseract\tesseract.exe` — inside its own unpacked bundle, not Program Files |
| The hint a user sees | "Tesseract is carried inside the program; nothing needs installing." |
| A page with no text layer | **0 characters** extractable the ordinary way |
| That same page, through the unpacked copy | **all three lines read back**, with nothing installed reachable |

**13 of 13.** The one thing this could not prove is the case it was built for:
a machine that has never had Tesseract installed. A bare `PATH` and a resolution
order that reaches the bundled copy first were as close as this machine could
get. That case has since been closed on a second PC, further down this
section.

### And the whole way through, 10 December 11:14

Recognition working is not the same as a scanned CV working. The text that comes
out of a picture is not clean text — it carries the odd wrong character — and
the model has to read *that*. So the whole path was run on the shipping exe: a
PDF of pure pixels in, a candidate out, with the server started from an empty
folder on a `PATH` holding nothing but Windows.

| What it proves | Result |
|---|---|
| The engine it chose | `"tesseract_source": "bundled"`, with nothing installed reachable |
| The document | 247,066 bytes, one page, **0 characters** extractable without recognition |
| The read | **26m02s**, recorded as `extraction_method: ocr`, `is_scanned: 1`, warning "Scanned PDF read with tesseract OCR." |
| How good the recognition was | **28 of 28 lines character for character** — 1,222 characters, the only differences double spaces collapsed to single |
| Name, email, location | `Marit Solberg` · `marit.solberg@example.no` · `Stavanger, Norway` |
| The spaced phone number | **`+47 938 21 507`** — the space inside a number survived |
| The certification code | **`NS-EN ISO 9606-1`** exactly, digits, letters and hyphens intact |
| Both employers, with dates | Rogaland Marine Systems AS `2019-03 – present` · Nordsjo Fabrication AS `2015-08 – 2019-02` |
| Experience, from dates on a picture | **11.42 years**, 94 months and 43 months, current role marked current |
| Seniority | **Senior**, from the title |
| The degree | `MSc Materials Science and Engineering`, NTNU Trondheim, 2015, normalised to **Masters, rank 5** |
| Skills | **7**, categorised — all five the document lists, plus both languages |
| Certifications | both, with `IWE International Welding Engineer` dated 2017 |

**17 of 17.** Nothing in this came from a text layer, because there was not one.

Two things in the run's own output were my scripts reading the wrong keys rather
than findings: it printed `seniority=None` where the stored value is `Senior`,
and counted "4 skills" where it had actually counted the four category names
over seven skills. Both were checked against the database directly, which is
what the figures above come from.

### On a PC that never had it, 10 December

Everything above was measured on the machine that built the exe, where Tesseract
was installed anyway. Scrubbing `PATH` is a good imitation of a clean PC, but it
is an imitation: the files are still on the disk. So the case the bundling
exists for was checked where it actually counts.

`first-run-check.ps1` (repo root) was run on a second PC and the result reported
back. It records whether that PC is in fact clean before it checks anything
else, because a pass means nothing otherwise, and it installs and downloads
nothing.

| | |
|---|---|
| Was that PC clean | **yes** — neither Ollama nor Tesseract on it |
| Checks reported not applicable | **0** — so every section ran, thirteen checks rather than the eleven this machine can reach |
| Result | **every check passed, none failed** |

So, on a machine with no other copy to find: the exe started, recognition
reported `"tesseract_source": "bundled"` and resolved inside its own unpacked
folder, the bundled binary read text drawn on that PC, the launcher named its
download and installed nothing when given no answer, and stopping left nothing
running.

Two honest notes about this one. It is the only result in this report not taken
here — it is that machine's own tally, written to `first-run-report.txt` beside
the exe, reported back rather than measured by me. And it does not include a CV
read: that needs Ollama, a model and half an hour, which is why the script
leaves it out.

### What this cost, and one thing it caught

The exe is **36.4 MB larger** — a real cost, paid so that a tester with a
scanned CV does not have to go and find an installer.

The first build of this change also put **`pefile` in the bundle**: reading PE
import tables is how the build picks the DLLs, and PyInstaller reads function
bodies when it follows imports, so a build tool was being handed to end users.
It is excluded by name now, and a test asserts it is not in there. That is 127
KB and no behaviour, but a build tool in a shipped binary is the kind of thing
that stays for years once nobody is looking.

**11 new tests** cover it: the bundle layout, the import walk keeping less than
the whole folder, the licence travelling with the copy, and the resolution
order — including that a configured binary beats the bundled one and that an
existing `TESSDATA_PREFIX` is left alone.

---

## 10. Verdict

The application is **healthy and materially safer than it was**: nothing known
to be vulnerable is bundled, the API can no longer be reached by a foreign host,
the score no longer credits silence, and the launcher no longer destroys its own
interface.

It is **proven end to end on the exe that ships**: a .docx CV read correctly,
overlapping roles merged rather than summed, tools named only in prose
recovered, the score honest about what the job did not ask, and the workbook
produced — 37 checks of 37 on this binary, and every figure the same as the
three builds before it. The bundle checks, the Excel export and the
double-click launch were all re-run on it too, rather than inherited.

**A scan no longer depends on the machine.** Recognition runs from a copy of
Tesseract inside the exe, and the whole path has been run on the shipping binary
with nothing installed reachable: a page of pure pixels became a candidate in
26m02s, with the spaced phone number, the certification code, both employers'
dates, 11.42 years of experience derived from those dates, and all five of the
document's skills (§9). The one prerequisite a tester used to have to go and
find is gone, at a cost of 36 MB. That claim no longer rests on a scrubbed
`PATH` either: the first-run check has been run on a second PC with neither
Ollama nor Tesseract on it, and every check passed with none skipped.

**Search is the part that has changed since.** Two defects that made ordinary
searches useless are fixed, and fixing them exposed a third that no API-level
test could see, because it only appears when someone clicks. All three are in
the exe above, checked there rather than only in the source: a `%` finds the
five CVs that contain one instead of all fourteen, "senior engineer" finds five
people instead of nobody, and the page it serves has no handler left that the
security policy would block.

**The structure has changed since too.** The three refactors that were left
until after the release are done: the 96 KB reading pipeline is one module per
stage, the 77 KB page script is one file per tab, and the two Excel styling
stacks are one. All three were carried out as moves and checked as moves — every
definition accounted for, character for character — so nothing the application
computes was touched. The one thing a user could notice is that the comparison
workbook now wears the same blue as the candidate database.

**Nothing from the review is left open that was worth doing.** What remains is
one design decision the reviewer disagreed with, one documentation layout that
was asked for differently, and the commit that lives at the route handler
because that is where the transaction boundary belongs. The findings that did
matter — the vulnerable libraries, the open host, the missing policy, the score
that credited silence, the search that could not search, the installer that
asked nobody, the repair work repeated on every launch — are all closed, each
with a test that fails without the fix.

The project is now in version control with CI, so the next person to change it
finds out within minutes if they break something, rather than after a rebuild.
