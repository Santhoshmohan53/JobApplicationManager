# Job Application Manager

**Local-first · Windows Native · Python 3.12 · SQLite WAL · Browser Use / Playwright**

Job Application Manager is an automated local application for job discovery, multi-signal duplicate detection, transparent 100-point candidate matching, application drafting, and approval tracking across LinkedIn, Indeed, Naukri Gulf, and Foundit.

---

## 1. Key Architectural Principles & Safety Guardrails

- **Mandatory Human Approval**: No application can ever be submitted without explicit user approval.
- **Duplicate Prevention**: Multi-signal detection (canonical URLs, platform IDs, fuzzy title/company matching, and text token overlap) prevents duplicate submissions across any platform.
- **Truthful Candidate Profile**: Never hallucinates or fabricates candidate qualifications, experience, degrees, or salaries.
- **Local-First & Offline Resilience**: Document extraction, local database management, and rule-based matching operate completely offline without external network dependency.
- **Replaceable AI Provider**: Pluggable provider interface (`app/ai/provider_base.py`) with Ollama abstraction, supporting non-intrusive placeholders during active model benchmarking.
- **Crash Recovery & Reconciliation**: Interrupted submissions automatically transition to `REQUIRES_VERIFICATION`. Never marks a failed or ambiguous submission as successful.

---

## 2. Platform Connector Status & Limitations

| Platform | Connector Class | Status Classification | Discovery / Search | Application Submission Workflow | Limitation / Terms Note |
|:---|:---|:---|:---|:---|:---|
| **LinkedIn** | `LinkedInConnector` | Implemented (Tested in local harness) | DOM & URL search query | Assisted/Manual handoff | Strictly adheres to anti-bot restrictions. Checkpoint/CAPTCHA triggers manual intervention. |
| **Indeed** | `IndeedConnector` | Implemented (Tested in local harness) | DOM & URL search query | Assisted/Manual handoff | Cloudflare Turnstile protected. Automation bypass forbidden; manual handoff enforced. |
| **Naukri Gulf** | `NaukriGulfConnector` | Implemented (Tested in local harness) | DOM & URL search query | Assisted/Manual handoff | Gulf regional search tuple parsing. Assisted package preparation. |
| **Foundit** | `FounditConnector` | Implemented (Tested in local harness) | DOM & URL search query | Assisted/Manual handoff | Monster/Foundit SRP parsing. Assisted package preparation. |

*Note: In accordance with Section 4 and Section 21, automated submission on external portals is gated by site anti-bot policies. For all platforms where automated submission cannot be verified safely, the system prepares an assisted package (tailored cover letter DOCX, selected CV version, and drafted questionnaire answers) for seamless manual handoff.*

---

## 3. Directory Layout

```
JobApplicationManager/
├── app/
│   ├── main.py                  # FastAPI application entry point & lifespan
│   ├── config.py                # Pydantic-settings configuration (.env)
│   ├── api/                     # REST API routers (jobs, applications, candidates, settings)
│   ├── core/                    # Recovery, workflow, logging, and scheduler
│   ├── database/                # SQLite models, WAL pragmas, migrations, repositories
│   ├── ai/                      # Decoupled AI provider interface & Ollama adapter
│   ├── documents/               # PyMuPDF / python-docx extraction & document generator
│   ├── matching/                # 100-point transparent scoring, eligibility, duplicate detector
│   ├── browser/                 # Playwright persistent context & platform connectors
│   ├── applications/            # Approval manager, submission manager, status tracker
│   └── services/                # Excel export, backup service, notification service
├── frontend/                    # Single-page application (index.html, style.css, app.js)
├── data/
│   ├── database/                # SQLite database (job_manager.db)
│   ├── cvs/                     # Immutable original CV storage
│   ├── generated/               # Generated tailored cover letters & resumes
│   ├── backups/                 # Point-in-time SQLite backups
│   └── browser_profiles/        # Isolated Chromium session directories
├── logs/                        # Rotating diagnostic logs & screenshots
├── scripts/                     # PowerShell automation (setup, start, stop, backup)
└── tests/                       # Unit, integration, browser, and recovery tests
```

---

## 4. Quick Start & Operational Procedures

### Prerequisites
- Windows 11
- Python 3.12 (`py -3.12`)
- Git

### Setup
Run the automated PowerShell setup script:
```powershell
.\scripts\setup.ps1
```
This initializes the virtual environment (`.venv`), installs all dependencies, downloads Playwright's Chromium runtime, and executes database migrations.

### Starting the Application
```powershell
.\scripts\start.ps1
```
The server will start at `http://127.0.0.1:8089` (deconflicted from active benchmark ports). Open your browser to access the dashboard.

### Stopping the Application
```powershell
.\scripts\stop.ps1
```

### Backing Up the Database
```powershell
.\scripts\backup.ps1
```
Point-in-time online backups are generated in `data/backups/` using the SQLite backup API.

### Running Tests
Execute the comprehensive test suite (24 tests):
```powershell
.\.venv\Scripts\python.exe -m pytest
```

---

## 5. Security & Sensitive Data Guardrails

- All passwords, cookies, tokens, and authorization headers are scrubbed from log files via `SensitiveDataFilter`.
- Browser session data is isolated in separate local profile directories (`data/browser_profiles/`).
- Local API is bound strictly to `127.0.0.1`.
