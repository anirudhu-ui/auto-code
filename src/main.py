"""Main runner. Random platform + problem, solve via Groq, dry-run or submit, log Excel.

Usage:
  python -m src.main                          # 2 problems, dry-run, random platforms
  python -m src.main --submit                 # submit any pending dry-runs FIRST, then pick new
  python -m src.main --submit-pending         # ONLY submit pending dry-runs, do not pick new
  python -m src.main --platform leetcode      # force platform (also filters pending)
  python -m src.main --count 3
"""
from __future__ import annotations
import argparse
import json
import random
import re
import traceback
from datetime import date
from pathlib import Path
from .config import PLATFORMS, DEFAULT_ROTATION, PROBLEMS_PER_RUN, DRY_RUN, LANGUAGE, SOL_DIR
from .solver import solve
from .excel_logger import append, now_row, list_pending, mark_status
from .agents.base import Problem
from .agents.leetcode import LeetCodeAgent
from .agents.codeforces import CodeforcesAgent
from .agents.hackerrank import HackerRankAgent
from .agents.codechef import CodeChefAgent

AGENTS = {
    "leetcode": LeetCodeAgent,
    "codeforces": CodeforcesAgent,
    "hackerrank": HackerRankAgent,
    "codechef": CodeChefAgent,
}

EXT = {"java": "java", "python": "py", "cpp": "cpp"}


def _sol_path(platform: str, problem_no: str, day: str | None = None) -> Path:
    d = SOL_DIR / platform
    day = day or date.today().isoformat()
    safe_no = re.sub(r'[<>:"/\\|?*]', "_", problem_no)[:80]
    return d / f"{day}_{safe_no}.{EXT.get(LANGUAGE, 'txt')}"


def _meta_path(sol: Path) -> Path:
    return sol.with_suffix(sol.suffix + ".meta.json")


def save_solution(platform: str, problem: Problem, code: str) -> Path:
    d = SOL_DIR / platform
    d.mkdir(parents=True, exist_ok=True)
    f = _sol_path(platform, problem.problem_no)
    f.write_text(code, encoding="utf-8")
    _meta_path(f).write_text(json.dumps({
        "platform": platform,
        "problem_no": problem.problem_no,
        "title": problem.title,
        "difficulty": problem.difficulty,
        "tags": problem.tags,
        "url": problem.url,
        "starter_code": problem.starter_code,
    }, indent=2), encoding="utf-8")
    return f


def _load_problem_for_pending(platform: str, problem_no: str) -> tuple[Problem, str] | None:
    """Find saved solution + meta for a pending problem. Returns (Problem, code) or None."""
    d = SOL_DIR / platform
    if not d.exists():
        return None
    ext = EXT.get(LANGUAGE, "txt")
    matches = sorted(d.glob(f"*_{problem_no}.{ext}"), reverse=True)
    if not matches:
        return None
    sol = matches[0]
    meta_f = _meta_path(sol)
    if not meta_f.exists():
        return None
    meta = json.loads(meta_f.read_text(encoding="utf-8"))
    code = sol.read_text(encoding="utf-8")
    problem = Problem(
        problem_no=meta.get("problem_no", problem_no),
        title=meta.get("title", ""),
        difficulty=meta.get("difficulty", ""),
        tags=meta.get("tags", ""),
        statement="",
        url=meta["url"],
        starter_code=meta.get("starter_code"),
    )
    return problem, code


