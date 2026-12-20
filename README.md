<div align="center">
  <img src="docs/assets/findflare-mark.png" alt="Findflare falcon compass logo" width="112">

  <h1>Findflare</h1>

  <p><strong>Know where you rank. See who outranks you. Find what to improve.</strong></p>

  <p>A local-first SEO intelligence workspace for organic search growth.<br>
  Track rankings, discover competitors, uncover keyword gaps, and analyze backlinks — without losing control of your data or API spend.</p>

  <p>
    <a href="https://github.com/alankabisov/findflare/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/alankabisov/findflare?style=flat-square&amp;logo=github&amp;color=00BFA5"></a>
    <a href="https://github.com/alankabisov/findflare/forks"><img alt="GitHub forks" src="https://img.shields.io/github/forks/alankabisov/findflare?style=flat-square&amp;logo=github&amp;color=00BFA5"></a>
    <a href="https://github.com/alankabisov/findflare/issues"><img alt="Open issues" src="https://img.shields.io/github/issues/alankabisov/findflare?style=flat-square"></a>
    <a href="https://github.com/alankabisov/findflare/commits"><img alt="Last commit" src="https://img.shields.io/github/last-commit/alankabisov/findflare?style=flat-square&amp;color=00BFA5"></a>
  </p>

  <p>
    <a href="https://www.python.org/"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white"></a>
    <a href="https://fastapi.tiangolo.com/"><img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&amp;logo=fastapi&amp;logoColor=white"></a>
    <a href="https://www.postgresql.org/"><img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&amp;logo=postgresql&amp;logoColor=white"></a>
    <a href="https://docs.docker.com/compose/"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&amp;logo=docker&amp;logoColor=white"></a>
  </p>

  <p>
    <a href="#quick-start"><strong>Get started</strong></a> ·
    <a href="#features">Features</a> ·
    <a href="#data-sources">Data sources</a> ·
    <a href="#documentation">Documentation</a> ·
    <a href="#contributing">Contribute</a>
  </p>
</div>

---

## Why Findflare?

SEO shouldn't mean juggling disconnected reports, spreadsheets, and expensive subscriptions just to answer a simple question: **what is stopping my website from growing in search?**

Findflare brings the essentials together in one workspace, from a domain and a set of target keywords to search visibility, competitor insights, keyword gaps, and backlink reports.

Built for developers, indie founders, SEO specialists, and small teams who want actionable data, transparent collection costs, and the freedom to run their own tooling.

- **Local-first by design:** run the application on your own machine and keep project history in your own database.
- **Try before you connect:** the demo works without API keys or paid requests.
- **No surprise API calls:** paid collection is disabled by default, and jobs require a confirmed usage estimate.
- **Evidence over vanity metrics:** reports show what was actually observed, not an imaginary picture of the entire search market.

## Why we built it

