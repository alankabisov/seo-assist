# Site audit: HTTP, Lighthouse, and provider evidence

SEO Assist keeps three evidence sets separate: a bounded raw HTTP crawl, an optional local Lighthouse lab measurement, and optional provider observations. A failed or unavailable source does not turn into a zero score, a pass, or evidence that a URL is absent from search. The [benchmark matrix](benchmark-matrix.md) tracks coverage and remaining gaps.

## Start locally

- For HTTP audits and scheduled crawls, set `BACKLINK_VERIFY_ENABLED=true` in the local `.env`, then run `docker compose --profile backlink-verify up --build -d`.
- For native Lighthouse, set `LIGHTHOUSE_ENABLED=true`, then run `docker compose --profile lighthouse up --build -d`. Combine the profiles if you want to choose pages from a crawl and compare their raw and rendered observations. Both modes are off by default; neither needs a paid API.
- Open **Site Audit** and choose a domain. The HTTP panel contains findings, evidence, filters, history, and downloadable JSON or CSV. Its latest 25 runs can be selected in the UI; the API accepts a cursor for older runs. Old link-only reports are still readable.

### HTTP coverage and rules

The existing queue audits up to 16 exact-host URLs, with a 100-second request scheduling window and per-connection timeouts, up to eight sitemap documents and eight outbound checks. Seeds include the HTTPS homepage, supported sitemap indexes/gzip and in-scope HTML links/canonicals. Outbound checks do not recurse. Crawl coverage describes the known sample only. Click depth uses observed links from the homepage rather than sitemap-only discovery. No AI grades the site.

```bash
python apps/api/site_audit.py > /tmp/seo-assist-rule-catalog.json
```

The versioned catalog contains **75 tested checks**: 27 hard, 11 heuristic and 37 advisory. It covers HTTP/redirects (11), robots/index directives (2), canonical (10), sitemaps (10), links (9), on-page (17), mobile (2), media (3), JSON-LD syntax (1), hreflang (5), social cards (4), and exact main-text duplication (1). Lighthouse audits and provider records are separate. To add a check, register its observation scope, source and remediation in `apps/api/site_audit.py`, and test an issue, a pass and missing or inapplicable data in `tests/test_site_audit.py`.

Exact main-text matching is a heuristic for one observed `<main>` with at least 150 normalized characters. It is not near-duplicate analysis. Hreflang reciprocity checks use observed HTML from same-host targets; other hosts, redirects and unobserved alternates cannot provide a pass. The hreflang rules do not reconcile alternate declarations in headers or sitemaps.

### Local Lighthouse

In the Lighthouse panel choose mobile or desktop, the homepage, one explicit same-host URL, up to five representative path groups, or all parsed pages from the selected bounded crawl. Path groups are a first-segment heuristic, not template detection. One to three observations are supported via API; the UI offers one or three. Each sample starts a fresh headless Chromium profile. The workspace has one running lab job at a time and a rolling limit of 36 requested samples per day. Identical finished jobs can be reused for 15 minutes unless a new measurement is requested. Transport/runner failures get one delayed retry without overwriting samples already saved.

Review metrics, all four category scores, resource evidence, and prioritizable Lighthouse audits; overlapping HTTP/SEO checks are not counted again in the technical engine. The full Lighthouse JSON is available per sample (retained for 14 days by the worker); metadata, device, Chrome and Lighthouse versions, summary and raw/rendered comparison remain in PostgreSQL. On matching URLs, the JS observation compares title, description, canonical, generic meta `noindex`, and counts of declaration elements, H1, anchors with `href`, and JSON-LD blocks where both observations permit it. Count changes are not comparisons of the underlying links or schema entities, and do not establish what a search crawler rendered or indexed. Lighthouse TBT is diagnostic and **not** INP.

Historical lab deltas require matching target, device, sample count, profile, Chrome, Lighthouse, final URL and throttling method. The UI labels a possible regression only when each comparable median has three measurements and the increase is at least 10% and the metric floor (250 ms LCP, 200 ms FCP/Speed Index, 100 ms TBT, 0.025 CLS). Treat those as investigation signals, not significance tests or field regressions.

#### Isolation and limitations

`lighthouse-browser` is an opt-in Linux container with `network_mode: none`, non-root, all capabilities dropped, read-only root, no new privileges, a seccomp filter, resource limits and an ephemeral Chrome profile. It receives no database credentials or provider keys. DevTools uses a pipe, not an HTTP port. Do not use `--no-sandbox`, host networking or a Docker socket mount. A host that cannot start the Chromium user-namespace sandbox cannot run this measurement.

Only the separate Python worker has network access. Unix IPC allows a short-lived job token to request GETs from its exact host; each actual connection uses revalidated public DNS pinned to the IP, original HTTP Host and TLS SNI, no automatic redirects, no cookies and no environment proxy. It checks robots, request/byte/time budgets and redirect scope; it never forwards browser request headers. HTTPS redirects may change the scheme but not the host. Chrome cannot use a direct-network fallback for service workers, popups or clients not intercepted by the runner. Third-party dependencies, state-changing methods, some service worker traffic, downloads and unsupported or oversized resources will not load. The lab report reflects this environment, **not** unfiltered end-user performance. Avoid submitting secrets in audited URLs; full reports can include page excerpts or URLs and should be treated as private.

