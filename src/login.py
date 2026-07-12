"""Cookie capture with two-tier strategy.

Usage:
  python -m src.login <platform>            # auto: try browser-cookie3, then CDP-launch
  python -m src.login <platform> --launch   # force CDP-launch (skip browser-cookie3)

Path A (fast) — browser-cookie3 reads Chrome's SQLite cookie store directly.
  Fails on Chrome 127+ because of App-Bound Encryption (ABE).
Path B (fallback) — launches a dedicated Chrome instance with a persistent
  profile at .chrome-profile/ via --remote-debugging-port. You log in once;
  cookies are pulled over CDP after login. Profile persists across runs so
  subsequent logins for the same platform are auto — just re-run and press Enter.
"""
from __future__ import annotations
import sys
import os
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
from .config import COOKIE_DIR, PLATFORM_URLS, PLATFORMS, ROOT

PROFILE_DIR = ROOT / ".chrome-profile"
CDP_PORT = 9222

COOKIE_DOMAINS = {
    "leetcode": "leetcode.com",
    "codeforces": "codeforces.com",
    "hackerrank": "hackerrank.com",
    "codechef": "codechef.com",
}


# ---------- Path A: browser-cookie3 ----------

def _to_playwright(cj_cookies) -> list[dict]:
    out = []
    for c in cj_cookies:
        if not c.value:
            continue
        out.append({
            "name": c.name,
            "value": c.value,
            "domain": c.domain,
            "path": c.path or "/",
            "expires": float(c.expires) if c.expires else -1,
            "httpOnly": bool(getattr(c, "_rest", {}).get("HttpOnly", False)),
            "secure": bool(c.secure),
            "sameSite": "Lax",
        })
    return out


def extract_from_chrome(platform: str) -> list[dict]:
    import browser_cookie3
    profile = os.getenv("CHROME_PROFILE", "Default")
    domain = COOKIE_DOMAINS[platform]
    print(f"[A] reading Chrome cookies (profile={profile}) for domain {domain}...")
    try:
        cj = browser_cookie3.chrome(domain_name=domain)
    except TypeError:
        cj = browser_cookie3.chrome()
    cookies = _to_playwright(cj)
    cookies = [c for c in cookies if domain in c["domain"]]
    return cookies


# ---------- Path B: CDP-launch ----------

def find_chrome() -> str | None:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    return shutil.which("chrome")


def wait_for_port(host: str, port: int, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def cdp_capture(platform: str) -> list[dict]:
    chrome = find_chrome()
    if not chrome:
        raise SystemExit(
            "Google Chrome not found. Install it or edit find_chrome() in src/login.py."
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    url = PLATFORM_URLS[platform]
    args = [
        chrome,
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-popup-blocking",
        "about:blank",   # DO NOT load the real url yet — race with debugger-trap JS
    ]
    print(f"[B] launching Chrome ({PROFILE_DIR.name})...")
    proc = subprocess.Popen(args)
    if not wait_for_port("127.0.0.1", CDP_PORT):
        proc.terminate()
        raise SystemExit(
            "Chrome did not open the CDP port in time. "
            "Is another Chrome instance already using this profile? Close it and retry."
        )
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")

            # Anti-anti-bot: sites like HackerRank spam `debugger;` statements
            # to freeze the tab when a CDP inspector attaches. Arm the bypass
            # on every existing + future page BEFORE navigating anywhere.
            def _neutralize(page):
                try:
                    cdp = page.context.new_cdp_session(page)
                    cdp.send("Debugger.enable")
                    cdp.send("Debugger.setSkipAllPauses", {"skip": True})
                except Exception:
                    pass

            for ctx0 in browser.contexts:
                for pg in ctx0.pages:
                    _neutralize(pg)
                ctx0.on("page", _neutralize)

            ctx = browser.contexts[0] if browser.contexts else browser.new_context()

            # Root cause: once a CDP client attaches, Chrome sets
            # navigator.webdriver = true on every page in this context.
            # HackerRank checks that flag and fires the debugger-loop trap
            # as punishment. Mask it BEFORE any page script runs.
            ctx.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', "
                "{get: () => undefined});"
            )

            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _neutralize(page)          # re-arm just in case the loop above missed it
            page.goto(url)             # NOW navigate — bypass + mask are already active

            print(f"[B] Log in to {platform} in the opened Chrome window.")
            print("[B] Tip: use GitHub/Google OAuth to skip reCAPTCHA.")
            print("[B] If a blank popup appears, you can close it — the login tab is fine.")
            input("[B] Press ENTER here once you see your dashboard/profile... ")
            cookies = ctx.cookies()
            domain = COOKIE_DOMAINS[platform]
            filtered = [c for c in cookies if domain in c.get("domain", "")]
            return filtered
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


# ---------- entry ----------

def capture(platform: str, launch: bool = False) -> None:
    if platform not in PLATFORMS:
        raise SystemExit(f"platform must be one of {PLATFORMS}")
    COOKIE_DIR.mkdir(parents=True, exist_ok=True)

    cookies: list[dict] = []
    if not launch:
        try:
            cookies = extract_from_chrome(platform)
        except ImportError:
            print("[A] browser-cookie3 not installed; falling back to CDP-launch")
        except Exception as e:
            print(f"[A] browser-cookie3 failed ({type(e).__name__}: {str(e)[:120]})")
            print("[A] Likely Chrome 127+ App-Bound Encryption. Falling back to CDP-launch.")

    if not cookies:
        cookies = cdp_capture(platform)

    if not cookies:
        raise SystemExit(f"No cookies captured for {platform}.")

    out = COOKIE_DIR / f"{platform}.json"
    out.write_text(json.dumps(cookies, indent=2))
    print(f"saved {len(cookies)} cookies -> {out}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("usage: python -m src.login <platform> [--launch]")
        sys.exit(1)
    launch = "--launch" in args
    platform = next((a for a in args if not a.startswith("--")), None)
    if not platform:
        print("usage: python -m src.login <platform> [--launch]")
        sys.exit(1)
    capture(platform, launch=launch)