Findflare started with a real problem: finding a practical SEO assistant for **[MAIA](https://edumaia.ru)**, an AI tutor that helps students prepare for the Unified State Exam (EGE) and Basic State Exam (OGE).

The goal was simple: understand what students search for, see who competes for those searches, and identify where MAIA could grow — without stitching together disconnected tools or paying for features it didn't need.

The search for a better workflow became a product of its own. **Findflare is built on the belief that useful search data should be transparent, actionable, and under your control.**

## Features

| Capability | What you can do |
| --- | --- |
| **Rank tracking** | Track a domain against selected keywords, inspect SERP results, compare historical checks, and export CSV reports. |
| **Competitor discovery** | Identify domains competing for the same tracked keywords and compare observed search visibility. |
| **Keyword Gap** | Discover observed gaps between your domain and competitors across tracked queries. |
| **Wordstat research** | Explore popular and similar queries, monthly demand, and regional interest in Yandex; add selected phrases to a search profile. |
| **Saved keyword measurements** | Collect positions and Yandex Wordstat frequency together. Google positions are period averages for an accessible Search Console property. |
| **Search profiles** | Maintain separate keyword sets and ranking histories by search engine, region, and device. |
| **Backlink analytics** | Collect and review project-scoped backlink reports through SE Ranking Data API, with separate live HTML verification. |
| **Site audit** | Run 75 tested technical rules, inspect evidence, compare saved runs, and schedule recurring checks. |
| **Performance and visibility evidence** | Run isolated Lighthouse and explicitly refresh optional PSI, CrUX, verified webmaster data, or Ahrefs Domain Rating. |
| **Cost-aware collection** | Review request or credit estimates before paid jobs enter the queue. Reopen saved backlink reports without triggering new collection. |
| **Demo mode** | Explore the workflow using synthetic data, with no credentials or paid API calls. |
| **Your data, your history** | Keep project history locally, distinguish data sources, revisit past runs, and export rank reports. |

### From domain to SEO insight

```mermaid
flowchart LR
    A[Domain] --> B[Search profile]
    B --> C[Target keywords]
    C --> D[Usage estimate]
    D --> E[Confirmed job]
    E --> F[SERP collection]
    F --> G[Rankings]
    F --> H[Competitors]
    F --> I[Keyword Gap]
```

## Quick start

**Prerequisites:** Git, Make, and Docker with Docker Compose v2.

```bash
git clone https://github.com/alankabisov/findflare.git
cd findflare
make up
make smoke
```

Open **[http://localhost:3000](http://localhost:3000)** in your browser.

The default configuration needs no API credentials and makes no paid API requests.

> [!IMPORTANT]
> Findflare is currently a local development application, not a production-ready multi-user SaaS. It binds to the loopback interface and has no multi-user authentication. Do not expose it directly to the public internet.

<details>
<summary>Existing installations, ports, health checks, and database migrations</summary>

New installations use the `findflare` Compose project. To upgrade an existing `seo-assist` installation without switching to a new PostgreSQL volume, add `COMPOSE_PROJECT_NAME=seo-assist` to your local `.env` before running `make up`. Keep using the same project name for all Compose commands.

If port 3000 is busy:

```bash
WEB_PORT=3001 make up
SMOKE_URL=http://127.0.0.1:3001 make smoke
```

| Endpoint | Purpose |
| --- | --- |
| `/api/v1/docs` | OpenAPI documentation |
| `/api/v1/health` | API health check |

Database migrations run automatically when the API starts. To run them manually, use `make migrate`.

To stop the application while preserving its data:

```bash
docker compose down
```

</details>

### Take it for a spin with MAIA

1. Select `edumaia.ru` on the home page and save the suggested keywords as a project.
2. Open the rank-check workflow and start a **demo run**.
3. Inspect search results for individual queries, compare past runs, or download a CSV in the rankings section.
4. Open the competitor section and view the Keyword Gap for a competing domain.

The demo uses clearly marked synthetic history. Queries without a demo fixture are flagged as coverage errors. Demo results, official live results, and legacy archived results remain separate.

## Data sources

Findflare separates observation from estimation, and demo data from live data.

| Source | Use | Status |
| --- | --- | --- |
| Yandex Search API | Live SERP and rank checks | Official provider · opt-in |
| Yandex Wordstat API | Keyword demand, related queries, trends, and regions | Official provider · opt-in |
| SE Ranking Data API | Backlink reports | Opt-in, credit-based |
| Demo fixtures | Explore the rank-tracking workflow | Available without API keys |
| XMLRiver | Legacy ranking history | Archive only |

### Live rank tracking

See the [account setup guide](docs/SETUP_ACCOUNTS.md) for detailed instructions.

Create a local environment file **only if it does not already exist**:

```bash
cp .env.example .env
```

Configure `YANDEX_CLOUD_FOLDER_ID` and `YANDEX_SEARCH_API_KEY` locally. Keep `PAID_API_ENABLED` and `YANDEX_SEARCH_MAX_DAILY_REQUESTS` disabled until the provider's pricing, data rights, and expected spend have been reviewed.

Each project can have independent search profiles. Adding the same profile again opens it and adds only new keywords.

<details>
<summary>What live ranking data means and how requests are controlled</summary>

- The official Yandex Search API performs one synchronous request per keyword, collecting the first page (up to 10 documents) for the selected search profile. An empty region uses API defaults.
- Rankings reflect the API response and may differ from browser search results. A short response is not treated as proof that a domain is absent from the top 10.
- Report and CSV records include the observed depth, timestamps, and status. Public competitor positions in Google are not available.
- Reports describe only the tracked keyword set, not the entire market.
- The estimate shows the number of API requests, not their monetary price. A paid job is created only after the estimate is confirmed.
- Request reservations are held through job completion and for another 24 hours, even after cancellation. In-flight requests are not interrupted or automatically retried.
- The Yandex API integration has been tested against contract fixtures; paid live execution has not yet been validated.

</details>

### Wordstat keyword research

Open **Wordstat** to look up a phrase, inspect its monthly trend or regional demand, and add selected popular or similar queries to a search profile. Each report is an explicit provider call; importing phrases is local and does not call Wordstat.

See the [Wordstat guide](docs/WORDSTAT.md) for setup, limits, and how to save position and frequency measurements together from **Projects**.

### Backlink analytics

Backlink reports are stored per project and collected asynchronously through the SE Ranking Data API after approval of the estimated credit usage. Viewing a saved report reads existing data rather than issuing new paid requests.

Live HTML checks are stored separately from provider data. Both paid backlink collection and crawling are disabled by default.

See [Backlinks: provider setup, crawler, and migration from Common Crawl](docs/BACKLINKS.md).

### Site audit and Lighthouse

Site Audit provides bounded HTTP crawls with evidence, rule filters, exports and comparison. Enable crawling with `BACKLINK_VERIFY_ENABLED=true` and the `backlink-verify` Compose profile. To add native mobile/desktop Lighthouse and a JavaScript observation, opt in with `LIGHTHOUSE_ENABLED=true` and the `lighthouse` profile. The browser has no direct network access; its lab results reflect a restricted same-host gateway rather than the complete end-user experience.

See the [audit guide](docs/audit/README.md) for the test commands, verified provider setup and operational limits, and the [benchmark matrix](docs/audit/benchmark-matrix.md) for coverage and gaps.

## Architecture

Findflare is designed as a local application with a web interface, an API, and background collection jobs.

```mermaid
flowchart LR
    UI[Web UI] --> API[FastAPI]
    API --> DB[(PostgreSQL)]
    Worker[Background worker] --> DB
    Worker --> Yandex[Yandex Search API]
    Worker --> Backlinks[SE Ranking Data API]
```

Provider calls are opt-in. PostgreSQL stores project data, history, and the job queue; Redis is reserved in the Compose configuration and is not used for the current queue.

| Component | Responsibility |
| --- | --- |
| `apps/web/app/` | Pages, charts, tables, forms, light and dark themes |
| `apps/api/main.py` | FastAPI, migrations, projects, estimates, history, and export |
| `apps/api/providers.py` and `worker.py` | Yandex Search API adapter and background jobs |
| `apps/api/wordstat.py` | Wordstat request validation, budget reservations, and provider adapter |
| `apps/api/analysis.py` | Keyword and competitor overlap calculations |
| `apps/api/backlinks.py` and `backlink_*.py` | Backlink reports, provider adapters, credit-aware jobs, and URL observations |
| `apps/api/site_audit.py` and `audit_enrichment.py` | Deterministic crawl rules and separate optional provider evidence |
| `apps/lighthouse/` and `apps/api/lighthouse_jobs.py` | Isolated Chromium, native Lighthouse, and the bounded lab queue and gateway |
| `apps/api/migrations/` | PostgreSQL schema migrations |
| `docs/` | Architecture, specifications, data sources, security, and roadmap |

## Development

For local development outside the containerized workflow, Python 3.12 and Node.js/npm are required.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r apps/api/requirements.txt

npm --prefix apps/web ci
npm --prefix apps/web run build

make test lint
make up smoke test-db
```

## Documentation

| Guide | Description |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | System design and component responsibilities |
| [Metrics](docs/METRICS.md) | How SEO metrics are defined and interpreted |
| [Data sources](docs/DATA_SOURCES.md) | Provider boundaries and data provenance |
| [Account setup](docs/SETUP_ACCOUNTS.md) | Configure optional live search access |
| [Wordstat](docs/WORDSTAT.md) | Configure optional demand research and interpret its data |
| [Backlink analytics](docs/BACKLINKS.md) | Provider setup, crawling, and migration |
| [Site audit and Lighthouse](docs/audit/README.md) | Start audits, read evidence, connect providers, and run isolation tests |
| [Roadmap](docs/ROADMAP.md) | Project direction and upcoming work |
| [Acceptance criteria](docs/ACCEPTANCE.md) | Functional and integration checks |
| [Security](docs/SECURITY.md) | Security constraints and operational guidance |

## Project status

Findflare is an evolving local-first product. Rank tracking, keyword and backlink reports, bounded technical audits, and optional lab performance measurements are available.

Paid live execution remains unvalidated. The audit does not provide full browser-crawl or enterprise coverage. Wordstat research does not score niches automatically. OAuth authorization and refresh flows, GEO (generative engine optimization), alerts, and SaaS authentication are not implemented yet.

See the [roadmap](docs/ROADMAP.md) for the broader direction.

<details>
<summary>Upgrade from a legacy XMLRiver installation</summary>

1. Stop the old worker: `docker compose stop worker`.
2. Run `make up` with the existing database volume.
3. Previous history remains available in the XMLRiver archive. Unfinished legacy jobs are not replayed.
4. Old provider credentials are no longer used and can be removed from `.env`.

See the [backlink migration guide](docs/BACKLINKS.md) if upgrading from the old Common Crawl-based backlink system.

</details>

<details>
<summary>Security, troubleshooting, and backups</summary>

- Keep PostgreSQL, the worker, and API off public interfaces.
- Never commit `.env`, database dumps, or secrets. Provider credentials are sent in headers only to the official endpoint; raw responses and HTTP-client errors are not exposed to users.
- Public deployment first requires authentication and RBAC, shared usage limits, audit logging, and a review of data licenses and retention policies.

Check service status and logs:

```bash
docker compose ps
docker compose logs api worker web
```

If the worker stops, run `docker compose restart worker`. Interrupted running jobs are not retried automatically; stale jobs (two hours) are marked as failed.

Create a database backup:

```bash
docker compose exec -T postgres pg_dump -U kontur -Fc kontur > kontur.dump
```

Test restoration in a **separate, empty database**:

```bash
docker compose exec -T postgres createdb -U kontur kontur_restore
docker compose exec -T postgres pg_restore -U kontur -d kontur_restore < kontur.dump
```

The database volume preserves history between runs. Do not use `docker compose down -v` unless you intend to delete that data.

See [Security](docs/SECURITY.md) for operational details.

</details>

## Contributing

Ideas, bug reports, and improvements are welcome.

- [Open an issue](https://github.com/alankabisov/findflare/issues/new) to report a bug or suggest a feature.
- [Browse existing issues](https://github.com/alankabisov/findflare/issues) before starting work.
- Fork the repository, create a focused branch, run the relevant checks, and submit a [pull request](https://github.com/alankabisov/findflare/pulls).
- Never include API keys, production data, or private customer information in issues or pull requests.

---

<div align="center">
  <strong>Build smarter. Rank with confidence.</strong>
  <p>If Findflare helps you, consider giving the project a <a href="https://github.com/alankabisov/findflare">star on GitHub</a>.</p>
  <sub>Built from the real-world challenges of growing <a href="https://edumaia.ru">MAIA</a>.</sub>
</div>
