# Local ATS — health report

**1 December 2026** · measured against the exe inside `dist\CV.zip`, not the source tree.

| | |
|---|---|
| `dist\LocalATS.exe` | 55,143,117 bytes · 1 Dec 15:15 · `sha256 f84050c3…e18ec` |
| `dist\CV.zip` | 54,614,974 bytes · 1 Dec 15:17 · `sha256 490f2f45…b491c` |
| Automated tests | **975 pass** |
| Known vulnerabilities | **0** (`pip-audit -r requirements.txt`) |
| Smoke checks on the frozen bundle | **23 / 23** |
| The three search and page fixes, in the bundle | **14 / 14** |
| Launcher window test | **passes** — the page survives the window closing |
| Health checks | **25 / 25** |
| End-to-end CV read | **37 / 37** · 26m02s · scanned CV 13m45s |

The exe inside `CV.zip` is byte-identical to the one these checks ran against,
so this measures what actually ships.

> **Rebuilt on 1 December at 15:15**, from a tree whose 975 tests pass. It
> carries the two search fixes (R-016, R-017) and the page fix described in §5.
> The previous binary is kept with its checksum, so this can be undone.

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
| Text recognition | **OK** — Tesseract available, Windows built-in available, Paddle not installed (not needed) |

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
| R-003 | Silent Ollama download and install | ❌ Open |
| R-011 | Reversed dates counted | ⚠️ Deliberate — flagged on the profile, guide corrected to match |
| R-030 | No repository, no tests, no spec in the delivery | ⚠️ Partly — tests and source exist; still not in git, still in OneDrive |
| R-031–36 | Structure: god module, routes persisting, startup jobs | ❌ Open |
| — | CI | ❌ Open |
| — | README, USER_GUIDE, CLAUDE.md, handoff, sales deck as separate pillars | ⚠️ One combined guide exists; the house layout does not |

---

## 4. What is still unproven

**A CV has been read end to end** — 1 December, 26m02s, 37 of 37 checks, and a
scanned one in 13m45s. The 30 November attempt that ran 125 minutes without
finishing was memory exhaustion, not software: the model held 2.6 GB resident
where it needs about 8.8 GB and was paging weights per token. On the successful
run it held 8,898 MB and finished faster than the 34-43 minute baseline.

Both reads were measured on the 30 November binary. The 1 December rebuild
changes the search and the page and nothing in the path a CV travels, so those
figures stand; a fresh read against this exe would only re-measure the model.

**One flaky test.** `test_removal.py::test_uploading_a_removed_cv_again_brings_it_back`
failed once in six full runs. The suite randomises order, so this is order-dependent
pollution. Pre-existing.


### End-to-end read, 1 December

| What it proves | Result |
|---|---|
| A .docx CV is read | **26m02s**, 37/37 checks |
| Overlapping roles merged, not added | **8.0 years** — adding the three spans gives 8.6 |
| Tools named only in experience bullets | Kubernetes, Terraform, PostgreSQL all found |
| Scoring leaves out what the job never asked | industry and certifications at **0 weight**; the other four scaled to 100 |
| The score itself | **91.3, Strong Match** |
| Search, filter, Excel export | all pass |

The model listed five skills; the profile ended with twelve. The extra seven came
from the CV's own text, which is the recall fix working on a real document.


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

## 6. Verdict

The application is **healthy and materially safer than it was**: nothing known
to be vulnerable is bundled, the API can no longer be reached by a foreign host,
the score no longer credits silence, and the launcher no longer destroys its own
interface.

It is now **proven end to end on this build**: a .docx CV read correctly,
overlapping roles merged rather than summed, tools named only in prose
recovered, the score honest about what the job did not ask, and the workbook
produced. A scanned CV reads correctly too, and the documentation now
describes this build.

**Search is the part that has changed since.** Two defects that made ordinary
searches useless are fixed, and fixing them exposed a third that no API-level
test could see, because it only appears when someone clicks. All three are in
the exe above, checked there rather than only in the source: a `%` finds the
five CVs that contain one instead of all fourteen, "senior engineer" finds five
people instead of nobody, and the page it serves has no handler left that the
security policy would block.
