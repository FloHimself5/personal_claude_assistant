"""Console output that cannot fail on a character.

On Windows, output sent to a file or a pipe (``jarvis-instances status > out.txt``, a wrapper script) is
encoded with the ANSI code page, which has no check mark, arrow or emoji: ``print`` raises
``UnicodeEncodeError`` there. The same happens under a Latin-1 locale on Linux."""

from __future__ import annotations

import sys
from typing import TextIO


def tolerant_stdout(stream: TextIO | None = None) -> None:
    """Call first in a command-line entry point. Where stdout is not UTF-8, a character the stream cannot
    encode is written as a ``\\uXXXX`` escape instead of ending the command. The encoding stays as it is
    (whoever reads the pipe expects it); UTF-8 streams are left untouched."""
    out = sys.stdout if stream is None else stream
    if out is None:  # pythonw.exe: no console at all
        return
    encoding = (getattr(out, "encoding", None) or "").lower().replace("-", "").replace("_", "")
    reconfigure = getattr(out, "reconfigure", None)
    if encoding == "utf8" or reconfigure is None:
        return
    try:
        reconfigure(errors="backslashreplace")
    except (OSError, ValueError):  # closed or detached stream: nothing to protect
        pass
