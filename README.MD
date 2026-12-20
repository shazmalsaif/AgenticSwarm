# AgentSwarm

Autonomous multi-agent browser testing, hybrid code RAG diagnosis, and self-healing QA platform.

AgentSwarm coordinates specialized AI agents through LangGraph and headless Playwright to explore web applications, capture DOM/console/network/screenshot evidence, trace failures back to source and test files via hybrid code retrieval, and synthesize self-healing locator patches with human-approved GitHub PR previews.

## Features

- **5-Agent LangGraph Pipeline (`backend/app/agent/`)**:
  - **Planner Agent**: Generates structured end-to-end test scenarios from a target URL and instructions.
  - **Persona Agent**: Models realistic user behavior and edge-case journeys.
  - **Navigator Agent**: Executes browser steps via Playwright with live progress streaming.
  - **Triage Agent**: Analyzes failures using screenshots, DOM snapshots, console logs, and network events.
  - **Healing Agent**: Proposes resilient replacement locators and diff previews for broken selectors.
- **Multi-Provider LLM Routing**: Supports Google Gemini (`GOOGLE_API_KEY` / `GEMINI_API_KEY`), OpenRouter (`OPENROUTER_API_KEY`), and OpenAI (`OPENAI_API_KEY`).
- **Real-Time Browser Execution & Evidence (`backend/app/browser/`)**: Runs headless Chromium via Playwright with Server-Sent Events (SSE) live screenshot streaming, recorded video playback, and structured failure artifacts.
- **Hybrid Code RAG (`backend/app/rag/`)**: Indexes connected repositories into semantic + lexical/selector chunks (`repository_indexer.py`, `code_retriever.py`) and runs repository-aware root-cause diagnosis (`diagnosis.py`).
- **GitHub PR Integration (`backend/app/services/github_service.py`)**: Computes line-accurate unified diffs against source/test files and opens Pull Requests only when explicitly approved (`human_approved=True`).
- **Next.js 16 App Router Console (`frontend/`)**: Marketing landing page (`/`) and 7 workspace views (`/app`, `/app/run`, `/app/trace`, `/app/findings`, `/app/repos`, `/app/agents`, `/app/settings`) featuring Light/Dark mode, `Cmd/Ctrl + K` command palette, JWT authentication, and local demo fallback.

## Tech Stack

| Layer | Technologies |
| --- | --- |
| Frontend | Next.js 16 (App Router, Turbopack), React 19, TypeScript |
| Backend | Python 3.11+, FastAPI, Uvicorn, Pydantic |
| Agent Orchestration | LangGraph, LangChain |
| LLM Providers | Google Gemini, OpenRouter, OpenAI |
| Browser Automation | Playwright (Chromium), SSE live streaming |
| Database & RAG | PostgreSQL, SQLAlchemy, `pgvector`, Hybrid Code RAG |
| GitHub & Deployment | PyGithub / `httpx`, Docker, Render (backend), Vercel (frontend) |

## Repository Structure

```text
AgenticSwarm/
├── frontend/                      # Next.js 16 + TypeScript production web app
│   ├── app/
│   │   ├── page.tsx               # Landing page
│   │   ├── globals.css
│   │   └── app/                   # Workspace routes (/app, /run, /trace, /findings, /repos, /agents, /settings)
│   ├── components/                # AppProvider, ConsoleShell, GlobalOverlays, marketing sections
│   ├── lib/                       # API client, TypeScript types, demo fallback data
│   ├── .env.example
│   └── package.json
├── backend/                       # FastAPI backend & multi-agent runtime
│   ├── app/
│   │   ├── main.py                # FastAPI entrypoint, auth & health routes
│   │   ├── config.py              # Environment & CORS configuration
│   │   ├── schemas.py
│   │   ├── auth.py                # JWT authentication helpers
│   │   ├── agent/                 # planner, persona, navigator, triage, healing agents
│   │   ├── api/                   # projects, test_runs, findings, repositories routers
│   │   ├── browser/               # playwright_runner, evidence_collector, trace_manager
│   │   ├── database/              # SQLAlchemy models & connection
│   │   ├── rag/                   # repository_indexer, code_retriever, diagnosis
│   │   └── services/              # github_service, persistence_service, repository_service
│   ├── .env.example
│   └── requirements.txt
├── Dockerfile                     # Container build for FastAPI + Playwright Chromium
├── .gitignore
└── README.MD
```

## API Overview

