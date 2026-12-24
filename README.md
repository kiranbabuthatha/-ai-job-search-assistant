# AI Job Search Assistant

Finds matching jobs on public company job boards, scores them against your resume, writes a tailored CV and cover letter for the best ones, and
keeps everything in your own Google Sheet. **You review and apply yourself.** It never applies, emails or messages anyone.

It works with the language model you already have: a Claude subscription, an API key (Claude, OpenAI, Gemini, Mistral, Groq,
OpenRouter, DeepSeek), or a free model on your own computer.

**What you get for each good match:** a row in the sheet with the score, the reasons and the gaps, plus a CV and a one-page letter as PDF and Word files.

- **Your resume is the only source of facts.** The model may rephrase, never invent. Code checks every number and tool name, then a second model call reviews the text. Still read everything before you send it.
- **Your data stays with you.** Files live on your computer and in your own Google account. The text of your resume goes to the model provider you choose, and nowhere if you use a local model.
- **It respects websites.** No scraping of LinkedIn, Indeed or StepStone, no working around logins or blocks, and `robots.txt` is followed.

**Contents:** [Set up](#set-up) · [Every day](#every-day) · [Which model](#which-model) · [Connect Google](#connect-google-free) · [The sheet](#the-sheet) ·
[Your resume](#your-resume) · [Settings](#settings) · [If something goes wrong](#if-something-goes-wrong) · [Privacy](#privacy) · [How it works](#how-a-run-works)

## Set up

**You need:** Python 3.12 or newer (`python3 --version`), Git, one of Chrome, Chromium, Edge or Brave, your resume as PDF, Word or text file, and
one [language model](#which-model). Built and tested on macOS. Linux, and Windows through WSL, should work but have not been tested yet.

**1. Get the project.** Click the green **Code** button on GitHub, copy the address, and use it here:

```bash
git clone ADDRESS job-search
cd job-search
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**2. Create your private settings.**

```bash
python run.py --init
```

Open the new `config.yaml` and fill in three parts. Every line is explained in the file.

- `llm`: the model you want to use. If it needs a key, put the key into `.env`, not here.
- `candidate`: your country, city and languages.
- `profiles`: the kinds of jobs you want. The two examples are product analyst and SEO jobs. Change the titles, or delete one.

**3. Import your resume.** This creates `templates/my_resume.yaml`. Read every line of it and correct mistakes, because all later texts are built on it.

```bash
python run.py --import-resume my_cv.pdf
python run.py --preview                 # shows it as a PDF in output/base/
```

When it is right, set `resumes_approved: true` in `config.yaml`. `examples/resume.example.yaml` shows the format with a made-up person.

**4. Try it without Google.**

```bash
python run.py --dry-run                 # finds and scores jobs, writes no documents
python run.py --local --limit 1         # also writes one application, into output/
```

**5. Connect Google and start.** Follow [Connect Google](#connect-google-free) once, then:

```bash
python run.py --check                   # tests the resume, browser, model and Google
python run.py                           # the full run
python run.py --schedule 3              # from now on by itself, three times a day
```

## Every day

1. Open your Google Sheet. New jobs with finished documents have the status `Ready to Apply`. `Needs Review` means that the check found something a person should look at.
2. Read the CV and the letter, change what you like, and apply on the company's website.
3. Tick **Done**. The job moves to the `Applied` tab.
4. Found a job yourself? Paste its link into the `Add Links` tab.
5. Want to watch a company? Put its name and the link of its career page into the `Companies` tab.

**How often it runs** is up to you:

```bash
python run.py --schedule                # show what is on
python run.py --schedule 2              # two runs a day, spread between 08:00 and 18:00
python run.py --schedule 07:30 12:00    # exactly these times
python run.py --schedule off            # everything off (on: back on)
```

On macOS this switches it on directly (launchd). On Linux it prints the lines for `crontab -e`. Your computer must be on. On macOS a run
missed during sleep starts when the Mac wakes up. Every 15 minutes a small check reads links you pasted into the sheet. It uses the model
only when there is a new link.

`python run.py --help` lists all commands. Run `source .venv/bin/activate` first in every new terminal window.

## Which model

Set `llm > provider` in `config.yaml`, and the key in `.env` if there is one. `fast_model` scores jobs, `writer_model` writes and reviews.

| provider | Needs | Costs | Tested |
|---|---|---|---|
| `claude_code` | [Claude Code](https://code.claude.com/docs) and a Claude subscription | nothing extra, uses your plan's limits | yes, in daily use |
| `ollama` | [Ollama](https://ollama.com) with a model, e.g. `gemma4:12b` | free | yes, from resume import to finished letter |
| `command` | any command-line tool that reads standard input, e.g. `ollama run {model} --think=false --hidethinking` | depends | yes, with Ollama |
| `custom` | the address of an OpenAI-style service in `base_url`, optional `LLM_API_KEY` | depends | yes, with Ollama's OpenAI-style address |
| `anthropic` | an account at the Claude Console, `pip install anthropic`, then `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart` | per use | against a test server, not with a real account |
| `openai` `gemini` `mistral` `groq` `openrouter` `deepseek` | an API key in `.env` | per use, some have free tiers | against a test server, not with real accounts |
| `lmstudio` | [LM Studio](https://lmstudio.ai) with its server running | free | not yet |

- **Quality:** small local models score reasonably, but check their letters closely. In a test, one counted years of experience wrongly and its own review missed it. Use the best model you can for `writer_model`.
- **Small models:** set `batch_size: 1` or `2`. The model needs room for about 32,000 tokens. Ollama is set up for that automatically, LM Studio is not.
- **Web search:** `claude_code` and `anthropic` can also search the web for new company job boards and for facts about a company. Other providers skip both steps, and letters then use only the job post.
- **Spending:** `daily_token_limit` stops the app for the day. As an example, one run that scored one job and wrote three applications read about 336,000 tokens and
  wrote 40,000, nearly half of it for the web search, which happens once a day. With `claude_code`, API keys are removed from each call, so a run cannot be billed to an API account by accident.

## Connect Google (free)

1. Open https://console.cloud.google.com/auth/overview/personal with the Google account that should own the sheet.
   Personal mode is for apps only you use: no publishing and no verification.
2. Create a new project, choose **Desktop app** as the application type, accept the terms, click **Continue**.
3. Click **Download JSON** and move the file into the `secrets/` folder. Any file name works.
   https://console.cloud.google.com/auth/audience must show user type **Personal**. If it shows External, the login fails with
   "Error 403: access_denied". An External project cannot be switched, so create a new one from the page in step 1.
4. In the same project, enable **Google Drive API** and **Google Sheets API** under https://console.cloud.google.com/apis/library
   (and **Google Picker API** if you want to use a sheet you already have).
5. Run `python run.py --setup` and sign in. It creates a sheet and a folder, both called "Job applications", and writes their IDs into `config.yaml`.
   To use your own files instead, put their IDs into `config.yaml` first and select them during the login.

**Why the `drive.file` permission:** it covers only files the app creates or you select. The wider alternatives would open your whole Drive.

## The sheet

| Tab | What it holds |
|---|---|
| `Sheet1` | Jobs you still need to apply for. Tick **Done** when you have applied |
| `Add Links` | Paste job links here, one per row. The app answers in the Result column |
| `Companies` | Companies you want to watch: name and career page link. The app searches them for your roles in every run |
| `Applied` | Jobs you ticked, with the applied date. Untick Done to send one back |
| `Skipped` | Jobs whose Status you set to Skipped. Set it back to New to return one |
| `Runs` | One line per run |

**Rows move at once with the Google script**, also when your computer is off. Without it they move at the next run. Install it once:

1. Copy the text of `google_script/Code.gs`.
2. In the sheet, open **Extensions > Apps Script**, delete what is in the editor, paste, and save.
3. Reload the sheet. A **Jobs** menu appears. Ticking Done needs no permission. The menu entry asks for permission the first time.

**Links you add** are never dropped by the rules or the score: a low salary or a missing language is written into Gaps instead.
LinkedIn, Indeed, StepStone, Glassdoor, Xing, Monster and the Arbeitsagentur are never opened. For those, paste the job text next to the link.

**Companies you watch:** every full run opens each career page again, looks for jobs that fit your profiles, and adds the good ones to the main tab. The Result column
names every matching job and says what happened to it, for example "in your list" or "not added, score 55 is below 70". New rows and changed links are already read by
the 15-minute check.

- **Which link:** the page that lists the open jobs, or the company's job board (Greenhouse, Lever, Ashby, Personio, SmartRecruiters). Boards are the most reliable.
- **"Only a part of the job list could be read":** search for your role on that page and paste the link of the result. You can add one row per search.
- **"Can't read this page":** the site does not allow automated reading. The app does not work around that.
- The app opens pages in a hidden browser when they need one, reads each job page once, and follows `robots.txt`.

**Your edits are safe.** The app remembers the last value it wrote in each cell. If a cell shows something else, you changed it, and the app
leaves it alone. It never writes to `Notes` and does not bring back rows you delete. `Job ID` and `Region` are hidden, the app needs them.

## Your resume

`templates/<name>.yaml` holds your approved resume. Several profiles can share one or have their own.

- `layout: simple`: one column in normal reading order, up to two pages.
- `layout: photo_a` or `photo_b`: two fixed pages with a round photo. Needs `templates/assets/photo.jpg`, `page: 1` or `page: 2` on every job and
  school, exactly three achievements work best, and `dots: 1` to `5` for each language. Adjust the spacing in `templates/layout.yaml`.

The app may change only the headline, summary, skills and the wording or order of bullets. Employers, titles, dates and education always stay.

## Settings

- `config.yaml`: model, schedule, your situation, score threshold, daily cap, salary, job titles, searches. Every line is explained in `config.example.yaml`
- `companies.yaml`: a starter list of company job boards, mostly European. Your own companies are easier to keep in the `Companies` tab
- `inbox/`: paste links into `urls.txt`, or save a job post as a text file

**Built for Europe:** places, the German language check and salaries in euros are made for it. For another country, set `home_country` and add its cities under `places`.

## If something goes wrong

Start with `python run.py --check`. It tests each part and says what to fix. Details of every run are in `data/run.log`.

| What you see | What to do |
|---|---|
| No or few jobs | Open `output/last_run_dropped.txt`: it lists every dropped job with the reason. Then widen `titles`, lower `threshold`, or add companies in the `Companies` tab |
| "resumes_approved is still false" | Check `templates/my_resume.yaml`, then set `resumes_approved: true` in `config.yaml` |
| "Error 403: access_denied" at the Google login | The Google project is not in Personal mode, see step 3 of [Connect Google](#connect-google-free) |
| "The Google login is no longer valid" | Run `python run.py --setup` again |
| "API is switched off" | Open the link in the message and click **Enable** |
| "usage limit reached" | Nothing is lost. The remaining jobs wait for the next run |
| "The API key was refused" | Check the key in `.env` and the `provider` in `config.yaml` |
| "The model only read ... tokens of a longer text" | Give a local model a larger context window (32,000 tokens or more) |
| "Commit stopped" or "Push stopped" | The privacy check found a key or personal data. The message names the file |

## Privacy

Your resume, settings, keys, documents and database are in `.gitignore`. So are all JSON, key, PDF, Word and photo files, wherever you save them.

`python run.py --init` also switches on two checks. They compare your files with your private ones:

- **Before each commit:** stops keys, private files, and texts with your name, email, phone, employers or Google IDs.
- **Before each push:** checks all new commits again, including their messages and the email address of the author.

Check everything at any time with `.githooks/pre-commit --all`. Two things it cannot see: your name as the author of a commit, and text inside pictures.

If a key ever was public, deleting the file is not enough. Create a new key and delete the old one at the provider.

## How a run works

| Step | File | Who decides |
|---|---|---|
| Read the links you pasted into `Add Links` | `sources/links.py` | code, the fast model only for pages without job data |
| Read the career pages in `Companies` | `sources/careers.py` | code, the fast model only for job pages without job data |
| Read company feeds, Arbeitnow, your `inbox/` | `sources/` | code |
| Search the web for new company job boards, once a day | `sources/websearch.py` | the fast model finds links, code reads the jobs |
| Drop by title, place, language, age, salary, duplicates | `filters.py` | code |
| Score 0 to 100 | `scorer.py` | **agent 1**, fast model |
| Write the sheet row | `sheet.py` | code |
| Tailor CV, write letter | `writer.py`, `research.py` | **agent 2**, writer model |
| Check every claim | `facts.py`, then `reviewer.py` | code, then **agent 3**, writer model |
| PDF, DOCX, upload, links, status | `render.py`, `docx_out.py`, `google_api.py` | code |

`pipeline.py` runs these in order. `output/last_run_dropped.txt` lists every dropped job with the reason.

- **A fixed pipeline, not one free-roaming agent.** Code controls the order. The model is asked narrow questions. That is cheaper, testable and predictable.
- **Agents return data, not documents.** Each reply must match a JSON schema. The writer returns only changed parts, and code puts them into a copy of your resume.
- **The reviewer is separate from the writer.** It sees only the results and your base resume. One rewrite is allowed, then the job becomes `Needs Review`.
- **Web text is untrusted.** Job posts go inside `<data>` tags, the scoring and writing agents have no tools, and sheet cells are written as plain text, never formulas.

## Tests

```bash
python -m pytest        # no network, no tokens. Needs git, and Node for the Google script test
```

## Credits

Remote and German jobs come partly from the free job board API of [Arbeitnow](https://www.arbeitnow.com). Fonts: PT Sans and Volkhov, SIL Open Font License (`licenses/`).
Code: MIT License. Check that the terms of any source you add allow automated reading.
