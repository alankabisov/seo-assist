<div align="center">
  <img src="docs/assets/seo-assist-logo.png" alt="SEO Assist — falcon compass logo" width="560">

  <h1>SEO Assist</h1>

  <p><strong>Know where you rank. See who outranks you. Find what to improve.</strong></p>

  <p>A local-first SEO intelligence workspace for the Russian search market.<br>
  Track rankings, discover competitors, uncover keyword gaps, and analyze backlinks — without losing control of your data or API spend.</p>

  <p>
    <a href="https://github.com/alankabisov/seo-assist/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/alankabisov/seo-assist?style=flat-square&amp;logo=github&amp;color=00BFA5"></a>
    <a href="https://github.com/alankabisov/seo-assist/forks"><img alt="GitHub forks" src="https://img.shields.io/github/forks/alankabisov/seo-assist?style=flat-square&amp;logo=github&amp;color=00BFA5"></a>
    <a href="https://github.com/alankabisov/seo-assist/issues"><img alt="Open issues" src="https://img.shields.io/github/issues/alankabisov/seo-assist?style=flat-square"></a>
    <a href="https://github.com/alankabisov/seo-assist/commits"><img alt="Last commit" src="https://img.shields.io/github/last-commit/alankabisov/seo-assist?style=flat-square&amp;color=00BFA5"></a>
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

## Why SEO Assist?

SEO shouldn't mean juggling disconnected reports, spreadsheets, and expensive subscriptions just to answer a simple question: **what is stopping my website from growing in search?**

SEO Assist brings the essentials together in one workspace, from a domain and a set of target keywords to search visibility, competitor insights, keyword gaps, and backlink reports.

Built for developers, indie founders, SEO specialists, and small teams who want actionable data, transparent collection costs, and the freedom to run their own tooling.

- **Local-first by design:** run the application on your own machine and keep project history in your own database.
- **No surprise API calls:** paid collection is disabled by default, and jobs require a confirmed usage estimate.
- **Evidence over vanity metrics:** reports show what was actually observed, not an imaginary picture of the entire search market.

## Why we built it

