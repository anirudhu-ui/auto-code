"""Base agent — shared browser session.

Reuses the SAME persistent Chrome profile (.chrome-profile/) that src.login
signs into. Sites like HackerRank are SPAs that store auth state in
localStorage/IndexedDB, not just cookies — a fresh browser profile with
cookies injected is NOT logged in even if the cookie file has a valid
session cookie. Reusing the actual profile carries everything over.
"""
from __future__ import annotations
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from playwright.sync_api import BrowserContext, Page, sync_playwright
from ..config import COOKIE_DIR, HEADLESS, ROOT

PROFILE_DIR = ROOT / ".chrome-profile"


@dataclass
class Problem:
    problem_no: str
    title: str
    difficulty: str
    tags: str
    statement: str
    url: str
    starter_code: str | None = None


def _has_chrome() -> bool:
    if shutil.which("chrome"):
        return True
    for c in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]:
        if Path(c).exists():
            return True
    return False


class BaseAgent:
    name: str = "base"

    def _cookie_file(self) -> Path:
        return COOKIE_DIR / f"{self.name}.json"

    def _load_cookies(self, ctx: BrowserContext) -> None:
        f = self._cookie_file()
        if not f.exists():
            raise RuntimeError(f"cookies missing for {self.name}. Run: python -m src.login {self.name}")
        cookies = json.loads(f.read_text())
        ctx.add_cookies(cookies)

    def run_session(self):
        return _Session(self)

    def pick_random_problem(self, page: Page) -> Problem: ...
    def submit(self, page: Page, problem: Problem, code: str) -> tuple[str, str]: ...


class _Session:
    def __init__(self, agent: BaseAgent):
        self.agent = agent

    def __enter__(self):
        self._p = sync_playwright().start()
        if not PROFILE_DIR.exists():
            raise RuntimeError(
                f".chrome-profile/ not found. Run: python -m src.login {self.agent.name} --launch"
            )
        launch_kwargs = dict(
            user_data_dir=str(PROFILE_DIR),
            headless=HEADLESS,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            ignore_default_args=["--enable-automation"],
            viewport=None,
        )
        if _has_chrome():
            launch_kwargs["channel"] = "chrome"
        self.ctx = self._p.chromium.launch_persistent_context(**launch_kwargs)
        # Cookie file is a fallback/overlay only — profile already has full
        # login state (cookies + localStorage). Skip hard failure if missing.
        try:
            self.agent._load_cookies(self.ctx)
        except RuntimeError:
            pass
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        return self.page

    def __exit__(self, *a):
        try:
            self.ctx.close()
        except Exception:
            pass
        self._p.stop()