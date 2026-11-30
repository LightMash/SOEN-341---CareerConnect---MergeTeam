# CareerConnect

## Project description
CareerConnect is a web-based platform designed to help job seekers manage their job search activities. The system allows users to create profiles, upload and manage resumes, search for job opportunities, track submitted applications, and follow the progress of their application process. The platform aims to centralize job-search activities and help users stay organized throughout their career development journey. Primary users are **job seekers** and **recruiters**.

## Identified problem
Job seekers typically spread their job search across multiple disconnected tools — job boards, spreadsheets, email threads, and separate resume files — with no single place to track where they've applied, what stage each application is in, or which jobs they're actually qualified for. This makes it easy to lose track of deadlines, forget follow-ups, and waste time applying to roles that don't match their qualifications. On the other side, recruiters lack a simple, centralized way to post openings and see relevant candidates without relying on third-party platforms.

## Proposed solution
CareerConnect centralizes the entire job-search workflow in one platform: a single account lets a job seeker manage their profile and resumes, search and filter job postings, submit applications, and track each application's status (Applied, Interview, Offered, Rejected) from one dashboard. Recruiters get a straightforward way to post and manage job listings. On top of this core workflow, CareerConnect layers Generative-AI-assisted features — resume/job matching, and the original features described below — to reduce the manual effort involved in finding the right job and applying to it.


## Project overview
CareerConnect is a full-stack web application that brings a job seeker's entire search into one place and gives recruiters a simple way to post jobs and review candidates. The React 19 + TypeScript front end (Vite) talks to a FastAPI back end through a REST API, and all data is stored in PostgreSQL (the shared development database is hosted on Supabase).

**Architecture:** a client-server system with a layered back end. The React single-page app calls the FastAPI API; each request flows through `routers/` (HTTP + auth), `services/` (business logic, AI and Google integrations), and `models/` + `database.py` (SQLAlchemy persistence), with Pydantic `schemas/` validating input and output. The qualification-matching engine lives in `backend/matching/` as a self-contained module (parsing, rules, scoring).

**Security:** stateless 24-hour JWTs, bcrypt-hashed passwords, optional Google sign-in, and strict type, size and ownership checks on uploaded files.

## Implemented features (Sprint 4)
- **Accounts:** registration and login for job seekers and recruiters, plus **Sign in with Google**.
- **Profile:** headline, skills, education, experience, links and photo, with a live completeness score.
- **Resume management:** upload, replace, download, delete and mark a primary PDF/DOCX resume.
- **Job postings (recruiters):** create, edit and manage listings with structured requirements.
- **Job search and filtering** for job seekers, including a "qualified only" filter.
- **Applications and tracking:** apply to jobs and follow status (Applied, Interview, Offered, Rejected) from a dashboard; recruiters review applicants.
- **Notifications** for application and status events.
- **AI resume/job matching:** resumes are parsed into qualifications and compared with each listing's requirements to show a per-listing standing.
- **AI resume feedback:** Gemini-powered suggestions on an uploaded resume.
- **AI study partner:** when a requirement is missing, points the user to legitimate resources for obtaining it.

## Team members
- Diego / dc905
- Essam / Essamamiri
- Ethan / Eitanius
- Ismail / icherfa
- Mamadou / LightMash


## Technologies
**Backend:** Python, FastAPI, SQLAlchemy, Pydantic v2, PostgreSQL (Supabase for development), `pg8000`, `python-jose` (JWT), `bcrypt`, `google-auth` (Google sign-in), `google-genai` (Gemini), `pypdf` and `python-docx` (resume parsing), Uvicorn.

**Frontend:** React 19, TypeScript, Vite, React Router v7, `@react-oauth/google`, Vitest.

**Quality tooling:** pytest, ESLint, ruff, bandit, GitHub Actions.

## Setup instructions

**Prerequisites:** Python 3, Node.js/npm, and Git. You also need the shared Supabase `DATABASE_URL` from a teammate (and the Google client ID / Gemini API key if you want those features).

