# Repository guidance

Keep Python packages at the repository root. Use a flat package layout without a `src/` directory.

Use this structure inside each application package:

- `application/` contains business logic, including recommendations, imports, history and resync workflows. It receives clients through dependency injection. Keep package-level modules for composition, configuration and thin command entry points.
- `application/builder.py` exposes `build(dep1, dep2, ...)` and assembles the application from its injected dependencies.
- `config.py` defines and loads application configuration.
- `models/` contains the application's shared data models.
- `clients/` contains adapters that talk to external systems, including the database. Keep client-specific models with the client that owns them.
- `main.py` loads configuration, builds the clients, passes them to `application.builder.build`, and runs the resulting application.

Callers supply dependencies explicitly. Every dependency is required and non-nullable unless the user explicitly specifies otherwise. Use constructors for direct initialization. Use `build(dep1, dep2, ...)` for composition that wires or adapts collaborators.

The database must be an injected client. Business logic receives it as a required dependency and accesses the database through it. Open connections and manage their lifetime in the database client, with `main.py` responsible for wiring it in.

For user-facing UI, UX, styling, and interaction work, read and follow [docs/ux-guidelines.md](docs/ux-guidelines.md), along with any applicable page-specific brief. Preserve existing user changes and follow newer explicit user instructions when they conflict with the guidelines.

## Patterns to avoid

- Do not generate a factory that only forwards arguments to a constructor, even if the component has collaborators. Avoid redundant truthiness or `None` guards for required inputs. Validate actual configuration constraints at the boundary where configuration is read. Supply concrete dependencies when composing the app.
- Never use `print()`. Use Python logging for CLI messages, progress and diagnostics. Do not write those messages directly to stdout or stderr. Never log credentials. Display interactive credentials only on the operator's terminal. Run Ruff to check this rule.
- Use SQLAlchemy for database access through the injected client. Prefer Core expressions and bind every data value in SQL. Keep dynamic SQL identifiers and fragments fixed in code or select them from an explicit allowlist. Keep the user-authored SQL console behind SQLite's read-only authorizer, separate from application statements.
- Do not hide services behind module globals, service locators, singleton getters such as `get_application()` or `get_settings()`, lazy initialization, or startup guards that raise when a dependency is missing. Pass the application, settings and job service into the HTTP and Reflex builders that need them. Use the same builders with fakes in tests.
- Do not open SQLite connections from UI, routes, commands or business logic. The injected database client owns connection lifetime. Keep shared models in `models/` and client-specific models with the owning client.
- Keep runtime configuration in the database and edit it through Settings. Bootstrap paths, key material and deployment inputs stay outside the database. Avoid import-time configuration and credential lookups.
- Keep Reflex as the UI and serve stateless FastAPI routes alongside it. No Flask bridge, internal HTTP test client, legacy templates or dependence on browser session state in the API.
- Submit Admin and scheduled work through the injected Kubernetes job service. No local subprocess launchers or scheduler loops inside web workers. Persist job output in the database and prune entries older than seven days on every job log read and write.
- Keep BPM values displayed as integers and use floating notifications for transient match counts. Follow the existing UX guidelines for all UI changes.

## REST API

Follow [REST API Best Practices](https://restfulapi.net/rest-api-best-practices/) and the [MusicMind API contract](docs/api.md). Use versioned, lowercase resource paths with plural collection nouns. Represent ownership with nested resources and filters, ordering and pagination with query parameters. Keep GET safe. Use POST for creation or processing, PUT for replacement, PATCH for partial updates and DELETE for removal. Return accurate status codes, validation errors with a stable shape, and a Location header for identifiable new resources.

Keep request models explicit, inputs bounded, private responses protected and logs free of credentials and request bodies. Keep the OpenAPI schema, callers, migration notes and contract tests in sync. Preserve compatible clients during version changes and never retain a mutating GET for compatibility.