def submit_pending(platform_filter: str | None) -> int:
    """Submit any status='dry-run' rows in Excel. LIFO — newest first (stack).
    Returns number of rows processed."""
    pending = list_pending(platform_filter)
    if not pending:
        return 0
    print(f"pending backlog: {len(pending)} dry-runs to submit "
          f"({'all platforms' if not platform_filter else platform_filter})")

    # Group by platform so we open one session per platform, not one per row
    by_platform: dict[str, list] = {}
    for row in pending:
        by_platform.setdefault(row["platform"], []).append(row)

    processed = 0
    for platform, rows in by_platform.items():
        if platform not in AGENTS:
            print(f"skip unknown platform: {platform}")
            continue
        agent = AGENTS[platform]()
        try:
            with agent.run_session() as page:
                for row in rows:  # rows come back newest-first from list_pending
                    loaded = _load_problem_for_pending(platform, row["problem_no"])
                    if not loaded:
                        print(f"[{platform} #{row['problem_no']}] saved solution/meta missing — "
                              f"marking orphaned so it stops resurfacing")
                        mark_status(row["_row"], status="orphaned",
                                    notes="solution file or .meta.json not found on disk")
                        processed += 1
                        continue
                    problem, code = loaded
                    print(f"[pending] submitting {platform} #{row['problem_no']} {problem.title}")
                    try:
                        status, runtime = agent.submit(page, problem, code)
                        print(f"verdict: {status}  runtime: {runtime}")
                        mark_status(row["_row"], status=status, runtime=runtime)
                    except Exception as e:
                        traceback.print_exc()
                        mark_status(row["_row"], status="submit-error",
                                    notes=str(e)[:200])
                    processed += 1
        except Exception as e:
            traceback.print_exc()
            print(f"session error on {platform}: {e}")
    return processed


def run_one(platform: str, submit: bool) -> None:
    print(f"\n=== {platform} ===")
    Agent = AGENTS[platform]
    agent = Agent()
    with agent.run_session() as page:
        problem = agent.pick_random_problem(page)
        print(f"picked: [{problem.problem_no}] {problem.title} ({problem.difficulty})")
        print(f"url: {problem.url}")
        try:
            sol = solve(problem.statement, platform, problem.starter_code)
        except Exception as e:
            append(now_row(platform,
                           problem_no=problem.problem_no, title=problem.title,
                           difficulty=problem.difficulty, tags=problem.tags,
                           status="solver-error", language=LANGUAGE,
                           notes=str(e)[:200]))
            print(f"solver error: {e}")
            return
        path = save_solution(platform, problem, sol.code)
        print(f"saved: {path}  (model: {sol.model})")

        status, runtime = "dry-run", ""
        if submit:
            try:
                status, runtime = agent.submit(page, problem, sol.code)
                print(f"verdict: {status}  runtime: {runtime}")
            except Exception as e:
                status = "submit-error"
                runtime = ""
                traceback.print_exc()
                print(f"submit error: {e}")

        append(now_row(platform,
                       problem_no=problem.problem_no, title=problem.title,
                       difficulty=problem.difficulty, tags=problem.tags,
                       status=status, language=LANGUAGE, runtime=runtime,
                       notes=f"model={sol.model}"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--submit", action="store_true",
                    help="submit pending dry-runs first, then pick new")
    ap.add_argument("--submit-pending", action="store_true",
                    help="only submit pending dry-runs, do not pick new problems")
    ap.add_argument("--platform", choices=PLATFORMS, help="force one platform")
    ap.add_argument("--count", type=int, default=PROBLEMS_PER_RUN)
    args = ap.parse_args()

    do_submit = args.submit or args.submit_pending

    # 1) Drain the pending stack first if user asked to submit anything.
    if do_submit:
        n = submit_pending(args.platform)
        print(f"pending processed: {n}")

    # 2) Pick new problems unless --submit-pending said "backlog only"
    if args.submit_pending:
        return

    if DRY_RUN and not args.submit:
        print("DRY_RUN mode (no submit). Pass --submit to submit.")

    for _ in range(args.count):
        platform = args.platform or random.choice(DEFAULT_ROTATION)
        try:
            run_one(platform, submit=args.submit)
        except Exception as e:
            traceback.print_exc()
            append(now_row(platform, status="run-error", language=LANGUAGE, notes=str(e)[:200]))


if __name__ == "__main__":
    main()