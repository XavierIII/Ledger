"""Summarize local pilot outcomes since a rolling seven-day cutoff."""
import json
import sqlite3
import statistics
import time
from service import DATA

if __name__ == "__main__":
    con = sqlite3.connect((DATA/"invoices.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    con.row_factory = sqlite3.Row
    cutoff = time.time()-7*86400
    cohort = con.execute("""
        SELECT j.status,j.details,e.at submitted,
               (SELECT MIN(at) FROM event WHERE job=j.id AND status='review') reviewed
        FROM event e JOIN job j ON e.job=j.id
        WHERE e.status='queued' AND e.at>=?
    """,(cutoff,)).fetchall()
    from collections import Counter
    durations = [r["reviewed"]-r["submitted"] for r in cohort if r["reviewed"] is not None]
    print(json.dumps(dict(submissions=len(cohort),states=Counter(r["status"] for r in cohort),
        median_seconds_to_review=statistics.median(durations) if durations else None,
        exceptions=Counter(json.loads(r["details"]).get("reason") for r in cohort if r["status"]=="exception"),
        feedback=[dict(r) for r in con.execute("SELECT job,note FROM feedback WHERE at>=? ORDER BY at",(cutoff,))]),indent=2))
