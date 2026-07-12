"""LeetCode agent. Uses GraphQL for problem list + statement, browser for submit."""
from __future__ import annotations
import random
import json
import re
import time
from playwright.sync_api import Page
from .base import BaseAgent, Problem

GQL = "https://leetcode.com/graphql/"

Q_LIST = """
query problemsetQuestionList($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {
  problemsetQuestionList: questionList(categorySlug: $categorySlug, limit: $limit, skip: $skip, filters: $filters) {
    total: totalNum
    questions: data {
      titleSlug title difficulty topicTags { name } isPaidOnly
    }
  }
}
"""

Q_DETAIL = """
query questionData($titleSlug: String!) {
  question(titleSlug: $titleSlug) {
    questionFrontendId title titleSlug content difficulty topicTags { name }
    codeSnippets { lang langSlug code }
  }
}
"""


class LeetCodeAgent(BaseAgent):
    name = "leetcode"

    def _gql(self, page: Page, query: str, variables: dict) -> dict:
        cookies = {c["name"]: c["value"] for c in page.context.cookies()}
        csrf = cookies.get("csrftoken", "")
        headers = {
            "content-type": "application/json",
            "referer": "https://leetcode.com/problemset/",
            "origin": "https://leetcode.com",
            "x-csrftoken": csrf,
        }
        resp = page.request.post(
            GQL,
            data=json.dumps({"query": query, "variables": variables}),
            headers=headers,
        )
        if resp.status != 200:
            raise RuntimeError(
                f"LeetCode GraphQL HTTP {resp.status}. "
                f"Body head: {resp.text()[:400]}"
            )
        try:
            body = resp.json()
        except Exception as e:
            raise RuntimeError(f"LeetCode returned non-JSON: {resp.text()[:400]}") from e
        if "data" not in body or body.get("errors"):
            raise RuntimeError(f"LeetCode GraphQL error: {json.dumps(body)[:600]}")
        return body["data"]

    def pick_random_problem(self, page: Page) -> Problem:
        page.goto("https://leetcode.com/problemset/")
        page.wait_for_load_state("networkidle")
        difficulty = random.choice(["EASY", "MEDIUM", "HARD"])
        skip = random.randint(0, 200)
        data = self._gql(page, Q_LIST, {
            "categorySlug": "", "limit": 20, "skip": skip,
            "filters": {"difficulty": difficulty},
        })["problemsetQuestionList"]["questions"]
        free = [q for q in data if not q["isPaidOnly"]]
        if not free:
            raise RuntimeError(f"no free {difficulty} problems in slice skip={skip}")
        q = random.choice(free)
        slug = q["titleSlug"]
        d = self._gql(page, Q_DETAIL, {"titleSlug": slug})["question"]
        java_snip = next((s["code"] for s in d["codeSnippets"] if s["langSlug"] == "java"), None)
        return Problem(
            problem_no=d["questionFrontendId"],
            title=d["title"],
            difficulty=d["difficulty"],
            tags=",".join(t["name"] for t in d["topicTags"]),
            statement=d["content"] or "",
            url=f"https://leetcode.com/problems/{slug}/",
            starter_code=java_snip,
        )

    def _select_java(self, page: Page) -> None:
        """LeetCode redesigns its problem-page UI often (see project notes).
        Hardcoded 'button:has-text(C++/Python/Java)' selectors go stale.
        Try several strategies, then VERIFY Java is actually showing before
        returning — raise loudly instead of silently submitting against
        whatever language happened to be selected."""
        # Fast path: Java already selected
        try:
            page.get_by_role("button", name=re.compile(r"^Java", re.I)).first.wait_for(timeout=4000)
            return
        except Exception:
            pass

        strategies = [
            lambda: page.locator("[id^='headlessui-listbox-button'], button[aria-haspopup='listbox']").first.click(),
            lambda: page.get_by_role("button", name=re.compile(r"C\+\+|Python|JavaScript", re.I)).first.click(),
            lambda: page.locator("button").filter(has_text=re.compile(r"^(C\+\+|Python3?|JavaScript)$")).first.click(),
        ]
        for strat in strategies:
            try:
                strat()
                page.wait_for_timeout(300)
                for label in ["Java", "java"]:
                    try:
                        page.get_by_text(label, exact=True).first.click(timeout=1500)
                        page.wait_for_timeout(300)
                        break
                    except Exception:
                        continue
            except Exception:
                continue
            try:
                confirmed = page.get_by_role(
                    "button", name=re.compile(r"^Java", re.I)
                ).first.is_visible(timeout=1500)
            except Exception:
                confirmed = False
            if confirmed:
                return

        raise RuntimeError(
            "Could not confirm Java was selected on LeetCode — aborting submit "
            "instead of sending Java code against the wrong language (LeetCode "
            "likely changed its language-picker markup again; update "
            "_select_java() selectors in leetcode.py)."
        )

    def submit(self, page: Page, problem: Problem, code: str) -> tuple[str, str]:
        # Grant clipboard perms for leetcode.com so writeText works
        try:
            page.context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://leetcode.com"
            )
        except Exception:
            pass
        page.goto(problem.url)
        # networkidle is unreliable on LeetCode's SPA (live analytics/ws) —
        # wait for the actual editor instead.
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(".monaco-editor", timeout=20_000)
        self._select_java(page)  # raises if it can't confirm — no silent wrong-language submits
        # Focus editor + paste
        editor = page.locator(".monaco-editor").first
        editor.click()
        page.keyboard.press("Control+A")
        page.keyboard.press("Delete")
        # Try clipboard paste first, fall back to typing if it fails
        pasted = False
        try:
            page.evaluate("(text) => navigator.clipboard.writeText(text)", code)
            page.keyboard.press("Control+V")
            pasted = True
        except Exception as e:
            print(f"[submit] clipboard paste failed ({e}); typing instead")
        if not pasted:
            page.keyboard.type(code, delay=0)
        time.sleep(1)
        page.get_by_role("button", name="Submit").click()
        # Wait verdict
        page.wait_for_selector("[data-e2e-locator='submission-result']", timeout=90_000)
        verdict = page.locator("[data-e2e-locator='submission-result']").inner_text()
        runtime = ""
        try:
            runtime = page.locator("text=/\\d+ ms/").first.inner_text(timeout=3000)
        except Exception:
            pass
        return verdict, runtime