from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all ORM models.

    Models will subclass this and be imported in the Alembic env so that
    autogenerate can detect them. No models exist yet.
    """

    pass
