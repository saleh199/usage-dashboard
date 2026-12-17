"""Incremental JSONL scanner that turns Claude Code transcripts into normalized events.

Schema notes (verified on Claude Code 2.1.34x transcripts):

* Main transcript:   ~/.claude/projects/<project-slug>/<sessionId>.jsonl
* Subagent transcript: ~/.claude/projects/<project-slug>/<sessionId>/subagents/agent-<agentId>.jsonl
  with a sibling   agent-<agentId>.meta.json  -> {"agentType", "model", "toolUseId", "description", ...}
  (Other files under subagents/, e.g. model-calls/calls.jsonl.record, are internal and skipped.)
* One API response is written as several `type: "assistant"` lines (one per content block) that
  share `message.id` and each repeat the `usage` object.  We merge them by message.id and keep the
  max of every usage field, so tokens are counted once per API call.
* Tool calls are `tool_use` blocks in assistant content; results are `tool_result` blocks in the
  next `type: "user"` line, keyed by `tool_use_id`.
* A PreToolUse hook that exits 2 shows up as an error tool_result whose text starts with
  `PreToolUse:<Tool> hook error: ["<hook command>"]: <stderr>`.
* An advisor call is a `server_tool_use` block named "advisor" whose `advisor_tool_result` arrives in
  the same assistant response (other server tools are not indexed as tool calls).  The advisor's own tokens are NOT in the
  top-level usage: they are a `usage.iterations[]` entry with type "advisor_message" and its own model,
  so each one is indexed as a separate priced call (FileState.advisor).
* Successful hook runs are `type: "attachment"` lines with attachment.type == "hook_success"
  (hookEvent, hookName, command, durationMs, exitCode).

Files are re-read incrementally: we remember the byte offset per file and only parse appended
lines when (mtime, size) changes.  A shrunk/rewritten file is re-parsed from scratch.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ._pricing import price

IMAGE_TOKENS = 1600   # rough per-image estimate; base64 bytes are not what the model is billed for
CHARS_PER_TOKEN = 4


def est_tokens(res: dict) -> int:
    """Estimated context tokens of one tool_result (text chars / 4 + images)."""
    return res.get("chars", 0) // CHARS_PER_TOKEN + res.get("images", 0) * IMAGE_TOKENS


USAGE_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
PROMPT_FIELDS = USAGE_FIELDS[:3]
EXTRA_USAGE = ("cache_write_5m", "cache_write_1h", "web_search_requests")  # also deduped by max
HOOK_BLOCK_RE = re.compile(r"^(?:Error: )?(?P<event>\w+):(?P<tool>\w+) hook error: \[(?P<hook>.*?)\]: (?P<msg>(?:Blocked|[A-Z]).*)", re.S)
ROUTED_TO_RE = re.compile(r"`([a-z0-9:_-]+)` subagent")


def parse_ts(s: str | None) -> float:
    if not s:
        return 0.0
    try:
        # 2026-12-14T13:32:43.883Z
        from datetime import datetime
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def model_family(model: str | None) -> str:
    m = (model or "").lower()
    for fam in ("opus", "sonnet", "haiku", "fable"):
        if fam in m:
            return fam
    return "other" if m and m != "<synthetic>" else "synthetic"


def _text_len(content) -> int:
    """Characters of non-image content (images are counted separately by _image_count)."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        n = 0
        for c in content:
            if isinstance(c, dict) and c.get("type") != "image":
                n += len(c.get("text") or "") if c.get("type") == "text" else len(json.dumps(c))
        return n
    return 0


def prompt_text(t: str) -> str:
    """Readable one-line form of a prompt: `/command args` for slash commands, wrapper tags dropped."""
    cmd = re.search(r"<command-name>(.*?)</command-name>", t, re.S)
    if cmd:
        args = re.search(r"<command-args>(.*?)</command-args>", t, re.S)
        return f"{cmd.group(1).strip()} {args.group(1).strip() if args else ''}".strip()
    t = re.sub(r"<pasted_content[^>]*>", "[pasted] ", t)
    t = re.sub(r"</?[a-z][\w-]*(?:\s[^>]*)?>", " ", t)
    return " ".join(t.split())


