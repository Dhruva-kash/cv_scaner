# Local ATS — AI CV Screening and Candidate Comparison

Local ATS reads CVs for you. You give it a pile of CV files and, if you have
them, cover letters. It reads each one, pulls out the facts a recruiter actually
needs, and puts them in a searchable table. Add a job description and it scores
every candidate against it, showing its working for each one.

Everything runs on your own computer: the CV files, the extracted data, the
database and the AI model.

No OpenAI key. No Anthropic key. No Google key. No CV upload.

**This file is the single source for the documentation.** The Word guide,
`Local ATS - Complete Guide.docx`, is generated from it, so the two cannot drift
apart. Edit this file, then rebuild the guide:

```bash
python scripts/build_guide.py
```

**Part I** is everything you need to use Local ATS, in plain language. Read it in
order the first time; after that it works as a quick reference.

**Part II** is the complete technical documentation: how the application is
built and why, how to run it from source, every configuration setting, how
scoring and duplicate detection work, and the full troubleshooting reference.
Several topics appear in both parts on purpose — Part I to get you working, Part
II for the detail when you need it.

---

# Part I — Using Local ATS

## 1. What Local ATS is

Local ATS turns a folder of CVs into a searchable candidate database with
explainable relevance scores and a formatted Excel workbook. It is not a hiring
decision: it is a way of reading two hundred CVs without reading two hundred
CVs, so that your own time goes on the shortlist instead of on the sorting.

```
Local CV folder
      ↓  PDF / DOCX / TXT / RTF / image parsing, OCR for scans
Document text
      ↓  local LLM, constrained to a JSON schema
Structured candidate facts
      ↓  validation, normalisation, grounding checks
SQLite database (normalised tables)
      ↓  job description requirements
Deterministic ATS score, 0–100, fully explained
      ↓
Search · filter · rank · compare · shortlist · Excel export
```

A recruiter goes from *"I have 500 CVs in a folder"* to *"I have a ranked,
filterable candidate database and a formatted Excel workbook"* without opening a
single file by hand.

**What you get per candidate:** name and contact details, current role and
employer, total and relevant experience (both computed from the employment
dates; relevant counts only roles in the candidate's main field, so it can never
exceed the total), full employment history with computed
durations, education with normalised qualification levels, categorised skills,
certifications, achievements, strengths, gaps, an AI-written summary, a
0–100 relevance score with a line-by-line explanation, and a link back to the
original file.

### What makes it different

- **It runs on your machine.** The AI model is installed locally. No CV, name or
  email is sent to any company, cloud service or API.
- **Every fact shows its evidence.** Hover or open a candidate and you can see
  the exact words on the CV that produced each skill, date and job title.
- **It refuses to invent.** A skill the AI suggests but which appears nowhere in
  the CV text is thrown away rather than scored, and the profile tells you it
  happened.
- **The original is always one click away.** You are never asked to trust a
  summary you cannot check.

---

## 2. Before you begin

You need three things. Two are already on your PC; one is a download.

| What | Why | How |
|---|---|---|
| Windows 10 or 11 | The app is a single Windows program | Already there |
| About 10 GB free disk | The AI model is roughly 9 GB | Check your C: drive |
| Ollama and a model | This is the AI that reads the CVs | See below |

### Installing the AI model

1. Download Ollama from <https://ollama.com> and install it. It is a normal
   installer.
2. Open Command Prompt and run the command below. It downloads about 9 GB, so it
   takes a while on a slow connection.

```bash
ollama pull qwen3:14b
```

That is the whole setup. Local ATS finds Ollama by itself. If you skip this
step, the app still opens and you can browse candidates already read, but it
cannot read new CVs and will tell you so clearly.

**If you would rather not do it by hand**, open Local ATS without installing
anything: it offers to do both steps for you. It shows what it would download,
from where and how large it is, and waits to be told to go ahead — pressing
Enter alone declines the Ollama installer, since that is a program being put on
your computer. What it downloads is checked against Windows' own signature
verification and deleted unread if Windows will not vouch for it. Saying no to
either question leaves the app perfectly usable for everything except reading
new CVs.

> **Why this model?** Smaller models were tried and dropped. They invented
> experience figures, skipped jobs and filed soft skills as technical ones often
> enough that the time they saved was not worth the re-reading. Accuracy was
> chosen over speed deliberately.

---

## 3. How long it takes

> **Please read this first.** On a laptop without a graphics card, one CV takes
> 34 to 43 minutes. This is normal. It is the AI model's speed, not a fault in
> the application, and the app is not frozen while it works.

This surprises people, so it is worth being plain about it. The reading is done
by a 14-billion-parameter AI model running on your processor. That is genuinely
slow work.

| Your hardware | Time for one CV | Ten CVs would take |
|---|---|---|
| A modern graphics card | 5 to 20 seconds | A few minutes |
| Laptop processor only | 34 to 43 minutes | About 6 to 7 hours |

The sensible way to use it on a laptop is to start a batch at the end of the day
and look at the results in the morning.

### You can leave it alone

- **Your PC will not fall asleep mid-run.** While CVs are being read the
  application asks Windows to stay awake, and lets go the moment the run
  finishes. Your screen still turns off normally.
- **Closing the window does not stop it.** The reading continues in the
  background. Closing the browser tab is safe too.
- **A crash or power cut is not a disaster.** Whatever had not been read is
  queued again automatically next time you start. Only the CV being read at that
  exact moment has to be redone.

> **One thing to know:** closing the laptop lid still sends it to sleep, and so
> does choosing Sleep from the Start menu. The app can only prevent the idle
> timer, not a decision you make yourself.

---

## 4. Installing and starting

1. Unzip `CV.zip` wherever you like. Your Desktop or Documents folder is fine.
2. Double-click `LocalATS.exe`.
3. A small window opens, checks what it needs, and opens your browser at the app.

There is no installer and nothing is added to your system. The application keeps
its database, exports and logs in folders beside the program file, so moving or
deleting that folder moves or deletes everything with it.

`LocalATS.exe` starts the server as a separate process with no window of its
own, so closing the small window it opens stops nothing. Starting the program
again finds the copy already running and opens the page on it, rather than
starting a second one.

> **First launch on an existing database:** if you are upgrading from an earlier
> version, the app spends a few seconds bringing stored candidate profiles up to
> date with the current rules. No CV is re-read and no AI is involved. It writes
> a line in its log saying what it changed.

### Stopping it properly

Because it deliberately keeps running in the background, closing the window is
not how you stop it. Go to **Settings** and choose **Stop Local ATS**. If CVs
are being read it says so and asks again before stopping.

---

## 5. Reading your first CVs

### Uploading

Go to **Upload CVs** and choose **Add CVs and cover letters**. Select as many
files as you like, in any order, CVs and cover letters mixed together. Reading
starts straight away.

