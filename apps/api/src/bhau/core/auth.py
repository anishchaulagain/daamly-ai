"""Who is asking.

Everything in :mod:`bhau.core.scoping` depends on one thing being right: the
user id a session is opened for. That module makes it impossible to read
another user's rows *given* a correct id, and says nothing about where the id
came from. This is where it comes from, so this is the other half of the same
guarantee.

Three decisions, each about keeping a credential from being useful to anyone
who finds it somewhere it should not be:

**Passwords are hashed with scrypt, from the standard library.** A memory-hard
KDF is the requirement; a dependency is not. scrypt has been in ``hashlib``
since 3.6, is memory-hard by construction, and leaves one less package to keep
patched. Argon2 would be a defensible swap and would change nothing else here.

**Only a hash of a session token is stored.** A stolen database then yields no
usable sessions, which is the difference between a breach and a breach plus
every live login.

**Verification is constant-time throughout**, so neither a wrong password nor
an unknown email can be distinguished by how long the answer took.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ApiSession, User

logger = logging.getLogger(__name__)

# scrypt parameters. n=2**15 with r=8 is the interactive-login profile from
# the original paper, costing roughly 32MB and a few tens of milliseconds --
# slow enough to make offline guessing expensive, fast enough that a login
# does not feel broken.
_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_KEY_BYTES = 32

# OpenSSL refuses scrypt above 32MB unless told otherwise, and the
# parameters above need exactly that -- so the default rejects them. The
# ceiling is set with headroom rather than to the exact figure, so raising
# the cost later is a one-line change here instead of a puzzling
# 'memory limit exceeded' at the next login.
_SCRYPT_MAXMEM = 128 * 1024 * 1024

# 32 bytes of urandom. Long enough that guessing is not a strategy.
_TOKEN_BYTES = 32

DEFAULT_SESSION_TTL = timedelta(days=30)

# A hash to verify against when the email is unknown, so a login attempt for a
# non-existent account costs the same time as one for a real account. Without
# it, response time tells an attacker which addresses are registered.
_DUMMY_HASH = ""


class AuthError(Exception):
    """Base class for authentication failures."""


class InvalidCredentialsError(AuthError):
    """The email or the password was wrong.

    Deliberately one error for both. Telling somebody which half they got
    right turns a password guess into an account-enumeration tool.
    """


class EmailTakenError(AuthError):
    """An account with that email already exists."""


def hash_password(password: str) -> str:
    """Hash a password for storage, salt included.

    The stored form carries the parameters it was made with, so raising the
    cost later does not invalidate every existing password -- old hashes keep
    verifying under the parameters they were written with.
    """
    salt = secrets.token_bytes(_SALT_BYTES)
    key = hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_KEY_BYTES,
        maxmem=_SCRYPT_MAXMEM,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Whether a password matches a stored hash.

    A malformed stored hash returns False rather than raising. The caller is a
    login endpoint, and one corrupt row should fail that login rather than
    500 the service.
    """
    try:
        scheme, n, r, p, salt_hex, key_hex = stored.split("$")
    except ValueError:
        logger.warning("stored password hash is malformed")
        return False

    if scheme != "scrypt":
        logger.warning("stored password hash uses unknown scheme %r", scheme)
        return False

    try:
        candidate = hashlib.scrypt(
            password.encode(),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(key_hex) // 2,
            maxmem=_SCRYPT_MAXMEM,
        )
    except (ValueError, MemoryError):
        logger.warning("stored password hash has unusable parameters")
        return False

    return hmac.compare_digest(candidate.hex(), key_hex)


