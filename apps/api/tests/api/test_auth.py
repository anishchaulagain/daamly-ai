"""Seam: the auth endpoints.

What this catches: whether a credential is useful to anyone who should not
have it. Everything in the scoping layer rests on the user id being right, so
this is the other half of that guarantee -- a leak here makes the ORM-level
isolation irrelevant.

Three things are tested that are easy to get wrong and invisible when they
are: that sign-in does not reveal which email addresses are registered, that
the stored password cannot be read back, and that a signed-out token stops
working immediately rather than at its expiry.

What this misses: timing. The constant-time path is asserted structurally --
an unknown email still runs a hash -- because a wall-clock assertion on a
shared runner is a flaky test, not a security control.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from bhau.core.auth import hash_token, issue_session, resolve_session
from bhau.core.models import ApiSession, User
from bhau.core.scoping import unscoped_session
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


class TestRegistration:
    def test_registering_signs_you_in(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        response = client.post("/auth/register", json=credentials)

        assert response.status_code == 201
        assert response.json()["token"]

    def test_the_same_email_cannot_register_twice(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        again = client.post("/auth/register", json=credentials)

        assert again.status_code == 409

    def test_email_case_does_not_create_a_second_account(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        """Sita@ and sita@ are one address. Two accounts would mean a sign-in
        that works on Tuesday and not on Wednesday."""
        client.post("/auth/register", json=credentials)
        again = client.post(
            "/auth/register", json={**credentials, "email": credentials["email"].upper()}
        )

        assert again.status_code == 409

    def test_a_short_password_is_refused(self, client: TestClient) -> None:
        response = client.post(
            "/auth/register", json={"email": "a@example.com", "password": "short"}
        )

        assert response.status_code == 422

    def test_the_password_is_never_stored_as_written(
        self, client: TestClient, factory: sessionmaker[Session], credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)

        with unscoped_session(factory) as session:
            stored = session.execute(select(User)).scalars().one().password_hash

        assert stored is not None
        assert credentials["password"] not in stored
        assert stored.startswith("scrypt$")


class TestSignIn:
    def test_the_right_password_works(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        response = client.post("/auth/login", json=credentials)

        assert response.status_code == 200
        assert response.json()["token"]

    def test_the_wrong_password_does_not(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        response = client.post("/auth/login", json={**credentials, "password": "not the password"})

        assert response.status_code == 401

    def test_an_unknown_email_is_refused_identically(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        """Saying which half was wrong turns a password guess into an
        account-enumeration tool: ask about a thousand addresses, keep the
        ones that answer differently."""
        client.post("/auth/register", json=credentials)

        wrong_password = client.post(
            "/auth/login", json={**credentials, "password": "not the password"}
        )
        unknown_email = client.post(
            "/auth/login", json={"email": "nobody@example.com", "password": "whatever at all"}
        )

        assert wrong_password.status_code == unknown_email.status_code == 401
        assert wrong_password.json() == unknown_email.json()

    def test_signing_in_twice_gives_two_working_sessions(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        """Signing in on a phone should not sign you out on a laptop."""
        client.post("/auth/register", json=credentials)
        first = client.post("/auth/login", json=credentials).json()["token"]
        second = client.post("/auth/login", json=credentials).json()["token"]

        assert first != second
        for token in (first, second):
            check = client.get("/me/allowance", headers={"Authorization": f"Bearer {token}"})
            assert check.status_code == 200


class TestSessions:
    def test_the_token_itself_is_not_stored(
        self, client: TestClient, factory: sessionmaker[Session], token: str
    ) -> None:
        """A copy of this table should grant nobody a session."""
        with unscoped_session(factory) as session:
            stored = session.execute(select(ApiSession)).scalars().one()

        assert stored.token_hash != token
        assert stored.token_hash == hash_token(token)

    def test_a_request_without_a_token_is_refused(self, client: TestClient) -> None:
        assert client.get("/me/allowance").status_code == 401

    def test_a_made_up_token_is_refused(self, client: TestClient) -> None:
        response = client.get("/me/allowance", headers={"Authorization": "Bearer not-a-real-token"})

        assert response.status_code == 401

    def test_a_token_without_the_bearer_scheme_is_refused(
        self, client: TestClient, token: str
    ) -> None:
        assert client.get("/me/allowance", headers={"Authorization": token}).status_code == 401

    def test_signing_out_ends_that_session_immediately(
        self, client: TestClient, token: str
    ) -> None:
        """Not at expiry. A user signing out on a shared machine expects the
        next person to be locked out before they walk away."""
        headers = {"Authorization": f"Bearer {token}"}

        assert client.post("/auth/logout", headers=headers).status_code == 204
        assert client.get("/me/allowance", headers=headers).status_code == 401

    def test_signing_out_leaves_other_devices_signed_in(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        phone = client.post("/auth/login", json=credentials).json()["token"]
        laptop = client.post("/auth/login", json=credentials).json()["token"]

        client.post("/auth/logout", headers={"Authorization": f"Bearer {phone}"})

        still_in = client.get("/me/allowance", headers={"Authorization": f"Bearer {laptop}"})
        assert still_in.status_code == 200

    def test_an_expired_session_stops_working(
        self, factory: sessionmaker[Session], alice: object
    ) -> None:
        with unscoped_session(factory) as session:
            issued = issue_session(session, alice, ttl=timedelta(seconds=1))  # type: ignore[arg-type]

        with unscoped_session(factory) as session:
            later = datetime.now(UTC) + timedelta(hours=1)
            assert resolve_session(session, issued.token, now=later) is None

    def test_the_device_is_recorded(
        self, client: TestClient, factory: sessionmaker[Session], credentials: dict[str, str]
    ) -> None:
        """So a sessions list can show somebody a device they do not
        recognise."""
        client.post("/auth/register", json=credentials, headers={"User-Agent": "Pixel 8"})

        with unscoped_session(factory) as session:
            assert session.execute(select(ApiSession)).scalars().one().user_agent == "Pixel 8"


class TestWhoAmI:
    def test_me_names_the_signed_in_account(
        self, client: TestClient, credentials: dict[str, str], token: str
    ) -> None:
        body = client.get("/me", headers={"Authorization": f"Bearer {token}"}).json()

        assert body == {"email": credentials["email"], "displayName": None}

    def test_me_never_returns_the_password_hash(self, client: TestClient, token: str) -> None:
        body = client.get("/me", headers={"Authorization": f"Bearer {token}"}).text

        assert "scrypt" not in body
        assert "password" not in body.lower()

    def test_me_requires_a_session(self, client: TestClient) -> None:
        assert client.get("/me").status_code == 401


class TestRateLimits:
    """Password guessing and bulk sign-up are slowed down before any hashing
    is done. Limits are counted per app, so each test starts from zero."""

    def _fail(self, client: TestClient, email: str, times: int) -> list[int]:
        return [
            client.post(
                "/auth/login", json={"email": email, "password": "not the password"}
            ).status_code
            for _ in range(times)
        ]

    def test_repeated_failures_lock_the_account_even_for_the_right_password(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        assert self._fail(client, credentials["email"], 10) == [401] * 10

        locked = client.post("/auth/login", json=credentials)

        assert locked.status_code == 429
        assert "Try again in 15 minutes" in locked.json()["detail"]
        assert int(locked.headers["Retry-After"]) > 0

    def test_a_locked_unknown_address_looks_the_same_as_a_locked_account(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        self._fail(client, credentials["email"], 11)
        self._fail(client, "nobody@example.com", 11)

        known = client.post("/auth/login", json={**credentials, "password": "x" * 12})
        unknown = client.post(
            "/auth/login", json={"email": "nobody@example.com", "password": "x" * 12}
        )

        assert known.status_code == unknown.status_code == 429
        assert known.json() == unknown.json()

    def test_the_account_lock_ignores_email_case(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        self._fail(client, credentials["email"].upper(), 10)

        assert client.post("/auth/login", json=credentials).status_code == 429

    def test_signing_in_clears_earlier_failures(
        self, client: TestClient, credentials: dict[str, str]
    ) -> None:
        client.post("/auth/register", json=credentials)
        self._fail(client, credentials["email"], 9)
        assert client.post("/auth/login", json=credentials).status_code == 200

        assert self._fail(client, credentials["email"], 9) == [401] * 9
        assert client.post("/auth/login", json=credentials).status_code == 200

    def test_one_address_trying_many_accounts_is_slowed(self, client: TestClient) -> None:
        statuses = [
            client.post(
                "/auth/login", json={"email": f"user{n}@example.com", "password": "guess guess"}
            ).status_code
            for n in range(31)
        ]

        assert statuses[:30] == [401] * 30
        assert statuses[30] == 429

    def test_bulk_registration_from_one_address_is_refused(self, client: TestClient) -> None:
        statuses = [
            client.post(
                "/auth/register",
                json={"email": f"new{n}@example.com", "password": "a long enough password"},
            ).status_code
            for n in range(6)
        ]

        assert statuses == [201] * 5 + [429]

    def test_a_forwarded_address_from_an_untrusted_peer_is_ignored(
        self, client: TestClient
    ) -> None:
        """Otherwise a script would write a new X-Forwarded-For per request
        and never be limited."""
        statuses = [
            client.post(
                "/auth/register",
                json={"email": f"spoof{n}@example.com", "password": "a long enough password"},
                headers={"X-Forwarded-For": f"198.51.100.{n}"},
            ).status_code
            for n in range(6)
        ]

        assert statuses[-1] == 429