You do not need to pair anything up by hand. Each document is identified from
its own content, the CVs are read first, and each cover letter is then attached
to the candidate it belongs to. A letter is matched on the first of these that
settles it:

| Signal | Example |
|---|---|
| Uploaded as a pair by hand | the two-file box described below |
| Email address | the letter's address matches the candidate's |
| Phone number | normalised the same way the CV's was |
| A name on the letter | first lines or the sign-off |
| The letter's own filename | `Cover Letter Nils Berg.pdf` |
| The matching CV's filename | `cl2.pdf` belongs to `cv2.pdf`, `John_CoverLetter_PLM.pdf` to `John_Resume_PLM.pdf` |
| Wording shared with one CV | the same employer, town and school as exactly one stored CV, and no other |

A letter it cannot place with confidence is left to one side and shown on the
Processing panel, because a letter on the wrong profile is worse than one
waiting. There is a box there for tying those to the right CV by hand.

Files it can read:

- PDF, including scanned ones, through text recognition
- Word `.docx` files, including template-built CVs using text boxes
- Plain text, RTF and Markdown
- Photos and scans saved as images

Old `.doc` files are not supported; save them as `.docx` first. Anything a scan
leaves out is listed with the reason why.

### Watching it work

The **Processing** panel shows how many files are done, how many succeeded or
failed, which file is being read now, how long it has taken and an estimate for
the rest.

- **One bad file never stops the batch.** Failures are listed with the stage that
  failed and why. **Retry Failed** re-runs only those files.
- **Cancel is immediate.** The CV being read goes back in the queue rather than
  counting as a failure.

### A folder instead of a file picker

For a folder of hundreds, use **Auto-sync a folder** on the same page. Point it
at a folder and it reads whatever appears there, on a timer. A folder that has
not changed never wakes the AI.

---

## 6. Finding the right candidate

### Add a job description

Go to **Job Descriptions**, paste the text or upload the file, and save. The AI
reads it once and pulls out required skills, preferred skills, minimum
experience, seniority, education and industry. Anything it gets wrong you can
correct, and your correction wins.

### Score everyone

Click **Score**. Every candidate is scored against that job in one pass. This is
arithmetic on data already stored, so it takes milliseconds per candidate, not
minutes. No CV is re-read.

### Filter, or just ask

The **Candidates** table is the main workspace: sortable columns, multi-select,
and filters for score, experience, education, degree, institution, location,
company, job title, skills, industry, certification, status and recommendation.

You can also simply describe who you want:

```
Find Python developers with more than 5 years experience
Show candidates with AWS, SQL and fintech experience
Candidates with an MBA and sales experience
```

The AI turns your sentence into a filter, shows you how it understood the
request so you can check it, and the filtering itself is done by the database.
**The AI never sees candidate data when you search.** If it is unavailable the
search falls back to keywords rather than failing, and tells you which words it
searched for.

A few words are treated as a keyword search without troubling the AI at all.
Either way the words are looked for one at a time and a candidate has to match
them all, so `python london` finds a Londoner who knows Python rather than a CV
carrying that exact pair of words. Put `"quotation marks"` around words that
must appear together. Everything you type is searched for literally, `%` and
`_` included.

---

## 7. Looking at one candidate

Click any row. The profile shows the overview, a written summary, skills, a
job-by-job timeline with durations worked out for you, education,
certifications, strengths and gaps, the full score breakdown, and a link to open
the original CV.

Skills are split into **Technical** (programming languages, frameworks,
databases, cloud, software and tools) and **Non-technical** (business and sector
knowledge, working with people, spoken languages). Around 460 known skills are
filed automatically, so a skill the AI put in the wrong place is corrected.
Hovering a skill shows the exact wording used on the CV.

> **Check the review panel.** Near the top of a profile, a yellow panel lists
> anything worth a second look — for example a skill the AI suggested that
> appears nowhere in the CV text, which was discarded rather than counted. This
> is the application telling you where it was unsure. It is worth a glance before
> you rely on a profile.

---

## 8. Comparing and shortlisting

Tick 2 to 5 candidates and click **Compare** for a side-by-side table. The best
value on each job-relevant measure is highlighted, with shared skills, unique
skills, and a requirement-by-requirement matrix.

Set a status, add your own notes, mark the ones worth taking forward, then
export:

| Button | What you get |
|---|---|
| **Export all** | `Candidate_Database.xlsx` — everyone |
| **Export current filters** | `Filtered_Candidates.xlsx` — what you are looking at |
| **Export shortlist** | `Shortlisted_Candidates.xlsx` — the ones you marked |

### Removing someone

Click the **×** beside a row, or tick several and use **Remove CV**. After a
confirmation the candidate is deleted along with everything read from their CV.
If the file was uploaded through the browser the file is deleted too; a file in a
folder of your own is left where it is, and the message tells you which
happened. Candidate codes are never reused, so an old export cannot end up
pointing at a different person.

---

## 9. Understanding the score

The score is out of 100 and is built from six things. Nothing else is considered
— the part of the program that calculates it has no access to a name, an age, a
photograph or an address.

| What is measured | Points | How |
|---|---:|---|
| Skills | 35 | Required skills at full credit, preferred ones at 0.4 |
| Relevant experience | 25 | Years against the minimum the job asks for |
| Seniority | 15 | Their level against the level the job is pitched at |
| Education | 10 | Highest qualification against the requirement |
| Industry | 10 | How much of the industry experience is evidenced |
| Certifications | 5 | Proportion of required certifications held |

Every score explains itself. The profile shows each line's percentage, its
weight, the points it contributed and a sentence saying why, along with what was
matched, what was missing, and what the candidate has that the job did not ask
for:

```
ATS Score 87 / 100          Recommended

Skills          92%  x  35 pts  =  32.20   4 of 5 required skills matched,
                                           plus 2 of 3 preferred
Experience     100%  x  25 pts  =  25.00   8 years meets the 5-year minimum
Seniority      100%  x  15 pts  =  15.00   Senior matches the requirement
Education      100%  x  10 pts  =  10.00   Masters meets the requirement
Industry       100%  x  10 pts  =  10.00   1 of 1 requirement evidenced
Certifications  60%  x   5 pts  =   3.00   no AWS certification found
                                  -------
                                    87.00

Matched:  Python - SQL - AWS - Airflow - 5+ years - Senior - Fintech
Missing:  Snowflake - AWS Certification
Also has: Kubernetes - Terraform - Kafka
```

| Score | What it says |
|---|---|
| 90–100 | Strong Match |
| 80–89 | Recommended |
| 70–79 | Consider |
| Below 70 | Low Match |

**A dimension the job says nothing about is left out of the score**, and the
dimensions it did state are scaled up to carry the whole hundred. A job naming
only skills and experience used to award the other four their full points to
everyone, so a candidate with none of the required skills still reached the
sixties. The breakdown shows such a dimension as "not scored" rather than as a
full bar worth nothing.

