# MusicMind Kubernetes runtime

The [Helm patch](musicmind-jobs.patch) targets `musicmind/helm` in the sibling cluster-setup repository at chart version 0.1.7. It adds opt-in job support and bumps the chart to 0.2.0. It leaves the running release unchanged. Validate with `git -C ../cluster-setup apply --check "$PWD/deploy/musicmind-jobs.patch"` from the MusicMind checkout.

## Release sequence

1. Build and publish a reviewed image. Use its immutable digest in the HelmRelease. Apply the chart patch in cluster-setup and use chart version 0.2.0 together with the new image. The old image has no dispatcher or worker command.
2. Back up SQLite consistently and save the encryption key separately. Keep the existing data claim and node selector. The web, dispatcher and workers must be able to open the same local file and lock files concurrently. A single-node ReadWriteOnce claim supports this layout. Verify the storage driver before changing nodes or access mode.
3. Set `jobs.enabled: true` with `jobs.suspended: true` for the initial rollout. The template uses the existing image pull secrets, media and data claims, node selector and security context. The backend runs the image entrypoint directly. The previous Flask debug wrapper is unused. Expose the backend only through authenticated access, including Settings and Admin.
4. By default the generated key lives alongside the database. For a separately managed key set `jobs.settingsKeySecret` to an existing Secret with a `key` entry containing the same Fernet key. Keep it consistent across web, dispatcher and worker pods. Replacing it without re-encryption loses access to saved credentials.
5. Check Settings after the one-time import. Verify migrations and a read-only Admin task in a test namespace. Each worker runs one execution, records its state in SQLite and has no service account token. The web service account lists pods and reads pod logs in the release namespace. Web and dispatcher use separate service accounts with namespace-scoped Job create, get and delete permissions. Kubernetes RBAC cannot restrict Job creation by image. Protect the namespace and worker template accordingly.
6. Drain previous jobs and disable earlier schedules. Set `jobs.suspended: false` through Flux to start the minute dispatcher. Verify one daily and two hourly schedules using the selected account and timezone. Check deadlines and resource requests for long-running audio work.

## Account migrations

Chart 0.2.1 can run the Alembic account migrations in a Deployment init container. It uses the release's pinned image and mounts the same SQLite claim as the web process. The web container starts after the migration succeeds. Use an image that provides `musicmind_cli db migrate-accounts`. [Kubernetes init containers](https://kubernetes.io/docs/concepts/workloads/pods/init-containers/)

Enable schema migration in the HelmRelease values or manual Helm values when pinning a compatible image.

```yaml
databaseMigrations:
  enabled: true
```

This initializes the base catalogue schema if needed and upgrades Alembic to `accounts_01`. It works on a fresh claim before anyone has signed in. Leave the legacy ratings backfill disabled on this first release.

After the Plex owner signs in, back up the database and settings key. To backfill legacy ratings on a subsequent rollout, supply the verified server and owner identifiers explicitly.

```yaml
databaseMigrations:
  enabled: true
  legacyRatings:
    enabled: true
      ownerPlexID: "your-plex-owner-account-id"
```

This upgrades to `accounts_02`. A repeat rollout is safe. If the owner or source cannot be verified, the init container fails and the pod stays unready. Read its logs with `kubectl logs -n media deployment/musicmind -c database-migrations`. A Helm rollback changes the release resources. Use the database backup to revert database changes. See the [migration runbook](../docs/rework/11-identity-and-tenancy.md#database-upgrade-and-legacy-ratings).

## Plex sign-in

Chart 0.2.2 supports Plex sign-in with an SSO-capable MusicMind image. Pin that image in the HelmRelease and add these values to the existing HTTPS ingress configuration.

```yaml
plexAuth:
  enabled: true
  serverID: "your-plex-server-machine-identifier"
ingress:
  enabled: true
  hostname: "musicmind.example.com"
  tlsSecretName: "musicmind-tls"
```

The chart uses `https://<ingress.hostname>` for the Plex callback and Reflex API. On first startup, MusicMind reuses the Plex server ID from existing accounts or discovers it from the saved Plex URL and token. It persists the binding on the SQLite claim. For a fresh claim, supply the existing Plex URL and credentials Secret so the entrypoint can seed Settings before sign-in starts.

Keep the existing `ingress.basicAuthSecretName` during the initial rollout. Sign in as the Plex owner and verify Settings and the API before clearing that value to use Plex sign-in alone. The ingress keeps its private source ranges in both modes. Keep Plex callback query strings out of proxy access logs. See the [Plex sign-in runbook](../docs/rework/11-identity-and-tenancy.md#1-sign-in-as-the-plex-server-owner).

## Operations

The dispatcher checks due work and reconciles active executions each minute. Repeated attempts use stable execution IDs. Worker Jobs have one completion, no controller retries and a one-day cleanup TTL. Admin refreshes the latest worker output directly from Kubernetes while a job runs. Once Kubernetes removes a worker pod or rotates its output, those logs are no longer available in Admin. Older database log tables are left intact during upgrades.

Outside a configured Kubernetes deployment, run supported CLI commands directly. Admin submission requires cluster access. No local process launcher takes over. See the [cutover checks](../docs/rework/09-cutover.md) for recovery steps.
