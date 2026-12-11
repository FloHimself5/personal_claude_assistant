"""IMAP bridge: runs on another interpreter (e.g. macOS ``/usr/bin/python3``, LibreSSL) for servers that
reject logins from the venv's OpenSSL build. Stdlib only, Python 3.9 compatible.

Protocol: one JSON object per line on stdin -> one JSON object per line on stdout.
  {"op": "login", "host": ..., "port": 993, "user": ..., "password": ..., "timeout": 60}
  {"op": "select", "folder": "INBOX", "readonly": true}        -> result: UIDVALIDITY
  {"op": "uids_above", "uid": 41} / {"op": "max_uid"}
  {"op": "idle_start"} / {"op": "idle_check", "timeout": 5} / {"op": "idle_done"}
  {"op": "envelopes", "uids": [..]}                             -> result: {"uid": [sender, subject]}
  {"op": "headers", "uids": [..]}                               -> result: {"uid": [base64 header, seen]}
  {"op": "raw", "uid": n} -> base64 message / {"op": "mark_seen", "uids": [..]}
  {"op": "folders"} / {"op": "move", "uids": [..], "folder": ...} / {"op": "logout"}
Replies: {"ok": true, "result": ...} or {"ok": false, "error": "...", "auth": bool}.
The password only ever arrives on stdin; errors never contain it or the user name.
"""

import base64
import email
import imaplib
import json
import re
import select
import sys
from email.header import decode_header, make_header
from email.utils import parseaddr

# --- modified UTF-7 (RFC 3501 mailbox names) ---------------------------------------------------------


def utf7_encode(name):
    out, buf = [], []

    def flush():
        if buf:
            b = base64.b64encode("".join(buf).encode("utf-16-be")).decode("ascii")
            out.append("&" + b.rstrip("=").replace("/", ",") + "-")
            del buf[:]

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def utf7_decode(name):
    out, i = [], 0
    while i < len(name):
        j = name.find("&", i)
        if j < 0:
            out.append(name[i:])
            break
        out.append(name[i:j])
        k = name.find("-", j)
        if k < 0:
            out.append(name[j:])
            break
        chunk = name[j + 1 : k]
        if not chunk:
            out.append("&")
        else:
            b = chunk.replace(",", "/")
            out.append(base64.b64decode(b + "=" * (-len(b) % 4)).decode("utf-16-be"))
        i = k + 1
    return "".join(out)


def quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def mailbox(name):
    return quote(utf7_encode(name))


def uid_set(uids):
    return ",".join(str(int(u)) for u in uids)


# --- parsing helpers ---------------------------------------------------------------------------------

_LIST_RE = re.compile(rb'\((?P<flags>[^)]*)\) (?P<delim>"(?:[^"\\]|\\.)*"|NIL) ?(?P<name>.*)$')


def parse_list(data):
    """Folder names from LIST response data (quoted, atom or literal names)."""
    names = []
    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):  # name sent as a literal
            raw = item[1]
        else:
            m = _LIST_RE.match(item)
            if not m:
                continue
            raw = m.group("name").strip()
            if raw.startswith(b'"') and raw.endswith(b'"') and len(raw) >= 2:
                raw = re.sub(rb"\\(.)", rb"\1", raw[1:-1])
        names.append(utf7_decode(raw.decode("utf-8", "replace")))
    return names


def _text(s):
    if not s:
        return ""
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        return s


_UID_RE = re.compile(rb"UID (\d+)")


def parse_headers(data):
    """{uid: [sender, subject]} from a UID FETCH of BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)]."""
    out = {}
    for item in data:
        if not isinstance(item, tuple):
            continue
        m = _UID_RE.search(item[0])
        if not m:
            continue
        msg = email.message_from_bytes(item[1])
        sender = parseaddr(_text(msg.get("From", "")))[1].lower()
        out[int(m.group(1))] = [sender, _text(msg.get("Subject", ""))]
    return out


