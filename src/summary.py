"""Publish aggregate counts only, via a separate read-only mount for InvoiceShelf."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from .intake import company, database


def publish(directory):
    with database() as db:
        rows = db.execute("SELECT period,kind,state,count(*) AS total FROM docs GROUP BY period,kind,state")
        summary = dict(company=company(), generated=datetime.now(timezone.utc).isoformat(),
                       counts=[dict(row) for row in rows])
    target = Path(directory) / f"{company()}.json"
    temp = target.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(summary))
    temp.chmod(0o644)
    os.replace(temp, target)


if __name__ == "__main__":
    publish("/summary")
