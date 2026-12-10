"""In-process MCP server "files": send a file into the current chat, save a task report as a file."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from ..core.interfaces import Channel, OutgoingMessage
from ..delegation.registry import AgentSpec
from ..delegation.reports import ReportSaver, report_of, report_url
from ..delegation.store import JobStore
from ..library.store import TRASH, LibraryError, LibraryStore, looks_secret

FILES_PROMPT = """\
- send_file(ref) uploads a library file (#id) or a report / agent output file into this chat. For long
  task reports, or when the user wants a task result as a file, link or copy, call task_save(id) and then
  send_file with the returned library id; give the dashboard link too when task_save returns one. Never
  claim you can't produce a file for a finished task.
"""

TOOL_NAMES = ["send_file", "task_save"]
SEND_EXTENSIONS = frozenset({"pdf", "md", "txt", "csv", "png", "jpg", "jpeg", "docx", "html"})
SEND_MAX_MB = 8.0
REPORT_JOBS = 100
"""Recent jobs whose REPORT `file=` items may be sent from registered agent folders."""


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _inside(p: Path, root: Path) -> bool:
    try:
        return p.is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


@dataclass
class SendRoots:
    """Where send_file may read from."""

    data_dir: Path
    library: LibraryStore | None = None
    job_store: JobStore | None = None
    registry: dict[str, AgentSpec] = field(default_factory=dict)
    extensions: Iterable[str] = SEND_EXTENSIONS
    max_mb: float = SEND_MAX_MB

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    def _report_files(self) -> set[Path]:
        """Files named by `file=` items of recent finished jobs, inside their agent's folder."""
        out: set[Path] = set()
        if self.job_store is None:
            return out
        for job in self.job_store.list(limit=REPORT_JOBS):
            spec = self.registry.get(job.agent)
            if spec is None or job.status != "done":
                continue
            root = spec.path.expanduser().resolve()
            for item in report_of(job).items:
                raw = (item.get("file") or "").strip()
                if not raw:
                    continue
                p = Path(raw).expanduser()
                try:
                    real = (p if p.is_absolute() else root / p).resolve(strict=True)
                except (OSError, RuntimeError):
                    continue
                if real.is_relative_to(root):
                    out.add(real)
        return out

    def _allowed(self, real: Path) -> bool:
        if self.library is not None:
            lib = self.library.root.resolve()
            if real.is_relative_to(lib) and not real.is_relative_to(lib / TRASH):
                return True
        if _inside(real, self.reports_dir) or _inside(real, self.data_dir / "agents"):
            return True
        return real in self._report_files()

    def resolve(self, ref: str) -> Path:
        """The sendable file for `ref` (library id/#id or a path in an allowed root); else LibraryError."""
        ref = ref.strip()
        if not ref:
            raise LibraryError("Give a library id or a file path.")
        real: Path | None = None
        if ref.lstrip("#").isdigit():
            real = self.library.resolve(ref) if self.library is not None else None
            if real is None:
                raise LibraryError(f"No library file {ref}.")
        else:
            p = Path(ref).expanduser()
            candidates = [p] if p.is_absolute() else [p, self.data_dir / p, self.reports_dir / p]
            if not p.is_absolute() and self.library is not None:
                candidates.append(self.library.root / p)
            for c in candidates:
                try:
                    r = c.resolve(strict=True)
                except (OSError, RuntimeError):
                    continue
                if self._allowed(r):
                    real = r
                    break
            if real is None:
                raise LibraryError(
                    f"{Path(ref).name}: not found in the library, data/reports, data/agents or a task's "
                    "reported files."
                )
        if not real.is_file():
            raise LibraryError(f"{real.name}: not a file.")
        if real.suffix.lower().lstrip(".") not in set(self.extensions):
            raise LibraryError(f"{real.name}: file type not allowed ({', '.join(sorted(self.extensions))}).")
        if real.stat().st_size > self.max_mb * 1024 * 1024:
            raise LibraryError(f"{real.name}: larger than {self.max_mb:g} MB.")
        if looks_secret(real):
            raise LibraryError(f"{real.name}: looks like a secret (key, token or .env); not sent.")
        return real


def file_tools(
    roots: SendRoots,
    channel: Channel | None,
    chat_id: str,
    saver: ReportSaver | None = None,
    public_url: str = "",
) -> list[SdkMcpTool[Any]]:
    @tool(
        "send_file",
        "Upload a file into this chat: a library id (#12) or a path in the library, data/reports, "
        "data/agents or a file a task reported.",
        {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
    )
    async def send_file(args: dict[str, Any]) -> dict[str, Any]:
        try:
            path = roots.resolve(str(args.get("ref") or ""))
        except LibraryError as err:
            return _text(str(err))
        if channel is None or not chat_id:
            return _text("Can't send files in this chat.")
        try:
            await channel.send(OutgoingMessage(chat_id, f"📎 {path.name}", files=[path]))
        except Exception as err:  # channel errors are reported to the agent, not raised
            return _text(f"Could not send {path.name}: {err}")
        return _text(f"Sent {path.name} to the chat (already visible; don't repeat its content).")

    @tool(
        "task_save",
        "Save a finished task's full report as a markdown file in the library (reports); returns its id.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "task id"},
                "title": {"type": "string"},
                "category": {"type": "string", "description": "default reports"},
            },
            "required": ["id"],
        },
    )
    async def task_save(args: dict[str, Any]) -> dict[str, Any]:
        if saver is None or roots.job_store is None:
            return _text("Task reports can't be saved (library or delegation disabled).")
        job = roots.job_store.get(str(args.get("id", "")).strip())
        if job is None:
            return _text("Unknown task.")
        try:
            e, created = saver.save(job, args.get("title") or None, str(args.get("category") or "reports"))
        except (LibraryError, OSError) as err:
            return _text(str(err))
        text = f"{'Saved' if created else 'Already saved'} as library #{e.id} ({e.filename})."
        if link := report_url(public_url, job.id):
            text += f" Dashboard: {link}"
        return _text(text)

    return [send_file, task_save]


def create_files_server(
    roots: SendRoots,
    channel: Channel | None,
    chat_id: str,
    saver: ReportSaver | None = None,
    public_url: str = "",
) -> tuple[McpSdkServerConfig, list[str]]:
    server = create_sdk_mcp_server(name="files", tools=file_tools(roots, channel, chat_id, saver, public_url))
    return server, [f"mcp__files__{n}" for n in TOOL_NAMES]