# --- connection --------------------------------------------------------------------------------------


class BridgeIMAP(imaplib.IMAP4_SSL):
    """IMAP4_SSL with its own read buffer (so IDLE can poll the socket) and IDLE support."""

    _buf = b""
    _idle_tag = None

    def _fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise imaplib.IMAP4.abort("connection closed by server")
        self._buf += chunk

    def readline(self):
        while b"\n" not in self._buf:
            self._fill()
        i = self._buf.index(b"\n") + 1
        line, self._buf = self._buf[:i], self._buf[i:]
        return line

    def read(self, size):
        while len(self._buf) < size:
            self._fill()
        data, self._buf = self._buf[:size], self._buf[size:]
        return data

    def _ready(self, timeout):
        if b"\n" in self._buf or self.sock.pending():
            return True
        return bool(select.select([self.sock], [], [], timeout)[0])

    def idle_start(self):
        tag = self._new_tag()
        self.send(tag + b" IDLE\r\n")
        while True:
            line = self.readline()
            if line.startswith(b"+"):
                break
            if line.startswith(tag):
                raise imaplib.IMAP4.error("IDLE refused: " + line.decode("ascii", "replace").strip())
        self._idle_tag = tag

    def idle_check(self, timeout):
        lines = []
        if not self._ready(timeout):
            return lines
        while True:
            lines.append(self.readline().decode("utf-8", "replace").strip())
            if not self._ready(0):
                return lines

    def idle_done(self):
        tag, self._idle_tag = self._idle_tag, None
        self.send(b"DONE\r\n")
        while True:
            line = self.readline()
            if tag is not None and line.startswith(tag + b" "):
                if b" OK" not in line[: len(tag) + 4]:
                    raise imaplib.IMAP4.error("IDLE ended: " + line.decode("ascii", "replace").strip())
                return


def _check(typ, data, what):
    if typ != "OK":
        detail = b" ".join(d for d in data if isinstance(d, bytes)).decode("utf-8", "replace")
        raise imaplib.IMAP4.error(f"{what} failed: {detail[:200]}")
    return data


class AuthFailed(Exception):
    pass


