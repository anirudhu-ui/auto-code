"""Central config. Loads .env, exposes paths + constants."""
from __future__ import annotations
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

COOKIE_DIR = ROOT / "cookies"
LOG_DIR = ROOT / "logs"
SOL_DIR = ROOT / "solutions"
LOG_XLSX = LOG_DIR / "solutions.xlsx"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3-32b")
GROQ_FALLBACK = "llama-3.3-70b-versatile"

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
PROBLEMS_PER_RUN = int(os.getenv("PROBLEMS_PER_RUN", "2"))
LANGUAGE = os.getenv("LANGUAGE", "java").lower()
HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"

PLATFORMS = ["leetcode", "codeforces", "hackerrank", "codechef"]
# codeforces excluded from default random rotation — qwen's 6000 TPM cap is
# too tight for CF-length problem statements, every run wastes a guaranteed
# 413 before falling back to llama. Still runnable explicitly via
# --platform codeforces.
DEFAULT_ROTATION = ["leetcode", "hackerrank"]

PLATFORM_URLS = {
    "leetcode": "https://leetcode.com",
    "codeforces": "https://codeforces.com",
    "hackerrank": "https://www.hackerrank.com",
    "codechef": "https://www.codechef.com",
}

# Language code per platform submit dropdown
LANG_CODE = {
    "leetcode": "java",
    "codeforces": "java 21",  # display label may differ, agent resolves
    "hackerrank": "java",
    "codechef": "JAVA",
}