def _image_count(content) -> int:
    return sum(1 for c in content if isinstance(c, dict) and c.get("type") == "image") if isinstance(content, list) else 0


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text") or "" for c in content if isinstance(c, dict) and isinstance(c.get("text") or "", str))
    return ""


def prompt_leg(m: dict, first: bool = False) -> dict:
    """The usage that describes the prompt: the response's last (or first) `message` leg when the top-level
    usage summed several, else the call itself. For sizes and cache prefixes, never for billing."""
    return m.get("first_leg" if first else "last_leg") or m


@dataclass
class FileState:
    path: Path
    session_id: str
    project_dir: str
    agent_id: str | None = None          # None => main thread
    agent_type: str | None = None
    agent_meta: dict = field(default_factory=dict)
    mtime: float = 0.0
    size: int = 0
    offset: int = 0
    cwd: str | None = None
    project_cwd: str | None = None   # session's launch directory (set on subagents from their parent)
    messages: dict = field(default_factory=dict)      # message.id -> normalized assistant call
    tool_uses: dict = field(default_factory=dict)     # tool_use_id -> {...}
    tool_results: dict = field(default_factory=dict)  # tool_use_id -> {...}
    hooks: list = field(default_factory=list)         # hook_success executions
    injections: list = field(default_factory=list)    # hook_additional_context (text the model sees)
    user_turns: int = 0
    bad_lines: int = 0
    credential: str | None = None                     # "login" (subscription) or an API-key style value
    cost_states: dict = field(default_factory=dict)   # startTime -> {"total", "models"} (Claude Code's own)
    head: bytes = b""                                 # first bytes, to detect rewrites
    raw_assistant_lines: int = 0
    seq: int = 0
    title: str | None = None                          # ai-title line (main threads)
    prompts: list = field(default_factory=list)       # turns started by the user (or a notification)
    compactions: list = field(default_factory=list)   # compact_boundary records
    has_origin: bool = False                          # newer transcripts mark prompts with `origin`
    parent_prompt: int | None = None                  # subagents: index of the parent prompt that spawned them
    advisor: dict = field(default_factory=dict)       # "<message.id>#<n>" -> advisor model call (usage.iterations)
    advisor_toggles: list = field(default_factory=list)  # advisor_tool attachments (enabled/disabled, model)

    # ---- parsing -------------------------------------------------------------------------
    def feed(self, line: str) -> None:
        try:
            d = json.loads(line)
            if not isinstance(d, dict):
                raise TypeError("record is not a JSON object")
            self._dispatch(d)
        except Exception:  # malformed/unexpected record: skip it, never block the offset
            self.bad_lines += 1

    def _dispatch(self, d: dict) -> None:
        t = d.get("type")
        if d.get("cwd") and not self.cwd:
            self.cwd = d["cwd"]
        if t == "assistant":
            self._assistant(d)
        elif t == "user":
            self._user(d)
        elif t == "ai-title":
            self.title = d.get("aiTitle") or self.title
        elif t == "system" and d.get("subtype") == "compact_boundary":
            cm = d.get("compactMetadata") or {}
            self.compactions.append({"ts": parse_ts(d.get("timestamp")), "trigger": cm.get("trigger"),
                                     "pre_tokens": cm.get("preTokens"), "post_tokens": cm.get("postTokens"),
                                     "duration_ms": cm.get("durationMs")})
        elif t == "api-request-route":
            self.credential = d.get("credential") or self.credential
        elif t == "cost-state":
            # Claude Code's own running cost; cumulative per process (startTime) -> keep the max.
            k = d.get("startTime")
            prev = self.cost_states.get(k)
            if prev is None or (d.get("totalCostUSD") or 0) >= prev["total"]:
                self.cost_states[k] = {"total": d.get("totalCostUSD") or 0, "models": {
                    mid: mu.get("costUSD") for mid, mu in (d.get("modelUsage") or {}).items()}}
        elif t == "attachment":
            a = d.get("attachment") or {}
            if a.get("type") == "hook_additional_context":
                items = a.get("content")
                items = items if isinstance(items, list) else [items]
                self.injections.append({
                    "ts": parse_ts(d.get("timestamp")), "event": a.get("hookEvent"), "name": a.get("hookName"),
                    "kinds": a.get("hookKinds") or [],
                    "items": [{"chars": len(t), "head": t[:400]} for t in items if isinstance(t, str)],
                })
            if a.get("type") == "advisor_tool":
                self.advisor_toggles.append({"ts": parse_ts(d.get("timestamp")), "available": a.get("available"),
                                             "model": a.get("model"), "change": a.get("toolChange")})
            if a.get("type") == "hook_success":
                self.hooks.append({
                    "ts": parse_ts(d.get("timestamp")),
                    "event": a.get("hookEvent"),
                    "name": a.get("hookName"),
                    "command": a.get("command") or "",
                    "duration_ms": _num(a.get("durationMs")),
                    "exit_code": a.get("exitCode"),
                })

    def _assistant(self, d: dict) -> None:
        m = d.get("message") or {}
        mid = m.get("id") or d.get("requestId") or d.get("uuid")
        self.raw_assistant_lines += 1
        u = m.get("usage") or {}
        rec = self.messages.get(mid)
        if rec is None:
            self.seq += 1
            rec = self.messages[mid] = {
                "id": mid, "seq": self.seq, "ts": parse_ts(d.get("timestamp")),
                "model": m.get("model") or "", "family": model_family(m.get("model")),
                "tools": [], **{f: 0 for f in USAGE_FIELDS + EXTRA_USAGE},
                "speed": None, "inference_geo": None, "prompt": len(self.prompts) - 1,
            }
        cc = u.get("cache_creation") or {}
        extra = {"cache_write_5m": cc.get("ephemeral_5m_input_tokens"),
                 "cache_write_1h": cc.get("ephemeral_1h_input_tokens"),
                 "web_search_requests": (u.get("server_tool_use") or {}).get("web_search_requests")}
        for f in USAGE_FIELDS:  # streaming dedup: keep max per field
            v = u.get(f) or 0
            if v > rec[f]:
                rec[f] = v
        for f, v in extra.items():
            if (v or 0) > rec[f]:
                rec[f] = v
        its = [it for it in (u.get("iterations") or []) if isinstance(it, dict) and it.get("type") == "message"]
        if len(its) > 1:  # server tool (advisor): top-level usage sums the legs, so keep each end's prompt
            for key, it in (("first_leg", its[0]), ("last_leg", its[-1])):
                rec[key] = {f: it.get(f) or 0 for f in PROMPT_FIELDS}
        rec["speed"] = u.get("speed") or rec["speed"]
        rec["inference_geo"] = u.get("inference_geo") or rec["inference_geo"]
        self._advisor_iterations(mid, rec, u)
        line_ts = parse_ts(d.get("timestamp"))
        for c in m.get("content") or []:
            if not isinstance(c, dict):
                continue
            ctype = c.get("type") or ""
            if ctype == "server_tool_use" and c.get("name") == "advisor" and c.get("id") not in self.tool_uses:
                tid = c.get("id")
                rec["tools"].append(c.get("name"))
                rec.setdefault("advisor_tids", []).append(tid)
                self.tool_uses[tid] = {"id": tid, "name": c.get("name"), "ts": line_ts or rec["ts"], "msg_id": mid,
                                       "server": True, "command": None, "subagent_type": None, "description": None,
                                       "target": None, "input_hash": None}
            elif ctype == "advisor_tool_result" and c.get("tool_use_id"):
                body = c.get("content")
                btype = body.get("type", "") if isinstance(body, dict) else ""
                self.tool_results[c["tool_use_id"]] = {
                    "id": c["tool_use_id"], "ts": line_ts, "is_error": "error" in btype, "hook_block": None,
                    "chars": _text_len(body) if isinstance(body, (list, str)) else 0, "images": 0,
                    "redacted": "redacted" in btype}
            if ctype == "tool_use":
                tid = c.get("id")
                if tid in self.tool_uses:
                    continue
                inp = c.get("input") or {}
                rec["tools"].append(c.get("name"))
                self.tool_uses[tid] = {
                    "id": tid, "name": c.get("name"), "ts": rec["ts"], "msg_id": mid,
                    "command": inp.get("command") if isinstance(inp.get("command"), str) else None,
                    "subagent_type": inp.get("subagent_type") if isinstance(inp.get("subagent_type"), str) else None,
                    "description": inp.get("description") if isinstance(inp.get("description"), str) else None,
                    "target": next((inp[k] for k in ("file_path", "path", "pattern", "url", "query")
                                    if isinstance(inp.get(k), str)), None),
                    "input_hash": hashlib.sha1(json.dumps(inp, sort_keys=True, default=str).encode()).hexdigest()[:12],
                }

    def _advisor_iterations(self, mid, rec: dict, u: dict) -> None:
        """Advisor runs are `advisor_message` entries in usage.iterations, billed on the advisor's model
        and left out of the top-level usage. Deduped per (message, n) with the max of each field."""
        its = [it for it in (u.get("iterations") or []) if isinstance(it, dict) and it.get("type") == "advisor_message"]
        for n, it in enumerate(its):
            key = f"{mid}#{n}"
            a = self.advisor.get(key)
            if a is None:
                a = self.advisor[key] = {
                    "id": key, "msg_id": mid, "n": n, "seq": rec["seq"], "ts": rec["ts"], "advisor": True,
                    "model": it.get("model") or "", "family": model_family(it.get("model")), "tools": [],
                    **{f: 0 for f in USAGE_FIELDS + EXTRA_USAGE}, "speed": None, "inference_geo": None,
                    "prompt": rec["prompt"], "caller_model": rec["model"],
                }
            cc = it.get("cache_creation") or {}
            vals = {**{f: it.get(f) for f in USAGE_FIELDS}, "cache_write_5m": cc.get("ephemeral_5m_input_tokens"),
                    "cache_write_1h": cc.get("ephemeral_1h_input_tokens")}
            for f, v in vals.items():
                if isinstance(v, (int, float)) and v > a[f]:
                    a[f] = v
            a["inference_geo"] = rec["inference_geo"]  # same request, same data-residency setting

    def _user(self, d: dict) -> None:
        m = d.get("message") or {}
        content = m.get("content")
        if isinstance(content, str) or (isinstance(content, list) and any(
                isinstance(c, dict) and c.get("type") == "text" for c in content)):
            if not d.get("isMeta"):
                self.user_turns += 1
                self._prompt(d, content)
        if not isinstance(content, list):
            return
        for c in content:
            if not (isinstance(c, dict) and c.get("type") == "tool_result"):
                continue
            tid = c.get("tool_use_id")
            text = _text(c.get("content"))
            res = {
                "id": tid, "ts": parse_ts(d.get("timestamp")), "is_error": bool(c.get("is_error")),
                "chars": _text_len(c.get("content")), "images": _image_count(c.get("content")), "hook_block": None,
            }
            if res["is_error"]:
                res["error"] = text.strip()[:300]
                hm = HOOK_BLOCK_RE.match(text.strip())
                if hm:
                    r = ROUTED_TO_RE.search(hm.group("msg"))
                    res["hook_block"] = {
                        "event": hm.group("event"), "tool": hm.group("tool"),
                        "hook": hm.group("hook").strip('"'), "reason": hm.group("msg").strip()[:300],
                        "routed_to": r.group(1) if r else None,
                    }
            tur = d.get("toolUseResult")
            if isinstance(tur, dict) and tur.get("agentId"):
                res["agent_id"] = tur.get("agentId")
            self.tool_results[tid] = res

    def _prompt(self, d: dict, content) -> None:
        """Record a turn-starting user message. Newer transcripts tag them with `origin`
        ({"kind": "human" | "task-notification" | "peer"}); older ones fall back to plain text that
        is not a command wrapper or compaction summary."""
        if self.agent_id:
            return  # a subagent's "prompt" is its task, which belongs to the parent's turn
        origin = d.get("origin")
        if isinstance(origin, dict):
            self.has_origin = True
            kind = origin.get("kind") or "human"
        elif self.has_origin or d.get("isCompactSummary"):
            return
        else:
            kind = "human"
        if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return
        text = _text(content).strip()
        if not isinstance(origin, dict) and text.startswith("<"):
            return  # <command-name>, <local-command-stdout>, ... wrappers
        self.prompts.append({"ts": parse_ts(d.get("timestamp")), "kind": kind, "text": prompt_text(text[:2000])[:300],
                             "chars": len(text)})

    def later_calls(self, after_ts: float) -> int:
        """Main-thread calls after `after_ts`, stopping at the next compaction/context reset.
        Used to estimate how many times text added at `after_ts` is re-read from cache."""
        n, prev = 0, None
        for m in sorted(self.messages.values(), key=lambda m: m["seq"]):
            ctx = sum(prompt_leg(m)[f] for f in PROMPT_FIELDS)
            if m["ts"] > after_ts:
                if prev and ctx < .5 * prev:
                    break
                n += 1
            prev = ctx
        return n

    def cache_write_ttl(self) -> str | None:
        w1h = sum(m["cache_write_1h"] for m in self.messages.values())
        w5m = sum(m["cache_write_5m"] for m in self.messages.values())
        return None if not (w1h or w5m) else ("1h" if w1h > w5m else "5m")

    # ---- normalized output ---------------------------------------------------------------
    def context(self) -> dict:
        return {
            "session_id": self.session_id,
            "project": project_name(self.project_cwd or self.cwd, self.project_dir),
            "cwd": self.cwd,
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "is_subagent": self.agent_id is not None,
            # the definition's model as of launch; None if the caller named one (or meta doesn't say)
            "launch_model": self.agent_meta.get("model") if self.agent_meta.get("modelNotNamed") else None,
            "title": self.title,
        }


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def project_name(cwd: str | None, project_dir: str) -> str:
    if cwd:
        home = str(Path.home())
        return "~" + cwd[len(home):] if cwd.startswith(home) else cwd
    return project_dir


