import os
from contextlib import closing

import psycopg2
from fastapi import APIRouter, Response

from memory_lab.version import __version__

router = APIRouter(tags=["health"])

_SERVICE = "memory-lab-api"
_VERSION = __version__


@router.get("/health")
def get_health(response: Response) -> dict:
    """Report readiness using a bounded, read-only database query."""
    database_url = os.environ.get("DATABASE_URL", "").strip()
    reason = "database_url_not_configured"
    if database_url:
        try:
            with closing(psycopg2.connect(
                database_url, connect_timeout=3,
                options="-c statement_timeout=3000 -c default_transaction_read_only=on",
            )) as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    if cursor.fetchone() != (1,):
                        raise psycopg2.DatabaseError("Unexpected readiness result")
            return {"status": "ok", "service": _SERVICE, "version": _VERSION}
        except psycopg2.Error:
            reason = "database_unavailable"
    response.status_code = 503
    return {
        "status": "unavailable",
        "reason": reason,
        "service": _SERVICE,
        "version": _VERSION,
    }
