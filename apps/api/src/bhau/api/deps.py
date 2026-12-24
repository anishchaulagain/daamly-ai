"""What a request is given.

The important one is :func:`current_user`. Every route that touches user data
takes a session already scoped to the caller, so a new endpoint cannot forget
to filter -- it has nothing to filter *with* unless it asks for a scoped
session, and asking for one is how it gets a database connection at all.

That is the pairing :mod:`bhau.core.scoping` is built around. The ORM makes
another user's rows unreachable given a correct id; this is where the id comes
from; and the only way for a route to reach the database conveniently is
through the dependency that applies both.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from bhau.core.auth import resolve_session
from bhau.core.db import session_scope
from bhau.core.ratelimit import RateLimiter
from bhau.core.scoping import owned_session
from bhau.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)


def settings(request: Request) -> Settings:
    """The settings this application was built with.

    Read from the app rather than from the cached global, so that
    ``create_app(settings=...)`` actually changes what the routes see. Taking
    them from the global would make that argument silently decorative -- it
    would configure CORS and nothing else, and a test or a second app in one
    process would quietly run on production configuration.
    """
    configured = getattr(request.app.state, "settings", None)
    return configured if isinstance(configured, Settings) else get_settings()


SettingsDep = Annotated[Settings, Depends(settings)]


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to continue",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return authorization[7:].strip()


def current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> UUID:
    """Who is making this request.

    Resolved on an unscoped database session, which is the one place that is
    correct: scoping is by user, and this is the lookup that decides which
    user.
    """
    token = _bearer(authorization)

    with session_scope(request.app.state.sessions) as session:
        user_id = resolve_session(session, token)

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="That session has expired. Sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user_id


UserDep = Annotated[UUID, Depends(current_user)]


def scoped_db(request: Request, user_id: UserDep) -> Iterator[Session]:
    """A database session that can only see this user's rows.

    The only convenient way for a route to reach the database, deliberately.
    A route wanting an unscoped session has to reach past this and say so,
    which is visible in review in a way a missing ``where`` clause is not.
    """
    with owned_session(request.app.state.sessions, user_id) as session:
        yield session


DbDep = Annotated[Session, Depends(scoped_db)]


def anonymous_db(request: Request) -> Iterator[Session]:
    """An unscoped session, for the two routes that run before a user exists.

    Registration and sign-in only. Named so that seeing it anywhere else is
    immediately suspicious.
    """
    with session_scope(request.app.state.sessions) as session:
        yield session


AnonDbDep = Annotated[Session, Depends(anonymous_db)]


def rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


RateLimiterDep = Annotated[RateLimiter, Depends(rate_limiter)]


def _is_trusted(address: str, trusted: list[str]) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    for entry in trusted:
        try:
            if ip in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            logger.warning("ignoring an invalid BHAU_TRUSTED_PROXIES entry: %r", entry)
    return False


def client_address(request: Request, config: SettingsDep) -> str:
    """Who is on the other end, as far as can be known.

    The direct peer, unless it is a trusted proxy -- the dashboard's server --
    in which case the nearest address it forwarded that is not itself a
    proxy. Reading from the right matters: everything left of the entry our
    proxy appended was written by the client and proves nothing.
    """
    peer = request.client.host if request.client else "unknown"
    if not _is_trusted(peer, config.trusted_proxies):
        return peer

    forwarded = [
        hop.strip()
        for header in request.headers.getlist("x-forwarded-for")
        for hop in header.split(",")
        if hop.strip()
    ]
    for hop in reversed(forwarded):
        if not _is_trusted(hop, config.trusted_proxies):
            return hop
    return forwarded[0] if forwarded else peer


ClientAddressDep = Annotated[str, Depends(client_address)]
