"""Codeforces agent. API for problem list, browser for submit."""
from __future__ import annotations
import random
import time
from playwright.sync_api import Page
from bs4 import BeautifulSoup
from .base import BaseAgent, Problem

# Codeforces changes the exact Java version label over time — try in order.
JAVA_LABELS = ["Java 21 64bit", "Java 17 64bit", "Java 11 64bit", "Java 8 64bit"]


class CodeforcesAgent(BaseAgent):
    name = "codeforces"

    def pick_random_problem(self, page: Page) -> Problem:
        r = page.request.get("https://codeforces.com/api/problemset.problems")
        data = r.json()["result"]["problems"]
        # filter rated
        rated = [p for p in data if p.get("rating") and p["rating"] <= 2000]
        buckets = {"easy": [p for p in rated if p["rating"] <= 1200],
                   "medium": [p for p in rated if 1200 < p["rating"] <= 1700],
                   "hard": [p for p in rated if 1700 < p["rating"] <= 2000]}
        pick_bucket = random.choice(list(buckets.values()))
        p = random.choice(pick_bucket)
        url = f"https://codeforces.com/problemset/problem/{p['contestId']}/{p['index']}"
        page.goto(url)
        # networkidle is unreliable across this codebase — same issue hit on
        # HackerRank/LeetCode. Wait for the actual content instead.
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(".problem-statement", timeout=20_000)
        html = page.content()
        soup = BeautifulSoup(html, "lxml")
        stmt = soup.select_one(".problem-statement")
        return Problem(
            problem_no=f"{p['contestId']}{p['index']}",
            title=p["name"],
            difficulty=str(p["rating"]),
            tags=",".join(p.get("tags", [])),
            statement=stmt.get_text("\n") if stmt else "",
            url=url,
        )

    def _select_java(self, page: Page) -> str:
        """Try known Java version labels in order, verify the selection
        actually took (Playwright's select_option raises if the label
        doesn't exist, so this already fails loud on a bad label — just
        gives it several to try before giving up)."""
        last_err: Exception | None = None
        for label in JAVA_LABELS:
            try:
                page.select_option("select[name='programTypeId']", label=label)
                return label
            except Exception as e:
                last_err = e
                continue
        raise RuntimeError(
            f"Could not select any known Java version on Codeforces "
            f"(tried {JAVA_LABELS}). Site likely changed the label text — "
            f"inspect select[name='programTypeId'] and update JAVA_LABELS. "
            f"Last error: {last_err}"
        )

    def submit(self, page: Page, problem: Problem, code: str) -> tuple[str, str]:
        cid = ''.join(c for c in problem.problem_no if c.isdigit())
        idx = ''.join(c for c in problem.problem_no if c.isalpha())
        page.goto(f"https://codeforces.com/problemset/submit/{cid}/{idx}")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector("select[name='programTypeId']", timeout=20_000)
        self._select_java(page)
        # textarea[name='source'] hidden=true — CodeMirror overlay sits on top,
        # real textarea only shown if "plain text editor" checkbox toggled.
        # fill() needs visible+editable, times out on hidden el. Set value via
        # JS + dispatch input event instead (CodeMirror listens for this and
        # syncs), works regardless of hidden state.
        page.evaluate(
            "(code) => { const el = document.querySelector(\"textarea[name='source']\"); "
            "el.value = code; el.dispatchEvent(new Event('input', {bubbles: true})); "
            "el.dispatchEvent(new Event('change', {bubbles: true})); }",
            code,
        )
        # verify CodeMirror actually picked it up before submitting
        cm_text = page.evaluate(
            "() => { const cm = document.querySelector('.CodeMirror'); "
            "return cm && cm.CodeMirror ? cm.CodeMirror.getValue() : null; }"
        )
        if cm_text is not None and cm_text.strip() != code.strip():
            page.evaluate(
                "(code) => { const cm = document.querySelector('.CodeMirror'); "
                "if (cm && cm.CodeMirror) cm.CodeMirror.setValue(code); }",
                code,
            )
        page.click("input[value='Submit']")
        # actual redirect is .../status?my=on, not .../my — old glob never matched
        page.wait_for_url("**/status?my=on", timeout=30_000)
        # Poll verdict
        for _ in range(40):
            page.reload()
            time.sleep(3)
            v = page.locator("table.status-frame-datatable td.status-cell").first
            try:
                text = v.inner_text(timeout=2000)
                if text and "In queue" not in text and "Running" not in text:
                    return text, ""
            except Exception:
                continue
        return "TIMEOUT", ""