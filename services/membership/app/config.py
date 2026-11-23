import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_private_key_file: Path
    jwt_public_key_file: Path
    membership_payment_token: str
    booking_membership_token: str
    payment_base_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ["DATABASE_URL"],
            jwt_private_key_file=Path(os.environ["JWT_PRIVATE_KEY_FILE"]),
            jwt_public_key_file=Path(os.environ["JWT_PUBLIC_KEY_FILE"]),
            membership_payment_token=os.environ["MEMBERSHIP_PAYMENT_TOKEN"],
            booking_membership_token=os.environ["BOOKING_MEMBERSHIP_TOKEN"],
            payment_base_url=os.getenv("PAYMENT_BASE_URL", "http://payment:8000"),
        )

    def __post_init__(self) -> None:
        for token in (self.membership_payment_token, self.booking_membership_token):
            if not token or not token.isascii():
                raise ValueError("Service tokens must be nonempty ASCII strings")
