# KithAI Production Deployment & Operations Guide

## 1. Recommended Hosting Architecture

| Component | Recommended Managed Hosting | Notes |
|---|---|---|
| **Frontend** | Vercel or Cloud Run | Builds `frontend/` Next.js App Router; set `NEXT_PUBLIC_API_ORIGIN` to HTTPS API URL. |
| **Backend + Scheduler** | Railway, Render, Fly.io, or Google Cloud Run | Runs `uvicorn app.main:app` with `alembic upgrade head` on startup. |
| **Database** | Managed PostgreSQL (Neon, Supabase, RDS, or Cloud SQL) | Automated daily snapshots + point-in-time recovery (PITR). |
| **Avatar Storage** | S3 / GCS / Cloudflare R2 (or persistent volume) | Mount `/app/uploads` persistently if using container local storage. |
| **Email Delivery** | Resend (`PRM_RESEND_API_KEY`) or Amazon SES / Postmark SMTP | Required for email verification, password reset, reminders, and briefings. |

---

## 2. Pre-Launch Checklist

1. Copy `.env.production.example` to `.env.production` and generate unique `PRM_SECRET_KEY` and `PRM_ENCRYPTION_KEY`.
2. Ensure `PRM_ENVIRONMENT=production` and `PRM_ALLOW_TEST_BILLING_SIMULATION=false`.
3. Configure **Stripe** (`PRM_STRIPE_SECRET_KEY`, `PRM_STRIPE_WEBHOOK_SECRET`) pointing webhook to `POST https://api.yourdomain.com/api/v1/billing/webhooks/stripe` and/or **Razorpay** (`PRM_RAZORPAY_KEY_ID`, `PRM_RAZORPAY_KEY_SECRET`, `PRM_RAZORPAY_WEBHOOK_SECRET`) pointing to `POST https://api.yourdomain.com/api/v1/billing/webhooks/razorpay`.
4. Terminate TLS (HTTPS) via reverse proxy (Caddy/Nginx/Cloudflare/Vercel) with HSTS enabled.
5. Promote an initial operator account to admin in PostgreSQL:
   ```sql
   UPDATE users SET role = 'admin' WHERE email = 'founder@yourdomain.com';
   ```
6. Have legal counsel review the draft templates at `/legal/privacy` and `/legal/terms`.

---

## 3. Running with Docker Compose

```bash
cp .env.production.example .env.production
# Edit .env.production with real credentials
docker compose up -d --build
```

Verify health:
```bash
curl -fsS http://localhost:8000/health
```

---

## 4. Backup & Disaster Recovery Procedures

### Automated / Manual Backup (`pg_dump`)
```bash
pg_dump "$PRM_DATABASE_URL_NO_DRIVER" -Fc -f "backups/prm_$(date +%Y%m%d_%H%M%S).dump"
```
Admin users can also trigger an on-demand SQL snapshot via `POST /api/v1/privacy/backup` (or Settings → Admin: Run PostgreSQL Backup).

### Restore from Backup
```bash
pg_restore --clean --if-exists -d "$PRM_DATABASE_URL_NO_DRIVER" backups/prm_YYYYMMDD_HHMMSS.dump
```
> **Important:** Back up `PRM_ENCRYPTION_KEY` securely in your secret manager (AWS Secrets Manager / GCP Secret Manager / Vault). Without the original `PRM_ENCRYPTION_KEY`, encrypted contact notes cannot be decrypted after recovery.