The weights and these thresholds can all be changed in Settings, and weights are
renormalised to 100 if they do not add up. Changing them recalculates every score
instantly from stored data — no CV is re-read and the AI is not called.

> **What the score is for.** It is a measure of how well a CV matches a job
> description. It is not a measure of ability, potential or character, and it is
> not a recommendation to hire or reject. You make that decision.

---

## 10. The Excel workbook

Every export is a proper Excel workbook of nine sheets:

| Sheet | What is on it |
|---|---|
| **Dashboard** | Headline numbers, four charts, the top ten |
| **Candidate Database** | One row per candidate, 46 columns |
| **Candidate Skills** | One row per skill, with its category |
| **Employment History** | One row per job, with duration worked out |
| **Education** | One row per qualification |
| **ATS Analysis** | Every part of every score, matched and missing |
| **Certifications** | One row per certification |
| **Data Quality** | Anything flagged as worth checking |
| **Processing Log** | Every file, its result and timing |

Each sheet is a real Excel table with autofilter, frozen headings, and sized and
wrapped columns. Scores are
colour-coded and also carry a word ("Excellent", "Strong", "Moderate", "Low"),
so the workbook still reads correctly in black and white or for anyone who finds
colour hard to distinguish.

---

## 11. Privacy

This was the point of building it this way. Candidate data is some of the most
sensitive information an organisation handles.

- The AI runs on your computer. No CV, name, email or phone number is sent to any
  outside service.
- CV files stay where they are. Nothing is copied unless you enable
  `COPY_CV_INTO_STORE` or upload through the browser.
- The database is a single file on your disk.
- The only outbound connection the application makes is to your own model server.
- The app answers only to your own machine. Nobody else on your network can reach
  it, and it refuses any request that arrives under another name: a page on a
  website cannot point a name it owns at your computer and read your candidates
  through the browser.
- Every response carries a content security policy and the headers that go with
  it, so the page cannot load a script from anywhere but itself and cannot be
  framed by another site. Nothing in the page runs from an attribute either —
  the policy would block it, so every control is wired up in a script file and
  a test over the source keeps it that way.
- The packaged build allows no browser origin at all. The development ones are
  present only when running from source.
- The web page loads nothing from the internet — no fonts, no scripts, no images.
- Full CV text is never written to the log, and emails and phone numbers are
  masked in it. The whole behaviour is off unless `LOG_CV_TEXT=true`.
- Company proxy settings are deliberately ignored, so an inherited proxy cannot
  route candidate data off the machine.

CV files are also treated as untrusted, because they arrive from outside.
Filenames are cleaned, file paths are confined to the chosen folder, symlinks
that escape it are refused, any markup inside a CV is stripped before it is
shown, and a spreadsheet cell beginning with
`=`, `+`, `-` or `@` is quoted so a candidate's name can never run as a formula
when you open the export.

Configurable in Settings: database location, CV directory, export directory and a
retention period.

---

## 12. When something goes wrong

| What you see | What to do |
|---|---|
| "The local model server is not reachable" | Ollama is not running. Start it, then try again. |
| "The AI model is not downloaded yet" | Settings → AI model → Download and use, or run `ollama pull qwen3:14b` |
| It seems frozen, nothing is happening | Almost certainly normal. One CV takes 34 to 43 minutes on a laptop. Check the Processing panel for elapsed time. |
| A CV failed: "only N characters could be read" | It is a scan with no text in it. Check Settings shows text recognition available, then use Retry Failed. |
| A `.doc` file was skipped | Open it in Word and save as `.docx`. The old format is not supported. |
| A candidate is missing a skill on their CV | Check the review panel on the profile. Unusually written skills can be missed; the evidence links show what was read. |
| Excel will not open the export | Close the file if it is already open, and check you have disk space. |
| The browser shows a "Not Found" message | Another program is using the usual address. The app moves to a free one and prints it in its window — use that address. |
| The first launch after an update is slow to open | Expected, once. A new version improves how CVs are read, so it brings the stored profiles up to the new rules — about a quarter of a second per candidate, without re-reading a single CV. Every launch after that skips it. |

Section 32 has the full reference, including the settings each fix involves.

---

## 13. What it does not do

Said plainly, so nobody has to guess:

- It does not decide who to hire, or who to reject.
- It does not measure ability, potential or personality.
- It does not read anything that is not written on the CV.
- It does not rank anyone on a personal or protected characteristic.
- It does not promise the model read every CV perfectly. That is exactly why
  every fact carries its evidence and the original file is always one click away.

### Known rough edges

These are understood and being worked on. If you meet one, it is already known
rather than a new discovery:

- A few unusual job titles come through shortened.
- A skill written as two things joined together can lose one half.
- Length of service on a stored profile is worked out when the CV is read and
  does not keep counting up afterwards.

---

# Part II — Technical reference

## 14. Technology used

| Layer | Technology |
|---|---|
| Language | Python 3.11 |
| Web framework | FastAPI 0.165 with Uvicorn 0.54 |
| Interface | Plain HTML, CSS and JavaScript — no framework, no build step |
| Database | SQLite via SQLAlchemy 2.0 |
| Images and OCR | Pillow 13, Tesseract or the Windows engine |
| AI model | Qwen3-14B, run locally through Ollama |
| AI interface | Any OpenAI-compatible server (Ollama, LM Studio, vLLM, llama.cpp) |
| PDF reading | PyMuPDF |
| Word reading | python-docx |
| Text recognition | Windows built-in OCR, or Tesseract / PaddleOCR |
| Excel output | openpyxl |
| Skill matching | RapidFuzz |
| Settings and validation | Pydantic 2 |
| Packaging | PyInstaller, one file, no installer |
| Tests | pytest — 1,018 automated tests |

---

## 15. What it does

