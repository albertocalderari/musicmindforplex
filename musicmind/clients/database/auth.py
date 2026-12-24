"""Server-side Plex accounts, login transactions and sessions."""

import json

from sqlalchemy import (
    Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, MetaData, Table, Text, UniqueConstraint,
    delete, select, update,
)
from sqlalchemy.dialects.sqlite import insert

from musicmind.clients.database import Database
from musicmind.clients.database.account_migration import backfill_legacy_ratings, inspect_catalogue
from musicmind.migrations.runner import upgrade_account_schema, upgrade_legacy_ratings
from musicmind.models.auth import AccountAccess, PlexIdentity, PlexLogin, UserGrant

metadata = MetaData()
logins = Table(
    "auth_logins", metadata,
    Column("key", Text, primary_key=True),
    Column("data", Text, nullable=False),
    Column("expires", Float, nullable=False, index=True),
)
accounts = Table(
    "auth_accounts", metadata,
    Column("id", Integer, primary_key=True),
    Column("server_id", Text, nullable=False),
    Column("plex_account_id", Text, nullable=False),
    Column("email", Text),
    Column("plex_username", Text),
    Column("role", Text, nullable=False),
    UniqueConstraint("server_id", "plex_account_id"),
    CheckConstraint("role IN ('owner', 'member')"),
)
grants = Table(
    "auth_account_grants", metadata,
    Column("account_id", Integer, ForeignKey(accounts.c.id), primary_key=True),
    Column("role", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
    CheckConstraint("role IN ('admin', 'member')"),
)
sessions = Table(
    "auth_sessions", metadata,
    Column("key", Text, primary_key=True),
    Column("server_id", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("account_id", Integer, ForeignKey(accounts.c.id), nullable=False),
    Column("expires", Float, nullable=False, index=True),
)

server_binding = Table(
    "auth_server_binding", metadata,
    Column("id", Integer, primary_key=True),
    Column("server_id", Text, nullable=False),
    CheckConstraint("id = 1"),
)


class AuthStore:
    def __init__(self, database: Database):
        self.database = database

    def initialize(self):
        with self.database.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            upgrade_account_schema(conn)
            server_binding.create(conn.sqlalchemy_connection, checkfirst=True)

    def bound_server_id(self):
        with self.database.connection() as conn:
            return conn.execute(select(server_binding.c.server_id)).scalar_one_or_none()

    def legacy_server_ids(self):
        with self.database.connection() as conn:
            return set(conn.execute(select(accounts.c.server_id).distinct()).scalars())

    def bind_server(self, server_id):
        with self.database.connection() as conn:
            conn.execute(insert(server_binding).values(id=1, server_id=server_id).on_conflict_do_nothing())
            return conn.execute(select(server_binding.c.server_id)).scalar_one()

    def migrate_accounts(self, *, server_id, owner_plex_id, schema_only, dry_run):
        with self.database.connection() as conn:
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")
            inspect_catalogue(conn)
            if not dry_run:
                upgrade_account_schema(conn)
            if schema_only:
                return None
            backfill = backfill_legacy_ratings(conn, server_id, owner_plex_id, dry_run=True)
            return backfill if dry_run else upgrade_legacy_ratings(conn, server_id, owner_plex_id)

    def start_login(self, key, data, now, expires):
        with self.database.connection() as conn:
            conn.execute(delete(logins).where(logins.c.expires <= now))
            conn.execute(logins.insert().values(key=key, data=json.dumps(data), expires=expires))

    def consume_login(self, key, now):
        with self.database.connection() as conn:
            value = conn.execute(delete(logins).where(logins.c.key == key, logins.c.expires > now)
                                 .returning(logins.c.data)).scalar_one_or_none()
        return json.loads(value) if value is not None else None

    def create_session(self, key, server_id, login: PlexLogin, previous_key, now, expires):
        identity = login.identity
        with self.database.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if login.owns_server:
                account = insert(accounts).values(server_id=server_id, plex_account_id=identity.account_id,
                                                   role="owner")
                account_id = conn.execute(account.on_conflict_do_update(
                    index_elements=[accounts.c.server_id, accounts.c.plex_account_id],
                    set_={"role": "owner"},
                ).returning(accounts.c.id)).scalar_one()
                role = "owner"
            else:
                row = conn.execute(select(accounts.c.id, grants.c.role).join(grants).where(
                    accounts.c.server_id == server_id, accounts.c.plex_account_id == identity.account_id,
                    accounts.c.role == "member", grants.c.enabled.is_(True),
                )).one_or_none()
                if row is None:
                    return None
                account_id, role = row
            conn.execute(update(accounts).where(accounts.c.id == account_id).values(
                email=identity.email, plex_username=identity.username,
            ))
            conn.execute(delete(sessions).where(sessions.c.expires <= now))
            if previous_key:
                conn.execute(delete(sessions).where(sessions.c.key == previous_key))
            conn.execute(sessions.insert().values(
                key=key, server_id=server_id, subject=identity.account_id, account_id=account_id, expires=expires,
            ))
        return AccountAccess(account_id, role, identity.account_id)

    def session_account(self, key, server_id, now):
        with self.database.connection() as conn:
            row = conn.execute(select(accounts.c.id, accounts.c.role, grants.c.role, grants.c.enabled, accounts.c.plex_account_id)
                               .select_from(sessions.join(accounts).outerjoin(grants)).where(
                                   sessions.c.key == key, accounts.c.server_id == server_id,
                                   sessions.c.expires > now,
                               )).one_or_none()
        if row is None:
            return None
        account_id, account_role, grant_role, enabled, plex_account_id = row
        if account_role == "owner":
            return AccountAccess(account_id, "owner", plex_account_id)
        return AccountAccess(account_id, grant_role, plex_account_id) if enabled else None

    def user_grants(self, server_id):
        with self.database.connection() as conn:
            rows = conn.execute(select(accounts.c.plex_account_id, accounts.c.email, accounts.c.plex_username,
                                       grants.c.role, grants.c.enabled).join(grants).where(
                                           accounts.c.server_id == server_id, accounts.c.role == "member",
                                       )).all()
        return {account_id: UserGrant(PlexIdentity(account_id, email, username), role, enabled)
                for account_id, email, username, role, enabled in rows}

    def set_user_access(self, server_id, actor: AccountAccess, user: PlexIdentity, role, enabled):
        with self.database.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            actor_role = conn.execute(select(accounts.c.role, grants.c.role, grants.c.enabled)
                                      .outerjoin(grants).where(accounts.c.id == actor.account_id,
                                                              accounts.c.server_id == server_id)).one_or_none()
            if not actor_role or (actor_role[0] != "owner" and actor_role[1:] != ("admin", True)):
                return False
            owner = actor_role[0] == "owner"
            account = insert(accounts).values(
                server_id=server_id, plex_account_id=user.account_id, role="member",
                email=user.email, plex_username=user.username,
            )
            account_id = conn.execute(account.on_conflict_do_update(
                index_elements=[accounts.c.server_id, accounts.c.plex_account_id],
                set_={"plex_account_id": account.excluded.plex_account_id},
                where=accounts.c.role == "member",
            ).returning(accounts.c.id)).scalar_one_or_none()
            if account_id is None:
                return False
            current_role = conn.execute(select(grants.c.role).where(grants.c.account_id == account_id)).scalar()
            if not owner and (role == "admin" or current_role == "admin"):
                return False
            grant = insert(grants).values(account_id=account_id, role=role, enabled=enabled)
            conn.execute(grant.on_conflict_do_update(
                index_elements=[grants.c.account_id],
                set_={"role": grant.excluded.role, "enabled": grant.excluded.enabled},
            ))
            if not enabled or (current_role and current_role != role):
                conn.execute(delete(sessions).where(sessions.c.account_id == account_id))
            return True

    def revoke_session(self, key):
        with self.database.connection() as conn:
            conn.execute(delete(sessions).where(sessions.c.key == key))
