"""Groq LLM solver. Feed problem statement → get Java solution.

Uses prompt caching by keeping stable system prompt first.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from groq import Groq
from tenacity import retry, stop_after_attempt, wait_exponential
from .config import GROQ_API_KEY, GROQ_MODEL, GROQ_FALLBACK, LANGUAGE

SYSTEM = """You are an expert competitive programmer.
Given a coding problem statement, output ONE complete, self-contained {lang} solution.
Rules:
- Read input from stdin OR implement the required class/method signature (depending on platform hint).
- Fast I/O when helpful (BufferedReader, StringBuilder).
- No prose. No explanations. Output ONLY a fenced code block: ```{lang} ... ```
- Correct handling of edge cases.
- Do not include package declaration.
- Class name: `Main` for stdin-based platforms (Codeforces/CodeChef/HackerRank stdin problems).
- LeetCode: use `class Solution` with the exact method signature given in the starter code."""


@dataclass
class Solution:
    code: str
    model: str
    raw: str


def _extract(text: str, lang: str) -> str:
    # Reasoning models (Qwen3 etc.) emit a <think>...</think> block before
    # the real answer. Strip it — otherwise, if the model runs out of
    # tokens mid-thought and never reaches a code fence, the old fallback
    # silently returned the raw reasoning trace as "code" and it got
    # pasted straight into the submit editor.
    stripped = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    # Handle an unterminated <think> (response got cut off before closing)
    if "<think>" in stripped:
        stripped = stripped.split("<think>")[0].strip()

    m = re.search(rf"```{lang}\s*(.*?)```", stripped, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m = re.search(r"```\s*(.*?)```", stripped, re.DOTALL)
    if m:
        return m.group(1).strip()

    raise RuntimeError(
        "No fenced code block found in model output after stripping "
        "<think> reasoning — refusing to submit raw text as code. "
        "Likely the model ran out of max_tokens mid-reasoning before "
        "writing the answer. Raw response head: " + text[:200]
    )


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=15))
def _call(client: Groq, model: str, sys_prompt: str, user: str) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
        max_tokens=8192,
    )
    return resp.choices[0].message.content or ""


def solve(problem_statement: str, platform: str, starter_code: str | None = None) -> Solution:
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY missing in .env")
    client = Groq(api_key=GROQ_API_KEY)
    sys_prompt = SYSTEM.format(lang=LANGUAGE)
    user = f"Platform: {platform}\n\nProblem:\n{problem_statement}\n"
    if starter_code:
        user += f"\nStarter code (use this signature exactly):\n```{LANGUAGE}\n{starter_code}\n```\n"
    user += f"\nOutput ONE {LANGUAGE} code block. No other text."
    try:
        raw = _call(client, GROQ_MODEL, sys_prompt, user)
        model_used = GROQ_MODEL
    except Exception:
        raw = _call(client, GROQ_FALLBACK, sys_prompt, user)
        model_used = GROQ_FALLBACK
    code = _extract(raw, LANGUAGE)
    return Solution(code=code, model=model_used, raw=raw)