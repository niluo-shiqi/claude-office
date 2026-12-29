#!/usr/bin/env python3
"""Cozy Claude office: a tiny local server that shows your Claude Code agents at work.

Run:   python3 office.py            then open http://localhost:4747
Demo:  http://localhost:4747/?demo=1

Read-only. It tails the session logs in ~/.claude/projects and listens on 127.0.0.1 only.
No dependencies beyond the Python standard library.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
KEEP_IDLE_S = 12 * 3600     # an open session with no activity goes home after this
KEEP_DONE_S = 5 * 60        # a finished subagent naps this long, then leaves
STALE_SUBAGENT_S = 20 * 60  # an unfinished subagent with a silent log is assumed gone

READ = {"Read", "Grep", "Glob", "LS", "NotebookRead", "ToolSearch", "Skill"}
WRITE = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
RUN = {"Bash", "BashOutput", "Monitor", "KillShell", "TaskStop"}
TEAM = {"Agent", "Task", "Workflow", "SendMessage", "ListAgents"}
ASK = {"AskUserQuestion", "ExitPlanMode"}
# Logged as user text, but they don't put Claude to work.
NOT_PROMPTS = ("<bash-", "<local-command", "<command-name")


def station_for(tool):
    low = tool.lower()
    if tool in ASK:
        return "door"
    if tool in WRITE:
        return "desk"
    if tool in RUN or "terminal" in low:
        return "workshop"
    if tool in TEAM or "start_session" in low:
        return "table"
    if tool in ("WebSearch", "WebFetch") or "browser" in low or "chrome" in low:
        return "telescope"
    if tool in READ or "memory" in low or "search" in low or "read" in low or "list" in low:
        return "library"
    return "desk"


def describe(tool, args):
    """One short line about a tool call. Never includes file contents or full commands."""
    args = args if isinstance(args, dict) else {}
    name = Path(str(args.get("file_path") or args.get("notebook_path") or "")).name
    if tool in WRITE:
        text = f"Writing {name}" if name else "Writing"
    elif tool == "Read":
        text = f"Reading {name}" if name else "Reading"
    elif tool in ("Bash", "Agent", "Task"):
        text = str(args.get("description") or ("Running a command" if tool == "Bash" else "Briefing a helper"))
    elif tool in ("Grep", "Glob"):
        text = "Searching the files"
    elif tool == "WebSearch":
        text = "Searching the web"
    elif tool == "WebFetch":
        text = "Reading a web page"
    elif tool in ASK:
        text = "Question for you"
    elif "browser" in tool.lower() or "chrome" in tool.lower():
        text = "Using the browser"
    elif tool.startswith("mcp__"):
        text = tool.split("__")[-1].replace("_", " ").capitalize()
    else:
        text = tool
    return text[:110]


def model_name(model):
    """claude-opus-5-6 -> Opus 5.6"""
    m = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?!\d)", str(model or ""))
    return f"{m[1].capitalize()} {m[2]}{'.' + m[3] if m[3] else ''}" if m else None


def project_name(cwd):
    name = Path(cwd or "").name
    return None if name.startswith("scratch-") else name or None


def running(pid):
    """Is this process alive? Only looks, never signals it."""
    if os.name == "nt":     # os.kill(pid, 0) is not a harmless check on Windows
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)     # just enough access to ask for its status
        if not handle:
            return ctypes.get_last_error() == 5     # access denied: it exists, it just isn't ours
        code = wintypes.DWORD()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259    # still active
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass    # it exists, it just isn't ours
    except OSError:
        return False
    return True


def parse_time(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


class Log:
    """Follows one .jsonl log, reading only what was appended since last time."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.sub = "subagents" in path.parts
        self.title = None
        self.prompt = None
        self.cwd = None
        self.pending = {}       # tool_use id -> (tool, description)
        self.last = None        # (tool, description) most recently used
        self.phase = "idle"     # idle | thinking
        self.time = 0.0
        self.tools = 0
        self.since = 0.0        # when the current turn began or ended
        self.finished = False   # the last turn ended by itself, not by an interruption
        self.steps = deque(maxlen=5)    # (time, description), oldest first
        self.model = None
        self.context = 0        # tokens the agent held at its last reply
        self.written = 0        # tokens written, before the reply in self.reply
        self.reply = (None, 0)  # (message id, tokens); one reply spans several rows

    def turn(self, phase, finished=False):
        if phase != self.phase or phase == "idle":
            self.since = self.time
        self.phase, self.finished = phase, finished

    def update(self):
        size = self.path.stat().st_size
        if size < self.offset:
            self.__init__(self.path)
        if size == self.offset:
            return
        with self.path.open("rb") as f:
            f.seek(self.offset)
            chunk = f.read(size - self.offset)
        end = chunk.rfind(b"\n") + 1    # leave a half-written last line for next time
        self.offset += end
        for line in chunk[:end].splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                self.feed(row)

    def feed(self, row):
        kind = row.get("type")
        if kind == "custom-title":
            self.title = row.get("customTitle") or self.title
        elif kind == "ai-title":
            self.title = self.title or row.get("aiTitle")
        if kind not in ("user", "assistant"):
            return
        self.cwd = row.get("cwd") or self.cwd
        self.time = parse_time(row.get("timestamp")) or self.time
        message = row.get("message")
        if not isinstance(message, dict):
            return
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            return
        blocks = [b for b in blocks if isinstance(b, dict)]
        if kind == "assistant":
            for b in blocks:
                if b.get("type") == "tool_use":
                    self.last = (b.get("name", "?"), describe(b.get("name", "?"), b.get("input")))
                    self.pending[b.get("id")] = self.last
                    self.tools += 1
                    if not self.steps or self.steps[-1][1] != self.last[1]:
                        self.steps.append((self.time, self.last[1]))
            self.count_tokens(message)
            done = message.get("stop_reason") in ("end_turn", "stop_sequence", "refusal", "max_tokens")
            if done and not self.pending:
                self.turn("idle", finished=True)
            else:
                self.turn("thinking")
            return
        for b in blocks:
            if b.get("type") == "tool_result":
                self.pending.pop(b.get("tool_use_id"), None)
                self.turn("thinking")
            elif b.get("type") == "text":
                text = (b.get("text") or "").strip()
                if text.startswith("[Request interrupted"):
                    self.pending.clear()
                    self.turn("idle")
                elif text and not row.get("isMeta") and not row.get("isCompactSummary") \
                        and not text.startswith(NOT_PROMPTS):
                    if not text.startswith("<") and not self.prompt:
                        self.prompt = text.splitlines()[0][:80]
                    self.last = None
                    self.turn("thinking")

    def count_tokens(self, message):
        usage = message.get("usage")
        name = model_name(message.get("model"))
        if not isinstance(usage, dict) or not name:
            return
        self.model = name
        n = lambda key: usage.get(key) if isinstance(usage.get(key), int) else 0
        self.context = n("input_tokens") + n("cache_read_input_tokens") + n("cache_creation_input_tokens")
        if message.get("id") != self.reply[0]:
            self.written += self.reply[1]
        self.reply = (message.get("id"), n("output_tokens"))