| Group | Endpoints |
| --- | --- |
| Health & Auth | `GET /api/health`, `POST /api/auth/login`, `POST /api/auth/signup`, `GET /api/auth/me` |
| Projects | `GET /api/projects`, `POST /api/projects`, `GET/PATCH/DELETE /api/projects/{project_id}` |
| Test Runs & Streaming | `GET/POST /api/test-runs`, `GET /api/test-runs/models`, `POST /api/test-runs/heal-locator`, `GET /api/test-runs/stream/{stream_id}`, `GET /api/test-runs/stream-state/{stream_id}`, `GET /api/test-runs/videos/{filename}`, `POST /api/test-runs/{run_id}/rerun` |
| Findings & Healing | `GET/POST /api/findings`, `GET/PATCH/DELETE /api/findings/{finding_id}`, `POST /api/findings/{finding_id}/heal` |
| Repositories & Hybrid RAG | `GET/POST /api/repositories`, `GET/PATCH/DELETE /api/repositories/{repo_id}`, `POST /api/repositories/{repo_id}/index`, `POST /api/repositories/{repo_id}/retrieve`, `POST /api/repositories/{repo_id}/diagnose`, `POST /api/repositories/{repo_id}/pr-preview`, `POST /api/repositories/{repo_id}/pull-requests` |

## Getting Started

### Prerequisites

- **Python 3.11+**
- **Node.js 18+** and **npm**
- **PostgreSQL** (with `pgvector` if using vector storage)
- **Git**
- At least one LLM API key (`GOOGLE_API_KEY` / `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, or `OPENAI_API_KEY`)

### 1. Clone the Repository

```bash
git clone https://github.com/shazmalsaif/AgenticSwarm.git
cd AgenticSwarm
```

### 2. Set Up & Run the Backend

Create and activate a virtual environment:

**Windows PowerShell**

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
```

Install Python dependencies and Playwright Chromium:

```bash
pip install -r requirements.txt
playwright install chromium
```

Create `backend/.env` (using `backend/.env.example` as a starting point):

```env
DATABASE_URL=postgresql+psycopg://username:password@localhost:5432/database_name
SECRET_KEY=replace_with_a_strong_random_secret

# Configure at least one LLM provider key
GOOGLE_API_KEY=your_gemini_api_key
# OPENROUTER_API_KEY=your_openrouter_api_key
# OPENAI_API_KEY=your_openai_api_key

# Optional: required only for private repos or opening real GitHub PRs
# GITHUB_TOKEN=your_github_pat
```

Start the FastAPI server from the repository root (or inside `backend/`):

```powershell
# From repository root:
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

Verify the API at `http://127.0.0.1:8000/api/health` (interactive Swagger docs at `http://127.0.0.1:8000/docs`).

### 3. Set Up & Run the Frontend (`frontend/`)

In a separate terminal:

```powershell
cd frontend
npm install
```

Copy `frontend/.env.example` to `frontend/.env.local` and verify the backend URL (no trailing slash):

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
```

Run in development mode (Turbopack):

```powershell
npm run dev
```

Or build and run for production:

```powershell
npm run build
npm run start
```

Open `http://localhost:3000` in your browser.

## Deployment

- **Backend (Docker / Render)**: The root `Dockerfile` installs `backend/requirements.txt` and Playwright Chromium (`--with-deps chromium`), copies `backend/`, and launches Uvicorn on `${PORT:-7860}`. Configure `DATABASE_URL`, `SECRET_KEY`, your LLM API key, and optional `GITHUB_TOKEN` in your host's environment variables.
- **Frontend (Vercel)**: In Vercel Project Settings, set the **Root Directory** to `frontend` (with **Framework Preset** set to `Next.js`) and add `NEXT_PUBLIC_API_URL` pointing to your deployed backend URL (e.g., `https://agenticswarm.onrender.com`).

## MCP Architecture (Planned)

AgentSwarm will expose its Hybrid Code RAG, failure diagnosis, self-healing locator synthesis, unified PR diff previews, and findings via an official Python `mcp` SDK (`FastMCP`) server in `backend/app/mcp_server.py` over both `stdio` and FastAPI Streamable HTTP (`/mcp`).

## Security & Responsible Use

- Only run autonomous tests against websites and repositories you own or are explicitly authorized to test.
- Use staging environments and synthetic test credentials rather than production customer data.
- Never commit `.env` files, API tokens, or database credentials to Git.
- GitHub Pull Request creation is gated on explicit human approval (`human_approved=True`) and a configured `GITHUB_TOKEN`.
