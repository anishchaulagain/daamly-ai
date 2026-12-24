"""Alembic migrations for the database schema.

Run on start (``BHAU_MIGRATE_ON_START``, on by default) and by
``npm run db:migrate``. A model change needs a revision, numbered after the
last one: ``npm run db:revision -- --rev-id 0002 -m "what changed"``. Read
what it generated before committing it.
"""
