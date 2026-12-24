"""Registering, signing in, signing out."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status

from bhau.api.deps import AnonDbDep, ClientAddressDep, RateLimiterDep, UserDep
from bhau.api.schemas import LoginRequest, RegisterRequest, SessionResponse
from bhau.core.auth import (
    EmailTakenError,
    InvalidCredentialsError,
    authenticate,
    issue_session,
    register,
    revoke_session,
)
from bhau.core.ratelimit import (
    LOGIN_FAILURES_PER_ACCOUNT,
    LOGIN_PER_ADDRESS,
    REGISTER_PER_ADDRESS,
    Decision,
    wait_in_words,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _too_many(decision: Decision, what: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many {what}. Try again in {wait_in_words(decision.retry_after_seconds)}.",
        headers={"Retry-After": str(decision.retry_after_seconds)},
    )


@router.post("/register", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def register_account(
    body: RegisterRequest,
    session: AnonDbDep,
    limiter: RateLimiterDep,
    address: ClientAddressDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> SessionResponse:
    """Create an account and sign in."""
    # Counted before the work: a new account is a new daily allowance of
    # model requests, which is what makes creating them in bulk worth it.
    decision = limiter.hit(REGISTER_PER_ADDRESS, address)
    if not decision.allowed:
        logger.warning("registration rate limit reached for %s", address)
        raise _too_many(decision, "new accounts from this network")

    try:
        user = register(session, body.email, body.password, body.display_name)
    except EmailTakenError:
        # The one place account existence is unavoidably disclosed: we cannot
        # create a second account on an address and cannot pretend we did.
        # The sign-in path below gives nothing away, which is where guessing
        # would actually happen.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That email already has an account. Sign in instead.",
        ) from None

    issued = issue_session(session, user.id, user_agent=user_agent)

    return SessionResponse(token=issued.token, expires_at=issued.expires_at)


@router.post("/login", response_model=SessionResponse)
def login(
    body: LoginRequest,
    session: AnonDbDep,
    limiter: RateLimiterDep,
    address: ClientAddressDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> SessionResponse:
    """Sign in."""
    decision = limiter.hit(LOGIN_PER_ADDRESS, address)
    if not decision.allowed:
        logger.warning("sign-in rate limit reached for %s", address)
        raise _too_many(decision, "sign-in attempts")

    # The same answer for an account that exists and one that does not, so
    # the limit cannot be used to find out which addresses are registered.
    account = body.email.strip().casefold()
    decision = limiter.check(LOGIN_FAILURES_PER_ACCOUNT, account)
    if not decision.allowed:
        logger.warning("sign-in locked after repeated failures for one account")
        raise _too_many(decision, "failed sign-ins for this account")

    try:
        user = authenticate(session, body.email, body.password)
    except InvalidCredentialsError:
        limiter.hit(LOGIN_FAILURES_PER_ACCOUNT, account)
        # One message for a wrong password and an unknown address, and both
        # paths take the same time. Saying which half was wrong turns a
        # password guess into an account-enumeration tool.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email or password is incorrect",
        ) from None

    # A correct password clears the account's failures: the owner who
    # mistyped twice should not carry those into the next window.
    limiter.reset(LOGIN_FAILURES_PER_ACCOUNT, account)
    issued = issue_session(session, user.id, user_agent=user_agent)

    return SessionResponse(token=issued.token, expires_at=issued.expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    session: AnonDbDep,
    _: UserDep,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Sign out, ending this session only.

    Other devices stay signed in. Ending every session from one of them would
    be a surprise, and the sessions list is where that belongs.
    """
    token = (authorization or "")[7:].strip()
    revoke_session(session, token)
