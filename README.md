# AI Workflow Automation Platform

A production-grade, scoped workflow automation platform (in the spirit of n8n / Zapier) for building, scheduling, and running AI-powered workflows. The stack pairs a **Next.js 14** (App Router, TypeScript, TailwindCSS) frontend with a **FastAPI** backend, backed by **PostgreSQL** for persistence, **Redis** for caching, **RabbitMQ** for task queuing, and **MinIO** for object storage — all orchestrated with **Docker**. This repository currently contains only the project skeleton; business logic, data models, and routes will be added incrementally.

## Project Structure

```
.
├── frontend/   # Next.js 14 app (App Router, TypeScript, TailwindCSS)
├── backend/    # FastAPI app (api, core, models, schemas, services, workers, db)
├── docker/     # docker-compose.yml (service stubs)
└── README.md
```

## Getting Started

> _Placeholder — detailed setup, environment configuration, and Docker instructions coming soon._

Deployment options:

- [Vercel Hobby + Neon free deployment](docs/DEPLOY_VERCEL.md)
- [Single-host Docker deployment](docs/DEPLOY.md)

### Frontend

```bash
cd frontend
npm install
npm run dev
```

The app will be available at http://localhost:3000.

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API will be available at http://localhost:8000 (interactive docs at http://localhost:8000/docs).


### Celery

```bash
cd backend && source .venv/bin/activate
set -a && source ../.env && set +a
celery -A app.workers.celery_app worker --loglevel=info
```

### Infra (Postgres/Redis/RabbitMQ/MinIO):

```bash
docker compose -f docker/docker-compose.yml --env-file .env up -d
docker compose -f docker/docker-compose.yml ps   # all should be healthy
```
