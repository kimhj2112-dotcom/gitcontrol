"""브라우저 에이전트가 작업 상태를 남기는 도구.

    python job.py <작업ID> --status running|done|failed [--note "..."] [--url "..."]
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass

JOBS = Path(__file__).resolve().parent / "data" / "jobs.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job_id")
    ap.add_argument("--status", choices=["queued", "running", "done", "failed"])
    ap.add_argument("--note")
    ap.add_argument("--url")
    a = ap.parse_args()
    jobs = json.loads(JOBS.read_text(encoding="utf-8")) if JOBS.is_file() else []
    for j in jobs:
        if j["id"] == a.job_id:
            if a.status:
                j["status"] = a.status
            if a.url:
                j["url"] = a.url
            if a.note:
                j.setdefault("log", []).append(a.note)
            j["updated"] = datetime.now().isoformat(timespec="seconds")
            break
    else:
        sys.exit(f"작업 {a.job_id} 이 없어요.")
    tmp = JOBS.with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(JOBS)
    print("ok")


if __name__ == "__main__":
    main()
