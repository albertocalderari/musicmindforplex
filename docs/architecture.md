# MusicMind architecture

This describes the reworked source tree. For the previous implementation and the findings that motivated the changes, see the [baseline review](architecture-baseline.md). The [work files](rework/README.md) record the assignments and acceptance criteria. The [deployment guide](../deploy/README.md) covers Kubernetes integration.

## Runtime and dependency injection

```mermaid
flowchart TD
    Browser[Browser] --> UI[Reflex session events]
    HTTP[HTTP caller] --> Routes[FastAPI routes]
    UI --> App[Application]
    Routes --> App
    UI --> Settings[Settings service]
    UI --> Jobs[Job service]
    Dispatch[Minute dispatcher] --> Jobs
    Jobs --> K8s[Kubernetes Jobs API]
    K8s --> Worker[One worker pod per execution]
    Worker --> Tasks[Import, analysis and daily tasks]
    Worker --> DB[(SQLite)]
    Jobs --> DB
    Settings --> DB
    App --> DB
    Tasks --> DB
    Tasks --> Providers[Plex, Last.fm, OpenAI and metadata services]
    App --> Providers
```

[main.py](../musicmind/main.py) loads bootstrap inputs, builds the database, settings and jobs services, and passes required collaborators to [application.builder.build](../musicmind/application/builder.py). The resulting runtime has concrete dependencies. [Reflex startup](../musicmind_ui/musicmind_ui.py) supplies them to the state and HTTP builders and initializes the schema during backend startup. Compiling the frontend does not require a working Plex connection.

The [Reflex state](../musicmind_ui/state.py) owns browser-specific drafts, errors and selection. [FastAPI](../musicmind_ui/http_api.py) serves stateless requests from the same backend. Both use [application operations](../musicmind/application/workflows.py) directly. HTTP requests never need the caller's Reflex state. Flask, its internal test client, legacy templates and local job streaming endpoints have been removed. The [REST API contract](api.md) and [route migration table](rework/10-rest-api.md) record versioned paths and compatibility decisions.

For a playlist preview, the application interprets the prompt, applies explicit filters, queries the catalogue, logs the query and sequences the draft through the [playlist engine](../musicmind/application/playlist.py). Saving a manual playlist uses the Plex client. The reserved For You name protects the daily playlist identity.

## State and configuration

| State | Owner | Lifetime |
| --- | --- | --- |
| Catalogue, analysis, play history and query history | [SQLite client](../musicmind/clients/database/__init__.py) and [schema](../musicmind/db/schema.py) | Persistent across worker and web restarts |
| Integration settings and encrypted secrets | [Settings service](../musicmind/application/settings.py) and [repository](../musicmind/clients/database/settings.py) | Versioned record in SQLite. The key is outside the database |
| Job identity, claims, progress and result | [Job store](../musicmind/clients/database/jobs.py) | Persists beyond the Kubernetes Job lifetime |
| Job output | Kubernetes worker pod | Admin reads a bounded tail while the worker pod and its logs are available |
| Daily payload and play checkpoints | [Daily store](../musicmind/clients/database/daily.py) | Independent of job logs and Kubernetes cleanup |
| Live playlist and track availability | Plex | A successful publication requires verified membership and order |

[Bootstrap configuration](../musicmind/config.py) locates the database, assets and encryption key. The [Settings page](../musicmind_ui/views/settings.py) at `/settings` edits integration values. Credentials are write-only in the UI. Updating a stale revision fails without overwriting another editor's changes. A worker takes a settings snapshot when it starts. The dispatcher reads the current schedule on every tick. Protect the entire service with authenticated ingress and back up the key and database together.

## Job execution

Admin and scheduled submissions go through the [job service](../musicmind/application/jobs.py). A transaction reserves the execution ID and conflict keys. The [Kubernetes client](../musicmind/clients/kubernetes.py) creates a named Job using the deployment's worker template. The pod claims the execution atomically before calling any task. This prevents a replacement pod from repeating side effects for the same execution.

The [worker](../musicmind/application/job_worker.py) emits sanitized output to the pod, including task boundaries and elapsed time during long runs. Admin uses the stored execution and Kubernetes identities to verify the pod and refresh its output. Group and Full Sync stages run inside one worker pod in dependency order. Failure skips dependent stages and allows unrelated work to continue. Native audio utilities and Synapse's isolated analysis process remain internal to the task. They do not launch Admin or scheduled jobs.

The [dispatcher](../musicmind/job_runtime.py) runs as a Kubernetes CronJob every minute. It reconciles active jobs and considers the current local day for For You and the current hour for Plex history and Last.fm. Automatic checks require the relevant integrations and enabled settings. The deployment uses the same node-local data volume for all three process types. Multiple independent copies of the SQLite file would break coordination.

## For You

The [daily workflow](../musicmind/application/daily.py) checks the configured Plex account. The first check considers qualifying plays since publication. A play can come from any Plex source. A saved checkpoint defers publication for the remainder of that local day. Later days consider only newer plays for that mix. The check runs again before writing. Unavailable history prevents replacement.

An eligible run ranks owned songs from listening history, ratings and recent picks. [Selection](../musicmind/application/for_you.py) combines the date, anniversaries, news and historical events with structured OpenAI output, bounded retries and a personal fallback. It varies the opening artists and saves 30 ordered picks before publishing. Unpublished runs do not consume future picks.

A pending run reuses the same payload after failure. A completed run compares saved keys with Plex in order. A rerun repairs an unplayed missing or altered playlist without another recommendation request. The publisher updates a regular playlist in place and verifies the final order before recording success.

## Verification boundaries

The local suite exercises application operations, SQLite persistence, settings, API and UI adapters, scheduling and simulated Kubernetes and Plex failures. Live admission, volume locking across real pods, worker resource sizing, registry access and rollout remain deployment checks. Follow the [cutover plan](rework/09-cutover.md) before enabling schedules.
