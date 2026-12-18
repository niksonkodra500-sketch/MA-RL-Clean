"""Bounded, server-owned execution plans for MA-RL.

This module deliberately exposes only typed, predeclared capabilities. It does
not accept shell commands, Python expressions, arbitrary paths, or agent args.
Task plans are submitted for review, then started only by an explicit approval
request. State and metadata-only audit events are kept in a private SQLite DB.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from execution_sandbox import AgentSandbox, SandboxError, SandboxOutputLimit

MAX_TASK_STEPS = 8
MAX_TASK_PARALLEL = 2
MAX_INPUT_BINDINGS = 4
MAX_TASKS_RETAINED = 100
MAX_STEP_OUTPUT_BYTES = 2_000
MAX_TASK_OUTPUT_BYTES = 16_000
MAX_AGENT_SECONDS = 900
MAX_TASK_SECONDS = 900
MAX_SEARCH_QUERY_CHARS = 120
MAX_SEARCH_RESULTS = 5
MAX_SEARCH_FILE_BYTES = 500_000
MAX_SEARCH_FILES = 1_500
MAX_SEARCH_TOTAL_BYTES = 20_000_000

TASK_ID_RE = re.compile(r"^[0-9a-f]{12}$")
STEP_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9._:-]{16,128}$")
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".json", ".java", ".kt", ".xml", ".gradle",
    ".properties", ".toml", ".yaml", ".yml", ".sh", ".rst", ".cfg",
}
SKIP_DIRS = {
    ".git", ".gradle", ".idea", "__pycache__", "build", "out", "target",
    "external", "third_party", "native", "assets", "releases", "results",
    "venv", ".venv", "node_modules", "dist", "vendor",
}
SENSITIVE_NAMES = (".env", "secret", "credential", "token", "private", "id_rsa")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", re.DOTALL)
SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|password|secret|credential)(\s*[:=]\s*)(['\"]?)[A-Za-z0-9_./+=-]{8,}\3")
BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{12,}")
TOKEN_SHAPE_RE = re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")
TERMINAL_TASK_STATES = {"succeeded", "failed", "partial", "cancelled", "expired", "interrupted"}


class ExecutionerError(ValueError):
    """A client-supplied plan is invalid or a task transition is not allowed."""


class IdempotencyConflict(ExecutionerError):
    """An idempotency key was reused for a different plan."""


class TaskCapacityError(ExecutionerError):
    """The bounded Executioner task capacity is full."""


class PlannerProviderError(ExecutionerError):
    """An explicitly requested external planning call failed."""


def _now():
    return time.time()


def _compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _tail_text(value, byte_limit):
    raw = str(value).encode("utf-8", errors="replace")
    if len(raw) > byte_limit:
        raw = raw[-byte_limit:]
        while raw and (raw[0] & 0xC0) == 0x80:
            raw = raw[1:]
    return raw.decode("utf-8", errors="replace")


def _redact_sensitive_text(value):
    value = PRIVATE_KEY_RE.sub("[REDACTED PRIVATE KEY]", value)
    value = SENSITIVE_ASSIGNMENT_RE.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", value)
    value = BEARER_RE.sub("Bearer [REDACTED]", value)
    return TOKEN_SHAPE_RE.sub("[REDACTED API KEY]", value)


def _terminate_process(proc):
    if proc.poll() is None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
        else:
            try:
                proc.terminate()
            except OSError:
                pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        elif proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def capability_catalog(registry, online_search=False):
    """Return public descriptors; never reveal filesystem paths or command args."""
    capabilities = [{
        "id": "project.search",
        "version": 1,
        "title": "Search MA-RL project knowledge",
        "description": "Search project-owned source and documentation; excludes external clones, build outputs, and credential-like files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": MAX_SEARCH_QUERY_CHARS},
                "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "bindable_inputs": ["query"],
        "output_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": MAX_SEARCH_QUERY_CHARS},
                "files_scanned": {"type": "integer"},
                "results": {"type": "array", "items": {"type": "object"}},
                "top_result_path": {"type": "string", "maxLength": MAX_SEARCH_QUERY_CHARS},
            },
        },
        "referenceable_outputs": ["query", "top_result_path"],
        "effects": ["read_only"],
        "permission": "project_read",
        "timeout_seconds": 10,
        "max_output_bytes": MAX_STEP_OUTPUT_BYTES,
        "concurrency_group": "local_read",
        "approval_required": True,
    }]
    if online_search:
        capabilities.append({
            "id": "online.web_search",
            "version": 1,
            "title": "Search the public web",
            "description": "One bounded OpenRouter web search; only the query and optional domain filters are sent to the configured provider.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 2, "maxLength": 300},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 3},
                    "allowed_domains": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            "bindable_inputs": [],
            "output_schema": {
                "type": "object",
                "properties": {
                    "answer": {"type": "string", "maxLength": 1200},
                    "first_citation_title": {"type": "string", "maxLength": 100},
                    "citations": {"type": "array", "items": {"type": "object"}},
                },
            },
            "referenceable_outputs": ["answer", "first_citation_title"],
            "effects": ["external_network", "external_data_share", "possible_provider_charge"],
            "permission": "online_research",
            "timeout_seconds": 45,
            "max_output_bytes": MAX_STEP_OUTPUT_BYTES,
            "concurrency_group": "external_provider",
            "approval_required": True,
            "provider": "OpenRouter",
            "cost_notice": "May incur separate model and search-provider charges; limited to one search and at most three results.",
        })
    for entry in registry:
        if entry.get("kind") != "local" or entry.get("access", "runnable") != "runnable":
            continue
        agent_id = entry.get("id", "")
        if not isinstance(agent_id, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", agent_id):
            continue
        capabilities.append({
            "id": f"agent.quick.{agent_id}",
            "version": 1,
            "title": entry.get("title", agent_id),
            "description": "Run the registry-defined quick preset only; no caller-supplied arguments.",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "effects": ["local_process", "project_output_possible"],
            "permission": "run_local_agent",
            "timeout_seconds": MAX_AGENT_SECONDS,
            "max_output_bytes": MAX_STEP_OUTPUT_BYTES,
            "concurrency_group": "local_agents",
            "approval_required": True,
            "isolation": "host_process_not_sandboxed",
        })
    return capabilities


def validate_plan(request, capabilities):
    """Validate a bounded DAG and its allowlisted scalar data bindings."""
    if not isinstance(request, dict) or set(request) - {"steps", "max_parallel"}:
        raise ExecutionerError("plan must contain only steps and max_parallel")
    steps = request.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_TASK_STEPS:
        raise ExecutionerError(f"steps must be a list of 1 to {MAX_TASK_STEPS} items")
    parallel = request.get("max_parallel", 2)
    if isinstance(parallel, bool) or not isinstance(parallel, int) or not 1 <= parallel <= MAX_TASK_PARALLEL:
        raise ExecutionerError(f"max_parallel must be an integer from 1 to {MAX_TASK_PARALLEL}")

    cap_map = {item["id"]: item for item in capabilities}
    normalized = []
    ids = set()
    for raw in steps:
        if not isinstance(raw, dict) or set(raw) - {
                "id", "capability_id", "input", "depends_on", "input_bindings"}:
            raise ExecutionerError(
                "each step must contain only id, capability_id, input, depends_on, and input_bindings")
        step_id = raw.get("id")
        capability_id = raw.get("capability_id")
        if not isinstance(step_id, str) or not STEP_ID_RE.fullmatch(step_id) or step_id in ids:
            raise ExecutionerError("step ids must be unique and match [A-Za-z0-9_-]{1,32}")
        if not isinstance(capability_id, str) or capability_id not in cap_map:
            raise ExecutionerError("unknown or disabled capability")
        args = raw.get("input", {})
        if not isinstance(args, dict):
            raise ExecutionerError("step input must be a JSON object")
        raw_bindings = raw.get("input_bindings", [])
        if not isinstance(raw_bindings, list) or len(raw_bindings) > MAX_INPUT_BINDINGS:
            raise ExecutionerError(f"input_bindings must be a list of at most {MAX_INPUT_BINDINGS} scalar references")
        bindings = []
        targets = set()
        for binding in raw_bindings:
            if not isinstance(binding, dict) or set(binding) != {"target", "source_step", "source_field"}:
                raise ExecutionerError("each input binding must contain target, source_step, and source_field")
            target = binding.get("target")
            source_step = binding.get("source_step")
            source_field = binding.get("source_field")
            if (not isinstance(target, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", target)
                    or not isinstance(source_field, str)
                    or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", source_field)
                    or not isinstance(source_step, str) or not STEP_ID_RE.fullmatch(source_step)):
                raise ExecutionerError("input binding targets and source fields must be named scalar fields")
            if target in targets or source_step == step_id:
                raise ExecutionerError("input bindings must be unique and may not reference their own step")
            targets.add(target)
            bindings.append({"target": target, "source_step": source_step,
                             "source_field": source_field})

        if capability_id.startswith("agent.quick."):
            if args or bindings:
                raise ExecutionerError("quick agent capabilities accept no caller-supplied inputs or bindings")
            normalized_input = {}
        elif capability_id == "project.search":
            if set(args) - {"query", "max_results"}:
                raise ExecutionerError("project.search accepts only query and max_results")
            query = args.get("query")
            query_is_bound = "query" in targets
            if query_is_bound and "query" in args:
                raise ExecutionerError("project.search query must be either literal or bound, not both")
            if query is None and not query_is_bound:
                raise ExecutionerError("project.search requires a literal query or an input binding for query")
            if query is not None and (not isinstance(query, str)
                                      or not 2 <= len(query.strip()) <= MAX_SEARCH_QUERY_CHARS):
                raise ExecutionerError("project.search query must contain 2 to 120 characters")
            if any(binding["target"] not in cap_map[capability_id].get("bindable_inputs", [])
                   for binding in bindings):
                raise ExecutionerError("project.search input binding targets are not allowlisted")
            max_results = args.get("max_results", 5)
            if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= MAX_SEARCH_RESULTS:
                raise ExecutionerError("project.search max_results must be from 1 to 5")
            normalized_input = {"max_results": max_results}
            if query is not None:
                normalized_input["query"] = query.strip()
        elif capability_id == "online.web_search":
            if bindings:
                raise ExecutionerError("online.web_search query must be a literal in the reviewed plan")
            if set(args) - {"query", "max_results", "allowed_domains"}:
                raise ExecutionerError("online.web_search accepts only query, max_results, and allowed_domains")
            query = args.get("query")
            if not isinstance(query, str) or not 2 <= len(query.strip()) <= 300:
                raise ExecutionerError("online search query must contain 2 to 300 characters")
            max_results = args.get("max_results", 3)
            if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 3:
                raise ExecutionerError("online search max_results must be from 1 to 3")
            domains = args.get("allowed_domains", [])
            if not isinstance(domains, list) or len(domains) > 5:
                raise ExecutionerError("allowed_domains must be a list of at most 5 domain names")
            clean_domains = []
            for domain in domains:
                if (not isinstance(domain, str) or len(domain) > 253
                        or not re.fullmatch(r"(?i)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
                                            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", domain)):
                    raise ExecutionerError("allowed_domains entries must be hostnames without schemes or paths")
                clean_domains.append(domain.lower())
            if len(set(clean_domains)) != len(clean_domains):
                raise ExecutionerError("allowed_domains must not contain duplicates")
            normalized_input = {"query": query.strip(), "max_results": max_results,
                                "allowed_domains": clean_domains}
        else:
            if bindings:
                raise ExecutionerError("this capability does not accept input bindings")
            raise ExecutionerError("capability has no supported typed input validator")
        deps = raw.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(dep, str) for dep in deps):
            raise ExecutionerError("depends_on must be a list of step ids")
        if len(set(deps)) != len(deps) or step_id in deps:
            raise ExecutionerError("dependencies must be unique and may not include the step itself")
        ids.add(step_id)
        normalized.append({"id": step_id, "capability_id": capability_id,
                           "input": normalized_input, "depends_on": list(deps),
                           "input_bindings": bindings})

    by_step_id = {step["id"]: step for step in normalized}
    for step in normalized:
        if any(dep not in by_step_id for dep in step["depends_on"]):
            raise ExecutionerError("every dependency must reference a step in this plan")
        for binding in step["input_bindings"]:
            source_step = by_step_id.get(binding["source_step"])
            if source_step is None:
                raise ExecutionerError("every input binding must reference a step in this plan")
            if binding["source_step"] not in step["depends_on"]:
                raise ExecutionerError("every input binding source must be an explicit dependency")
            source_capability = cap_map[source_step["capability_id"]]
            output_field = source_capability.get("output_schema", {}).get("properties", {}).get(
                binding["source_field"], {})
            if (binding["source_field"] not in source_capability.get("referenceable_outputs", [])
                    or output_field.get("type") != "string"):
                raise ExecutionerError("input binding source field is not an allowlisted string output")
            target_capability = cap_map[step["capability_id"]]
            if binding["target"] not in target_capability.get("bindable_inputs", []):
                raise ExecutionerError("input binding target is not allowlisted for this capability")
    # Kahn's algorithm ensures cycles are rejected before anything is persisted.
    indegree = {step_id: len(step["depends_on"]) for step_id, step in by_step_id.items()}
    dependents = {step_id: [] for step_id in by_step_id}
    for step_id, step in by_step_id.items():
        for dep in step["depends_on"]:
            dependents[dep].append(step_id)
    ready = [step_id for step_id, degree in indegree.items() if degree == 0]
    seen = 0
    while ready:
        current = ready.pop()
        seen += 1
        for dependent in dependents[current]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if seen != len(normalized):
        raise ExecutionerError("plan dependencies contain a cycle")
    return {"max_parallel": parallel, "steps": normalized}


def search_project(root, query, max_results=5):
    """Rank matching project-owned text files and return bounded line snippets."""
    if not isinstance(query, str) or len(query.strip()) > MAX_SEARCH_QUERY_CHARS:
        raise ExecutionerError("query must contain no more than 120 characters")
    terms = list(dict.fromkeys(re.findall(r"[A-Za-z0-9_]{2,}", query.casefold())))
    if not terms:
        raise ExecutionerError("query must include at least one word of two or more characters")
    root = Path(root).resolve()
    matches = []
    scanned = 0
    total_bytes = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS and not name.startswith("."))
        current_path = Path(current)
        for name in sorted(files):
            if scanned >= MAX_SEARCH_FILES or total_bytes >= MAX_SEARCH_TOTAL_BYTES:
                break
            path = current_path / name
            if path.is_symlink() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            lowered = path.name.casefold()
            if any(token in lowered for token in SENSITIVE_NAMES):
                continue
            try:
                size = path.stat().st_size
                if size > MAX_SEARCH_FILE_BYTES or total_bytes + size > MAX_SEARCH_TOTAL_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            scanned += 1
            total_bytes += size
            folded = text.casefold()
            score = sum(folded.count(term) for term in terms)
            rel = path.relative_to(root).as_posix()
            path_text = rel.casefold()
            score += 3 * sum(term in path_text for term in terms)
            if score <= 0:
                continue
            lines = text.splitlines()
            line_hits = []
            for index, line in enumerate(lines):
                folded_line = line.casefold()
                hits = sum(folded_line.count(term) for term in terms)
                if hits:
                    line_hits.append((hits, index))
            if not line_hits:
                continue
            line_hits.sort(key=lambda item: (-item[0], item[1]))
            selected = sorted({index for _, index in line_hits[:3]})
            snippet = _redact_sensitive_text("\n".join(
                f"{index + 1}: {lines[index].strip()}" for index in selected))
            matches.append({"path": rel, "score": score, "snippet": _tail_text(snippet, 700)})
        if scanned >= MAX_SEARCH_FILES or total_bytes >= MAX_SEARCH_TOTAL_BYTES:
            break
    matches.sort(key=lambda item: (-item["score"], item["path"]))
    return {"query": query, "files_scanned": scanned, "results": matches[:max_results],
            "top_result_path": matches[0]["path"] if matches and len(matches[0]["path"]) <= MAX_SEARCH_QUERY_CHARS else ""}


class TaskStore:
    """SQLite task-state store with append-only metadata-only audit events."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.path.parent.chmod(0o700)
        except OSError:
            pass
        self._lock = threading.RLock()
        self._initialize()
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def _connect(self):
        con = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=10000")
        return con

    @contextmanager
    def _connection(self):
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def _transaction(self):
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise

    def _initialize(self):
        with self._connection() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    plan_hash TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approval_state TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );
                CREATE TABLE IF NOT EXISTS steps (
                    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
                    step_id TEXT NOT NULL,
                    capability_id TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output_tail TEXT NOT NULL DEFAULT '',
                    resolved_input_json TEXT NOT NULL DEFAULT '',
                    exit_code INTEGER,
                    started_at REAL,
                    finished_at REAL,
                    PRIMARY KEY(task_id, step_id)
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    at REAL NOT NULL,
                    event TEXT NOT NULL,
                    step_id TEXT
                );
                CREATE TABLE IF NOT EXISTS planner_requests (
                    idempotency_key TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    task_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_events_task_idx ON audit_events(task_id, seq);
            """)
            step_columns = {row["name"] for row in con.execute("PRAGMA table_info(steps)")}
            if "resolved_input_json" not in step_columns:
                con.execute("ALTER TABLE steps ADD COLUMN resolved_input_json TEXT NOT NULL DEFAULT ''")
        with self._lock:
            with self._connection() as con:
                active = con.execute("SELECT task_id FROM tasks WHERE status IN ('queued','running')").fetchall()
                for row in active:
                    task_id = row["task_id"]
                    con.execute("UPDATE tasks SET status='interrupted', updated_at=?, finished_at=? WHERE task_id=?",
                                (_now(), _now(), task_id))
                    con.execute("UPDATE steps SET status='interrupted', finished_at=? WHERE task_id=? AND status IN ('pending','running')",
                                (_now(), task_id))
                    self._event(con, task_id, "recovered_interrupted")

    @staticmethod
    def _event(con, task_id, event, step_id=None):
        con.execute("INSERT INTO audit_events(task_id, at, event, step_id) VALUES(?,?,?,?)",
                    (task_id, _now(), event, step_id))

    def create(self, plan, idempotency_key, planner_reserved=False):
        plan_json = _compact_json(plan)
        plan_hash = hashlib.sha256(plan_json.encode("utf-8")).hexdigest()
        with self._lock, self._transaction() as con:
            existing = con.execute("SELECT task_id, plan_hash FROM tasks WHERE idempotency_key=?",
                                   (idempotency_key,)).fetchone()
            if existing:
                if existing["plan_hash"] != plan_hash:
                    raise IdempotencyConflict("Idempotency-Key was already used for a different plan")
                return existing["task_id"], False
            reservation = con.execute("SELECT status FROM planner_requests WHERE idempotency_key=?",
                                      (idempotency_key,)).fetchone()
            if reservation and reservation["status"] == "pending" and not planner_reserved:
                raise IdempotencyConflict("Idempotency-Key is reserved by an in-progress planner request")
            count = con.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
            while count >= MAX_TASKS_RETAINED:
                old = con.execute("SELECT task_id FROM tasks WHERE status IN "
                                  "('succeeded','failed','partial','cancelled','expired','interrupted') "
                                  "ORDER BY updated_at LIMIT 1").fetchone()
                if not old:
                    raise TaskCapacityError("task history is full; wait for a task to finish")
                con.execute("DELETE FROM audit_events WHERE task_id=?", (old["task_id"],))
                con.execute("DELETE FROM tasks WHERE task_id=?", (old["task_id"],))
                count -= 1
            task_id = secrets.token_hex(6)
            now = _now()
            con.execute("INSERT INTO tasks(task_id,idempotency_key,plan_hash,plan_json,status,approval_state,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (task_id, idempotency_key, plan_hash, plan_json, "awaiting_approval", "pending", now, now))
            for step in plan["steps"]:
                con.execute("INSERT INTO steps(task_id,step_id,capability_id,depends_on_json,status) VALUES(?,?,?,?,?)",
                            (task_id, step["id"], step["capability_id"],
                             _compact_json(step["depends_on"]), "pending"))
            self._event(con, task_id, "plan_created")
            return task_id, True

    def reserve_planner_request(self, idempotency_key, request_hash):
        if not isinstance(idempotency_key, str) or not IDEMPOTENCY_RE.fullmatch(idempotency_key):
            raise ExecutionerError("a valid Idempotency-Key header is required")
        with self._lock, self._transaction() as con:
            row = con.execute("SELECT request_hash,status,task_id FROM planner_requests WHERE idempotency_key=?",
                              (idempotency_key,)).fetchone()
            if row:
                if row["request_hash"] != request_hash:
                    raise IdempotencyConflict("Idempotency-Key was already used for a different draft request")
                if row["status"] == "completed" and row["task_id"]:
                    return "completed", row["task_id"]
                raise IdempotencyConflict("This draft request is already in progress or failed; use a new key to retry")
            if con.execute("SELECT 1 FROM tasks WHERE idempotency_key=?", (idempotency_key,)).fetchone():
                raise IdempotencyConflict("Idempotency-Key was already used for a task")
            count = con.execute("SELECT COUNT(*) AS n FROM planner_requests").fetchone()["n"]
            while count >= MAX_TASKS_RETAINED:
                old = con.execute("SELECT idempotency_key FROM planner_requests WHERE status!='pending' "
                                  "ORDER BY created_at LIMIT 1").fetchone()
                if not old:
                    raise TaskCapacityError("planner request history is full")
                con.execute("DELETE FROM planner_requests WHERE idempotency_key=?", (old["idempotency_key"],))
                count -= 1
            now = _now()
            con.execute("INSERT INTO planner_requests(idempotency_key,request_hash,status,created_at,updated_at) "
                        "VALUES(?,?,?,?,?)", (idempotency_key, request_hash, "pending", now, now))
            return "reserved", None

    def finish_planner_request(self, idempotency_key, status, task_id=None):
        with self._lock, self._transaction() as con:
            con.execute("UPDATE planner_requests SET status=?,task_id=?,updated_at=? WHERE idempotency_key=?",
                        (status, task_id, _now(), idempotency_key))

    def get_row(self, task_id):
        with self._lock, self._connection() as con:
            task = con.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if not task:
                return None
            steps = con.execute("SELECT * FROM steps WHERE task_id=? ORDER BY rowid", (task_id,)).fetchall()
            events = con.execute("SELECT at,event,step_id FROM audit_events WHERE task_id=? ORDER BY seq DESC LIMIT 50",
                                 (task_id,)).fetchall()
            return dict(task), [dict(s) for s in steps], [dict(e) for e in reversed(events)]

    def list_rows(self):
        with self._lock, self._connection() as con:
            tasks = con.execute("SELECT task_id,status,approval_state,created_at,updated_at,started_at,finished_at,plan_json "
                                "FROM tasks ORDER BY created_at DESC LIMIT ?", (MAX_TASKS_RETAINED,)).fetchall()
            result = []
            for task in tasks:
                steps = con.execute("SELECT step_id,capability_id,status,exit_code,started_at,finished_at FROM steps "
                                    "WHERE task_id=? ORDER BY rowid", (task["task_id"],)).fetchall()
                plan = json.loads(task["plan_json"])
                result.append({"id": task["task_id"], "status": task["status"],
                               "approval_state": task["approval_state"], "created_at": task["created_at"],
                               "updated_at": task["updated_at"], "started_at": task["started_at"],
                               "finished_at": task["finished_at"], "step_count": len(plan["steps"]),
                               "steps": [dict(s) for s in steps]})
            return result

    def transition_task(self, task_id, expected, status=None, approval_state=None, event=None):
        with self._lock, self._transaction() as con:
            row = con.execute("SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if not row:
                return None
            if row["status"] not in expected:
                return row["status"]
            now = _now()
            fields = ["updated_at=?"]
            values = [now]
            if status is not None:
                fields.append("status=?")
                values.append(status)
            if approval_state is not None:
                fields.append("approval_state=?")
                values.append(approval_state)
            if status in TERMINAL_TASK_STATES:
                fields.append("finished_at=?")
                values.append(now)
            if status == "running":
                fields.append("started_at=?")
                values.append(now)
            values.append(task_id)
            con.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE task_id=?", values)
            if event:
                self._event(con, task_id, event)
            return status or row["status"]

    def set_step(self, task_id, step_id, status, output="", exit_code=None, resolved_input=None):
        output = _tail_text(output, MAX_STEP_OUTPUT_BYTES)
        resolved_input_json = _compact_json(resolved_input) if isinstance(resolved_input, dict) else ""
        now = _now()
        with self._lock, self._transaction() as con:
            row = con.execute("SELECT status FROM steps WHERE task_id=? AND step_id=?",
                              (task_id, step_id)).fetchone()
            if not row:
                return
            started = now if status == "running" else None
            finished = now if status in {"succeeded", "failed", "cancelled", "skipped", "expired", "interrupted"} else None
            if status == "running":
                if resolved_input_json:
                    con.execute("UPDATE steps SET status=?, started_at=?, resolved_input_json=? "
                                "WHERE task_id=? AND step_id=?",
                                (status, started, resolved_input_json, task_id, step_id))
                else:
                    con.execute("UPDATE steps SET status=?, started_at=? WHERE task_id=? AND step_id=?",
                                (status, started, task_id, step_id))
            else:
                con.execute("UPDATE steps SET status=?, output_tail=?, exit_code=?, finished_at=? WHERE task_id=? AND step_id=?",
                            (status, output, exit_code, finished, task_id, step_id))
            self._event(con, task_id, "step_" + status, step_id)
            con.execute("UPDATE tasks SET updated_at=? WHERE task_id=?", (now, task_id))

    def plan(self, task_id):
        with self._lock, self._connection() as con:
            row = con.execute("SELECT plan_json FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            return json.loads(row["plan_json"]) if row else None

    def event_for_task(self, task_id, event):
        if not TASK_ID_RE.fullmatch(task_id or ""):
            return
        with self._lock, self._transaction() as con:
            if con.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone():
                self._event(con, task_id, event)

    def set_running_steps(self, task_id, status, output="", exit_code=None):
        with self._lock, self._connection() as con:
            rows = con.execute("SELECT step_id FROM steps WHERE task_id=? AND status IN ('pending','running')",
                               (task_id,)).fetchall()
        for row in rows:
            self.set_step(task_id, row["step_id"], status, output, exit_code)


class Executioner:
    """Persistent plan manager and bounded concurrent DAG executor."""

    def __init__(self, database_path, root, registry, process_slots=None,
                 online_search_handler=None, planner_handler=None):
        self.root = Path(root).resolve()
        self.registry = list(registry)
        self.online_search_handler = online_search_handler
        self.planner_handler = planner_handler
        self.capabilities = capability_catalog(self.registry, online_search=callable(online_search_handler))
        self.capability_map = {item["id"]: item for item in self.capabilities}
        self.entries = {f"agent.quick.{item['id']}": item for item in self.registry
                        if item.get("kind") == "local" and item.get("access", "runnable") == "runnable"}
        self.process_slots = process_slots or threading.BoundedSemaphore(3)
        self.store = TaskStore(database_path)
        self._lock = threading.RLock()
        self._active = {}
        self._workers = {}
        self._shutting_down = False

    def catalog(self):
        return [dict(item) for item in self.capabilities]

    def create_task(self, request, idempotency_key):
        if not isinstance(idempotency_key, str) or not IDEMPOTENCY_RE.fullmatch(idempotency_key):
            raise ExecutionerError("a valid Idempotency-Key header is required")
        plan = validate_plan(request, self.capabilities)
        task_id, created = self.store.create(plan, idempotency_key)
        return self.get_task(task_id), created

    def create_drafted_task(self, goal, max_parallel, idempotency_key):
        if self.planner_handler is None:
            raise ExecutionerError("external model planning is not configured")
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 2000:
            raise ExecutionerError("goal must contain 1 to 2000 characters")
        if isinstance(max_parallel, bool) or not isinstance(max_parallel, int) \
                or not 1 <= max_parallel <= MAX_TASK_PARALLEL:
            raise ExecutionerError(f"max_parallel must be an integer from 1 to {MAX_TASK_PARALLEL}")
        goal = goal.strip()
        request_hash = hashlib.sha256(_compact_json({"goal": goal,
                                                      "max_parallel": max_parallel}).encode("utf-8")).hexdigest()
        state, existing_task_id = self.store.reserve_planner_request(idempotency_key, request_hash)
        if state == "completed":
            task = self.get_task(existing_task_id)
            if task:
                return task, False
            raise IdempotencyConflict("the task for this draft request is no longer available")
        try:
            proposed = self.planner_handler(goal, self.catalog(), max_parallel)
            if not isinstance(proposed, dict):
                raise PlannerProviderError("planner returned a non-object plan")
            proposed = dict(proposed)
            proposed_parallel = proposed.get("max_parallel", max_parallel)
            if isinstance(proposed_parallel, bool) or not isinstance(proposed_parallel, int) \
                    or not 1 <= proposed_parallel <= MAX_TASK_PARALLEL:
                raise PlannerProviderError("planner returned an invalid parallelism value")
            proposed["max_parallel"] = min(proposed_parallel, max_parallel)
            plan = validate_plan(proposed, self.capabilities)
            task_id, created = self.store.create(plan, idempotency_key, planner_reserved=True)
            self.store.finish_planner_request(idempotency_key, "completed", task_id)
            return self.get_task(task_id), created
        except Exception as exc:
            self.store.finish_planner_request(idempotency_key, "failed")
            if isinstance(exc, (ExecutionerError, PlannerProviderError)):
                raise
            raise PlannerProviderError("external planning request failed") from None

    def approve_task(self, task_id):
        if not TASK_ID_RE.fullmatch(task_id or ""):
            return None
        with self._lock:
            if self._shutting_down:
                raise TaskCapacityError("Executioner is shutting down; approve the plan after restart")
            row = self.store.get_row(task_id)
            if not row:
                return None
            status = row[0]["status"]
            if status != "awaiting_approval":
                return self.get_task(task_id)
            if len(self._active) >= 1:
                raise TaskCapacityError("one Executioner plan is already active")
            state = self.store.transition_task(task_id, {"awaiting_approval"},
                                               status="queued", approval_state="approved",
                                               event="plan_approved")
            if state != "queued":
                return self.get_task(task_id)
            cancel_event = threading.Event()
            self._active[task_id] = cancel_event
            worker = threading.Thread(target=self._execute_task, args=(task_id, cancel_event),
                                      name=f"executioner-{task_id}", daemon=True)
            self._workers[task_id] = worker
            worker.start()
        return self.get_task(task_id)

    def shutdown(self, timeout=50.0):
        """Cancel owned work during service shutdown; never resume it automatically."""
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 0:
            raise ValueError("shutdown timeout must be a non-negative number")
        with self._lock:
            self._shutting_down = True
            active = list(self._active.items())
            workers = list(self._workers.values())
            for task_id, cancel_event in active:
                cancel_event.set()
                self.store.event_for_task(task_id, "server_shutdown_requested")
        deadline = time.monotonic() + timeout
        for worker in workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        with self._lock:
            return sorted(task_id for task_id, worker in self._workers.items() if worker.is_alive())

    def cancel_task(self, task_id):
        if not TASK_ID_RE.fullmatch(task_id or ""):
            return None
        with self._lock:
            row = self.store.get_row(task_id)
            if not row:
                return None
            status = row[0]["status"]
            if status in TERMINAL_TASK_STATES:
                return self.get_task(task_id)
            if status == "awaiting_approval":
                self.store.transition_task(task_id, {"awaiting_approval"}, status="cancelled",
                                           approval_state="cancelled", event="plan_cancelled")
                self.store.set_running_steps(task_id, "cancelled")
                return self.get_task(task_id)
            event = self._active.get(task_id)
            if event:
                event.set()
            self.store.event_for_task(task_id, "cancel_requested")
        return self.get_task(task_id)

    def get_task(self, task_id):
        if not TASK_ID_RE.fullmatch(task_id or ""):
            return None
        data = self.store.get_row(task_id)
        if not data:
            return None
        task, steps, events = data
        plan = json.loads(task["plan_json"])
        plan_steps = {item["id"]: item for item in plan["steps"]}
        return {
            "id": task["task_id"], "status": task["status"],
            "approval_state": task["approval_state"], "created_at": task["created_at"],
            "updated_at": task["updated_at"], "started_at": task["started_at"],
            "finished_at": task["finished_at"], "max_parallel": plan["max_parallel"],
            "steps": [{"id": s["step_id"], "capability_id": s["capability_id"],
                       "input": plan_steps[s["step_id"]]["input"],
                       "input_bindings": plan_steps[s["step_id"]].get("input_bindings", []),
                       "resolved_input": json.loads(s["resolved_input_json"])
                       if s["resolved_input_json"] else None,
                       "depends_on": json.loads(s["depends_on_json"]), "status": s["status"],
                       "output_tail": s["output_tail"], "exit_code": s["exit_code"],
                       "started_at": s["started_at"], "finished_at": s["finished_at"]}
                      for s in steps],
            "events": [{"at": e["at"], "event": e["event"], "step_id": e["step_id"]}
                       for e in events],
        }

    def list_tasks(self):
        return self.store.list_rows()

    def _resolve_step_input(self, step, structured_outputs):
        resolved = dict(step["input"])
        for binding in step.get("input_bindings", []):
            source_output = structured_outputs.get(binding["source_step"])
            if not isinstance(source_output, dict):
                raise ExecutionerError("referenced step did not produce a structured result")
            value = source_output.get(binding["source_field"])
            if not isinstance(value, str):
                raise ExecutionerError("referenced output is not a string")
            if binding["target"] in resolved:
                raise ExecutionerError("a bound input may not overwrite a literal input")
            resolved[binding["target"]] = value
        if step["capability_id"] == "project.search":
            query = resolved.get("query")
            if not isinstance(query, str) or not 2 <= len(query.strip()) <= MAX_SEARCH_QUERY_CHARS:
                raise ExecutionerError("resolved project.search query must contain 2 to 120 characters")
            resolved["query"] = query.strip()
        return resolved

    def _run_capability(self, task_id, step, cancel_event, deadline, resolved_input=None):
        if cancel_event.is_set():
            return {"status": "cancelled", "output": "", "exit_code": None}
        capability_id = step["capability_id"]
        effective_input = resolved_input if resolved_input is not None else step["input"]
        if capability_id == "project.search":
            result = search_project(self.root, effective_input["query"], effective_input["max_results"])
            return {"status": "succeeded", "output": _compact_json(result), "exit_code": 0,
                    "structured_output": result}
        if capability_id == "online.web_search":
            if self.online_search_handler is None:
                return {"status": "failed", "output": "Online search is not configured", "exit_code": -1}
            try:
                result = self.online_search_handler(effective_input, cancel_event, deadline)
                if cancel_event.is_set():
                    return {"status": "cancelled", "output": "", "exit_code": None}
                return {"status": "succeeded", "output": _compact_json(result), "exit_code": 0,
                        "structured_output": result if isinstance(result, dict) else None}
            except Exception as exc:
                return {"status": "failed", "output": f"Online search failed: {type(exc).__name__}",
                        "exit_code": -1}
        entry = self.entries.get(capability_id)
        if not entry:
            return {"status": "failed", "output": "Capability unavailable", "exit_code": -1}
        args = list(entry.get("quick", []))
        path = (self.root / entry["path"]).resolve()
        if self.root not in path.parents or not path.is_file():
            return {"status": "failed", "output": "Registered agent path unavailable", "exit_code": -1}
        timeout = min(MAX_AGENT_SECONDS, max(0.1, deadline - time.monotonic()))
        acquired = False
        while not acquired and not cancel_event.is_set() and time.monotonic() < deadline:
            acquired = self.process_slots.acquire(timeout=0.2)
        if not acquired:
            return {"status": "cancelled" if cancel_event.is_set() else "expired",
                    "output": "", "exit_code": None}
        proc = None
        sandbox = None
        output = bytearray()
        reader = None
        timed_out = False
        output_limited = False
        try:
            sandbox = AgentSandbox(self.root, self.root / entry["path"], args,
                                   f"task-{task_id}-{step['id']}")
            proc = sandbox.start()

            def drain():
                try:
                    while True:
                        chunk = proc.stdout.read(2048)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > MAX_STEP_OUTPUT_BYTES:
                            del output[:-MAX_STEP_OUTPUT_BYTES]
                except OSError:
                    pass

            reader = threading.Thread(target=drain, name=f"task-output-{task_id}-{step['id']}", daemon=True)
            reader.start()
            step_deadline = min(deadline, time.monotonic() + timeout)
            while proc.poll() is None:
                if cancel_event.is_set():
                    _terminate_process(proc)
                    break
                try:
                    sandbox.assert_output_within_limits()
                except SandboxOutputLimit:
                    output_limited = True
                    _terminate_process(proc)
                    break
                if time.monotonic() >= step_deadline:
                    timed_out = True
                    _terminate_process(proc)
                    break
                time.sleep(0.1)
            code = proc.poll()
            if code is None:
                code = -1
            reader.join(timeout=2)
            text = bytes(output).decode("utf-8", errors="replace")
            if output_limited:
                return {"status": "failed", "output": _tail_text(
                    "OUTPUT LIMIT: per-run artifact budget exceeded\n" + text, MAX_STEP_OUTPUT_BYTES),
                    "exit_code": code}
            try:
                artifact_path = sandbox.persist_outputs()
            except SandboxError as exc:
                return {"status": "failed", "output": _tail_text(
                    f"Artifact persistence failed: {type(exc).__name__}: {exc}\n" + text,
                    MAX_STEP_OUTPUT_BYTES), "exit_code": code}
            if artifact_path:
                text = _tail_text(text + f"\nArtifacts saved: {artifact_path}\n", MAX_STEP_OUTPUT_BYTES)
            if timed_out:
                return {"status": "expired", "output": "TIMEOUT after bounded task budget\n" + text,
                        "exit_code": code}
            if cancel_event.is_set():
                return {"status": "cancelled", "output": text, "exit_code": code}
            return {"status": "succeeded" if code == 0 else "failed",
                    "output": text, "exit_code": code}
        except Exception as exc:
            if proc is not None and proc.poll() is None:
                _terminate_process(proc)
            if reader is not None:
                reader.join(timeout=2)
            return {"status": "failed", "output": f"Agent failed to start safely: {type(exc).__name__}: {exc}",
                    "exit_code": -1}
        finally:
            if sandbox is not None:
                sandbox.close()
            self.process_slots.release()

    def _execute_task(self, task_id, cancel_event):
        plan = self.store.plan(task_id)
        if not plan:
            self.store.transition_task(task_id, {"queued"}, status="failed", event="task_plan_missing")
            with self._lock:
                self._active.pop(task_id, None)
            return
        self.store.transition_task(task_id, {"queued"}, status="running", event="task_started")
        deadline = time.monotonic() + MAX_TASK_SECONDS
        steps = {step["id"]: step for step in plan["steps"]}
        states = {step_id: "pending" for step_id in steps}
        structured_outputs = {}
        futures = {}
        saw_expiry = False
        try:
            with ThreadPoolExecutor(max_workers=plan["max_parallel"],
                                    thread_name_prefix=f"executioner-step-{task_id}") as pool:
                while True:
                    if time.monotonic() >= deadline:
                        saw_expiry = True
                        cancel_event.set()
                    for step_id, step in steps.items():
                        if states[step_id] != "pending":
                            continue
                        dependency_states = [states[dep] for dep in step["depends_on"]]
                        if any(value in {"failed", "skipped", "cancelled", "expired"} for value in dependency_states):
                            states[step_id] = "skipped"
                            self.store.set_step(task_id, step_id, "skipped", "Dependency did not succeed")
                        elif cancel_event.is_set():
                            states[step_id] = "cancelled"
                            self.store.set_step(task_id, step_id, "cancelled")
                        elif all(value == "succeeded" for value in dependency_states) and len(futures) < plan["max_parallel"]:
                            try:
                                resolved_input = self._resolve_step_input(step, structured_outputs)
                            except ExecutionerError as exc:
                                states[step_id] = "failed"
                                self.store.set_step(task_id, step_id, "failed",
                                                    f"Input binding failed: {exc}", -1)
                                continue
                            states[step_id] = "running"
                            self.store.set_step(task_id, step_id, "running",
                                                resolved_input=resolved_input)
                            future = pool.submit(self._run_capability, task_id, step, cancel_event,
                                                 deadline, resolved_input)
                            futures[future] = step_id
                    if not futures and all(state in {"succeeded", "failed", "skipped", "cancelled", "expired"}
                                           for state in states.values()):
                        break
                    if not futures:
                        # A valid DAG always has a ready step; this guards unexpected store/runtime faults.
                        for step_id, state in list(states.items()):
                            if state == "pending":
                                states[step_id] = "failed"
                                self.store.set_step(task_id, step_id, "failed", "No runnable dependency state")
                        break
                    done, _ = wait(tuple(futures), timeout=0.2, return_when=FIRST_COMPLETED)
                    for future in done:
                        step_id = futures.pop(future)
                        try:
                            result = future.result()
                        except Exception as exc:
                            result = {"status": "failed", "output": f"Step failed: {type(exc).__name__}",
                                      "exit_code": -1}
                        state = result.get("status", "failed")
                        if state not in {"succeeded", "failed", "cancelled", "expired"}:
                            state = "failed"
                        if state == "expired":
                            saw_expiry = True
                            cancel_event.set()
                        states[step_id] = state
                        structured_output = result.get("structured_output")
                        if state == "succeeded" and isinstance(structured_output, dict):
                            structured_outputs[step_id] = structured_output
                        self.store.set_step(task_id, step_id, state,
                                            result.get("output", ""), result.get("exit_code"))
            if self._shutting_down:
                for step_id, state in states.items():
                    if state == "cancelled":
                        states[step_id] = "interrupted"
                        self.store.set_step(task_id, step_id, "interrupted",
                                            "Interrupted by graceful server shutdown")
                final = "interrupted"
            elif saw_expiry:
                final = "expired"
            elif cancel_event.is_set():
                final = "cancelled"
            elif all(state == "succeeded" for state in states.values()):
                final = "succeeded"
            elif any(state == "succeeded" for state in states.values()):
                final = "partial"
            else:
                final = "failed"
            self.store.transition_task(task_id, {"running", "queued"}, status=final,
                                       event="task_" + final)
        except Exception as exc:
            self.store.set_running_steps(task_id, "failed", f"Task failed: {type(exc).__name__}", -1)
            self.store.transition_task(task_id, {"queued", "running"}, status="failed",
                                       event="task_failed")
        finally:
            with self._lock:
                self._active.pop(task_id, None)
                self._workers.pop(task_id, None)
