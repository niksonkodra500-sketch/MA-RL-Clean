#!/usr/bin/env python3
"""Offline-only regression tests for opt-in OpenRouter planning and search.

The provider is a loopback mock. This test never contacts OpenRouter or the public
Internet. Run from the repo root: python3 tools/executioner_online_regression.py
"""

import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent_server
from executioner import Executioner, ExecutionerError, IdempotencyConflict


class RequireFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise RequireFailure(message)


class MockProvider:
    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()

        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                with owner.lock:
                    owner.requests.append({"body": body, "authorization": self.headers.get("Authorization")})
                if body.get("tools"):
                    if "oversized-output" in body.get("input", ""):
                        annotations = [{"type": "url_citation", "title": f"Long source {i}",
                                        "url": f"https://example.org/research/{i}/" + "x" * 220}
                                       for i in range(3)]
                        annotations.append({"type": "url_citation", "title": "Oversized link",
                                            "url": "https://example.org/" + "x" * 400})
                        answer = "é" * 3000
                    else:
                        annotations = [{"type": "url_citation", "title": "Example source",
                                        "url": "https://example.org/research"}]
                        answer = "A concise answer based on public sources."
                    result = {"output": [{"type": "message", "content": [{
                        "type": "output_text", "text": answer, "annotations": annotations,
                    }]}]}
                else:
                    user_payload = json.loads(body["messages"][1]["content"])
                    if user_payload["goal"].startswith("bad capability"):
                        plan = {"max_parallel": 1, "steps": [{
                            "id": "s1", "capability_id": "agent.quick.unregistered",
                            "input": {}, "depends_on": [],
                        }]}
                    elif user_payload["goal"].startswith("dataflow"):
                        plan = {"max_parallel": 2, "steps": [
                            {"id": "web", "capability_id": "online.web_search",
                             "input": {"query": "reviewed public source query", "max_results": 1},
                             "depends_on": []},
                            {"id": "local", "capability_id": "project.search",
                             "input": {"max_results": 2}, "depends_on": ["web"],
                             "input_bindings": [{"target": "query", "source_step": "web",
                                                 "source_field": "first_citation_title"}]},
                        ]}
                    else:
                        plan = {"max_parallel": user_payload["max_parallel_limit"], "steps": [{
                            "id": "knowledge", "capability_id": "project.search",
                            "input": {"query": "Executioner", "max_results": 2}, "depends_on": [],
                        }]}
                    result = {"choices": [{"message": {"content": json.dumps(plan)}}]}
                raw = json.dumps(result).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def count(self):
        with self.lock:
            return len(self.requests)

    def last(self):
        with self.lock:
            return self.requests[-1]


def request(url, method="GET", token=None, body=None, key=None):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Idempotency-Key"] = key
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, json.loads(raw.decode("utf-8")) if raw else None


