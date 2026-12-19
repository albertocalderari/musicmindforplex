# MusicMind rework

Start from the [baseline architecture review](../architecture-baseline.md) and [repository rules](../../AGENTS.md). The [current architecture](../architecture.md) records what has changed. Each document below is an independently assignable work item. Read the handoff at the end of each prerequisite before editing shared files.

| Work | Owner | Prerequisites |
| --- | --- | --- |
| [01 Database client](01-database.md) | Integration | Existing schema |
| [02 Persistent job logs](02-job-logs.md) | Jobs | 01 |
| [03 Kubernetes execution](03-kubernetes.md) | Jobs | 02, settings contract from 04 |
| [04 Configuration store](04-configuration.md) | Configuration | 01 |
| [05 Settings page](05-settings-page.md) | Configuration | 04 |
| [06 Application extraction](06-application.md) | Interfaces | 01 |
| [07 Flask removal](07-flask-removal.md) | Interfaces | 06, jobs contract from 03 |
| [08 For You](08-for-you.md) | Integration | 01, settings contract from 04 |
| [09 Integration and cutover](09-cutover.md) | Integration | 01–08 |

The three parallel tracks are Jobs, Configuration and Interfaces. Integration owns shared schema registration, CLI, packaging, composition and final checks. Interfaces owns changes to existing Reflex state and route wiring. Configuration owns the new page, page state and navigation link. Jobs owns the job registry, executor and scheduler. Keep the working tree intact. Do not run real imports, publish playlists or deploy during tests.

Use the local SQLite data claim on the same node for web, dispatcher and worker pods. Use an injected database client with a transaction-scoped `connection()` context. Resolve settings from the committed database revision. Keep worker credentials out of arguments and logs. Pass execution IDs between components. Job history, recommendation history and configuration have independent lifetimes. Only job log entries expire under the seven-day policy.

A ticket is complete when its tests pass, dependent callers have migrated and its handoff records any unverified runtime behaviour. Cutover is a separate operational action.

[10 · REST contract and final integration](10-rest-api.md) supersedes earlier route naming and method choices.

[11 · Plex sign-in and tenant isolation](11-identity-and-tenancy.md) plans the transition from the current single-owner deployment to multiple Plex users and servers.
