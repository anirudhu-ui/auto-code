"""HackerRank agent. Browser scrape + submit. Focuses on Algorithms domain."""
from __future__ import annotations
import random
import re
import time
from playwright.sync_api import Page
from bs4 import BeautifulSoup
from .base import BaseAgent, Problem

DIFFS = ["easy", "medium", "hard"]
SLUG_RE = re.compile(r"/challenges/([^/?]+)")


def _extract_slug(href: str) -> str:
    """href may be '/challenges/staircase' or the newer
    '/challenges/staircase/problem?isFullScreen=true' — always pull just
    the slug, never the trailing '/problem' segment or query string."""
    m = SLUG_RE.search(href)
    if m:
        return m.group(1)
    return href.rstrip("/").split("/")[-1].split("?")[0]


class HackerRankAgent(BaseAgent):
    name = "hackerrank"

    def pick_random_problem(self, page: Page) -> Problem:
        diff = random.choice(DIFFS)
        page.goto(f"https://www.hackerrank.com/domains/algorithms?difficulty={diff}&page={random.randint(1,5)}")
        # networkidle never fires on this SPA (persistent mixpanel/socket
        # connections) — wait for the actual content instead.
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(
            "a.challenge-list-item, a[href*='/challenges/']", timeout=20_000
        )
        cards = page.locator("a.challenge-list-item").all()
        if not cards:
            cards = page.locator("a[href*='/challenges/']").all()
        card = random.choice(cards)
        href = card.get_attribute("href") or ""
        title = (card.inner_text() or "").split("\n")[0].strip()
        slug = _extract_slug(href)
        url = f"https://www.hackerrank.com/challenges/{slug}"
        page.goto(url + "/problem")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(".challenge-body-html, .problem-statement", timeout=20_000)
        html = page.content()
        soup = BeautifulSoup(html, "lxml")
        stmt_el = soup.select_one(".challenge-body-html") or soup.select_one(".problem-statement")
        return Problem(
            problem_no=slug,
            title=title or "unknown",
            difficulty=diff,
            tags="algorithms",
            statement=stmt_el.get_text("\n") if stmt_el else "",
            url=url,
        )

    def _wait_for_final_verdict(self, page: Page, timeout: float = 120.0) -> str:
        """HackerRank streams test-case results in live over a websocket.
        Grabbing .submission-status once right after clicking Submit only
        catches a mid-run snapshot (e.g. 'Started\\nTest case 0...').
        Poll until the text stops changing for a few seconds — that means
        the run finished — instead of trusting the first read."""
        deadline = time.time() + timeout
        last_text = None
        stable_since = None
        while time.time() < deadline:
            try:
                text = page.locator(".submission-status, .compile-message").first.inner_text()
            except Exception:
                text = ""
            if text != last_text:
                last_text = text
                stable_since = time.time()
            elif stable_since and (time.time() - stable_since) >= 3:
                return last_text or ""
            time.sleep(1)
        return last_text or "timeout-waiting-for-verdict"

    def _select_java(self, page: Page) -> None:
        """The old blanket try/except here silently swallowed dropdown
        failures and let submissions go through against whatever language
        was already selected (often C++ default) — Java code got compiled
        as C++ and always failed. Now: try several selector strategies,
        then VERIFY the language actually shows Java before returning.
        Raise loudly if we can't confirm it — better to abort than burn
        a real submission on guaranteed-wrong-language code."""
        strategies = [
            lambda: page.locator("button[aria-label*='language']").click(),
            lambda: page.locator("[data-analytics-name='language-selector']").click(),
            lambda: page.get_by_role("button", name=re.compile("language", re.I)).click(),
            lambda: page.locator(".ui-select, .language-picker, .select-language").first.click(),
        ]
        for strat in strategies:
            try:
                strat()
                page.wait_for_timeout(300)
                # Try clicking a Java option in whatever menu opened
                for label in ["Java 15", "Java 8", "Java (openjdk", "Java"]:
                    try:
                        page.get_by_text(label, exact=False).first.click(timeout=1500)
                        page.wait_for_timeout(300)
                        break
                    except Exception:
                        continue
            except Exception:
                continue

            # Verify: does the visible language indicator now say Java?
            try:
                visible = page.locator(
                    "button[aria-label*='language'], "
                    "[data-analytics-name='language-selector'], "
                    ".ui-select, .language-picker, .select-language"
                ).first.inner_text()
            except Exception:
                visible = ""
            if "java" in visible.lower():
                return  # confirmed

        raise RuntimeError(
            "Could not confirm Java was selected in the language dropdown — "
            "aborting submit instead of sending Java code against the wrong "
            "compiler (site likely changed its dropdown markup; selectors "
            "in _select_java() need updating)."
        )

    def submit(self, page: Page, problem: Problem, code: str) -> tuple[str, str]:
        try:
            page.context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://www.hackerrank.com"
            )
        except Exception:
            pass
        page.goto(problem.url + "/problem")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector(".monaco-editor", timeout=20_000)
        self._select_java(page)  # raises if it can't confirm — no more silent wrong-language submits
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
        page.get_by_role("button", name="Submit Code").click()
        page.wait_for_selector(".submission-status, .compile-message", timeout=90_000)
        status = self._wait_for_final_verdict(page)
        return status, ""