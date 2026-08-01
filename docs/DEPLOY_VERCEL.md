# Deploy on Vercel Hobby for $0

This deployment uses two Vercel projects from the same Git repository and one
free Neon PostgreSQL database. It does not require a VM, RabbitMQ, Redis, MinIO,
or an always-running worker.

## What changes in the serverless profile

- Workflow runs execute inline and persist their results in PostgreSQL.
- The frontend reads completed run state from PostgreSQL instead of Redis
  WebSockets.
- Vercel Cron checks scheduled workflows once daily. Vercel Hobby does not allow
  more frequent cron invocations.
- File Upload and image OCR nodes are unavailable. They require persistent
  object storage and a Tesseract system binary. Other builder, authentication,
  workflow, template, versioning, HTTP request, and email functionality remains.
- Keep demo workflows comfortably below Vercel Hobby's five-minute Function
  duration.

## 1. Push the repository

The deployment files must be committed and pushed to the Git repository that
you will import into Vercel.

## 2. Create the API project

1. In Vercel, choose **Add New > Project** and import this repository.
2. Set **Root Directory** to `backend`.
3. Leave framework detection enabled. Vercel detects `index.py` as FastAPI.
4. Do not deploy yet; add the database first.

## 3. Add free PostgreSQL

From the API project's **Storage** tab, create a Neon Postgres resource and
select its `$0` free plan. Vercel injects `DATABASE_URL` into the project.

If Marketplace onboarding asks for billing information, create a free database
directly at Neon, copy its pooled PostgreSQL connection string, and add it as
`DATABASE_URL` in Vercel. Do not select a paid plan.

Choose a database region close to the API Function region. Use the pooled URL
and keep `sslmode=require` in the connection string.

## 4. Configure API environment variables

Add these for Production, Preview, and Development:

```text
EXECUTION_MODE=inline
JWT_SECRET_KEY=<64 random hexadecimal characters>
CRON_SECRET=<64 random hexadecimal characters>
CORS_ORIGINS=https://temporary.invalid
```

Generate each secret locally with:

```bash
openssl rand -hex 32
```

Deploy the API. The configured build step runs `alembic upgrade head` against
Neon before publishing the Function. Save its URL, for example:
`https://workflow-api-example.vercel.app`.

Verify:

```bash
curl https://workflow-api-example.vercel.app/health
```

Expected response:

```json
{"status":"ok","db":"connected"}
```

## 5. Create the frontend project

1. Import the same repository as another Vercel project.
2. Set **Root Directory** to `frontend`.
3. Vercel should select the Next.js framework automatically.
4. Add these environment variables:

```text
NEXT_PUBLIC_API_URL=https://workflow-api-example.vercel.app
NEXT_PUBLIC_REALTIME_MODE=polling
```

5. Deploy and save the frontend URL.

## 6. Finish CORS

Return to the API project's environment variables and replace
`CORS_ORIGINS=https://temporary.invalid` with the exact frontend URL:

```text
CORS_ORIGINS=https://workflow-ui-example.vercel.app
```

Redeploy the API so the new environment value is active.

For preview deployments, add trusted preview origins as a comma-separated list.
Vercel preview hostnames change, so use the stable production URL for the main
demo.

## 7. End-to-end check

1. Open the frontend URL and register an account.
2. Create a workflow containing Generic or HTTP Request nodes.
3. Save and run it.
4. Confirm the run drawer shows persisted node results.
5. Reload the page and confirm the workflow and run history remain available.
6. Visit the API `/docs` route to confirm the OpenAPI interface loads.

## Free-tier guardrails

- Vercel Hobby currently includes Function invocations and compute within its
  monthly allowance; it does not provide unlimited production capacity.
- Hobby cron expressions may run only once daily and have hourly timing
  precision.
- Neon may suspend idle compute and wake it on the next request, causing an
  occasional cold start.
- Avoid large or long-running workflows and do not use this profile for critical
  background processing.

The full Docker deployment remains the appropriate profile when continuous
workers, minute-level schedules, Redis WebSockets, uploads/OCR, Prometheus, and
Grafana are required.