def wait_terminal(executioner, task_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = executioner.get_task(task_id)
        if task["status"] in {"succeeded", "failed", "partial", "cancelled", "expired", "interrupted"}:
            return task
        time.sleep(0.03)
    raise RequireFailure("approved project-search task did not reach a terminal state")


def main():
    passed = []
    provider = MockProvider()
    old_executioner = agent_server.EXECUTIONER
    old_model = os.environ.get("MA_RL_OPENROUTER_PLANNER_MODEL")
    token = "executioner-online-regression-local-token"
    try:
        web_search = agent_server.build_openrouter_web_search_handler(
            "mock-provider-key", "mock/search-model", endpoint=provider.endpoint)
        before = provider.count()
        result = web_search({"query": "current MA-RL research", "max_results": 3,
                             "allowed_domains": ["example.org"]}, threading.Event(),
                            time.monotonic() + 20)
        require(result["answer"].startswith("A concise answer"), "web-search answer was not extracted")
        require(result["citations"] == [{"title": "Example source", "url": "https://example.org/research"}],
                "web-search citations were not preserved")
        call = provider.last()
        tool = call["body"]["tools"][0]
        parameters = tool["parameters"]
        require(tool["type"] == "openrouter:web_search", "wrong OpenRouter search tool was used")
        require(parameters.get("engine") == "exa" and parameters.get("mode") == "instant",
                "search engine/mode was not explicitly bounded")
        require(parameters.get("max_uses") == 1 and parameters.get("max_total_results") == 3
                and parameters.get("max_results") == 3 and parameters.get("max_characters") == 1200,
                "web-search request exceeded the configured usage/result/context limits")
        require(call["body"].get("max_tool_calls") == 1, "overall tool-call budget was not bounded")
        require(parameters.get("allowed_domains") == ["example.org"], "domain filter was not forwarded")
        require(call["authorization"] == "Bearer mock-provider-key", "provider auth header missing")
        passed.append("online search is capped to one tool call, one search, three results, and returns citations")

        oversized = web_search({"query": "oversized-output", "max_results": 3}, threading.Event(),
                               time.monotonic() + 20)
        serialized = json.dumps(oversized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        require(len(serialized) <= agent_server.MAX_STEP_OUTPUT_BYTES,
                "oversized online answer exceeded the shared per-step output byte limit")
        require(all(len(item["url"].encode("utf-8")) <= 300 for item in oversized["citations"])
                and all(item["url"].endswith("x" * 220) for item in oversized["citations"]),
                "online result truncated a citation URL instead of preserving or dropping it")
        passed.append("oversized online results stay within the output-byte cap and preserve complete citation URLs")

        before_cancel = provider.count()
        cancelled = threading.Event()
        cancelled.set()
        try:
            web_search({"query": "cancelled query", "max_results": 1}, cancelled,
                       time.monotonic() + 5)
        except RuntimeError:
            pass
        else:
            raise RequireFailure("cancelled search was sent to provider")
        require(provider.count() == before_cancel, "cancelled search reached the provider")
        passed.append("pre-cancelled online request is not sent")

        planner = agent_server.build_openrouter_planner_handler(
            "mock-provider-key", "mock/planner-model", endpoint=provider.endpoint)
        with tempfile.TemporaryDirectory(prefix="ma-rl-online-plan-test-") as temp:
            root = Path(temp)
            (root / "README.md").write_text("Executioner project notes for local review.\n", encoding="utf-8")
            executioner = Executioner(root / "private" / "tasks.sqlite3", root, [],
                                      planner_handler=planner,
                                      online_search_handler=web_search)
            before_plan = provider.count()
            task, created = executioner.create_drafted_task(
                "Find project executioner notes", 2, "online-plan-regression-key-001")
            require(created and task["status"] == "awaiting_approval",
                    "model-generated plan was not held for approval")
            require(task["steps"][0]["capability_id"] == "project.search"
                    and task["steps"][0]["input"]["query"] == "Executioner",
                    "exact validated plan input was not returned for review")
            plan_call = provider.last()
            planner_payload = json.loads(plan_call["body"]["messages"][1]["content"])
            require(planner_payload["goal"] == "Find project executioner notes",
                    "user goal was not passed explicitly to planner")
            require("allowed_capabilities" in planner_payload
                    and "agent.quick.unregistered" not in
                    {item["id"] for item in planner_payload["allowed_capabilities"]},
                    "planner was not constrained to the public capability catalog")
            catalog = {item["id"]: item for item in planner_payload["allowed_capabilities"]}
            require("top_result_path" in catalog["project.search"].get("referenceable_outputs", [])
                    and "query" in catalog["project.search"].get("bindable_inputs", [])
                    and "first_citation_title" in catalog["online.web_search"].get("referenceable_outputs", []),
                    "planner did not receive the typed binding input/output schemas")
            require("input_bindings" in plan_call["body"]["messages"][0]["content"]
                    and "online.web_search queries must be literal" in
                    plan_call["body"]["messages"][0]["content"],
                    "planner prompt omitted the constrained binding and external-query rules")
            require("README.md" not in plan_call["body"]["messages"][1]["content"],
                    "project snippets were unexpectedly sent to the planner")
            repeated, repeated_created = executioner.create_drafted_task(
                "Find project executioner notes", 2, "online-plan-regression-key-001")
            require(not repeated_created and repeated["id"] == task["id"]
                    and provider.count() == before_plan + 1,
                    "idempotent draft retry incurred a duplicate provider call")
            try:
                executioner.create_drafted_task("different goal", 2, "online-plan-regression-key-001")
            except IdempotencyConflict:
                pass
            else:
                raise RequireFailure("changed goal reused a draft idempotency key")
            require(provider.count() == before_plan + 1,
                    "idempotency conflict sent a second planner request")
            passed.append("planner receives only the goal and public catalog; draft is validated, approval-gated, and idempotent")

            try:
                executioner.create_drafted_task(
                    "bad capability must be rejected", 1, "online-plan-regression-key-002")
            except ExecutionerError:
                pass
            else:
                raise RequireFailure("unregistered model-proposed capability was accepted")
            require(all(item["capability_id"] != "agent.quick.unregistered"
                        for item in (executioner.get_task(task["id"])["steps"])),
                    "unregistered capability appeared in a task")
            passed.append("unregistered model-proposed capability is rejected before a task is created")

            dataflow_task, dataflow_created = executioner.create_drafted_task(
                "dataflow: search public sources then locally follow a citation", 2,
                "online-plan-dataflow-key-001")
            require(dataflow_created and dataflow_task["status"] == "awaiting_approval"
                    and dataflow_task["steps"][1]["input_bindings"][0]["source_field"] == "first_citation_title",
                    "model-generated dataflow plan was not validated and held for exact review")
            unsafe_binding_plan = {"max_parallel": 1, "steps": [
                {"id": "local", "capability_id": "project.search",
                 "input": {"query": "Executioner"}, "depends_on": []},
                {"id": "external", "capability_id": "online.web_search",
                 "input": {"max_results": 1}, "depends_on": ["local"],
                 "input_bindings": [{"target": "query", "source_step": "local",
                                     "source_field": "top_result_path"}]},
            ]}
            try:
                executioner.create_task(unsafe_binding_plan, "online-boundary-key-0001")
            except ExecutionerError:
                pass
            else:
                raise RequireFailure("local project output was allowed to populate an external search query")
            executioner.approve_task(dataflow_task["id"])
            dataflow_result = wait_terminal(executioner, dataflow_task["id"])
            require(dataflow_result["status"] == "succeeded"
                    and dataflow_result["steps"][1]["resolved_input"] == {
                        "query": "Example source", "max_results": 2},
                    "public search output was not safely resolved into local project search")
            passed.append("web-search outputs can feed only a local typed query; local outputs cannot feed web search")

            os.environ["MA_RL_OPENROUTER_PLANNER_MODEL"] = "mock/planner-model"
            agent_server.EXECUTIONER = Executioner(root / "private" / "api-tasks.sqlite3", root, [],
                                                   planner_handler=planner,
                                                   online_search_handler=web_search)
            local_server = agent_server.LanHTTPServer(("127.0.0.1", 0), agent_server.Handler, token)
            server_thread = threading.Thread(target=local_server.serve_forever, daemon=True)
            server_thread.start()
            base = f"http://127.0.0.1:{local_server.server_address[1]}"
            try:
                status, disclosure = request(base + "/api/planner", token=token)
                require(status == 200 and disclosure.get("enabled") is True
                        and disclosure.get("project_snippets_shared") is False
                        and disclosure.get("separate_run_approval_required") is True
                        and disclosure.get("provider_charges_may_apply") is True
                        and any("input/output schemas" in item
                                for item in disclosure.get("sends_to_provider", [])),
                        "planner disclosure omitted data-sharing, cost, or approval facts")
                count_before_ack = provider.count()
                status, _ = request(base + "/api/tasks/draft", "POST", token,
                                    {"goal": "Find project executioner notes",
                                     "confirm_external_model": False},
                                    "online-api-no-consent-key-01")
                require(status == 400 and provider.count() == count_before_ack,
                        "missing external-model acknowledgement reached the provider")
                passed.append("API requires explicit outbound-model acknowledgement before a planning request")

                status, submitted = request(base + "/api/tasks/draft", "POST", token,
                                            {"goal": "Find project executioner notes",
                                             "confirm_external_model": True,
                                             "max_parallel": 1},
                                            "online-api-consented-key-01")
                require(status == 201 and submitted["task"]["status"] == "awaiting_approval",
                        "consented API draft did not remain awaiting approval")
                task_id = submitted["task"]["id"]
                status, approved = request(base + f"/api/tasks/{task_id}/approve", "POST", token)
                require(status == 202 and approved["task"]["approval_state"] == "approved",
                        "separate explicit run approval failed")
                completed = wait_terminal(agent_server.EXECUTIONER, task_id)
                require(completed["status"] == "succeeded",
                        "approved task did not complete through the API-backed Executioner")
                passed.append("consented model draft executes only after a second explicit approval")

                before_bad = provider.count()
                status, _ = request(base + "/api/tasks/draft", "POST", token,
                                    {"goal": "bad capability must be rejected",
                                     "confirm_external_model": True},
                                    "online-api-bad-capability-key-01")
                require(status == 400 and provider.count() == before_bad + 1,
                        "unregistered model-proposed capability was not rejected at the API boundary")
                passed.append("API rejects an unregistered model-proposed capability")
            finally:
                local_server.shutdown()
                local_server.server_close()
                server_thread.join(timeout=3)
    finally:
        agent_server.EXECUTIONER = old_executioner
        if old_model is None:
            os.environ.pop("MA_RL_OPENROUTER_PLANNER_MODEL", None)
        else:
            os.environ["MA_RL_OPENROUTER_PLANNER_MODEL"] = old_model
        provider.close()

    for item in passed:
        print("PASS:", item)
    print(f"PASS: {len(passed)} online Executioner regression groups completed (mock provider only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
