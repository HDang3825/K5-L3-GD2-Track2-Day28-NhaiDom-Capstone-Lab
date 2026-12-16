import os
from dataclasses import asdict, dataclass, field
from secrets import compare_digest

from services.common.day28_auth import issue, verify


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

        return issue(username, username, secret=self.jwt_secret)

    def verify(self, token: str) -> dict:
        return asdict(verify(token, secret=self.jwt_secret))
