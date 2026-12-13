# MusicMind Kubernetes runtime

The [Helm patch](musicmind-jobs.patch) targets `musicmind/helm` in the sibling cluster-setup repository at chart version 0.1.7. It adds opt-in job support and bumps the chart to 0.2.0. It leaves the running release unchanged. Validate with `git -C ../cluster-setup apply --check "$PWD/deploy/musicmind-jobs.patch"` from the MusicMind checkout.

## Release sequence

1. Build and publish a reviewed image. Use its immutable digest in the HelmRelease. Apply the chart patch in cluster-setup and use chart version 0.2.0 together with the new image. The old image has no dispatcher or worker command.
2. Back up SQLite consistently and save the encryption key separately. Keep the existing data claim and node selector. The web, dispatcher and workers must be able to open the same local file and lock files concurrently. A single-node ReadWriteOnce claim supports this layout. Verify the storage driver before changing nodes or access mode.
3. Set `jobs.enabled: true` with `jobs.suspended: true` for the initial rollout. The template uses the existing image pull secrets, media and data claims, node selector and security context. The backend runs the image entrypoint directly. The previous Flask debug wrapper is unused. Expose the backend only through authenticated access, including Settings and Admin.
4. By default the generated key lives alongside the database. For a separately managed key set `jobs.settingsKeySecret` to an existing Secret with a `key` entry containing the same Fernet key. Keep it consistent across web, dispatcher and worker pods. Replacing it without re-encryption loses access to saved credentials.
5. Check Settings after the one-time import. Verify migrations and a read-only Admin task in a test namespace. Each worker runs one execution, records its state in SQLite and has no service account token. The web service account lists pods and reads pod logs in the release namespace. Web and dispatcher use separate service accounts with namespace-scoped Job create, get and delete permissions. Kubernetes RBAC cannot restrict Job creation by image. Protect the namespace and worker template accordingly.
6. Drain previous jobs and disable earlier schedules. Set `jobs.suspended: false` through Flux to start the minute dispatcher. Verify one daily and two hourly schedules using the selected account and timezone. Check deadlines and resource requests for long-running audio work.

## Operations

The dispatcher checks due work and reconciles active executions each minute. Repeated attempts use stable execution IDs. Worker Jobs have one completion, no controller retries and a one-day cleanup TTL. Admin refreshes the latest worker output directly from Kubernetes while a job runs. Once Kubernetes removes a worker pod or rotates its output, those logs are no longer available in Admin. Older database log tables are left intact during upgrades.

Outside a configured Kubernetes deployment, run supported CLI commands directly. Admin submission requires cluster access. No local process launcher takes over. See the [cutover checks](../docs/rework/09-cutover.md) for recovery steps.
