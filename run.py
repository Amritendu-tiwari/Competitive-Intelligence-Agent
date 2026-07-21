#!/usr/bin/env python3
"""Competitive Intelligence Agent -- CLI entrypoint.

Two ways to run it:

1. Just a company name (auto-discovers competitors via web search):
     python run.py --company "Linear" --description "Issue tracking for software teams"

2. A full input JSON with a seed competitor list (skips auto-discovery
   since competitors were already supplied):
     python run.py --input sample_input.json --output output/

See README.md for the full walkthrough of each step, and app.py for the
web UI version of the same pipeline.
"""
from __future__ import annotations

import argparse
import json
import sys

from src.pipeline import run_pipeline_from_payload, write_outputs


def load_input(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    parser = argparse.ArgumentParser(description="Competitive Intelligence Agent")
    parser.add_argument("--input", help="Path to input JSON (target + optional seed competitors)")
    parser.add_argument("--company", help="Target company name (alternative to --input; auto-discovers competitors)")
    parser.add_argument("--description", default="", help="One-line description of the target company (used with --company)")
    parser.add_argument("--domain", default=None, help="Target company domain (used with --company)")
    parser.add_argument("--max-competitors", type=int, default=5, help="Max auto-discovered competitors")
    parser.add_argument("--output", default="output", help="Output directory")
    parser.add_argument("--no-cache", action="store_true", help="Disable on-disk caching")
    parser.add_argument("--no-discover", action="store_true", help="Don't auto-discover competitors when none are supplied")
    parser.add_argument("--quiet", action="store_true", help="Suppress step-by-step logging")
    args = parser.parse_args()

    if not args.input and not args.company:
        parser.error("Provide either --input <file.json> or --company \"Name\"")

    if args.input:
        payload = load_input(args.input)
    else:
        payload = {"target": {"name": args.company, "domain": args.domain, "description": args.description}}

    log = None if args.quiet else print

    result = run_pipeline_from_payload(
        payload,
        cache_dir="cache",
        use_cache=not args.no_cache,
        auto_discover=not args.no_discover,
        max_discovered_competitors=args.max_competitors,
        log=log,
    )
    paths = write_outputs(result, args.output)
    if log:
        log(f"Wrote {paths['brief_path']}")
        log(f"Wrote {paths['evidence_path']}")


if __name__ == "__main__":
    sys.exit(main())
