from functools import lru_cache

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables / .env file.

    Env is read from the process environment first, then from a .env file.
    We look for .env both in the backend directory and at the project root so
    the same file used by docker-compose works when running the app locally.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Individual Postgres settings (mirror docker-compose / .env).
    POSTGRES_USER: str = "workflow"
    POSTGRES_PASSWORD: str = "workflow"
    POSTGRES_DB: str = "workflow_platform"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432

    # Optional explicit override. If set, it wins over the assembled URL.
    DATABASE_URL: str | None = None

    # JWT / auth settings. In production, ALWAYS override JWT_SECRET_KEY via env.
    JWT_SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Comma-separated list of allowed CORS origins (the frontend dev server).
    CORS_ORIGINS: str = "http://localhost:3000"

    # Celery: RabbitMQ as broker, Redis as result backend. Defaults target the
    # host-mapped docker-compose ports; the worker container overrides these
    # with the in-network service hostnames (rabbitmq / redis).
    CELERY_BROKER_URL: str = "amqp://workflow:workflow@localhost:5672//"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6380/1"

    # RabbitMQ management API — used by the /metrics endpoint to read queue depth.
    # Credentials mirror the broker's; the management UI/API lives on port 15672.
    RABBITMQ_USER: str = "workflow"
    RABBITMQ_PASSWORD: str = "workflow"
    RABBITMQ_MANAGEMENT_URL: str = "http://localhost:15672"
    # RabbitMQ vhost to inspect for queue depth ("/" is the default, URL-encoded
    # to %2F when querying the management API).
    RABBITMQ_VHOST: str = "/"

    # Port the Celery worker exposes its Prometheus metrics on (scraped directly
    # by Prometheus; separate from the API's /metrics since workers are their own
    # processes).
    WORKER_METRICS_PORT: int = 9808

    # Redis used for run-event pub/sub (separate concern from the Celery backend,
    # though it points at the same server). Pub/sub channels are not scoped by db.
    REDIS_URL: str = "redis://localhost:6380/0"

    # Runtime profile. ``celery`` is the full Docker deployment. ``inline`` is
    # for serverless platforms such as Vercel: tasks execute inside the request,
    # Redis events are disabled, and the UI polls persisted run state.
    EXECUTION_MODE: str = "celery"

    # MinIO (S3-compatible object storage). The API runs on the host, so the
    # default endpoint is the host-mapped port; presigned URLs it generates must
    # be reachable by the browser. The worker container overrides MINIO_ENDPOINT
    # with the in-network hostname (minio:9000).
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_USE_SSL: bool = False
    MINIO_BUCKET: str = "workflow-files"
    # Lifetime of presigned upload/download URLs, in seconds.
    PRESIGNED_URL_EXPIRE_SECONDS: int = 900

    # SMTP/email settings. For local dev, use a sandbox SMTP service like
    # MailHog/Mailpit/Mailtrap rather than a real SMTP relay.
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_USE_TLS: bool = False
    SMTP_FROM_ADDRESS: str = "no-reply@workflow.local"

    # Vercel sends this value as ``Authorization: Bearer <secret>`` when it
    # invokes a configured cron route.
    CRON_SECRET: str | None = None

    @property
    def inline_execution(self) -> bool:
        return self.EXECUTION_MODE.strip().lower() == "inline"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url_async(self) -> str:
        """SQLAlchemy async connection URL (asyncpg driver)."""
        url = self.DATABASE_URL or (
            f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )
        # Normalize to the asyncpg driver regardless of how the URL was provided.
        if url.startswith("postgresql+asyncpg://"):
            return url
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url_sync(self) -> str:
        """SQLAlchemy sync connection URL (psycopg2 driver), used by workers."""
        url = self.DATABASE_URL or (
            f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )
        # Strip any async driver and normalize to psycopg2.
        for prefix in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg2://" + url[len(prefix):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