def hash_token(token: str) -> str:
    """Hash a session token for storage.

    Plain SHA-256, not a KDF, and deliberately. A session token is 32 bytes of
    urandom with no structure to guess at, so the slow hashing that protects a
    human-chosen password buys nothing here -- and this runs on every single
    request.
    """
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new session, and the one time its token is ever readable."""

    token: str
    """Returned to the caller and never stored. Only its hash is kept, so a
    stolen database yields no usable sessions."""

    user_id: UUID
    expires_at: datetime


def register(session: Session, email: str, password: str, display_name: str | None = None) -> User:
    """Create an account.

    Raises:
        EmailTakenError: that address already has an account.
    """
    normalised = _normalise_email(email)

    existing = session.execute(select(User).where(User.email == normalised)).scalar_one_or_none()
    if existing is not None:
        raise EmailTakenError(f"{normalised} already has an account")

    user = User(
        email=normalised,
        password_hash=hash_password(password),
        display_name=display_name,
    )
    session.add(user)
    session.flush()

    logger.info("registered user %s", user.id)
    return user


def authenticate(session: Session, email: str, password: str) -> User:
    """Check an email and password.

    Raises:
        InvalidCredentialsError: either was wrong. Which one is not reported,
            and both paths take the same time.
    """
    user = session.execute(
        select(User).where(User.email == _normalise_email(email))
    ).scalar_one_or_none()

    # Hash against a throwaway even when the account does not exist, so the
    # response time of "no such user" matches "wrong password".
    stored = user.password_hash if user and user.password_hash else _dummy_hash()

    if not verify_password(password, stored) or user is None or user.password_hash is None:
        raise InvalidCredentialsError("Email or password is incorrect")

    return user


def issue_session(
    session: Session,
    user_id: UUID,
    *,
    ttl: timedelta = DEFAULT_SESSION_TTL,
    user_agent: str | None = None,
) -> IssuedSession:
    """Start a session and return its token.

    The token is readable exactly once, here. Everything stored is derived
    from it.

    ``user_agent`` is trimmed hard before storage: it is long, sent by the
    client, and shown back to the user on a sessions list, so only enough to
    recognise a device is kept.
    """
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    expires_at = datetime.now(UTC) + ttl

    session.add(
        ApiSession(
            user_id=user_id,
            token_hash=hash_token(token),
            expires_at=expires_at,
            user_agent=user_agent[:255] if user_agent else None,
        )
    )
    session.flush()

    return IssuedSession(token=token, user_id=user_id, expires_at=expires_at)


def resolve_session(session: Session, token: str, *, now: datetime | None = None) -> UUID | None:
    """Whose session this token is, or ``None`` if it is not a live one.

    Must be given an *unscoped* database session. Scoping is by user and this
    is the call that establishes which user -- asking a scoped session would
    require knowing the answer first.
    """
    if not token:
        return None

    moment = now or datetime.now(UTC)

    row = session.execute(
        select(ApiSession).where(ApiSession.token_hash == hash_token(token))
    ).scalar_one_or_none()

    if row is None:
        return None

    if _aware(row.expires_at) <= moment:
        # Expired sessions are left for the sweeper rather than deleted on the
        # read path: a request that is about to be refused should not also be
        # doing write work.
        logger.info("session for user %s has expired", row.user_id)
        return None

    if row.revoked_at is not None:
        return None

    return row.user_id


def revoke_session(session: Session, token: str) -> bool:
    """End one session. Returns whether there was one to end."""
    row = session.execute(
        select(ApiSession).where(ApiSession.token_hash == hash_token(token))
    ).scalar_one_or_none()

    if row is None or row.revoked_at is not None:
        return False

    row.revoked_at = datetime.now(UTC)
    session.flush()
    return True


def purge_expired_sessions(session: Session, *, now: datetime | None = None) -> int:
    """Delete sessions that can no longer be used. Returns how many went."""
    moment = now or datetime.now(UTC)

    rows = (
        session.execute(select(ApiSession).where(ApiSession.expires_at <= moment)).scalars().all()
    )
    for row in rows:
        session.delete(row)

    session.flush()
    return len(rows)


def _normalise_email(email: str) -> str:
    """Addresses differing only in case are one address.

    Only case and surrounding space. Not dots, not plus-addressing: those mean
    different things at different providers, and deciding on a user's behalf
    that two addresses are the same is how people lose access to accounts.
    """
    return email.strip().lower()


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if not _DUMMY_HASH:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(32))
    return _DUMMY_HASH


def _aware(moment: datetime) -> datetime:
    """SQLite hands back naive datetimes; Postgres does not."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
