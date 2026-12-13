"""Registering, signing in, signing out."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status

from bhau.api.deps import AnonDbDep, UserDep
from bhau.api.schemas import LoginRequest, RegisterRequest, SessionResponse
from bhau.core.auth import (
    EmailTakenError,
    InvalidCredentialsError,
    authenticate,
    issue_session,
    register,
    revoke_session,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def register_account(
    body: RegisterRequest,
    session: AnonDbDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> SessionResponse:
    """Create an account and sign in."""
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
    user_agent: Annotated[str | None, Header()] = None,
) -> SessionResponse:
    """Sign in."""
    try:
        user = authenticate(session, body.email, body.password)
    except InvalidCredentialsError:
        # One message for a wrong password and an unknown address, and both
        # paths take the same time. Saying which half was wrong turns a
        # password guess into an account-enumeration tool.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email or password is incorrect",
        ) from None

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
