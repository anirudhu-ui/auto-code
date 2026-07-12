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
- Correct handling of edge cases; use `long` not `int` if values could overflow.
- Trace your logic against the sample input before finalizing — it must match the sample output.
- Recursive helpers that mutate a primitive don't propagate in Java — return the value or use memoization (required for overlapping-subproblem DP; plain unmemoized recursion TLEs).
- Match algorithm complexity to constraints (don't brute-force large n).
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


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=15),
       reraise=True)
def _call(client: Groq, model: str, sys_prompt: str, user: str, max_tokens: int) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content or ""


# Groq enforces per-model, per-org TPM (tokens-per-minute) limits independent
# of context window size — llama-3.3-70b-versatile is capped at 12000 TPM on
# this org's tier, so max_tokens + prompt tokens must stay well under that.
# qwen/qwen3-32b has more headroom (reasoning model, separate/higher limit).
MAX_TOKENS_BY_MODEL = {
    "llama-3.3-70b-versatile": 6000,
    "qwen/qwen3-32b": 4500,
}
DEFAULT_MAX_TOKENS = 4096

# Rough token estimate: ~4 chars/token. qwen's 6000 TPM cap is SMALLER than
# llama fallback's 12000 TPM, so any prompt that wouldn't fit under qwen's
# budget is a guaranteed 413 there — skip straight to llama instead of
# wasting a call+retry on a request that can't possibly succeed.
QWEN_TPM_LIMIT = 6000
CHARS_PER_TOKEN = 4


def _estimate_tokens(*texts: str) -> int:
    return sum(len(t) for t in texts) // CHARS_PER_TOKEN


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
        qwen_max = MAX_TOKENS_BY_MODEL.get(GROQ_MODEL, DEFAULT_MAX_TOKENS)
        est = _estimate_tokens(sys_prompt, user) + qwen_max
        if GROQ_MODEL == "qwen/qwen3-32b" and est > QWEN_TPM_LIMIT:
            raise RuntimeError(
                f"skipping qwen — estimated {est} tokens exceeds its "
                f"{QWEN_TPM_LIMIT} TPM cap, guaranteed 413"
            )
        raw = _call(client, GROQ_MODEL, sys_prompt, user, qwen_max)
        code = _extract(raw, LANGUAGE)  # inside try: truncated/no-code output
        model_used = GROQ_MODEL         # must also trigger fallback, not just 413s
    except Exception as primary_err:
        print(f"[solver] primary model {GROQ_MODEL} failed, falling back "
              f"to {GROQ_FALLBACK}. Primary error: {primary_err}")
        raw = _call(client, GROQ_FALLBACK, sys_prompt, user,
                    MAX_TOKENS_BY_MODEL.get(GROQ_FALLBACK, DEFAULT_MAX_TOKENS))
        code = _extract(raw, LANGUAGE)
        model_used = GROQ_FALLBACK
    return Solution(code=code, model=model_used, raw=raw)