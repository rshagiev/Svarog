from __future__ import annotations

import argparse
import base64
import time

import httpx
import sqlalchemy as sa


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed a failed job for the demo queue flow.")
    parser.add_argument(
        "--db-url",
        dest="db_url",
        required=True,
        help="SQLAlchemy connection string (e.g. postgresql+psycopg://user:pass@host/db)",
    )
    parser.add_argument(
        "--tenant",
        default="demo",
        help="Tenant id for ingest (default: demo)",
    )
    parser.add_argument(
        "--source",
        default="demo",
        help="Source for ingest (default: demo)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    payload_b64 = base64.b64encode(f"system:fail-me-{int(time.time())}".encode()).decode()

    resp = httpx.post(
        "http://localhost:8000/ingest",
        json={
            "tenant_id": args.tenant,
            "source": args.source,
            "mime": "text/plain",
            "content_base64": payload_b64,
        },
        timeout=10.0,
    )
    resp.raise_for_status()
    doc_id = resp.json()["doc_id"]

    engine = sa.create_engine(args.db_url)
    with engine.begin() as conn:
        row = conn.execute(
            sa.text("SELECT id FROM jobs WHERE doc_id=:doc ORDER BY id DESC LIMIT 1"),
            {"doc": doc_id},
        ).fetchone()
        if not row:
            raise SystemExit("!!! job не найден")
        job_id = int(row[0])
        conn.execute(
            sa.text(
                """
                UPDATE jobs
                SET status='failed',
                    attempts=CASE WHEN attempts > 0 THEN attempts ELSE 1 END,
                    fail_reason='demo_forced_failure',
                    worker_id=NULL,
                    leased_until=NULL
                WHERE id=:job_id
                """
            ),
            {"job_id": job_id},
        )

    print(f"   doc {doc_id} → job {job_id} (fail_reason=demo_forced_failure)")


if __name__ == "__main__":
    main()