class Bridge:
    def __init__(self, factory=None):
        self.factory = factory or (lambda host, port, timeout: BridgeIMAP(host, port, timeout=timeout))
        self.conn = None
        self.secrets = []

    def handle(self, cmd):
        op = cmd.get("op")
        fn = getattr(self, "op_" + str(op), None)
        if fn is None:
            return {"ok": False, "error": f"unknown op {op!r}", "auth": False}
        if op != "login" and self.conn is None:
            return {"ok": False, "error": "not logged in", "auth": False}
        try:
            return {"ok": True, "result": fn(cmd)}
        except Exception as e:
            err = self.redact(f"{type(e).__name__}: {e}")[:300]
            return {"ok": False, "error": err, "auth": isinstance(e, AuthFailed)}

    def redact(self, text):
        for s in self.secrets:
            if s:
                text = text.replace(s, "***")
        return text

    def op_login(self, cmd):
        user, password = cmd.get("user", ""), cmd.pop("password", "")
        self.secrets = [password, user]
        try:
            self.conn = self.factory(cmd["host"], int(cmd.get("port", 993)), float(cmd.get("timeout", 60)))
        except Exception as e:
            raise ConnectionError(f"connect failed ({type(e).__name__})") from None
        try:
            self.conn.login(user, password)
        except Exception as e:
            self._close()
            raise AuthFailed(self.redact(str(e))[:200]) from None
        return True

    def op_select(self, cmd):
        conn = self.conn
        _check(*conn.select(mailbox(cmd["folder"]), readonly=bool(cmd.get("readonly"))), "SELECT")
        vals = conn.untagged_responses.get("UIDVALIDITY") or [b"0"]
        return int(vals[-1])

    def _search(self, *criteria):
        data = _check(*self.conn.uid("SEARCH", *criteria), "SEARCH")
        return [int(x) for x in (data[0] or b"").split()]

    def op_uids_above(self, cmd):
        uid = int(cmd["uid"])
        return [u for u in self._search("UID", f"{uid + 1}:*") if u > uid]

    def op_max_uid(self, cmd):
        return max(self._search("ALL"), default=0)

    def op_idle_start(self, cmd):
        self.conn.idle_start()

    def op_idle_check(self, cmd):
        return self.conn.idle_check(float(cmd.get("timeout", 5)))

    def op_idle_done(self, cmd):
        self.conn.idle_done()

    def op_envelopes(self, cmd):
        uids = cmd.get("uids") or []
        if not uids:
            return {}
        data = _check(
            *self.conn.uid("FETCH", uid_set(uids), "(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])"), "FETCH"
        )
        return {str(k): v for k, v in parse_headers(data).items()}

    def op_raw(self, cmd):
        data = _check(*self.conn.uid("FETCH", str(int(cmd["uid"])), "(BODY.PEEK[])"), "FETCH")
        for item in data:
            if isinstance(item, tuple):
                return base64.b64encode(item[1]).decode("ascii")
        return ""

    def op_headers(self, cmd):
        uids = cmd.get("uids") or []
        if not uids:
            return {}
        data = _check(*self.conn.uid("FETCH", uid_set(uids), "(UID FLAGS BODY.PEEK[HEADER])"), "FETCH")
        out = {}
        for item in data:
            if not isinstance(item, tuple):
                continue
            m = _UID_RE.search(item[0])
            if m:
                seen = b"\\SEEN" in item[0].upper()
                out[m.group(1).decode()] = [base64.b64encode(item[1]).decode("ascii"), seen]
        return out

    def op_mark_seen(self, cmd):
        _check(*self.conn.uid("STORE", uid_set(cmd["uids"]), "+FLAGS.SILENT", "(\\Seen)"), "STORE")

    def op_folders(self, cmd):
        return parse_list(_check(*self.conn.list(), "LIST"))

    def op_move(self, cmd):
        uids, folder = uid_set(cmd["uids"]), mailbox(cmd["folder"])
        caps = self._caps()
        if "MOVE" in caps:
            _check(*self.conn.uid("MOVE", uids, folder), "MOVE")
            return None
        # Fallback: copy + flag only these UIDs; expunge only them (UIDPLUS), never the whole folder.
        _check(*self.conn.uid("COPY", uids, folder), "COPY")
        _check(*self.conn.uid("STORE", uids, "+FLAGS.SILENT", "(\\Deleted)"), "STORE")
        if "UIDPLUS" in caps:
            _check(*self.conn.uid("EXPUNGE", uids), "UID EXPUNGE")
        return None

    def _caps(self):
        try:  # re-read: many servers advertise MOVE/UIDPLUS only after login
            typ, data = self.conn.capability()
            if typ == "OK" and data and data[0]:
                return set(data[0].decode("ascii", "replace").upper().split())
        except Exception:
            pass
        return set(getattr(self.conn, "capabilities", ()))

    def op_logout(self, cmd):
        self._close()

    def _close(self):
        conn, self.conn = self.conn, None
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:
            try:
                conn.shutdown()
            except Exception:
                pass


def serve(bridge, inp, out):
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except ValueError:
            cmd = {}
        line = None  # may hold the password
        if not isinstance(cmd, dict) or not cmd:
            reply = {"ok": False, "error": "bad command", "auth": False}
        else:
            reply = bridge.handle(cmd)
        op = cmd.get("op") if isinstance(cmd, dict) else None
        cmd = None
        out.write(json.dumps(reply) + "\n")
        out.flush()
        if op == "logout":
            break
    bridge._close()


if __name__ == "__main__":
    serve(Bridge(), sys.stdin, sys.stdout)
