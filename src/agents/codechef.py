"""CodeChef agent. Practice section, random pick."""
from __future__ import annotations
import random
import re
import time
from playwright.sync_api import Page
from bs4 import BeautifulSoup
from .base import BaseAgent, Problem

DIFF_MAP = {"school": "beginner", "easy": "easy", "medium": "medium", "hard": "hard"}


class CodeChefAgent(BaseAgent):
    name = "codechef"

    def pick_random_problem(self, page: Page) -> Problem:
        diff = random.choice(list(DIFF_MAP.keys()))
        page.goto(f"https://www.codechef.com/practice?difficulty%5B%5D={diff}&page={random.randint(0,10)}")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector("a[href^='/problems/']", timeout=20_000)
        rows = page.locator("a[href^='/problems/']").all()
        if not rows:
            raise RuntimeError("no problems found on CodeChef page")
        pick = random.choice(rows)
        href = pick.get_attribute("href") or ""
        title = pick.inner_text().strip()
        code = href.rstrip("/").split("/")[-1].split("?")[0]
        url = "https://www.codechef.com" + href
        page.goto(url)
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(
            "#problem-statement, .problem-statement, .content", timeout=20_000
        )
        html = page.content()
        soup = BeautifulSoup(html, "lxml")
        stmt = soup.select_one("#problem-statement, .problem-statement, .content")
        return Problem(
            problem_no=code,
            title=title,
            difficulty=diff,
            tags="practice",
            statement=stmt.get_text("\n") if stmt else "",
            url=url,
        )

    def _select_java(self, page: Page) -> None:
        """Same silent-failure bug class as HackerRank/LeetCode: the old
        blanket try/except: pass here let submissions go through against
        whatever language was already selected. Now verifies before
        proceeding, raises loudly if it can't confirm Java."""
        strategies = [
            lambda: page.locator("div[class*='language']").first.click(),
            lambda: page.get_by_role("button", name=re.compile("language", re.I)).click(),
            lambda: page.locator("[class*='lang-select'], [class*='langSelect']").first.click(),
        ]
        for strat in strategies:
            try:
                strat()
                page.wait_for_timeout(300)
                for label in ["JAVA", "Java"]:
                    try:
                        page.get_by_text(label, exact=False).first.click(timeout=1500)
                        page.wait_for_timeout(300)
                        break
                    except Exception:
                        continue
            except Exception:
                continue
            try:
                visible = page.locator(
                    "div[class*='language'], [class*='lang-select'], [class*='langSelect']"
                ).first.inner_text()
            except Exception:
                visible = ""
            if "java" in visible.lower():
                return

        raise RuntimeError(
            "Could not confirm Java was selected on CodeChef — aborting "
            "submit instead of sending Java code against the wrong "
            "language. Site markup likely changed; update _select_java() "
            "selectors in codechef.py."
        )

    def _wait_for_final_verdict(self, page: Page, timeout: float = 120.0) -> str:
        """CodeChef streams verdict/test results live like HackerRank does.
        Grabbing the result text once right after it appears risks catching
        a mid-run snapshot. Poll until stable instead."""
        deadline = time.time() + timeout
        last_text = None
        stable_since = None
        while time.time() < deadline:
            try:
                text = page.locator("[class*='result'], [class*='verdict']").first.inner_text()
            except Exception:
                text = ""
            if text != last_text:
                last_text = text
                stable_since = time.time()
            elif stable_since and (time.time() - stable_since) >= 3:
                return last_text or ""
            time.sleep(1)
        return last_text or "timeout-waiting-for-verdict"

    def submit(self, page: Page, problem: Problem, code: str) -> tuple[str, str]:
        try:
            page.context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://www.codechef.com"
            )
        except Exception:
            pass
        page.goto(problem.url)
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(".monaco-editor", timeout=20_000)
        self._select_java(page)  # raises if it can't confirm — no silent wrong-language submits
        editor = page.locator(".monaco-editor").first
        editor.click()
        page.keyboard.press("Control+A")
        page.keyboard.press("Delete")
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
        page.wait_for_selector("[class*='result'], [class*='verdict']", timeout=120_000)
        verdict = self._wait_for_final_verdict(page)
        return verdict, ""