SEO Assist started with a real problem: finding a practical SEO assistant for **[MAIA](https://edumaia.ru)**, an AI tutor that helps students prepare for Russia's Unified State Exam (EGE) and Basic State Exam (OGE).

The goal was simple: understand what students search for, see who competes for those searches, and identify where MAIA could grow — without stitching together disconnected tools or paying for features it didn't need.

The search for a better workflow became a product of its own. **SEO Assist is built on the belief that useful search data should be transparent, actionable, and under your control.**

## Features

| Capability | What you can do |
| --- | --- |
| **Rank tracking** | Track a domain against selected keywords, inspect SERP results, compare historical checks, and export CSV reports. |
| **Competitor discovery** | Identify domains competing for the same tracked keywords and compare observed search visibility. |
| **Keyword Gap** | Discover observed gaps between your domain and competitors across tracked queries. |
| **Search profiles** | Maintain separate keyword sets and ranking histories by search engine, region, and device. |
| **Backlink analytics** | Collect and review domain-scoped backlink reports through SE Ranking Data API, with separate live HTML verification. |
| **Site audit** | Run 43 tested HTTP and HTML rules, inspect evidence, compare saved runs, and schedule recurring checks. |
| **Performance evidence** | Run optional native Lighthouse in an isolated browser worker or explicitly refresh PSI, CrUX, and verified webmaster observations. |
| **Cost-aware collection** | Review request or credit estimates before paid jobs enter the queue. Reopen saved backlink reports without triggering new collection. |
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
git clone https://github.com/alankabisov/seo-assist.git
cd seo-assist
make up
```

Open **[http://localhost:3000](http://localhost:3000)** in your browser.

The default configuration needs no API credentials and makes no paid API requests.

> [!IMPORTANT]
> SEO Assist is currently a local development application, not a production-ready multi-user SaaS. It binds to the loopback interface and has no multi-user authentication. Do not expose it directly to the public internet.

<details>
<summary>Ports, health checks, and database migrations</summary>

If port 3000 is busy:

```bash
WEB_PORT=3001 make up
```

| Endpoint | Purpose |
| --- | --- |
| `/api/v1/docs` | OpenAPI documentation |
| `/api/v1/health` | API health check |

Database migrations run automatically when the API starts. To run them manually, use `make migrate`.

The default Docker Compose project name is `seo-assist`. If an earlier installation used a different name, keep its `COMPOSE_PROJECT_NAME` until you have backed up and restored its PostgreSQL data into the new stack. Renaming a Compose project does not move its volumes.

To stop the application while preserving its data:

```bash
docker compose down
```

</details>

### Run a rank check

1. Add your domain and target keywords. Type a region name or code in the profile form to find it in the Yandex region directory.
2. With the Yandex integration enabled, click **Check rankings**. The button shows the number of paid requests before you start.
3. View results and previous runs below the project settings. Inspect individual queries or download a CSV from the same page.
4. Open the competitor section to view the Keyword Gap for a competing domain.

## Data sources

The application shows live provider observations and legacy archived results separately.

| Source | Use | Status |
| --- | --- | --- |
| Yandex Search API | Live SERP and rank checks | Official provider · opt-in |
| SE Ranking Data API | Backlink reports | Opt-in, credit-based |
| XMLRiver | Legacy ranking history | Archive only |

### Live rank tracking

See the [account setup guide](docs/SETUP_ACCOUNTS.md) for detailed instructions.

Create a local environment file **only if it does not already exist**:

```bash
cp .env.example .env
```

Configure `YANDEX_CLOUD_FOLDER_ID` and `YANDEX_SEARCH_API_KEY` locally. Keep `PAID_API_ENABLED` and `YANDEX_SEARCH_MAX_DAILY_REQUESTS` disabled until the provider's pricing, data rights, and expected spend have been reviewed.

Each domain can have independent search profiles for rankings, keywords, search competitors, and ranking reports. Adding the same profile again opens it and adds only new keywords.

<details>
<summary>What live ranking data means and how requests are controlled</summary>

- The official Yandex Search API performs one synchronous request per keyword. It requests up to [100 results on the first page](https://github.com/yandex-cloud/cloudapi/blob/master/yandex/cloud/searchapi/v2/search_service.proto), without paging or retrying. An empty region uses API defaults.
- Rankings reflect the order in the API response and may differ from browser search results. If the host is absent, no position is inferred. A short response is not treated as proof that a domain is absent beyond the returned results. Competitor and Keyword Gap metrics still use the top 10.
- Report and CSV records include the requested and observed depth, timestamps, and status. Older live checks retain their original 10-result depth. Public competitor positions in Google are not available.
- Reports describe only the tracked keyword set, not the entire market.
- The check button shows the number of API requests, not their monetary price. Clicking it approves up to that number. Opening a project or report does not start collection.
- Request reservations are held through job completion and for another 24 hours, even after cancellation. In-flight requests are not interrupted or automatically retried.
- The Yandex API integration has been tested against contract fixtures; paid live execution has not yet been validated.

</details>

### Backlink analytics

Links and Site Audit are scoped to the domain, not to a search profile. Reports, monitoring, audits, and credit limits are shared across that domain's profiles. Brand mention checks use saved live search observations from those profiles without buying searches.

Backlink reports are collected asynchronously through the SE Ranking Data API after approval of the estimated credit usage. Viewing a saved report reads existing data rather than issuing new paid requests.

Live HTML checks are stored separately from provider data. Both paid backlink collection and crawling are disabled by default.

See [Backlinks: provider setup, crawler, and migration from Common Crawl](docs/BACKLINKS.md).

### Site audit and Lighthouse

Site Audit provides bounded HTTP crawls with evidence, rule filters, exports and comparison. Enable crawling with `BACKLINK_VERIFY_ENABLED=true` and the `backlink-verify` Compose profile. To add native mobile/desktop Lighthouse and a JavaScript observation, opt in with `LIGHTHOUSE_ENABLED=true` and the `lighthouse` profile. The browser has no direct network access; its lab results reflect a restricted same-host gateway rather than the complete end-user experience.

See the [audit guide](docs/audit/README.md) for the test commands, optional provider setup and operational limits, and the [benchmark matrix](docs/audit/benchmark-matrix.md) for coverage and gaps.

## Architecture

SEO Assist is designed as a local application with a web interface, an API, and background collection jobs.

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
make up test-db
```

Run `make smoke` only against a disposable instance. It creates test profiles and uses synthetic fixtures without sending paid requests.

## Documentation

| Guide | Description |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | System design and component responsibilities |
| [Metrics](docs/METRICS.md) | How SEO metrics are defined and interpreted |
| [Data sources](docs/DATA_SOURCES.md) | Provider boundaries and data provenance |
| [Account setup](docs/SETUP_ACCOUNTS.md) | Configure optional live search access |
| [Backlink analytics](docs/BACKLINKS.md) | Provider setup, crawling, and migration |
| [Site audit and Lighthouse](docs/audit/README.md) | Start audits, read evidence, connect providers, and run isolation tests |
| [Roadmap](docs/ROADMAP.md) | Project direction and upcoming work |
| [Acceptance criteria](docs/ACCEPTANCE.md) | Functional and integration checks |
| [Security](docs/SECURITY.md) | Security constraints and operational guidance |

## Project status

SEO Assist is an evolving local-first product. Rank tracking, keyword and backlink reports, bounded technical audits, and optional lab performance measurements are available.

Paid live execution remains unvalidated. The audit does not provide full browser-crawl or enterprise coverage. OAuth authorization and refresh flows, Wordstat, GEO (generative engine optimization), alerts, and SaaS authentication are not implemented yet.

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

- [Open an issue](https://github.com/alankabisov/seo-assist/issues/new) to report a bug or suggest a feature.
- [Browse existing issues](https://github.com/alankabisov/seo-assist/issues) before starting work.
- Fork the repository, create a focused branch, run the relevant checks, and submit a [pull request](https://github.com/alankabisov/seo-assist/pulls).
- Never include API keys, production data, or private customer information in issues or pull requests.

---

<div align="center">
  <strong>Build smarter. Rank with confidence.</strong>
  <p>If SEO Assist helps you, consider giving the project a <a href="https://github.com/alankabisov/seo-assist">star on GitHub</a>.</p>
  <sub>Built from the real-world challenges of growing <a href="https://edumaia.ru">MAIA</a>.</sub>
</div>
