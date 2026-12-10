"""Full task reports as markdown files (data/reports), registered in the file library."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..library.store import Entry, LibraryError, LibraryStore, slug
from .report import Report, parse_report
from .store import Job

ATTACH_CHARS = 1500
"""Finished reports longer than this are attached to the result as a .md file."""


def report_of(job: Job) -> Report:
    return Report.from_json(job.report_json) or parse_report(job.report or job.summary)


def report_text(job: Job) -> str:
    return (job.report or job.summary or "").strip()


def report_url(base_url: str, job_id: str) -> str:
    """Dashboard page of a task's report ("" without a reachable base URL). Never carries the token."""
    return f"{base_url.rstrip('/')}/tasks/{job_id}" if base_url else ""


def default_title(job: Job) -> str:
    r = report_of(job)
    first = " ".join(job.task.split())
    title = r.headline.lstrip("#").strip() or first[:80]
    return title or f"Task {job.id}"


def report_markdown(job: Job, title: str) -> str:
    task = " ".join(job.task.split())
    head = [
        f"# {title}",
        "",
        f"- Agent: {job.agent}",
        f"- Date: {(job.updated_at or job.created_at)[:10]}",
        f"- Task id: {job.id}",
        f"- Task: {task}",
        "",
        "---",
        "",
    ]
    return "\n".join(head) + report_text(job) + "\n"


class ReportSaver:
    """Writes a job's full report to `<reports_dir>/<date>_<slug>.md` and files it in the library."""

    def __init__(self, library: LibraryStore, reports_dir: Path) -> None:
        self.library = library
        self.reports_dir = reports_dir

    def save(self, job: Job, title: str | None = None, category: str = "reports") -> tuple[Entry, bool]:
        """(library entry, created); same content as an earlier save returns that entry."""
        if not report_text(job):
            raise LibraryError(f"Task {job.id} has no report yet.")
        title = " ".join((title or "").split()) or default_title(job)
        data = report_markdown(job, title).encode()
        if existing := self.library.by_hash(hashlib.sha256(data).hexdigest()):
            return existing, False
        day = (job.updated_at or job.created_at)[:10]
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        base = f"{day}_{slug(title)}"
        path = self.reports_dir / f"{base}.md"
        n = 2
        while path.exists():
            path = self.reports_dir / f"{base}-{n}.md"
            n += 1
        path.write_bytes(data)
        try:
            return self.library.save_path(
                path, title, category, [job.agent, "task report"], f"Full report of task {job.id}", job.id
            )
        except LibraryError:
            path.unlink(missing_ok=True)
            raise
