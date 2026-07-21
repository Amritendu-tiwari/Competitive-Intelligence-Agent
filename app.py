#!/usr/bin/env python3
"""Web UI for the Competitive Intelligence Agent.

Run it with:
    python app.py

Then open http://localhost:5000 in a browser. Type just a company name
(and optionally a one-line description to help auto-discovery) and the
agent will search the web for its competitors, ingest public discussion,
extract grounded claims, and render the competitive brief right in the
page -- no need to hand-craft an input JSON file for casual use.

This is a thin presentation layer over src/pipeline.py -- the exact same
pipeline that run.py (the CLI) calls. Nothing about the analysis logic
changes because it's driven from a browser instead of a terminal.
"""
from __future__ import annotations

import json
import threading
import uuid

import markdown as md
from flask import Flask, Response, jsonify, render_template, request

from src.pipeline import run_pipeline_from_payload

app = Flask(__name__)

# In-memory job store. Fine for a local, single-user tool; if this were
# ever deployed multi-user, swap this for a real task queue.
JOBS: dict = {}


def _start_job(payload: dict, auto_discover: bool, max_competitors: int) -> str:
    job_id = uuid.uuid4().hex
    JOBS[job_id] = {"logs": [], "status": "running", "result": None, "error": None}

    def log(msg: str):
        JOBS[job_id]["logs"].append(msg)

    def worker():
        try:
            result = run_pipeline_from_payload(
                payload,
                cache_dir="cache",
                use_cache=True,
                auto_discover=auto_discover,
                max_discovered_competitors=max_competitors,
                log=log,
            )
            JOBS[job_id]["result"] = result
            JOBS[job_id]["status"] = "done"
        except Exception as e:  # pragma: no cover -- defensive; pipeline itself shouldn't raise
            JOBS[job_id]["error"] = str(e)
            JOBS[job_id]["status"] = "error"

    threading.Thread(target=worker, daemon=True).start()
    return job_id


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/run", methods=["POST"])
def api_run():
    data = request.get_json(force=True) or {}
    company = (data.get("company") or "").strip()
    if not company:
        return jsonify({"error": "Company name is required"}), 400

    description = (data.get("description") or "").strip()
    domain = (data.get("domain") or "").strip() or None
    competitors_raw = (data.get("competitors") or "").strip()

    competitors = [{"name": n.strip()} for n in competitors_raw.split(",") if n.strip()]
    auto_discover = bool(data.get("auto_discover", True)) and not competitors
    # Reduced for faster processing
    max_competitors = int(data.get("max_competitors", 2))

    payload = {"target": {"name": company, "domain": domain, "description": description}}
    if competitors:
        payload["competitors"] = competitors

    job_id = _start_job(payload, auto_discover=auto_discover, max_competitors=max_competitors)
    return jsonify({"job_id": job_id})


@app.route("/api/status/<job_id>")
def api_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "unknown job"}), 404

    resp = {"status": job["status"], "logs": job["logs"]}

    if job["status"] == "done":
        result = job["result"]
        resp["result"] = {
            "target": result["target"],
            "competitors_summary": result["competitors_summary"],
            "accepted_competitors": result["accepted_competitors"],
            "competitors_table": result.get("competitors_table", []),
            "feature_matrix": result.get("feature_matrix", {"topics": []}),
            "competitor_breakdown": result.get("competitor_breakdown", {}),
            "opportunity_checklist": result.get("opportunity_checklist", {"exploit_weaknesses": [], "feature_gaps": []}),
            "pain_points_view": result.get("pain_points_view", []),
            "discovered": result["discovered"],
            "used_fallback": result.get("used_fallback", False),
            "brief_html": md.markdown(result["brief_md"], extensions=["tables", "fenced_code"]),
            "brief_md": result["brief_md"],
            "evidence": result["evidence"],
            "claim_count": result["claim_count"],
            "pain_point_count": result["pain_point_count"],
            "skip_count": result["skip_count"],
        }
    elif job["status"] == "error":
        resp["error"] = job["error"]

    return jsonify(resp)


if __name__ == "__main__":
    # use_reloader=False is important here: the pipeline writes new files into
    # cache/ while a background job thread is running, and Flask's debug
    # reloader watches the whole working directory -- without this it would
    # restart the process mid-job and silently kill the thread.
    app.run(debug=True, use_reloader=False, port=5000)
