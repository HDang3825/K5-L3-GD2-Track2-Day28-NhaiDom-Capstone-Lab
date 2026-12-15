import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from secrets import compare_digest

import jwt
from jwt import InvalidTokenError

ISSUER = "vin-day28"
ROLES = frozenset({"viewer", "analyst", "admin", "research"})


@dataclass(frozen=True)
class AuthSettings:
    jwt_secret: str = field(repr=False)
    viewer_password: str = field(repr=False)
    analyst_password: str = field(repr=False)

    @classmethod
    def from_env(cls) -> "AuthSettings":
        names = ("JWT_SECRET", "VIEWER_PASSWORD", "ANALYST_PASSWORD")
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise RuntimeError(f"Missing environment variables: {', '.join(missing)}")
        return cls(*(os.environ[name] for name in names))

    def login(self, username: str, password: str) -> str | None:
        expected_password = {
            "viewer": self.viewer_password,
            "analyst": self.analyst_password,
        }.get(username, "")
        passwords_match = compare_digest(
            password.encode("utf-8"), expected_password.encode("utf-8")
        )
        if not expected_password or not passwords_match:
            return None

        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "iss": ISSUER,
                "sub": username,
                "role": username,
                "iat": now,
                "exp": now + timedelta(hours=1),
            },
            self.jwt_secret,
            algorithm="HS256",
        )

    def verify(self, token: str) -> dict:
        claims = jwt.decode(
            token,
            self.jwt_secret,
            algorithms=["HS256"],
            issuer=ISSUER,
            options={"require": ["sub", "role", "exp"]},
        )
        role = claims["role"]
        if not claims["sub"] or not isinstance(role, str) or role not in ROLES:
            raise InvalidTokenError("Invalid identity or role")
        return claims