1. Clone the repository.
2. Run the setup script (one-time, or after pulling changes to `requirements.txt`/`package.json`):
```bash
cd "Sprint 4"
./setup.sh
```
3. Fill in `backend/.env` with the shared `DATABASE_URL` (and any other keys) if `setup.sh` flagged them as missing.
4. Run both servers:
```bash
cd "Sprint 4"
./run.sh
```
5. The API runs on `http://localhost:5000` (docs at `/docs`). Open the URL Vite prints (usually `http://localhost:5173`).

## Testing and Continuous Integration
Every push to `main` and every pull request into `main` triggers the **CI pipeline** in [`.github/workflows/ci.yml`](.github/workflows/ci.yml). Results appear as checks on the pull request.

| Job | What it does |
| --- | --- |
| **Backend tests (pytest)** | Starts a throwaway PostgreSQL 16 database and runs the tests in `Sprint 4/backend/tests/` (auth, Google sign-in, resumes, profile, jobs and search, applications, notifications, matching, AI features). |
| **Frontend (lint + build)** | Installs dependencies with `npm ci`, then runs ESLint and a production Vite build. |
| **Static analysis** | Runs **ruff** and **bandit** on the back end and **ESLint** on the front end, and uploads the raw JSON reports as the `static-analysis-reports` artifact. |

### Running the backend tests locally
The tests create many fake users, so they **refuse to run against anything except a local database** (never the shared Supabase one). Start a disposable Postgres with Docker, then run pytest:
```bash
docker run -d --name cc-test-db -p 5432:5432 \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=careerconnect_test postgres:16

cd "Sprint 4/backend"
pip install -r requirements.txt -r requirements-dev.txt   # use your venv
DATABASE_URL=postgresql+pg8000://postgres:postgres@localhost:5432/careerconnect_test pytest -v
```
Stop the database afterwards with `docker rm -f cc-test-db`. Front-end tests: `cd "Sprint 4/frontend" && npm test`.

### Adding tests for a new feature
1. Create `Sprint 4/backend/tests/test_<feature>.py`.
2. Write functions named `test_...` and ask for the shared helpers by name: `client`, `user` (a logged-in job seeker), `make_user(role=...)`. See `tests/conftest.py` and `tests/test_resume.py`.
3. Open a pull request. CI picks up the new file automatically.

## Static analysis
We use **ruff** (lint, bugbear, security, complexity), **bandit** (security) and **ESLint** (front end), configured in `Sprint 4/backend/ruff.toml`, `Sprint 4/backend/.bandit` and the frontend ESLint config.

Findings are documented in [`Sprint 4/docs/static-analysis/`](Sprint%204/docs/static-analysis/README.md):
- `baseline/` holds the raw tool output from the first run.
- `report-01-baseline.md` lists every finding with its status (Fixed, Accepted with a reason, or Open) and, for fixes, the commit that resolved it.
- `accepted.json` records intentionally accepted findings and why.

To run the tools locally:
```bash
cd "Sprint 4/backend"  && ruff check . && bandit -r . -c .bandit -ll
cd "Sprint 4/frontend" && npm run lint
```
To regenerate a report from new raw output: `python "Sprint 4/scripts/make_report.py" --help`.

## Feature roadmap
Original proposal for the platform, with current status:

| Feature | Status |
| --- | --- |
| Registration, authentication, profile management | Done |
| Resume upload and management | Done |
| Job posting management for recruiters | Done |
| Job search and filtering | Done |
| Job application submission and status tracking | Done |
| Application history dashboard | Done |
| Notifications | Done |
| AI resume/job matching ("Rupert") | Done |
| AI resume feedback | Done |
| AI job study partner (pathfinding to resources for missing qualifications) | Done |
| Sign in with Google | Done |
| Saved jobs and favourites | Not implemented |
| Forgotten password flow | Not implemented |
| AI cover letter generator | Not implemented |
| Sign-in with other providers (e.g. LinkedIn) | Not implemented |

## GitHub repository
https://github.com/LightMash/SOEN-341---CareerConnect---MergeTeam

## Work plan
https://docs.google.com/spreadsheets/d/1NvdVNPcXiwHXQwLHTXiUjov4u6uQEXXQDxeHuQ1j4xc/edit?usp=sharing

