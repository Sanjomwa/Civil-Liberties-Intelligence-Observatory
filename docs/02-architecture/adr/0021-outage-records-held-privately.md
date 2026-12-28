# ADR-0021: Outage records from IODA and Cloudflare Radar are held privately, as a control

**Status:** Accepted, 2026-12-27.
**Supersedes:** ADR-0003, for IODA only ("manual corroboration ... not pipeline ingestion").
**Related:** ADR-0008 (source acceptance gate); TD-151.

## Context

ADR-0003 placed IODA below the core sources because it answers much the same question as OONI: can the network be reached? That was a question about adding evidence to a score. Outage records now have a different job. When requests to one app fail, the first thing to ask is whether the network's own connection was failing in the same hours. OONI can't answer that well, because probes without a connection don't report. An outage record can, so it works as a control, not as more evidence of blocking.

## Decision

1. IODA outage events, the alerts behind them, and Cloudflare Radar traffic anomalies for Kenya are loaded into a private BigQuery dataset by `Bruin/scripts/outage_records/`.
2. The loader is public. The records aren't: they aren't in this repository, on the dashboard or in any mart, and nothing in the pipeline reads them.
3. An outage record can show that a connection was lost. It can't show who caused it. The absence of a record isn't proof that the connection was fine.
4. A published finding may say in words what these records show for its own hours, with credit to the source. It never includes the records, their values or charts of them. The sources' terms are checked again before anything is published.

## The ADR-0008 gate

| Dimension | IODA (Georgia Tech) | Cloudflare Radar |
|---|---|---|
| Licence | None published. The API's responses are marked "All Rights Reserved". Asked in November and December 2026; no reply yet | API data under CC BY-NC 4.0 |
| Commercial use | Treated as not allowed | Not allowed |
| Independence | Separate from OONI and from the networks it measures | Separate from OONI; it sees only Cloudflare's own traffic |
| Provenance and method | Published | Published in outline |
| Time | Start and duration | Start and end |
| Place | Country and network | Country and network |
| Says who or why | No | No |
| Effect on confidence | Can stop a wrong claim. Can't raise one by itself | The same |
| Value | Strengthens existing findings | Strengthens existing findings |
| Upkeep | Open API, no promise of stability | Official API, needs a token |

## Consequences

- Both sources are credited wherever a result rests on them. Records are never redistributed, and IODA's will be changed or removed if IODA asks.
- Neither source can support commercial use.
- Loading and using these records is settled by this ADR. A later review may question a published use, but it doesn't need to reopen the loading.
- The records are one download, not a feed. Each row carries its file, that file's hash and, where known, the time it was retrieved.

*Amended 2026-12-28: IODA's alerts were added. An event gives a start and a length; the size of the drop is in the alert that opened it.*