class TranscriptIndex:
    """Holds parsed state for every transcript file; call refresh() to pick up changes."""

    def __init__(self, root: Path | str | None = None, min_refresh_interval: float = 1.0):
        self.root = Path(root or os.environ.get("CLAUDE_PROJECTS_DIR") or Path.home() / ".claude" / "projects")
        self.files: dict[str, FileState] = {}
        self.lock = threading.RLock()
        self.min_refresh_interval = min_refresh_interval
        self.last_refresh = 0.0
        self.last_scan_ms = 0.0
        self.generation = 0  # bumps whenever any file changed; collectors can cache on it

    # ---- discovery -----------------------------------------------------------------------
    def _discover(self):
        if not self.root.is_dir():
            return
        for proj in self.root.iterdir():
            if not proj.is_dir():
                continue
            for f in proj.glob("*.jsonl"):
                yield f, f.stem, proj.name, None
            for f in proj.glob("*/subagents/agent-*.jsonl"):
                yield f, f.parent.parent.name, proj.name, f.stem[len("agent-"):]

    def refresh(self, force: bool = False) -> bool:
        with self.lock:
            now = time.time()
            if not force and now - self.last_refresh < self.min_refresh_interval:
                return False
            t0 = time.perf_counter()
            changed = False
            seen = set()
            for path, sid, pdir, agent_id in self._discover():
                key = str(path)
                seen.add(key)
                try:
                    st = path.stat()
                except OSError:
                    continue
                fs = self.files.get(key)
                if fs and fs.mtime == st.st_mtime and fs.size == st.st_size:
                    continue
                if fs is None or st.st_size < fs.offset or not self._same_head(path, fs):
                    fs = self.files[key] = FileState(path=path, session_id=sid, project_dir=pdir, agent_id=agent_id)
                if agent_id:
                    self._load_meta(fs)
                self._read_new(fs)
                fs.mtime, fs.size = st.st_mtime, st.st_size
                changed = True
            for gone in set(self.files) - seen:
                del self.files[gone]
                changed = True
            if changed:
                self.generation += 1
                self._link_subagents()
            self.last_refresh = now
            self.last_scan_ms = (time.perf_counter() - t0) * 1000
            return changed

    @staticmethod
    def _same_head(path: Path, fs: FileState) -> bool:
        if not fs.head:
            return True
        try:
            with open(path, "rb") as fh:
                return fh.read(len(fs.head)) == fs.head
        except OSError:
            return False

    def _read_new(self, fs: FileState) -> None:
        with open(fs.path, "rb") as fh:
            if not fs.head:
                fs.head = fh.read(256)
            fh.seek(fs.offset)
            data = fh.read()
        end = data.rfind(b"\n")
        if end < 0:
            return  # no complete line yet
        for raw in data[: end + 1].splitlines():
            if raw.strip():
                fs.feed(raw.decode("utf-8", "replace"))
        fs.offset += end + 1

    @staticmethod
    def _load_meta(fs: FileState) -> None:
        meta = fs.path.with_name(fs.path.stem + ".meta.json")
        try:
            fs.agent_meta = json.loads(meta.read_text())
            fs.agent_type = fs.agent_meta.get("agentType") or fs.agent_type
        except (OSError, ValueError):
            pass

    def _link_subagents(self) -> None:
        """Fallback naming: parent Agent/Task tool_use.subagent_type joined via toolUseResult.agentId."""
        by_agent = {}
        for fs in self.files.values():
            if fs.agent_id is None:
                for tid, res in fs.tool_results.items():
                    if res.get("agent_id"):
                        tu = fs.tool_uses.get(tid) or {}
                        by_agent[res["agent_id"]] = tu.get("subagent_type") or "general-purpose"
        for fs in self.files.values():
            if fs.agent_id and not fs.agent_type:
                fs.agent_type = by_agent.get(fs.agent_id) or ("unknown")
            if fs.agent_id:
                # A subagent belongs to its parent session's project, even if the session cd'd elsewhere
                # before spawning it (its own first cwd would then differ from the parent's launch dir).
                parent = self.files.get(str(fs.path.parent.parent.parent / f"{fs.session_id}.jsonl"))
                if parent and parent.cwd:
                    fs.project_cwd = parent.cwd
                    fs.cwd = fs.cwd or parent.cwd
                if parent:
                    fs.parent_prompt = self._spawning_prompt(fs, parent)

    @staticmethod
    def _spawning_prompt(fs: FileState, parent: FileState) -> int | None:
        """Parent prompt whose turn launched this subagent: via meta.toolUseId -> the Agent call's
        message, else the last parent prompt before the subagent's first call."""
        tu = parent.tool_uses.get(fs.agent_meta.get("toolUseId"))
        msg = parent.messages.get(tu["msg_id"]) if tu else None
        if msg and msg["prompt"] >= 0:
            return msg["prompt"]
        if not fs.messages:
            return None
        first = min(m["ts"] for m in fs.messages.values())
        idx = [i for i, p in enumerate(parent.prompts) if p["ts"] <= first]
        return idx[-1] if idx else None

    # ---- query API used by collectors ----------------------------------------------------
    def view(self, since: float = 0.0, project: str | None = None, model: str | None = None,
             session: str | None = None) -> "View":
        with self.lock:
            return View(self, since, project or None, model or None, session or None)