The overview, the pipeline and what you get per candidate are in
[section 1](#1-what-local-ats-is).

---

## 16. Architecture

The single most important design rule:

| Layer | Responsibility |
|---|---|
| **Local LLM** | *Understanding.* Reading CV prose, extracting facts, reading job descriptions, writing summaries, translating a recruiter's phrase into filters. |
| **Python** | *Everything countable.* Experience durations, ATS scores, weights, ranking, filtering, aggregation, Excel generation. |

The model never computes a number that reaches the recruiter. It is asked not to
calculate total experience at all; Python derives that from employment dates by
merging overlapping intervals, so two concurrent roles are not double-counted.

### Why that split matters

A language model that adds up dates will sometimes get it wrong, silently, and
differently each run. The same candidate would score 84 one day and 79 the next.
Here, given the same facts and weights, the score is always identical, and every
component can be traced to the arithmetic that produced it.

### Getting more out of the same model

The model is only as good as what reaches it, and only as trustworthy as what
is checked afterwards. Five things happen around the call, none of which costs
a model call:

- **Reading order.** A two-column CV read straight off the file interleaves the
  columns - a job title, then a skill, then the employer, then the next skill -
  and no model can untangle that. Lines are grouped into columns by their
  position on the page and each column is read top to bottom.
- **Contact details come from the document.** A model that drops a letter from
  an address gives the recruiter a bounced e-mail, so the address and phone
  number found in the CV text win over the model's version of them.
- **Grounding.** A skill that appears nowhere in the CV is discarded. Employers,
  job titles and institutions are checked the same way, but flagged rather than
  deleted: a real role is worth more than a tidy profile.
- **Dates that run backwards** are named on the profile and read in the order
  they were meant, since a transposed pair is a typing slip far more often than
  a claim; nothing is added quietly, because the flag says so. A span longer
  than a working life &mdash; 55 years in one role &mdash; is not counted at
  all, whether it runs backwards or forwards.
- **A worked example** in the prompt shows the model where the boundaries are:
  employer against job title, two promotions as two entries, an achievement
  against a responsibility.

### A second look at a doubtful section

One pass over a whole CV asks the model to fill nineteen arrays at once, and
when a 14B model slips it slips in recognisable ways. Four checks run against
the result, in code:

| Check | What it suggests |
|---|---|
| An experience heading, but no roles | the section was skipped |
| Half the roles have no start date | the dates were not read |
| Far more date ranges in the text than roles extracted | roles are missing |
| An education heading, but no qualification | the section was skipped |

When one fires, **that section alone** is read again: a short schema, the CV
text, the extracted section, and one question - what is missing or wrong -
with the model's reasoning switched on. The result replaces that section.

A CV that passes the checks costs exactly one model call, as before. A doubtful
one costs one more, which is the point: the extra work goes where the doubt is.
A review that comes back empty or unusable leaves the first reading alone, so a
second look can improve a section but never empty it. Turn it off with
`PROCESSING_REVIEW_DOUBTFUL=false` to make every CV cost exactly one call.

### Guarding a small local model

Local models are smaller than hosted ones, so the pipeline assumes imperfect
output and defends against it:

| Risk | Defence |
|---|---|
| Invalid JSON | Fence stripping, reasoning-block removal, brace balancing, literal repair, truncation recovery, then one constrained repair round trip |
| Missing fields | Every nested object marks its keys `required` in the JSON schema, with `null` an allowed value, so a constrained model emits the key rather than skipping it |
| Runaway output | Arrays carry `maxItems`; unbounded lists let a small model pad for thousands of tokens, which dominates latency on CPU inference |
| Invented skills | Every extracted skill is checked against the CV text before it is stored. Skills that appear nowhere are discarded and reported, because skills carry the largest scoring weight |
| Invented quotations | Each evidence quote is located in the source text and marked verified or not |
| Wrong experience | Recomputed from dates; the model's claim is kept only as a claim, and a mismatch raises a data-quality flag |
| Miscategorised skills | A canonical skill table assigns the category, overriding the model |
| Prompt injection inside a CV | Instruction-shaped passages are neutralised before the model sees the text, and the recruiter is told the CV contained them |
| One bad CV | Each file has its own transaction and error boundary; failures are logged per file and the batch continues |

### Project layout

```
cv_scaner/
├── backend/
│   ├── api/                  FastAPI routes and request models
│   ├── core/                 config, logging, security, hardware detection
│   ├── database/             engine, session, schema creation and migrations
│   ├── models/               SQLAlchemy ORM entities (22 tables)
│   ├── schemas/              Pydantic contracts + JSON Schema for the model
│   ├── prompts/              five separate prompt templates
│   ├── services/
│   │   ├── cv_parser/        PDF, DOCX, TXT, RTF, folder scanning
│   │   ├── ocr/              Tesseract (carried inside the exe) / PaddleOCR / Windows
│   │   ├── llm/              provider interface + Ollama, LM Studio, vLLM, llama.cpp
│   │   ├── extraction/       the CV pipeline, one module per stage
│   │   ├── normalization/    dates, skills, education, seniority, validators
│   │   ├── ats/              scoring engine and dashboard analytics
│   │   ├── matching/         job descriptions, search, candidate detail, comparison
│   │   ├── duplicate_detection/
│   │   ├── excel/            one styling stack, workbook builder, export service
│   │   ├── batch/            batch runner with retry and cancellation
│   │   └── maintenance.py    repairs a stored database after a rules change
│   └── main.py
├── frontend/                 dependency-free SPA (no CDN, no build step), one file per view
├── .github/workflows/        the suite and pip-audit, on every push
├── scripts/                  synthetic CV generator
├── tests/                    1,018 tests
├── data/                     SQLite database and saved settings
├── cv_uploads/               default CV folder, includes generated samples
├── exports/                  generated Excel workbooks
├── first-run-check.ps1       checks a built exe on a PC that has never had it
├── .env.example
├── requirements.txt
├── docker-compose.yml
└── run.py
```

**Why a dependency-free frontend rather than React?** For a privacy tool it
matters that the page makes zero external requests: no CDN, no font server, no
telemetry, and it works with the network cable pulled. There is no build step to
break, and the API is plain REST, so a React rewrite later is a drop-in
replacement rather than a migration.

### One module per stage

Reading a CV was one 96 KB module, and the page was one 77 KB script. Both were
coherent, and both had stopped being navigable: a change to how a degree's year
is read meant scrolling past employment, skills, contact details, persistence
and the summary writer to find it. They are now split along the seams that were
already there.

`backend/services/extraction/` — the stages the orchestrator runs in order:

| Module | What it does |
|---|---|
| `pipeline.py` | The orchestration alone: `process_cv_file` and the cover-letter path |
| `outcomes.py` | What a reading ends as — the error and the outcome record |
| `documents.py` | Stage 1: parse the file, defang anything instruction-shaped |
| `llm_extraction.py` | Stage 2: ask the model, validate the reply against the schema |
| `employment_rows.py` | Stage 3a: roles, and the four ways a role is half-found |
| `education_rows.py` | Stage 3b: qualifications, and which year a lone year is |
| `skill_rows.py` | Stage 3c: skills, canonicalised and checked against the CV |
| `profile_fields.py` | Stage 3d: contact, name, current role, claimed years |
| `source_text.py` | Shared: flatten a line, recognise "present", catch a bad date |
| `evidence.py` | Each stored fact traced back to the line of the CV it came from |
| `persistence.py` | Stage 4: write the candidate, plus the repair passes |
| `summaries.py` | Stage 5: the optional AI summary, and what rejects one |

`frontend/js/` — one file per tab: `view-candidates.js`, `view-jobs.js`,
`view-compare.js`, `view-analytics.js`, `view-duplicates.js`,
`view-exports.js`, `view-settings.js`. They are plain scripts sharing one
global scope, exactly as before, so a view may still call another's function;
`index.html` loads each one, and a test fails if a file on disk is not loaded.

`backend/services/excel/styles.py` — the house style for both workbooks. The
candidate database and the comparison report each used to declare their own
palette, and the two had drifted apart; every colour, font, fill and border is
now named once, for what it says rather than for what it is.

### Source control

The project is a git repository. What is tracked is the source, the tests, the
guide and the build definition — 127 files. What is not tracked, and must never
be, is anything belonging to the people whose CVs have been read: the database,
the CV folder, the exports and the logs, along with `.env` and the 92 MB exe
that is built from this source. `.gitignore` holds the full list.

`.github/workflows/tests.yml` runs the suite and the dependency audit on every
push, on Windows, which is what this ships on. It needs no model server, and
the tests that want something a clean machine has not got — Tesseract for a
scan, Node for the page — skip themselves and say why.

---

## 17. Requirements

- **Python 3.10 or newer** (developed on 3.11)
- **A local LLM server** (see section 5)
- **Roughly 6 GB of RAM free** for the smallest useful model, more for larger ones
- **OCR for scans and photos of CVs** — nothing to install. The exe carries
  Tesseract inside it. Running from source, Windows 10 and 11 fall back to
  their built-in OCR, and Tesseract or PaddleOCR are used when installed —
  needed on macOS and Linux.

---

## 18. Installation

```bash
git clone <this repository> cv_scaner
cd cv_scaner
python -m venv .venv
```

Activate the environment:

```bash
.venv\Scripts\activate
```

```bash
source .venv/bin/activate
```

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Then start it:

```bash
python run.py
```

Then open <http://127.0.0.1:8742>. If port 8742 is taken, the application picks
the next free port and says so in the log, naming the program that holds it. The
interactive API documentation is at `/docs`.

Create your configuration:

```bash
copy .env.example .env
```

```bash
cp .env.example .env
```

### OCR

Only needed for CVs that are pictures rather than text: scanned PDFs, photos or
scans saved as images (`.png`, `.jpg`, `.tif`, `.bmp`, `.webp`), and a scan
pasted into a Word file.

**Running the exe, there is nothing to install.** It carries Tesseract inside
it — the binary, the 33 libraries it loads and the English language data — and
prefers that copy over anything on the machine. `GET /api/system/ocr` reports
`"tesseract_source": "bundled"` when it is using it.

**Running from source, install it**, because the bundled copy only exists in a
built exe:

- **Windows** — install from <https://github.com/UB-Mannheim/tesseract/wiki>, then set `TESSERACT_CMD` in `.env` if it is not on `PATH`.
- **macOS** — `brew install tesseract`
- **Linux** — `sudo apt install tesseract-ocr`

`TESSERACT_CMD` wins over the bundled copy either way, so a build of your own
can be used in place of it.

The Settings page reports whether OCR is actually available and which copy is
in use. Without any, a scanned CV fails with a clear message rather than being
stored empty.

What the build puts in, and how it decides, is
[`backend/services/ocr/bundle.py`](backend/services/ocr/bundle.py): it reads
`tesseract.exe`'s import tables and takes only the libraries it actually loads
— 33 of the 55 in that folder — rather than a list that would go stale. Apache
2.0 requires the licence to travel with a redistributed copy, so `LICENSE` and
`AUTHORS` go in too.

---

## 19. Installing a local LLM

Any OpenAI-compatible server works. Ollama is the simplest.

### Ollama (recommended)

Install from <https://ollama.com>, then pull a model:

```bash
ollama pull qwen3:14b
```

Ollama serves at `http://localhost:11434/v1`, which is the default in `.env`.
`LocalATS.exe` downloads the model suited to the PC by itself on first launch.

Either model can also be downloaded from inside the application:
**Settings → AI model** shows both with their size, accuracy rating and whether
they fit this PC's memory and free disk. **Download and use** downloads one with
a progress bar and switches to it as soon as it is installed; **Use this model**
switches to one that is already downloaded. A model larger than this PC's memory
can still be downloaded after accepting a warning; only too little free disk
stops a download, and the button then says how much is needed and how much is
free. The sidebar says when the model in use has not been downloaded yet.

### LM Studio

Load a model, start the local server, and set:

```
LLM_PROVIDER=lmstudio
LLM_BASE_URL=http://localhost:1234/v1
```

### vLLM

```bash
python -m vllm.entrypoints.openai.api_server --model Qwen/Qwen3-14B-Instruct --port 8000
```

```
LLM_PROVIDER=vllm
LLM_BASE_URL=http://localhost:8000/v1
```

### llama.cpp

```bash
./llama-server -m qwen3-14b-q4_k_m.gguf --port 8080
```

```
LLM_PROVIDER=llamacpp
LLM_BASE_URL=http://localhost:8080/v1
```

llama.cpp's server offers JSON mode but not full JSON-schema constraint, so the
adapter falls back to schema-in-prompt with validation and repair.

---

## 20. Choosing a model for your hardware

**Two models are offered, both top tier.** Settings shows them side by side with
the download size, an accuracy rating and whether each fits this PC.

| Model | Ollama tag | Weights | Needs |
|---|---|---|---|
| Qwen3-30B-A3B | `qwen3:30b-a3b-instruct-2507-q4_K_M` | 18.6 GB | 24 GB+ RAM, or a 24 GB GPU |
| Qwen3-14B | `qwen3:14b` | 9.3 GB | 16 GB RAM, or a 12–16 GB GPU |

Both are 4-bit builds. Qwen3-30B-A3B is a mixture-of-experts model: 30B total
parameters but only about 3B active per token, so it is quicker than its size
suggests once loaded. Qwen3-14B is dense: every parameter runs for every token,
so it is slower per token but needs far less memory.

**Nothing smaller is offered any more.** Qwen3-8B, Qwen3-4B, `qwen2.5:3b`,
Llama 3 and Mistral 7B invented experience figures, skipped roles and filed soft
skills as technical ones often enough that the time they saved was not worth the
reading. An installation still pointed at one of them is moved to the model that
fits, by `LocalATS.exe` on its next launch, and Settings says so meanwhile.
A model you configure by hand in `.env` is left alone.

**Accuracy comes first:** the more accurate model is chosen when it fits, even
when it is slow, and a model split between a small GPU and system RAM still
counts as fitting. On a CPU, Qwen3-14B takes roughly 34 to 43 minutes per CV.
A download is only blocked by a full disk: a model larger than this PC's memory
can still be downloaded once the warning is accepted.

Sizing compares quantised weight size against detected memory with headroom for
the KV cache and the operating system. It is **not** a benchmark: throughput
depends on your runtime, context length and storage speed, and has not been
measured on your machine.

### Speed, honestly

Expect roughly:

| Hardware | Time per CV |
|---|---|
| Modern GPU with the model resident | 5 to 20 seconds |
| CPU only, 14B model, one CV at a time (measured: i5-10310U, 4 cores, 15.8 GB) | 34 to 43 minutes |
| CPU only, 30B-A3B model, one CV at a time (only ~3B parameters active) | 8 to 30 minutes |

CPU-only inference is genuinely slow. This is the model's speed, not the
application's. The defaults are set for it:

- `PROCESSING_CONCURRENCY=1`. On a CPU a second CV only queues behind the first
  inside the model server. Raise it on a machine with a GPU.
- `LLM_TIMEOUT=7200` seconds per request, so a slow CPU still finishes a long CV
  on the 14B model.
- If the model server stops answering, a batch pauses after three CVs in a row
  fail, instead of failing every remaining file. Start the server and click Retry.

Extraction happens **once per CV**. Changing the job description or the scoring
weights afterwards never re-reads a CV and never calls the model.

---

## 21. Starting and stopping

Starting, stopping and what happens to an interrupted run are in
[section 4](#4-installing-and-starting). Running from source is in
[section 18](#18-installation).

---

## 22. The recruiter workflow

### Uploading a pile of CVs and cover letters

**Upload CVs → Add CVs and cover letters** takes any number of files, in any
order and any mixture, and starts reading at once. There is nothing to pair up by
hand: every document is classified from its own content, the CVs are read first,
and each letter is then attached to the candidate it belongs to. A pile arriving
as `cv1, cv2, cv3, cl1, cl2, cl4, cv4, cl3` ends up on the right four profiles.

A letter is matched on the first of these that settles it:

| Signal | Example |
|---|---|
| Uploaded as a pair by hand | the two-file box described below |
| Email address | the letter's address matches the candidate's |
| Phone number | normalised the same way the CV's was |
| A name on the letter | first lines or the sign-off |
| The letter's own filename | `Cover Letter Nils Berg.pdf` |
| The matching CV's filename | `cl2.pdf` belongs to `cv2.pdf`, `John_CoverLetter_PLM.pdf` to `John_Resume_PLM.pdf` |
| Wording shared with one CV | the same employer, town and school as exactly one stored CV, and no other |

The last one only counts when there are several CVs to compare against: with one
CV every shared word looks distinctive, and two documents from the same
profession share plenty. Two documents must share at least two names — a person,
an employer, a town, a school — that no other CV contains, and win by a clear
margin. Otherwise the letter is left unattached and shown on the Processing
panel, because a letter on the wrong profile is worse than one waiting: use the
**tie a cover letter to a CV by hand** box for those, and the letter is attached
to that CV's candidate whatever it says.

A letter that names an employer but no role is not lost either: the employer is
shown under **Applied For** instead of "Not stated". A letter that refers to
"the advertised role" without naming it leaves the field empty rather than
recording "advertised".

### Watching the run

The **Processing** panel shows processed, successful, failed and remaining
counts, the current file, elapsed time and an estimate. **Cancel** stops the CV
being read straight away and puts it back in the queue.

**One failed CV never stops the batch.** Failures are listed with the stage that
failed and why, and **Retry Failed** re-runs only those. Closing the application
mid-run is safe: what it had not read is queued again the next time it starts.

### A folder instead of a file picker

**Auto-sync a folder**, on the same page, watches a folder on this machine and
reads whatever appears in it, on a timer. That is the way to process a folder of
hundreds: point it at the folder, and an unchanged folder never wakes the model.

### Step 3 — Add a job description

Go to **Job Descriptions**, paste the text or upload a file, and save. The model
reads it once and extracts required skills, preferred skills, minimum
experience, seniority, education and industry requirements. You can correct
anything it got wrong; your edits win.

### Step 4 — Score

Click **Score**. Every candidate is scored against the job in one pass. This is
pure arithmetic over stored data and takes milliseconds per candidate.

### Step 5 — Review and filter

The **Candidates** table is the main workspace: sortable columns, pagination,
multi-select, and a filter panel covering score, experience, education, degree,
institution, location, company, job title, skills, industry, certification,
status and recommendation.

You can also just describe what you want:

```
Find Python developers with more than 5 years experience
Show candidates with AWS, SQL and fintech experience
Candidates with an MBA and sales experience
```

The model translates the phrase into a structured filter, shows you how it read
your request, and Python runs that filter in SQL. **The model never sees
candidate data during a search.** If it is unavailable, the search degrades to a
keyword search rather than failing.

A phrase is split into terms before it reaches SQL. Filler words — *show me
someone who* — quantities left over from *5+ years*, and anything shorter than
three characters are dropped, since as a fragment they match inside unrelated
words; a `"quoted phrase"` is kept whole, and at most twelve terms survive.
Every surviving term has to be found: an AND across the terms, an OR across the
places each is looked for, which are the name, job title, company, both
summaries, location, skills, employment history and the stored CV text. If the
phrase is nothing but filler it is searched for as written rather than
abandoned, because a search with no filter at all would answer with everyone.

Terms are matched literally. The `%` and `_` of SQL's own pattern syntax are
escaped before the query runs, so a search for `100%` finds a percentage and a
search for `legacy_table` finds that name — rather than, as both once did,
everybody.

### Step 6 — Open a candidate

The profile shows the overview, AI summary, skills, a chronological employment
timeline with computed durations, education, certifications, strengths and gaps,
the full ATS breakdown, source evidence for each fact, and a link to open the
original CV.

Skills are split into **Technical** — programming languages, frameworks,
databases, cloud, software and tools, technical practices — and
**Non-technical** — business and sector knowledge, working with people, spoken
languages. A canonical table of about 460 skills decides the category, so a
model that files "AWS" as technical is corrected to cloud. A skill the table does
not hold is categorised from its own wording rather than dumped in "technical":
"Cross-cultural communication" is a soft skill, "Tender management" is business
knowledge, and a single word shaped like a product name ("Rhino3D") is software.
Hovering a skill shows the exact wording used on the CV.

### Step 7 — Compare

Select 2 to 5 candidates and click **Compare** for a side-by-side table with the
strongest value on each job-relevant metric highlighted, plus common skills,
unique skills, and a requirement-by-requirement matrix.

### Removing a CV

On the **Candidates** page, click the **×** beside a candidate's row, or tick
several and use **Remove CV** in the toolbar; an open profile has its own
**Remove CV** button. After a confirmation, the candidate is
deleted with everything read from their CV: details, scores, notes, the stored
CV text and any cover letter. The CV and cover letter **files are deleted too**
when they sit in the application's own CV folder (`cv_uploads\uploads`, where
browser uploads land); a file in a folder of your own is left exactly where it
is, and the message says which happened. Only the file's fingerprint is kept,
so the next folder run does not quietly add the candidate back; uploading the
file again on **Upload CVs** brings it back.
Candidate codes are never reused, so an old export or note cannot end up
pointing at a different person.

### Step 8 — Shortlist and export

Set statuses, add notes, shortlist candidates, then export:

- **Export all** → `Candidate_Database.xlsx`
- **Export current filters** → `Filtered_Candidates.xlsx`
- **Export shortlist** → `Shortlisted_Candidates.xlsx`

---

## 23. How the ATS score works

The six dimensions, the worked example and the recommendation bands are in
[section 9](#9-understanding-the-score).

---

## 24. Fairness and recruitment safety

The score is a **job-relevance indicator, not a hiring decision.** The recruiter
makes the decision.

The engine reads only six things: skills, experience, seniority, education,
industry and certifications. This is enforced structurally, not by policy. The
data structure passed to the scorer has no field for a name, an email, a
location, an age, a gender, or any other protected or irrelevant characteristic,
so none of them can reach the calculation. A test asserts that this structure
contains exactly the permitted fields and fails if one is ever added.

Alongside that:

- Extraction prompts forbid inferring or recording protected characteristics.
- Summary and gap-analysis prompts forbid mentioning them.
- The natural-language search filter has no field one could land in; a query
  mentioning one has that part ignored and the job-relevant remainder translated.
- Two candidates with identical qualifications produce byte-identical score
  breakdowns.

---

## 25. Privacy

What stays on the machine, and how CV content is treated as untrusted, is in
[section 11](#11-privacy).

---

## 26. Duplicate detection

**Duplicates** compares candidates on four signals, strongest first: identical
file bytes, identical extracted text, matching email or phone, and fuzzy
similarity of name, employers and CV text.

Comparison is blocked by shared keys rather than run over every pair, so 5,000
CVs do not require 12.5 million comparisons.

**Nothing is ever deleted automatically.** Each pair is shown with both records
side by side and the reasons it was flagged, for you to confirm or dismiss.

Exact duplicates are also caught during processing: a file whose bytes match one
already in the database is skipped in milliseconds with no model call.

---

## 27. Data quality

The application flags inconsistencies rather than quietly fixing them:

- Stated experience that contradicts the employment dates
- Roles with no usable dates, excluded from the calculation
- Employment gaps of a year or more
- Roles that end before they start
- Graduation years in the future
- A career longer than the time since the earliest qualification
- Missing name or contact details
- Skills the model produced that appear nowhere in the CV
- CVs containing text written to manipulate an automated screener

Warnings appear at the top of the candidate profile and on a dedicated Excel
sheet.

---

## 28. The Excel workbook

The nine sheets and how they are formatted are in
[section 10](#10-the-excel-workbook).

---

## 29. Configuration

Everything is settable in the **Settings** page or in `.env`. Settings-page
changes are written to `data/settings.json` and take precedence. Only values
that differ from the defaults are saved, so a field you never changed picks up
a better default in a later release. Files saved by earlier releases held every
field; when one is read, the old defaults it froze (a 180 to 3600 second
timeout, an 8192 context, two CVs at a time) are dropped in favour of today's.

The page itself is deliberately short: the two models, the model connection
(including the per-request timeout) and the ATS scoring. Folders, OCR and batch
behaviour are under **Advanced**, collapsed, because they are set once. The
machine-specification panel is gone: it told a recruiter nothing they could act
on, and which model fits is now said on the model itself.

| Group | Settings |
|---|---|
| **LLM** | provider, base URL, model, temperature, context length, max output tokens, timeout, retries, max input characters, JSON-schema constraint, reasoning-block stripping |
| **ATS** | six weights, three thresholds, preferred-skill credit, skill fuzzy threshold |
| **Storage** (Advanced) | database path, CV directory, export directory, retention days |
| **OCR** (Advanced) | on/off, engine, language, DPI, page limit, binary path |
| **Processing** (Advanced) | concurrency, retry count, summary generation, duplicate threshold, max file size, allowed extensions |
| **Workflow** | candidate status list |

---

## 30. Sample data

Twelve synthetic CVs across PDF, DOCX and TXT, plus two job descriptions:

```bash
python scripts/generate_sample_data.py
```

They are deliberately varied and include the awkward cases: a two-column PDF, a
DOCX with employment history inside a table, a CV with no dates anywhere, one
claiming twelve years while its dates show five, a byte-identical duplicate under
a different filename, and one carrying a hidden prompt-injection attempt.

Scan `cv_uploads/samples` to run the whole pipeline against them.

---

## 31. Tests

```bash
python -X utf8 -m pytest -q
```

`-X utf8` is what CI runs and what `CLAUDE.md` specifies. On Python 3.11 the
interpreter otherwise reads and writes files in the machine's own code page,
and this suite handles Norwegian names and whatever encoding a CV arrives in.
The suite passes either way on a machine whose code page copes; the flag is
what stops that being a question.

1,018 tests, no model server needed: anything requiring a model response uses
a fake provider, and every test runs against a throwaway database.

The bundled libraries are checked the same way, and this belongs in any build:

```bash
python -m pip_audit -r requirements.txt --strict
```

Pillow, python-multipart and starlette carried 97 known vulnerabilities between
them at the versions first shipped. The audit reports none today, and running it
is the only thing that keeps that true.

| File | Covers |
|---|---|
| `test_normalization.py` | Date parsing (including 2019.03 style dates), experience with overlap merging, skill canonicalisation and grounding, technical and non-technical categories including skills the table does not list, compound skills such as "HTML / CSS" split into their parts, the CV's own skills list read so a skill the model skipped is kept, education ranking, seniority, validators |
| `test_parsing.py` | PDF, DOCX, TXT parsing, folder scanning, filename safety, path traversal, prompt-injection defence, hashing |
| `test_scoring.py` | Every ATS component, weights, thresholds, explainability, fairness guarantees |
| `test_llm_contract.py` | JSON recovery from imperfect output, schema validation, repair round trips, placeholder handling |
| `test_pipeline.py` | End-to-end extraction, hallucination guard, failure isolation, caching, reprocessing, a lone year beside a degree read as its graduation year, roles written "since March 2020" counted as current, experience figures the CV never states ignored, the same job at another level kept in the main field, names in capitals or misspelt by the model, dates the model left out taken from the role's own line |
| `test_matching_and_export.py` | Scoring across candidates, search and filtering, duplicate detection, comparison, the full Excel workbook |
| `test_ports.py` | Port selection when another program holds the port, the fallback to any free port, and the launcher opening the browser only once Local ATS itself answers |
| `test_difficult_files.py` | Word templates (text boxes, content controls, fields, header boxes, two-column layout tables), UTF-16 and invisible characters, mis-named and damaged files, scans and photos through OCR including the OCR built into Windows, CVs that open with a covering note |
| `test_model_output.py` | Model replies with null sections, flat skill lists or plain-string rows; repeated and future-dated roles; the role cap warning |
| `test_batch.py` | Exact job counters with several workers, cover letters counted as successes, a mixed pile of CVs and letters read in one run and paired by itself, files added mid-run joining that run, resuming a cancelled job, pausing when the model server goes away |
| `test_cover_letters.py` | Telling a letter from a CV, the role applied for read without a model, pairing a pile of letters and CVs on email, name, filename, the matching CV's filename and shared wording, and a letter left unattached when nothing settles it |
| `test_models.py` | Accuracy-first model choice for the hardware, only the two top models offered, the upgrade away from a weaker model, background downloads, download-and-use and switching to an installed model, thinking switched off, cut-off replies |
| `test_settings.py` | Only changed settings are saved, and old saved defaults no longer shadow better ones |
| `test_removal.py` | Removing a CV deletes the candidate and their stored text, a folder run does not bring it back, uploading it again does, and codes are never reused |
| `test_maintenance.py` | The repairs a stored database gets after a rules change: that an upgrade still gets them, that an unchanged database is left alone, and that a skipped run does no work at all |
| `test_launcher_model_bootstrap.py` | Which model the launcher settles on, the packaged build not handing its unpack folder to the server, and that nothing is downloaded or installed without being agreed to - including that an installer Windows will not vouch for is never run |
| `test_excel_styles.py` | That both workbooks keep using one styling stack: no font, fill, border or bare colour declared outside `styles.py`, the two header rows the same blue, and a requirement met still a different shade from one missing |
| `test_ocr_bundle.py` | Tesseract inside the exe: the bundle layout, the import walk taking less than the whole folder, the licence travelling with it, and the resolution order — a configured binary beats the bundled copy, the bundled copy beats anything installed, and an existing `TESSDATA_PREFIX` is left alone |

The suite runs in a throwaway sandbox: it never reads your `.env` or saved
settings, never opens your database, and never contacts your model server.

### Checking a built exe on a PC that has never had it

One thing cannot be tested on the machine that built the exe: what happens on a
PC with no Ollama and no Tesseract. Every check here passes on a developer's
machine whether or not the bundling actually works, because that machine has
the pieces installed anyway.

`first-run-check.ps1` is for that. Copy it next to `LocalATS.exe` on the other
PC and run it:

```powershell
powershell -ExecutionPolicy Bypass -File .\first-run-check.ps1
```

It installs nothing and downloads nothing. It records whether that PC is in
fact clean — because a pass means nothing otherwise — then checks that the exe
starts, that recognition reports `"tesseract_source": "bundled"` and resolves
inside its own unpacked folder, that the bundled copy reads text drawn on that
machine, that the Ollama offer names its download and installs nothing when
given no answer, and that stopping leaves nothing running. It writes
`first-run-report.txt`.

It leaves a Local ATS you already have open alone: it records which processes
existed before it started and only stops its own.

What it does not cover is reading a real CV, which needs Ollama and a model and
takes about half an hour.

---

## 32. Troubleshooting

**"The local model server is not reachable"**
Start it. For Ollama, check <http://localhost:11434> responds. Confirm the base
URL in Settings matches, including the `/v1` suffix.

**"The AI model 'x' is not downloaded yet"**
Open **Settings → AI model → Qwen3 models** and click **Download and use**, or
run `ollama pull <model>`, or pick an installed model there with **Use**.

**Downloading a model from Settings fails or stalls**
The download runs on the server with a progress bar, keeps going if you leave
the page, and resumes where it stopped if the application is restarted. A
failure shows Ollama's own message, for example a misspelt model name or a full
disk. Downloading from the page needs Ollama; other servers use their own tools.

**Processing is very slow**
Check Settings for whether you are on CPU. Set `PROCESSING_CONCURRENCY=1`, raise
`LLM_TIMEOUT`, and consider a smaller model. Four to five tokens per second on a
laptop CPU is normal, and a CV needs several hundred tokens of output.

**"The model did not respond within N seconds"**
Raise `LLM_TIMEOUT` (the default is 7200). A timeout you chose yourself in
Settings still applies until you change it there; one that an earlier release
merely saved as its default is replaced automatically.

**A CV failed with "Only N characters of text could be read"**
It is a scan with no text layer and no OCR engine could read it. Check that
OCR is enabled in Settings, which also shows the engines found and which copy
of Tesseract is in use. Running the exe this should not happen — it carries
Tesseract. Running from source, install Tesseract, or on Windows add an OCR
language for the built-in engine (Settings > Time & language > Language). Then
use Retry Failed.

**"Model returned invalid structured output"**
The model is too small or too creative. Set `LLM_TEMPERATURE=0`, confirm
`LLM_USE_JSON_SCHEMA=true`, raise `LLM_MAX_RETRIES`, or use a larger model.

**A candidate is missing skills that are on their CV**
Check the profile for an "unverified skills removed" flag. If real skills were
dropped, they may be written in an unusual form. A larger model helps.

A tool named only in a sentence &mdash; "built the service with FastAPI and
PostgreSQL" &mdash; and not in the CV's own skills list is picked up by a sweep
of the document for the roughly 460 products and technologies the canonical
table knows, so it no longer depends on the model happening to list it. Only
named products are swept: a practice phrase such as "data management" reads as
ordinary paraphrase in prose and would put a skill on the profile that nobody
claimed. Web addresses and any markup a CV carries are excluded first, so a
`github.com` link in a contact line is not read as a skill.

**Skills on profiles read by an earlier version** are rebuilt from the text
already stored each time the application starts, so an improvement reaches old
profiles in seconds rather than by re-reading their CVs. No CV is re-read, no
model is called, and running it again changes nothing. The log says how many
profiles moved, and any whose skills changed are rescored.

**The browser shows `{"detail":"Not Found"}`**
Another program is answering on that port, usually a FastAPI-based tool such as
vLLM or ChromaDB. Local ATS never serves on a port another program already
answers on: it moves to the next free port, names the program holding the usual
one in the console, and opens the correct address itself. Use the address the
console shows. To choose the port, set `APP_PORT` in `.env`, placed next to
`LocalATS.exe` when running the executable.

**Legacy `.doc` files are skipped**
Convert to `.docx` and rescan. `.doc` is a different, much older format. The
same message appears for a password-protected Word file; save it unprotected.

**Which files are read**
PDF, Word (`.docx`, including resume templates built from text boxes or content
controls), plain text in any common encoding, RTF, Markdown, and images through
OCR. A file is read as what it really is, so a PDF saved with a `.docx` name
still works. A CV that opens with a covering note ("Dear Hiring Manager…") is
still treated as a CV. Every file a scan leaves out is listed with the reason.

**Excel will not open the file**
Check the export directory has space and the file is not already open.

---

## 33. What this tool does not do

The limits are stated in [section 13](#13-what-it-does-not-do).

---

