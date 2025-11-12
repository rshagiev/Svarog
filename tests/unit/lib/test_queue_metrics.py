from __future__ import annotations

import uuid
from datetime import datetime, timezone

from services.gateway import models as gateway_models
from services.lib.queue_metrics import get_queue_header_metrics


def test_queue_metrics_eta_defaults(in_memory_db):
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "tenant_id": "demo",
            "trace_id": str(uuid.uuid4()),
            "payload": {"tenant_id": "demo"},
            "created_at": datetime.now(timezone.utc),
        }
    )

    metrics = get_queue_header_metrics(
        in_memory_db.session_factory,
        gateway_models.jobs,
        gateway_models.audit_log,
        "demo",
    )
    assert metrics.tenant_pending == 1
    assert metrics.eta_seconds == -1
    headers = metrics.as_headers()
    assert headers["X-Queue-Depth"] == "1"
    assert headers["X-Queue-ETA"] == "-1"