class View:
    """A filtered, read-only view of the index handed to every collector.

    Iteration is lazy over live index state: hold `index.lock` while consuming a View
    (server.run_collector does) so a concurrent refresh() cannot mutate it mid-iteration."""

    def __init__(self, index: TranscriptIndex, since, project, model, session):
        self.index, self.since, self.project, self.model, self.session = index, since, project, model, session
        self.threads = []
        for fs in index.files.values():
            ctx = fs.context()
            if project and ctx["project"] != project:
                continue
            if session and ctx["session_id"] != session:
                continue
            self.threads.append((fs, ctx))

    def _ok_model(self, rec) -> bool:
        return not self.model or rec["family"] == self.model or rec["model"] == self.model

    def messages(self):
        """Deduplicated assistant API calls (one per message.id) with thread context merged in.
        Each carries `cost` (USD breakdown from pricing.json, or None for unknown/synthetic models)."""
        for fs, ctx in self.threads:
            for rec in fs.messages.values():
                if rec["ts"] >= self.since and self._ok_model(rec):
                    out = {**ctx, **rec, "cost": price(rec)}
                    if fs.agent_id:
                        out["prompt"] = fs.parent_prompt if fs.parent_prompt is not None else -1
                    yield out
            for rec in fs.advisor.values():  # advisor model runs, priced on their own model
                if rec["ts"] >= self.since and self._ok_model(rec):
                    out = {**ctx, **rec, "cost": price(rec)}
                    if fs.agent_id:
                        out["prompt"] = fs.parent_prompt if fs.parent_prompt is not None else -1
                    yield out

    def advisor_calls(self):
        """Advisor runs (also part of messages()), joined with their server_tool_use call and result:
        `latency_s` is result time minus call time, `error` whether the result was an error."""
        for m in self.messages():
            if not m.get("advisor"):
                continue
            fs = next(f for f, c in self.threads if c["session_id"] == m["session_id"] and c["agent_id"] == m["agent_id"])
            caller = fs.messages.get(m["msg_id"]) or {}
            tids = caller.get("advisor_tids") or []
            tid = tids[m["n"]] if m["n"] < len(tids) else None
            tu, res = fs.tool_uses.get(tid) or {}, fs.tool_results.get(tid) or {}
            lat = res["ts"] - tu["ts"] if tu.get("ts") and res.get("ts") else None
            yield {**m, "tool_use_id": tid, "latency_s": lat if lat is None or lat >= 0 else None,
                   "error": bool(res.get("is_error")), "answered": bool(res)}

    def advisor_toggles(self):
        for fs, ctx in self.threads:
            for t in fs.advisor_toggles:
                if t["ts"] >= self.since:
                    yield {**ctx, **t}

    def advisor_state(self):
        """The newest main-thread advisor_tool record, or None. Ignores the filters, which do not change the
        setting. A later call from any thread counts as on: a session still using it writes no new record."""
        latest = None
        for fs in self.index.files.values():
            if not fs.agent_id and fs.advisor_toggles:
                t = max(fs.advisor_toggles, key=lambda t: t["ts"])
                if latest is None or t["ts"] > latest["ts"]:
                    latest = {**fs.context(), **t}
        if latest and not latest["available"] and any(
                a["ts"] > latest["ts"] for fs in self.index.files.values() for a in fs.advisor.values()):
            latest["available"] = True
        return latest

    def reported_costs(self):
        """Claude Code's own cost-state totals per thread file (not filtered by range/model)."""
        for fs, ctx in self.threads:
            if fs.cost_states:
                yield {**ctx, "reported_usd": sum(c["total"] for c in fs.cost_states.values()),
                       "processes": len(fs.cost_states)}

    def tool_calls(self):
        """tool_use joined with its tool_result (if any)."""
        for fs, ctx in self.threads:
            for tid, tu in fs.tool_uses.items():
                if tu["ts"] < self.since:
                    continue
                msg = fs.messages.get(tu["msg_id"])
                if msg and not self._ok_model(msg):
                    continue
                prompt = fs.parent_prompt if fs.agent_id else (msg["prompt"] if msg else None)
                yield {**ctx, **tu, "model": msg["model"] if msg else None, "result": fs.tool_results.get(tid),
                       "prompt": -1 if prompt is None else prompt}

    def injections(self):
        """Hook-injected context blocks (one row per text item), with thread context."""
        for fs, ctx in self.threads:
            for inj in fs.injections:
                if inj["ts"] >= self.since:
                    for it in inj["items"]:
                        yield {**ctx, "ts": inj["ts"], "event": inj["event"], "name": inj["name"],
                               "kinds": inj["kinds"], **it}

    def prompts(self):
        """Turn-starting user messages of main threads (index = position in the thread's prompt list,
        which is what each call's `prompt` field refers to)."""
        for fs, ctx in self.threads:
            if ctx["is_subagent"]:
                continue
            for i, p in enumerate(fs.prompts):
                if p["ts"] >= self.since:
                    yield {**ctx, **p, "index": i}

    def compactions(self):
        for fs, ctx in self.threads:
            for c in fs.compactions:
                if c["ts"] >= self.since:
                    yield {**ctx, **c}

    def hook_runs(self):
        for fs, ctx in self.threads:
            for h in fs.hooks:
                if h["ts"] >= self.since:
                    yield {**ctx, **h}

    def thread_list(self):
        for fs, ctx in self.threads:
            yield fs, ctx

    def stats(self) -> dict:
        return {
            "files": len(self.index.files),
            "raw_assistant_lines": sum(f.raw_assistant_lines for f, _ in self.threads),
            "dedup_messages": sum(len(f.messages) for f, _ in self.threads),
        }