class Office:
    def __init__(self):
        self.logs = {}
        self.lock = threading.Lock()
        self.gpu_cache = (0.0, None)

    @staticmethod
    def live_sessions():
        """Session id -> status and start time, for each Claude Code process still running."""
        live = {}
        for f in (CLAUDE / "sessions").glob("*.json"):
            try:
                info = json.loads(f.read_text(encoding="utf-8"))
                if not running(int(info["pid"])):
                    continue
                live[info["sessionId"]] = {"status": info.get("status"), "started": info.get("startedAt") or 0}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return live

    def state(self):
        with self.lock:
            now = time.time()
            live = self.live_sessions()
            agents = []
            for path in (CLAUDE / "projects").rglob("*.jsonl"):
                sub = "subagents" in path.parts
                if sub and not path.name.startswith("agent-"):
                    continue
                try:
                    if now - path.stat().st_mtime > KEEP_IDLE_S:
                        self.logs.pop(path, None)
                        continue
                    log = self.logs.setdefault(path, Log(path))
                    log.update()
                except OSError:
                    continue
                agent = self.agent(log, live, now)
                if agent:
                    agents.append(agent)
            busy = {a["parent"] for a in agents if a["parent"] and a["status"] == "working"}
            for a in agents:
                if a["id"] in busy and a["status"] == "idle":
                    a.update(status="waiting", doing="Waiting for helpers", station="desk", finished=False)
            agents.sort(key=lambda a: (a["parent"] or a["id"], a["parent"] is not None, a["id"]))
            return {"now": now, "agents": agents, "gpu": self.gpu(now), "limits": self.limits(now)}

    @staticmethod
    def limits(now):
        """Plan limits, as last saved by the add-on in mod/. Empty without it."""
        try:
            saved = {w["kind"]: w for w in json.loads((CLAUDE / "office-limits.json").read_text(encoding="utf-8"))}
        except (OSError, ValueError, KeyError, TypeError):
            return []
        found = []
        for kind, name in (("five_hour", "5 hours"), ("seven_day", "Weekly")):
            window = saved.get(kind, {})
            used, resets = window.get("percentUsed"), parse_time(window.get("resetsAt"))
            if isinstance(used, (int, float)) and resets:
                over = resets <= now    # the window has started afresh since it was saved
                found.append({"name": name, "used": 0 if over else round(used), "resets": None if over else round(resets)})
        return found if any(w["resets"] for w in found) else []

    @staticmethod
    def agent(log, live, now):
        path, meta, parent = log.path, {}, None
        if log.sub:
            parent = path.parts[path.parts.index("subagents") - 1]
            try:
                meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        if (parent or path.stem) not in live:
            return None
        quiet = now - max(log.time, path.stat().st_mtime if log.sub else 0)

        # Claude Code itself says the session is idle, so a log that stopped mid-turn is a leftover.
        stale = not log.sub and live[path.stem]["status"] == "idle" and quiet > 15 \
            and not any(station_for(t) == "door" for t, _ in log.pending.values())

        if log.sub and (meta.get("finished") or (log.phase == "idle" and not log.pending)):
            if quiet > KEEP_DONE_S:
                return None
            status, station, doing = "done", "lounge", "Done"
        elif log.sub and quiet > STALE_SUBAGENT_S:
            return None
        elif log.pending and not stale:
            tool, doing = list(log.pending.values())[-1]
            station = station_for(tool)
            status = "asking" if station == "door" else "working"
        elif log.phase == "thinking" and not stale:
            # Keep the last station for a moment so nobody ping-pongs between tool calls.
            status, doing = "working", "Thinking"
            station = station_for(log.last[0]) if log.last and quiet < 6 else "desk"
        else:
            status, station, doing = "idle", "lounge", "Resting"

        name = meta.get("description") or log.title or log.prompt or (
            "Helper" if log.sub else Path(log.cwd or "").name or "Claude")
        return {"id": path.stem, "parent": parent, "name": str(name)[:60],
                "role": meta.get("agentType") if log.sub else "session",
                "status": status, "station": station, "doing": doing,
                "since": round(log.since or log.time), "finished": log.finished and status == "idle",
                "started": live[parent or path.stem]["started"], "project": project_name(log.cwd),
                "model": log.model, "tools": log.tools, "context": log.context,
                "written": log.written + log.reply[1],
                "steps": [{"at": round(t), "text": text} for t, text in log.steps]}

    def gpu(self, now):
        when, value = self.gpu_cache
        if now - when < 4 or not shutil.which("nvidia-smi"):
            return value
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3).stdout
            name, util, used, total, temp = [p.strip() for p in out.splitlines()[0].split(",")]
            value = {"name": name.replace("NVIDIA GeForce ", ""), "util": round(float(util)),
                     "used": round(float(used)), "total": round(float(total)), "temp": round(float(temp))}
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            value = None
        self.gpu_cache = (now, value)
        return value


def handler(office, port):
    allowed = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            # Refuse other host names, so a web page can't reach this through DNS tricks.
            if self.headers.get("Host") not in allowed:
                return self.reply(403, "text/plain", b"localhost only")
            route = self.path.split("?")[0]
            if route == "/":
                return self.reply(200, "text/html; charset=utf-8", (HERE / "index.html").read_bytes())
            if route == "/api/state":
                return self.reply(200, "application/json", json.dumps(office.state()).encode())
            return self.reply(404, "text/plain", b"not found")

        def reply(self, code, kind, body):
            try:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cozy Claude office")
    parser.add_argument("--port", type=int, default=4747)
    port = parser.parse_args().port
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(Office(), port))
    print(f"The office is open: http://localhost:{port}  (Ctrl+C to close)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nLights out.")
