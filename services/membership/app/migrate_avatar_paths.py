"""Move existing account avatars into the namespace for their current role."""

import argparse
import os
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .avatar import MEDIA_TYPES, lock_account, object_prefix
from .database import make_engine
from .models import User
from .storage import AvatarStorage, StorageCollision, StorageError, configured_avatar_storage


def migrate_account(database: Session, storage: AvatarStorage, user_id: UUID, *, apply: bool) -> bool:
    # Serialize the move with profile uploads and deletion for this account.
    with database.begin():
        user = lock_account(database, user_id)
        source = user.avatar_object_key
        prefix = object_prefix(user.id, user.role)
        if not source or source.startswith(prefix):
            return False
        allowed = (f"avatars/{user.id}/", *(object_prefix(user.id, role) for role in ("MEMBER", "STAFF", "ADMIN")))
        extension = source.rpartition(".")[2]
        if not source.startswith(allowed) or extension not in MEDIA_TYPES:
            raise ValueError(f"Unexpected avatar path for account {user.id}")
        if not apply:
            print(f"Pending role={user.role} account={user.id}")
            return True

        data = storage.get(source)
        if not data:
            raise StorageError(f"Source avatar unavailable for account {user.id}")
        destination = f"{prefix}{uuid4()}.{extension}"
        try:
            storage.put(destination, data, MEDIA_TYPES[extension])
        except StorageCollision:
            raise
        except StorageError:
            storage.delete(destination)
            raise
        if storage.get(destination) != data:
            storage.delete(destination)
            raise StorageError(f"Copied avatar verification failed for account {user.id}")
        user.avatar_object_key = destination

    # Keep both objects if the transaction has an uncertain outcome.
    # Delete the old object only after the verified copy and metadata commit succeed.
    storage.delete(source)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="copy, verify and switch avatar paths")
    args = parser.parse_args()
    engine = make_engine(os.environ["DATABASE_URL"])
    try:
        with configured_avatar_storage() as storage, Session(engine) as database:
            if storage is None:
                raise SystemExit("Avatar storage is not configured.")
            with database.begin():
                account_ids = database.scalars(select(User.id).where(User.avatar_object_key.is_not(None))).all()
            changed = sum(migrate_account(database, storage, user_id, apply=args.apply) for user_id in account_ids)
            print(f"{'Moved' if args.apply else 'Pending'} avatars: {changed}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
