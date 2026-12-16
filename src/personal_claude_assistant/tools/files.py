"""In-process MCP server "files": send a file into the current chat, save a task report as a file."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from ..core.interfaces import Channel, Notice, OutgoingMessage, send_with_actions
from ..delegation.registry import AgentSpec
from ..delegation.reports import ReportSaver, report_of, report_url
from ..delegation.store import JobStore
from ..library.store import TRASH, LibraryError, LibraryStore, looks_secret
from ..library.vault import REFUSAL as VAULT_REFUSAL
from ..library.vault import is_vault_ref
from .mac_open import open_actions, open_denied, open_on_mac

FILES_PROMPT = """\
- Files into the chat: send_file; a task result as a file: task_save then send_file; open a file on the
  laptop: open_on_mac (search these tools). Never claim you can't produce a file for a finished task.
"""

TOOL_NAMES = ["send_file", "task_save", "open_on_mac"]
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
    auto_open_max_mb: float = 20.0
    """App requests: files up to this size open on the phone by themselves (larger ones ask first)."""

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
        if real in self._report_files():
            return True
        return self._agent_output(real)

    def _agent_output(self, real: Path) -> bool:
        """A file in an `output/` or `reports/` folder below an agent folder (finished work)."""
        for spec in self.registry.values():
            try:
                rel = real.relative_to(spec.path.expanduser().resolve())
            except (OSError, RuntimeError, ValueError):
                continue
            if {"output", "reports"} & set(rel.parts[:-1]):
                return True
        return False

    def locate(self, ref: str) -> Path:
        """Containment only: the existing regular file `ref` names (library id/#id or a path, symlinks
        resolved) inside an allowed root; else LibraryError. Shared by send_file and open_on_mac."""
        ref = ref.strip()
        if not ref:
            raise LibraryError("Give a library id or a file path.")
        if is_vault_ref(ref):
            raise LibraryError(VAULT_REFUSAL)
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
        if looks_secret(real):
            raise LibraryError(f"{real.name}: looks like a secret (key, token or .env); not sent.")
        return real

    def resolve(self, ref: str) -> Path:
        """The sendable file for `ref` (contained, allowed type, size cap, no secret); else LibraryError."""
        real = self.locate(ref)
        if real.stat().st_size > self.max_mb * 1024 * 1024:
            raise LibraryError(f"{real.name}: larger than {self.max_mb:g} MB.")
        return real

    def resolve_open(self, ref: str) -> Path:
        """The file open_on_mac may open: contained like send_file (no size cap), never a program/script."""
        real = self.locate(ref)
        if open_denied(real):
            raise LibraryError(f"{real.name}: I don't open programs or scripts.")
        return real


def file_tools(
    roots: SendRoots,
    channel: Channel | None,
    chat_id: str,
    saver: ReportSaver | None = None,
    public_url: str = "",
    open_buttons: bool = False,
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
            await post_file(roots, channel, chat_id, path, open_buttons)
        except Exception as err:  # channel errors are reported to the agent, not raised
            return _text(f"Could not send {path.name}: {err}")
        return _text(f"Sent {path.name} to the chat (already visible; don't repeat its content).")

    @tool(
        "task_save",
        "Save a finished task's full report as a markdown file in the library (reports); returns its id. For "
        "long task reports, or when the user wants a task result as a file, link or copy: call this, then "
        "send_file with the returned id; give the dashboard link too when one is returned.",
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

    @tool(
        "open_on_mac",
        "Open a file on the user's Mac with its default app (reveal=true: show it in Finder) when they want "
        "to open or see it on the laptop, instead of uploading it. Same refs as send_file; programs and "
        "scripts are never opened.",
        {
            "type": "object",
            "properties": {"ref": {"type": "string"}, "reveal": {"type": "boolean"}},
            "required": ["ref"],
        },
    )
    async def open_on_mac_tool(args: dict[str, Any]) -> dict[str, Any]:
        reveal = args.get("reveal") is True or str(args.get("reveal")).lower() == "true"
        return _text(await open_on_mac(roots.resolve_open, str(args.get("ref") or ""), reveal))

    return [send_file, task_save, open_on_mac_tool]


async def post_file(roots: SendRoots, channel: Channel, chat_id: str, path: Path, open_buttons: bool) -> None:
    """Upload an already resolved file with "📎 name" (plus the open buttons when enabled)."""
    text = f"📎 {path.name}"
    if getattr(channel, "name", "") == "app":  # asked for in the phone app: it opens on the phone
        notice = Notice(auto_open=roots.auto_open_max_mb)
        await channel.send(OutgoingMessage(chat_id, text, files=[path], notice=notice))
    elif open_buttons:
        acts = open_actions(roots.resolve_open, [path], _notifier(channel, chat_id))
        await send_with_actions(channel, chat_id, text, acts, files=[path])
    else:
        await channel.send(OutgoingMessage(chat_id, text, files=[path]))


async def send_ref(roots: SendRoots, channel: Channel, chat_id: str, ref: str, open_buttons: bool) -> None:
    """Resolve `ref` like send_file (LibraryError when not allowed) and upload it into the chat."""
    await post_file(roots, channel, chat_id, roots.resolve(ref), open_buttons)


def _notifier(channel: Channel, chat_id: str) -> Callable[[str], Awaitable[None]]:
    async def notify(text: str) -> None:
        await channel.send(OutgoingMessage(chat_id, text))

    return notify


def create_files_server(
    roots: SendRoots,
    channel: Channel | None,
    chat_id: str,
    saver: ReportSaver | None = None,
    public_url: str = "",
    open_buttons: bool = False,
) -> tuple[McpSdkServerConfig, list[str]]:
    tools = file_tools(roots, channel, chat_id, saver, public_url, open_buttons)
    server = create_sdk_mcp_server(name="files", tools=tools)
    return server, [f"mcp__files__{n}" for n in TOOL_NAMES]