The seccomp profile is adapted from [Playwright v1.58.2](https://github.com/microsoft/playwright/blob/v1.58.2/utils/docker/seccomp_profile.json) under the included Apache-2.0 license. The additional allowed syscall is `chroot`, needed by Chromium inside its child user namespace on the tested Docker runtime. The container is not granted `CAP_SYS_CHROOT` or other capabilities.

### External sources

Set `AUDIT_ENRICHMENT_ENABLED=true` only when you want explicit refreshes. Provide only the intended credentials in `.env`, restart the API, and use **External observations**. The app caches a successful or no-data observation for 24 hours, allows one external refresh at a time and at most 12 refresh jobs per rolling day (Yandex may use two HTTP calls). Opening a report or setting a crawl schedule makes no external API calls. Non-HTTP(S), off-host and query-bearing targets are rejected. Provider values and dates are separate from observed HTTP and Lighthouse findings.

| Source | Settings | Data returned |
| --- | --- | --- |
| PageSpeed Insights | `PSI_API_KEY` | Remote Lighthouse **lab** metrics and performance score; no field data taken from PSI. |
| Chrome UX Report | `CRUX_API_KEY` | URL-level field p75 LCP, INP and CLS by device with collection dates. No implicit origin fallback; no record means not measured. |
| Google Search Console | `GSC_ACCESS_TOKEN`, `GSC_PROPERTY` | URL Inspection for a verified HTTPS root property or matching `sc-domain:host`, using a read-only access token. Inspection describes Google's observed version, not a live crawl or site-wide index size. |
| Yandex Webmaster | `YANDEX_WEBMASTER_ACCESS_TOKEN`, `YANDEX_WEBMASTER_USER_ID`, `YANDEX_WEBMASTER_HOST_ID` | Separate diagnostics and [host visibility](https://yandex.ru/dev/webmaster/doc/ru/reference/host-id-summary): site indexing status, Site Quality Index (SQI/ИКС), pages in Yandex search, and excluded pages for a verified, matching host (`https:host:443` or `http:host:80`). Not a per-URL index check or Yandex Cloud Search ranking. |
| Ahrefs Domain Rating | `AHREFS_API_KEY`, `PAID_API_ENABLED=true`, and an explicit paid confirmation on each refresh | [Domain Rating](https://docs.ahrefs.com/en/api/reference/site-explorer/get-domain-rating) for the project domain as of the requested UTC date. This uses Ahrefs API units on an uncached refresh and is not a Google or Yandex score. |

Missing Yandex figures are not treated as zero. The host summary is not timestamped by Yandex; the app records when it fetched the response, not when Yandex last indexed the site. If Yandex reports that the host is not indexed or the data is not loaded, the app saves that status without inventing counts. Ahrefs credentials are only passed to the API container, never the browser or audit worker. Ahrefs is not called by scheduled audits, report opens or provider-status checks.

Tokens are provisioned and renewed by the local operator; there is no OAuth consent or refresh flow yet. Agent/provider results are not used to invent ranking, traffic, or indexation counts.

### Comparison and monitoring

Compare each completed HTTP crawl to its predecessor or pass an earlier `baseline_id` to the comparison API. Only compatible scope, budget, source and rule versions are compared. An issue resolves only when the exact rule and page or source/target pair explicitly pass in the new crawl. Missing/no-data observations remain unchecked. Set a recurring raw crawl interval from 24 to 720 hours using the shared domain queue; changing a schedule does not enqueue a fresh job or spend external quota. The app reports changes in its history; it does not send notifications, run recurring Lighthouse jobs, or monitor competitor sites automatically.

Migrations `011_lighthouse.sql` through `014_audit_visibility_sources.sql` apply on API startup. The API paths under `/api/v1/projects/{project_id}` are `/links/internal-audit`, `/links/internal-audit/compare`, `/links/internal-audit/schedule`, `/lighthouse` and `/audit-sources`. Reports are scoped to the local project domain, not to an authenticated multi-user tenant. Keep the app loopback-only.

## Verification and limits

```bash
make test lint
npm --prefix apps/web run build
docker compose --profile lighthouse run --rm --no-deps --build lighthouse-browser node isolation-check.mjs
```

The offline Docker check uses a real Chrome/Lighthouse run on a controlled fixture, with a redirect, a JavaScript asset and a deliberately unavailable external resource. The PostgreSQL suite checks migrations, cache/retry, evidence scoping, scheduled queue deduplication and export; set `TEST_LIGHTHOUSE_SOCKET=/ipc/runner.sock` inside the Lighthouse worker container with the isolated browser running to include the native IPC test. Do not run that optional test while a real Lighthouse job is active, since both use the job gateway socket.

On Docker Desktop with Apple M4 Pro, Chromium `156.0.8078.149` and Lighthouse `13.9.1` measured the fixture in mobile and desktop modes. The approved single live mobile run for `https://edumaia.ru/` finished in 9.09 s with no Lighthouse runtime error. It intercepted 40 requests and did not load 29 under the gateway policy; its simulated LCP (2.18 s) and other values are not a field result or a full page baseline. No live PSI, CrUX, GSC, Yandex Webmaster or Ahrefs API call was made during validation; provider contracts and consent are checked offline.

For a separate CPU-only test of the rule engine, run `PYTHONPATH=apps/api python docs/tests/benchmark_audit.py 10000`. On Apple M4 Pro/macOS arm64 (Python 3.12), 100/1,000/10,000 synthetic observations took approximately 0.002/0.017/0.176 s and 46/48/73 MiB peak process RSS. This does **not** benchmark network throughput, PostgreSQL under load, Chromium concurrency or enterprise crawling. Runtime crawl limits were not increased.
