"""Checks which skill Claude picks for each trigger question.

Like skill-creator's run_eval.py, but both skills are installed side by side
as project skills in a scratch project, so a GA4 question that picks
gtm-setup (or the reverse) shows up as a mix-up. Runs `claude -p` once per
question and reads the first tool call from its stream.

    python3 evals/triggers/check.py <scratch-dir> [--model claude-opus-5-5]
"""

from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ("ga4-setup", "gtm-setup")


def make_project(scratch: Path) -> None:
    """A project with only the two SKILL.md files: what Claude sees when choosing."""
    if scratch.exists():
        shutil.rmtree(scratch)
    for skill in SKILLS:
        target = scratch / ".claude" / "skills" / skill
        target.mkdir(parents=True)
        shutil.copy(ROOT / "skills" / skill / "SKILL.md", target / "SKILL.md")


def first_skill(query: str, project: Path, model: str | None, timeout: int) -> str:
    """The skill Claude reaches for first, `none`, or `timeout`."""
    cmd = ["claude", "-p", query, "--output-format", "stream-json", "--verbose"]
    if model:
        cmd += ["--model", model]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    process = subprocess.Popen(cmd, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buffer, start = "", time.time()
    try:
        while time.time() - start < timeout:
            if not select.select([process.stdout], [], [], 1.0)[0]:
                if process.poll() is not None:
                    return "none"
                continue
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                return "none"
            buffer += chunk.decode("utf-8", errors="replace")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "result":
                    return "none"
                if event.get("type") != "assistant":
                    continue
                for item in event.get("message", {}).get("content", []):
                    if item.get("type") != "tool_use":
                        continue
                    text = json.dumps(item.get("input", {}))
                    for skill in SKILLS:
                        if item.get("name") in ("Skill", "Read") and skill in text:
                            return skill
                    # Any other first tool means no skill was consulted first.
                    return "none"
        return "timeout"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    scratch = args.scratch.resolve()
    if (scratch / ".claude").resolve() == (Path.home() / ".claude").resolve():
        raise SystemExit("Use a scratch folder, not your home folder.")
    make_project(scratch)

    jobs = []
    for skill in SKILLS:
        for item in json.loads((ROOT / "evals" / "triggers" / f"{skill}.json").read_text()):
            jobs.append({"skill": skill, **item})

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        picks = list(pool.map(lambda j: first_skill(j["query"], scratch, args.model, args.timeout), jobs))

    results = []
    for job, pick in zip(jobs, picks):
        if job["should_trigger"]:
            ok = pick == job["skill"]
        else:
            ok = pick != job["skill"]
        results.append({**job, "picked": pick, "ok": ok})
    summary = {
        skill: {
            "correct": sum(r["ok"] for r in results if r["skill"] == skill),
            "total": sum(1 for r in results if r["skill"] == skill),
        }
        for skill in SKILLS
    }
    print(json.dumps({"summary": summary, "misses": [r for r in results if not r["ok"]], "results": results}, indent=2))


if __name__ == "__main__":
    main()
