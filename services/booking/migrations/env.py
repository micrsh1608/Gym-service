from alembic import context

from app import models
from app.database import database_url, engine


def run_migrations() -> None:
    if context.is_offline_mode():
        context.configure(url=database_url(), target_metadata=models.Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    with engine().connect() as connection:
        context.configure(connection=connection, target_metadata=models.Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
