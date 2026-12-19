# Wordstat demand research

Findflare uses the official [Yandex Cloud Search API v2](https://yandex.cloud/en/docs/search-api/). Wordstat statistics measure queries in Yandex. They are not rankings, clicks, unique users, or a forecast of traffic. No data is collected in the background.

## Enable it locally

1. Review the [provider pricing](https://yandex.cloud/en/docs/search-api/pricing) and data terms. Create a service account in the Yandex Cloud folder used for requests, grant it `search-api.webSearch.user` on that folder, and create an API key with scope `yc.search-api.execute`. See the [Search API authentication guide](https://yandex.cloud/en/docs/search-api/api-ref/authentication).
2. Set `YANDEX_CLOUD_FOLDER_ID` and `YANDEX_WORDSTAT_API_KEY` in your local `.env`. Do not put the key in the browser or in Git. Set `PAID_API_ENABLED=true` and choose a positive `YANDEX_WORDSTAT_MAX_DAILY_REQUESTS` after reviewing costs. Keep other paid integrations' individual limits at zero if you do not intend to use them.
3. Run `make up` to recreate the services with the updated settings. Open **Integrations → Wordstat** to check configuration. A configured status does not check provider credentials or quota.

The Wordstat limit is separate from live rank tracking. Each confirmed report reserves one request in a rolling 24-hour PostgreSQL budget before calling the provider. The reservation counts even if the provider call times out or fails, and a repeated confirmation token does not call the provider again. Requests are not retried automatically. This is a local count of calls, not a currency limit or a substitute for the provider's quotas. The default local setup makes no paid requests.

## Read the reports

| Report | Meaning |
| --- | --- |
| **Popular and similar queries** | Counts over the last 30 days. The total covers searches with the supplied keywords and is not the sum of the displayed rows. Up to 50 popular phrases and 20 associations are shown. Associations need not contain the original keywords. |
| **Demand trend** | Monthly counts for the 12 most recent completed calendar months (UTC). Share is relative to all Yandex searches in each corresponding bucket. Findflare displays the value returned by the API without rescaling it. Missing months are not filled with zero. Monthly dynamics supports only the `+` search operator. |
| **Regional demand** | Counts over the last 30 days by region. Share is relative to searches within that region, not its share of worldwide matches. An interest index of 100% matches the national baseline. Geographic levels can overlap; do not add rows to estimate a total. |

All reports support an optional device filter. Popular queries and trends also support a single Yandex region filter; leave it blank for all regions. The geographic report returns the provider's full breakdown. Unknown region names are displayed by their Yandex IDs.

Select rows from either phrase list and import them into a search profile. This uses the normal local keyword import: duplicates are normalized and removed, and each profile can hold at most 100 phrases of up to 240 characters. Imported phrases do not start a rank check or issue another Wordstat request.

Results stay in the current view and are not saved as reports. Only imported phrases and minimal request reservations (a confirmation ID and time, expired entries removed on subsequent reservations) go into PostgreSQL. The service sends the requested phrase and filters to Yandex. Automatic niche scoring is not included.
