"""Local demo bearer authentication and server-controlled role permissions."""

# file flow:
# load server-owned bearer identities -> authenticate the token -> check the required
# read/write permission.

import os
from dataclasses import dataclass
from pathlib import Path
from secrets import compare_digest
from typing import Literal

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

# Define the three supported identities.
Role = Literal["noah", "sami", "admin"]

# Extract bearer tokens from incoming HTTP requests.
# auto_error=False allows us to handle authentication errors ourselves.
bearer = HTTPBearer(auto_error=False, scheme_name="demo bearer token")

# Role-Based Access Control (RBAC).
# Defines which operations each identity is allowed to perform.
PERMISSIONS = {"noah": {"write"}, "sami": {"read"}, "admin": {"read", "write"}}


@dataclass(frozen=True)
class Principal:
    """Represents an authenticated identity."""

    # The role is determined by the server, not the client.
    # frozen=True prevents the identity from being modified.
    role: Role


class TokenAuthenticator:
    def __init__(self, tokens: dict[str, str]):

        # Validate the authentication configuration:
        # 1. Every supported role must have a token.
        # 2. Each token must contain at least 32 characters.
        # 3. Tokens must be unique to prevent identity conflicts.
        if (
            set(tokens) != set(PERMISSIONS)
            or any(not isinstance(token, str) or len(token) < 32 for token in tokens.values())
            or len(set(tokens.values())) != 3
        ):
            raise ValueError("configure three distinct demo tokens of at least 32 characters")

        # Store a separate copy of the configured tokens.
        self._tokens = dict(tokens)

    @classmethod
    def from_environment(cls):

        # Load credentials from the .env file.
        # Existing environment variables are not overwritten.
        load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)

        # Retrieve each role's token from environment variables.
        # IOT_NOAH_TOKEN, IOT_SAMI_TOKEN, IOT_ADMIN_TOKEN.
        return cls({role: os.getenv(f"IOT_{role.upper()}_TOKEN", "") for role in PERMISSIONS})

    def authenticate(self, token: str) -> Principal:

        # Initially, no identity has been authenticated.
        matched = None

        # Compare the incoming token against every configured token.
        for role, configured in self._tokens.items():
            # Use constant-time comparison to reduce timing attack risks.
            # Convert strings to bytes to support non-ASCII input.
            if compare_digest(token.encode(), configured.encode()):
                matched = role

        # Reject the request if no matching token exists.
        if matched is None:
            raise HTTPException(401, "invalid bearer token", headers={"WWW-Authenticate": "Bearer"})

        # Return the authenticated identity.
        return Principal(role=matched)


# AUTHENTICATION: Determine who is making the API request.
def authenticated_user(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
) -> Principal:

    # Reject requests without valid bearer credentials.
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "bearer token required", headers={"WWW-Authenticate": "Bearer"})

    # Retrieve the authenticator stored in the application's state.
    authenticator = request.app.state.authenticator

    # Initialize the authenticator if it has not been created yet.
    if authenticator is None:
        try:
            authenticator = TokenAuthenticator.from_environment()

        except ValueError:
            # Fail securely if credentials are incorrectly configured.
            # Never allow anonymous access as a fallback.
            raise HTTPException(503, "demo access is not configured") from None

        # Reuse the authenticator for future requests.
        request.app.state.authenticator = authenticator

    # Verify the token and return the authenticated identity.
    return authenticator.authenticate(credentials.credentials)


# AUTHORIZATION: Determine whether the identity can read data.
def require_read(principal: Principal = Depends(authenticated_user)) -> Principal:

    # Reject authenticated identities without read permission.
    if "read" not in PERMISSIONS[principal.role]:
        raise HTTPException(403, "this identity cannot read")

    # Allow the API operation to proceed.
    return principal


# AUTHORIZATION: Determine whether the identity can write data.
def require_write(principal: Principal = Depends(authenticated_user)) -> Principal:

    # Reject authenticated identities without write permission.
    if "write" not in PERMISSIONS[principal.role]:
        raise HTTPException(403, "this identity cannot write")

    # Allow the API operation to proceed.
    return principal
