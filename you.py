#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════╗
║                                                                  ║
║                       YOU v2.0                                   ║
║         AI Tools Affiliate Channel · Faceless Shorts             ║
║                                                                  ║
║   python you.py                    → one video, random topic     ║
║   python you.py "pictory review"   → specific topic              ║
║   python you.py --batch 5          → make 5 videos               ║
║   python you.py --autopilot        → run forever, hands-free     ║
║   python you.py --voices           → list available voices       ║
║                                                                  ║
║   COST: ₹0 — Everything is free.                                ║
║   REVENUE: Affiliate commissions (Systeme 60%, Beehiiv 50%...)  ║
║                                                                  ║
╚══════════════════════════════════════════════════════════════════╝
"""

import argparse
import asyncio
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime
from pathlib import Path

from config import *


# ═══════════════════════════════════════════════════════════════
#  AGENT 1: BRAIN — Script Generation (Gemini + Groq Fallback)
# ═══════════════════════════════════════════════════════════════

def _call_gemini(prompt: str, key: str = None, model: str = None) -> str:
    """Call Gemini API via REST. No SDK needed.

    Verified 2026-08-22:
    - gemini-2.0-flash AND gemini-2.5-flash are both RETIRED (404). Only the
      floating "-latest" aliases resolve, so we pin to one of those.
    - The new AQ.-prefixed keys are legitimate (Google migrated Standard
      "AIza" keys to service-account-bound Auth keys). They authenticate
      fine via ?key= or the documented x-goog-api-key header — but NOT via
      Authorization: Bearer, which returns 401.
    """
    key = key or GEMINI_API_KEY
    model = model or GEMINI_MODEL
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "maxOutputTokens": 2048},
    }).encode()

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json",
                # Documented header form; works for both AIza and AQ. keys
                "x-goog-api-key": key,
            })
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode())
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")
            # 429 = quota exhausted — don't waste retries, switch immediately
            if e.code == 429 or "RESOURCE_EXHAUSTED" in body:
                raise RuntimeError(f"Gemini quota exhausted (429) — switching to Groq")
            if attempt < 2:
                print(f"      ⚠️  Gemini retry {attempt+1}: HTTP {e.code}")
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(f"Gemini failed: HTTP {e.code}")
        except Exception as e:
            if attempt < 2:
                print(f"      ⚠️  Gemini retry {attempt+1}: {e}")
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(f"Gemini failed: {e}")


def _call_openai_compatible(prompt: str, url: str, key: str, model: str,
                            reasoning_effort: str = "") -> str:
    """Call any OpenAI-compatible chat endpoint (Groq, Cerebras, OpenRouter).

    One implementation serves every provider in config.LLM_PROVIDERS, so
    adding a backup is a config entry plus a key — no new call path to test.
    """
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.9,
        "max_tokens": 2048,
    }
    # gpt-oss-120b is a REASONING model: by default it spent 677 of 829
    # completion tokens thinking and the JSON came back truncated
    # ("Unterminated string"). reasoning_effort=low cuts that to ~13 tokens
    # and the output parses. Raising max_tokens instead is not an option —
    # 8000 returns HTTP 413 against the org's 12k tokens/min limit.
    # Dropped automatically if a future model rejects the parameter.
    send_effort = bool(reasoning_effort)
    if send_effort:
        body["reasoning_effort"] = reasoning_effort

    for attempt in range(3):
        payload = json.dumps(body).encode()
        try:
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
                "User-Agent": "Mozilla/5.0",
            })
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode())
                # Some providers (several OpenRouter free models) return
                # content: null instead of text — .strip() on None crashes
                # the whole run, so treat it as a provider failure and move on.
                content = (data["choices"][0]["message"].get("content") or "").strip()
                if not content:
                    raise RuntimeError("empty content from provider")
                return content
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode(errors="ignore")[:200]
            except Exception:
                pass
            # Model doesn't know reasoning_effort → drop it and retry
            if e.code == 400 and send_effort and "reasoning_effort" in detail:
                print("      ℹ️  Model rejects reasoning_effort — retrying without")
                body.pop("reasoning_effort", None)
                send_effort = False
                continue
            # 404 (retired), 401/403 (bad key), 400, 402 (billing) never recover by
            # retrying — go straight to the next provider instead of burning
            # three attempts on each, which is what made the Aug 18 outage
            # slow as well as total.
            if e.code in (400, 401, 402, 403, 404):
                raise RuntimeError(f"HTTP {e.code} {detail[:120]}")
            if attempt < 2:
                print(f"      ⚠️  {model} retry {attempt+1}: HTTP {e.code} {detail[:80]}")
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(f"HTTP {e.code} {detail[:120]}")
        except Exception as e:
            if attempt < 2:
                print(f"      ⚠️  {model} retry {attempt+1}: {e}")
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(str(e))


def _call_ollama(prompt: str) -> str:
    """Call local Ollama API (llama3.1:8b) as final fallback. Free, unlimited, offline."""
    url = "http://localhost:11434/api/generate"
    payload = json.dumps({
        "model": "llama3.1:8b",
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.9, "num_predict": 2048},
    }).encode()

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json",
                # Documented header form; works for both AIza and AQ. keys
                "x-goog-api-key": key,
            })
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = json.loads(resp.read().decode())
                return data["response"].strip()
        except Exception as e:
            if attempt < 2:
                print(f"      ⚠️  Ollama retry {attempt+1}: {e}")
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(f"Ollama failed (is it running?): {e}")


def _score_hook(hook: str) -> int:
    """Heuristic hook quality score (1-10). No API call — instant.

    Rewards: specific numbers/money, personal pronouns, tool names, urgency.
    Penalizes: cliches, vague openers, questions without punch.
    """
    score = 5
    h = hook.lower().strip()

    # Hard penalize clichés — these kill retention
    cliches = [
        "did you know", "what if i told you", "have you ever", "imagine if",
        "fun fact", "believe it or not", "you won't believe", "shocking truth",
        "here's why", "this is why", "let me tell you", "in this video",
        "today i'm going to", "hey guys",
    ]
    for c in cliches:
        if c in h:
            score -= 3
            break

    # Reward personal threat / viewer involvement
    personal = ["you ", "your ", "we ", "our ", "us ", "i "]
    if any(p in h for p in personal):
        score += 2

    # Reward concrete numbers / money (specificity = credibility)
    if re.search(r'\$[\d,]+|\d+[kKxX%]|\d+', hook):
        score += 2

    # Reward declarative ending — confident statements stop scrolls
    if hook.rstrip().endswith(".") and not hook.rstrip().endswith("..."):
        score += 1

    # Penalize if it's too short (weak hook) or a plain question with no punch
    words = hook.split()
    if len(words) < 5:
        score -= 1
    if hook.strip().endswith("?") and len(words) < 8:
        score -= 1

    # Reward power language — curiosity vs affiliate depending on mode
    if MONETIZATION_ENABLED:
        power_words = [
            "free", "save", "replace", "kill", "stop", "waste", "paying",
            "$", "money", "revenue", "income", "profit", "automate",
            "secret", "nobody", "most people", "don't know", "hidden",
            "just dropped", "just launched", "right now", "already",
            "tool", "app", "software", "ai",
        ]
    else:
        # Curiosity/science power language — what actually makes a
        # science hook stop the scroll (modeled on the 740-view winner).
        power_words = [
            "universe", "reality", "physics", "scientists", "science",
            "death", "die", "dying", "kill", "dark", "infinite", "forever",
            "impossible", "never", "always", "secret", "hidden", "nobody",
            "most people", "actually", "truth", "wrong", "brain", "body",
            "blood", "space", "light", "time", "energy", "ancient", "alive",
            "billion", "trillion", "quadrillion", "should not", "shouldn't",
            "doesn't exist", "every", "right now", "inside you", "your body",
        ]
    if any(pw in h for pw in power_words):
        score += 1
    # Bonus: a concrete, specific noun-driven hook (two+ power signals)
    if sum(1 for pw in power_words if pw in h) >= 2:
        score += 1

    return max(1, min(score, 10))


def _call_llm(prompt: str) -> str:
    """Call an LLM, walking config.LLM_PROVIDERS until one answers.

    Every provider in that list is OpenAI-compatible, so adding a backup is
    a config entry plus a key — entries without a key are skipped, so this
    keeps working before any backup is configured.

    Why a chain at all: Groq alone silently stopped the channel for four days
    when it retired a model (2026-08-18), and Google's free tier has failed
    twice on this account. Rate limits get a short cooldown (per-minute
    limits recover); anything else moves straight to the next provider,
    because a dead model or bad key will never recover by waiting.

    Gemini is tried last and fails fast — kept only so a working key would
    slot back in automatically.
    """
    errors = []
    is_cloud = os.environ.get("CI", "").lower() == "true"

    def _is_rate_limit(err: str) -> bool:
        return "429" in err or "Too Many Requests" in err or "RESOURCE_EXHAUSTED" in err

    # Honour LLM_PRIMARY by moving that provider to the front
    chain = [p for p in LLM_PROVIDERS if p.get("key")]
    primary = (LLM_PRIMARY if "LLM_PRIMARY" in globals() else "").lower()
    chain.sort(key=lambda p: 0 if p["name"] == primary else 1)

    if not chain:
        print("      ⚠️  No LLM provider keys configured")

    for prov in chain:
        for attempt, wait in enumerate([0, 15, 30]):
            if wait:
                print(f"      ⏳ {prov['name']} cooldown {wait}s before retry {attempt}...")
                time.sleep(wait)
            try:
                if attempt == 0:
                    print(f"      🧠 {prov['name']} ({prov['model']})...")
                if prov.get("kind") == "gemini":
                    return _call_gemini(prompt, prov["key"], prov["model"])
                return _call_openai_compatible(
                    prompt, prov["url"], prov["key"], prov["model"],
                    prov.get("reasoning_effort", ""))
            except RuntimeError as e:
                msg = f"{prov['name']}: {e}"
                errors.append(msg)
                print(f"      ⚠️  {msg}")
                # Only a rate limit is worth waiting out; a retired model or
                # revoked key won't fix itself, so fall through immediately.
                if not _is_rate_limit(str(e)):
                    break

    # Ollama only makes sense locally — never works in GitHub Actions
    # runners (Ollama isn't installed). Skip it cleanly in cloud.
    if not is_cloud:
        try:
            print("      🔄 Switching to local Ollama (llama3.1:8b)...")
            return _call_ollama(prompt)
        except RuntimeError as e:
            errors.append(str(e))

    raise RuntimeError(f"All LLMs failed: {'; '.join(errors)}")


def _parse_json(text: str) -> dict:
    """Extract JSON from LLM response, handling markdown fences and control characters."""
    text = text.strip()
    if "```" in text:
        lines = text.split("\n")
        inside = False
        clean_lines = []
        for line in lines:
            if line.strip().startswith("```"):
                inside = not inside
                continue
            if inside:
                clean_lines.append(line)
        text = "\n".join(clean_lines)
    start, end = text.find("{"), text.rfind("}") + 1
    if start >= 0 and end > start:
        text = text[start:end]
    # Try strict parse first, fall back to lenient (handles control chars from local models)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(text, strict=False)


# ── Topic deduplication ───────────────────────────────────────────
_USED_TOPICS_FILE = BASE_DIR / "used_topics.json"

def _load_used_topics() -> list:
    if _USED_TOPICS_FILE.exists():
        try:
            return json.loads(_USED_TOPICS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []

def _save_used_topic(topic: str):
    topics = _load_used_topics()
    topics.append({"topic": topic, "date": datetime.now().isoformat()})
    topics = topics[-200:]
    _USED_TOPICS_FILE.write_text(json.dumps(topics, indent=2), encoding="utf-8")


# ── Feedback tracking + self-improving scripts ────────────────────
FEEDBACK_DIR = BASE_DIR / "feedback"
FEEDBACK_DIR.mkdir(exist_ok=True)
_UPLOADS_LOG      = FEEDBACK_DIR / "uploaded.json"
_TOP_PERFORMERS_F = BASE_DIR / "analyzer" / "top_performers.json"
_ANALYZER_DIR     = BASE_DIR / "analyzer"


def _log_upload(video_id: str, script: dict, title: str):
    """Record a successful upload so the feedback loop can pull 48hr stats later."""
    from datetime import timezone as _tz
    uploads = []
    if _UPLOADS_LOG.exists():
        try:
            uploads = json.loads(_UPLOADS_LOG.read_text(encoding="utf-8"))
        except Exception:
            pass
    uploads.append({
        "id": video_id,
        "title": title,
        # Store timezone-aware UTC timestamp so the 48hr feedback loop
        # can compare it correctly with datetime.now(timezone.utc)
        "uploaded_at": datetime.now(_tz.utc).isoformat(),
        "hook":   script.get("hook", ""),
        "script": script.get("script", ""),
        "topic":  script.get("topic", ""),
        "tags":   script.get("tags", []),
        # Track which affiliate was featured + archetype so the analyzer
        # can correlate revenue/views back to programs and content types
        "affiliate_program": script.get("affiliate_program", ""),
        "archetype":         script.get("archetype", ""),
        # Series identity — drives episode numbering and per-series readouts
        "series":            script.get("series", ""),
        "episode":           script.get("episode", 0),
        "voice":             script.get("voice", ""),
        # A/B arm for the visual-layer test (photos | videos | gameplay).
        # Group by this at the 72h readout.
        "visual_variant":    script.get("visual_variant", "photos"),
        # Logged so the hook scorer can eventually be VALIDATED against real
        # performance. It's a hand-written heuristic that has never been
        # checked for whether it actually predicts views or subscribers.
        "hook_score":        script.get("hook_score", 0),
        # Which opening treatment this video got (report.py compares them).
        "opening":           "v2" if OPENING_V2 else "v1",
        "word_count":        len(script.get("script", "").split()),
        # Public URL of the rendered mp4 on the monthly GitHub Release
        # (None if the archive failed). Read by compilations + cross-post.
        "render_url":        script.get("render_url"),
        "stats_fetched": False,
    })
    _UPLOADS_LOG.write_text(json.dumps(uploads, indent=2), encoding="utf-8")


def _archive_render(video_path: str) -> str | None:
    """Persist the rendered mp4 to a monthly GitHub Release; return its URL.

    Until 2026-09-12 no rendered Short survived a run: output/ is gitignored,
    CI runners are ephemeral, and create_video deletes the file after upload.
    Compilations (Phase 5) and Meta cross-posting (Phase 4, which needs a
    public video URL) both read from here.

    Non-fatal but loud. The YouTube upload must never be blocked by the
    archive; the weekly report counts records that are missing render_url.
    """
    if not RENDER_ARCHIVE_ENABLED:
        return None
    if not shutil.which("gh"):
        print("   ⚠️  Render archive skipped: gh CLI not on PATH")
        return None
    tag = f"renders-{datetime.now().strftime('%Y-%m')}"
    name = Path(video_path).name
    repo = ["-R", RENDER_ARCHIVE_REPO]
    try:
        if subprocess.run(["gh", "release", "view", tag, *repo],
                          capture_output=True, text=True, timeout=60).returncode != 0:
            c = subprocess.run(["gh", "release", "create", tag, *repo,
                                "--title", f"Renders {tag[8:]}",
                                "--notes", "Rendered Shorts, archived by the pipeline before the "
                                           "local file is deleted. Public repo, so these URLs are "
                                           "stable inputs for compilations and cross-posting."],
                               capture_output=True, text=True, timeout=60)
            if c.returncode != 0:
                print(f"   ⚠️  Render archive: could not create release {tag}: "
                      f"{c.stderr.strip()[:120]}")
                return None
        u = subprocess.run(["gh", "release", "upload", tag, video_path, *repo, "--clobber"],
                           capture_output=True, text=True, timeout=600)
        if u.returncode != 0:
            print(f"   ⚠️  Render archive upload failed: {u.stderr.strip()[:120]}")
            return None
    except Exception as e:
        print(f"   ⚠️  Render archive error: {str(e)[:120]}")
        return None
    url = f"https://github.com/{RENDER_ARCHIVE_REPO}/releases/download/{tag}/{name}"
    print(f"   📦 Archived render: {url}")
    return url


def _uploads_today() -> int:
    """Uploads so far in the channel's local day (CADENCE_TZ_OFFSET_HOURS).

    Used by the cadence guard in main(). Counted in local time, not UTC:
    the crons are pre-shifted for GitHub's measured ~4.5h queue delay, so
    a run can execute on either side of UTC midnight and still belong to
    the same broadcast day.
    """
    from datetime import timezone as _tz, timedelta as _td
    tz = _tz(_td(hours=CADENCE_TZ_OFFSET_HOURS))
    today = datetime.now(tz).date()
    n = 0
    if _UPLOADS_LOG.exists():
        try:
            for u in json.loads(_UPLOADS_LOG.read_text(encoding="utf-8")):
                ts = (u.get("uploaded_at") or "").replace("Z", "+00:00")
                if not ts:
                    continue
                dt = datetime.fromisoformat(ts)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=_tz.utc)
                if dt.astimezone(tz).date() == today:
                    n += 1
        except Exception:
            pass
    return n


# ── Analyzer brief + market intelligence ──────────────────────────

def _load_full_brief() -> dict:
    """Load the most recent analyzer report and return the full analysis dict.

    Returns a dict with keys: next_video_brief, market_pulse,
    competitor_intelligence, my_channel_diagnosis, content_opportunities.
    Returns empty dict if no report is found or it is stale (>24 hrs).
    """
    brief_db = _ANALYZER_DIR / "latest_brief.json"
    if not brief_db.exists():
        return {}
    try:
        data = json.loads(brief_db.read_text(encoding="utf-8"))
        generated = data.get("generated", "")
        if generated:
            from datetime import timezone as _tz
            gen_dt = datetime.fromisoformat(generated)
            # Make naive datetimes comparable
            if gen_dt.tzinfo is None:
                age_hrs = (datetime.now() - gen_dt).total_seconds() / 3600
            else:
                age_hrs = (datetime.now(_tz.utc) - gen_dt).total_seconds() / 3600
            if age_hrs > 24:
                print(f"   ⚠️  Analyzer brief is {age_hrs:.0f}hrs old — ignoring, run analyzer.py to refresh")
                return {}
        analysis = data.get("analysis", {})
        return analysis
    except Exception as e:
        print(f"   ⚠️  Could not load brief: {e}")
        return {}


def _build_market_intel_section(analysis: dict) -> str:
    """Format the analyzer's market intelligence as an LLM prompt block.

    This gives the script-writing LLM real, current data about what's
    working on YouTube this week — hook styles, viral triggers, competitor
    patterns, and your channel's specific weaknesses to fix.
    """
    if not analysis:
        return ""

    mp   = analysis.get("market_pulse", {})
    ci   = analysis.get("competitor_intelligence", {})
    diag = analysis.get("my_channel_diagnosis", {})

    lines = ["\n══ MARKET INTELLIGENCE (from today's YouTube analysis — calibrate every word to this) ══"]

    if mp.get("viral_trigger"):
        lines.append(f"VIRAL TRIGGER RIGHT NOW: {mp['viral_trigger']}")

    if mp.get("top_3_trending_hook_styles"):
        lines.append("HOOK STYLES CURRENTLY WINNING:")
        for s in mp["top_3_trending_hook_styles"]:
            lines.append(f"  • {s}")

    if mp.get("top_3_trending_topics"):
        topics = ", ".join(mp["top_3_trending_topics"])
        lines.append(f"TRENDING TOPICS THIS WEEK: {topics}")

    if mp.get("best_performing_content_type"):
        lines.append(f"BEST PERFORMING FORMAT: {mp['best_performing_content_type']}")

    if ci.get("their_secret"):
        lines.append(f"WHAT TOP COMPETITORS ARE DOING: {ci['their_secret']}")

    if ci.get("title_patterns"):
        lines.append("TITLE PATTERNS GETTING CLICKS: " + " | ".join(ci["title_patterns"]))

    if ci.get("hook_patterns"):
        lines.append("HOOK PATTERNS GETTING VIEWS: " + " | ".join(ci["hook_patterns"]))

    if diag.get("retention_problem"):
        lines.append(f"YOUR CHANNEL'S RETENTION PROBLEM TO FIX IN THIS VIDEO: {diag['retention_problem']}")

    if diag.get("my_gaps"):
        lines.append("YOUR CONTENT GAPS TO ADDRESS: " + " | ".join(diag["my_gaps"]))

    lines.append("══ END MARKET INTELLIGENCE — use the above to make every creative decision ══\n")
    return "\n".join(lines)


def _pop_content_opportunity(analysis: dict, used_topics: list) -> dict | None:
    """Return the highest-ranked unused content opportunity from the analyzer.

    Iterates content_opportunities in rank order and returns the first one
    whose topic hasn't been used yet. Returns None if all are used.
    """
    opportunities = analysis.get("content_opportunities", [])
    used_lc = {t["topic"].lower() for t in used_topics}
    for opp in sorted(opportunities, key=lambda x: x.get("rank", 99)):
        if opp.get("topic", "").lower() not in used_lc:
            return opp
    return None


def _load_top_performers() -> list:
    """Return top-performing video hooks/scripts for use as live few-shot examples."""
    if _TOP_PERFORMERS_F.exists():
        try:
            data = json.loads(_TOP_PERFORMERS_F.read_text(encoding="utf-8"))
            return [p for p in data.get("performers", []) if p.get("hook") and p.get("script")]
        except Exception:
            pass
    return []


# Markers that flag a past video as affiliate/sales content. Used to keep
# affiliate-era top performers out of the curiosity few-shot prompt so the
# reset content doesn't drift back toward "sell-y" scripts.
_AFFILIATE_TAINT = (
    "pinned comment", "link in", "$", "/mo", "/month", "free trial", "affiliate",
    "subscription", "cancel", "tool", "saas", "systeme", "beehiiv", "elevenlabs",
    "submagic", "fliki", "pictory", "canva", "subscribe",
)


def _is_affiliate_tainted(p: dict) -> bool:
    blob = f"{p.get('hook', '')} {p.get('script', '')}".lower()
    return any(m in blob for m in _AFFILIATE_TAINT)


# Phase 0 science few-shot — the exact curated examples from the build that
# pulled 312 avg views/video. Used as the curiosity fallback.
_CURIOSITY_STATIC_EXAMPLES = """PROVEN VIRAL SCRIPTS — study and replicate their structure, then write something equally powerful:

--- EXAMPLE 1 (2.3M views, 94% completion rate) ---
HOOK: "Your body is making a decision right now that will kill you in 40 years."
SCRIPT: "Your body is making a decision right now that will kill you in 40 years. Every meal you eat trains your immune system. Right now, chronic inflammation is quietly destroying your arteries — one molecule at a time. It takes 30 years to accumulate. By the time you feel symptoms, half the damage is done. The terrifying part? The foods triggering it taste incredible. Sugar. Seed oils. Ultra-processed carbs. Your immune system treats them like a slow invasion. Every bite fans the fire. The damage started years ago. And your body is making that decision right now."
WHY IT WORKS: Opens with a personal threat, builds dread through specificity, loops perfectly.

--- EXAMPLE 2 (5.1M views, 96% completion rate) ---
HOOK: "There is a version of you that never existed, and it almost did."
SCRIPT: "There is a version of you that never existed, and it almost did. Your mother released 400 eggs in her lifetime. Your father produced 525 billion sperm. The odds of the exact sperm meeting the exact egg that became you: one in 400 quadrillion. But it gets darker. Every ancestor you have ever had survived war, plague, famine, and predators — for 3.8 billion years straight. One death, anywhere in that chain, and you vanish. You are the result of the most improbable victory streak in the history of the universe. And yet — there is still a version of you that never existed."
WHY IT WORKS: Mathematical escalation creates awe, loop forces rewatch.

--- EXAMPLE 3 (3.7M views, 91% completion rate) ---
HOOK: "The universe should not exist. Physics says so."
SCRIPT: "The universe should not exist. Physics says so. At the Big Bang, matter and antimatter were created in equal amounts. They should have annihilated each other — perfectly, completely, leaving nothing. Not even darkness. Just void. But for every billion antimatter particles, there was one extra matter particle. One. That asymmetry is the only reason stars, planets, and you exist. Scientists have no explanation. The Standard Model — our best theory of reality — predicts a universe of pure emptiness. The universe should not exist. And yet here you are, proof that physics is missing something."
WHY IT WORKS: Opens with a paradox, ends with awe, leaves viewer questioning everything."""


# Legacy affiliate few-shot — used only while MONETIZATION_ENABLED is True.
_AFFILIATE_STATIC_EXAMPLES = """PROVEN VIRAL SCRIPTS — study and replicate their structure, then write something equally powerful:

--- EXAMPLE 1 (1.8M views, 92% completion rate) — TOOL REVIEW ---
HOOK: "This free AI tool just replaced my $500/month video editor."
SCRIPT: "This free AI tool just replaced my $500/month video editor. It's called Pictory, and it turns any blog post or script into a fully edited video in 3 minutes. Drop in your text. It picks the visuals. Adds captions. Picks music. Done. I tested it against Premiere Pro on the same script. Pictory finished in 2 minutes 40 seconds. Premiere took me 3 hours. The quality gap? Honestly smaller than I expected. For YouTube Shorts and social clips, it's not even close. I cancelled my Adobe subscription the same day. Link's in the pinned comment if you want to try it free."
WHY IT WORKS: Opens with dollar amount saved, names the tool naturally, ends with soft CTA.

--- EXAMPLE 2 (2.4M views, 94% completion rate) — MONEY HACK ---
HOOK: "I automated my entire YouTube channel for $0 per month."
SCRIPT: "I automated my entire YouTube channel for $0 per month. No editing. No scripting. No uploads. Everything is handled by 3 free AI tools working together. Tool one writes the script using Google Gemini — free. Tool two generates the voiceover with Edge TTS — free. Tool three assembles the video with FFmpeg — free. One Python command. Hit enter. A finished YouTube Short appears on my channel 4 minutes later. I've uploaded 200 videos this way. Zero manual effort after the first setup. The craziest part? The channel now makes more than my day job. Same three free tools. Link in the pinned comment."
WHY IT WORKS: $0 repeated, escalating reveal of automation stack, relatable outcome.

--- EXAMPLE 3 (1.5M views, 89% completion rate) — TOOL COMPARISON ---
HOOK: "Stop paying for Canva Pro. This free alternative does everything."
SCRIPT: "Stop paying for Canva Pro. This free alternative does everything. It's called Photopea. Same interface. Same features. No watermarks. No subscription. Here's what most people don't know — Photopea supports PSD files, layers, masks, and even Illustrator files. Canva can't do any of that. I tested both on the same thumbnail design. Photopea exported at higher quality. Canva added compression artifacts. The only advantage Canva has is templates. But Photopea has AI generation now. Free. No credit card. No trial that expires. Just the tool. You're welcome."
WHY IT WORKS: Opens by attacking a known paid tool, comparison creates drama, confident ending."""


def _build_few_shot_examples() -> str:
    """Build the few-shot section of the script prompt.

    Uses real top-performing videos when available (self-improving),
    otherwise falls back to curated static examples. In curiosity mode
    (MONETIZATION_ENABLED=False) affiliate-era performers are filtered
    out so the prompt can't drift back toward sales scripts.
    """
    performers = _load_top_performers()

    if performers and not MONETIZATION_ENABLED:
        performers = [p for p in performers if not _is_affiliate_tainted(p)]

    # Need at least 2 clean real examples to use the dynamic path
    if performers and len(performers) >= 2:
        lines = ["YOUR ACTUAL TOP PERFORMING VIDEOS — study and replicate their style, tone, and structure:\n"]
        for i, p in enumerate(performers[:3], 1):
            views = p.get("views", 0)
            eng   = p.get("engagement_rate", 0)
            lines.append(f"--- YOUR TOP VIDEO #{i} ({views:,} views | {eng}% engagement) ---")
            lines.append(f'HOOK:   "{p["hook"]}"')
            lines.append(f'SCRIPT: "{p["script"][:500]}..."')
            lines.append(f"WHY IT WORKED: This is a real video from your channel that outperformed — replicate its energy.\n")
        return "\n".join(lines)

    # Static fallback — curiosity science when monetization is off, else affiliate
    return _AFFILIATE_STATIC_EXAMPLES if MONETIZATION_ENABLED else _CURIOSITY_STATIC_EXAMPLES


def _pick_featured_program(used_topics: list) -> str:
    """Pick the next affiliate to feature using least-recently-used rotation.

    Looks at the last 10 uploads and picks whichever PRIORITY_PROGRAM
    has been featured least recently. Prevents the random.choice() bias
    that was concentrating impressions on one program.
    """
    if not PRIORITY_PROGRAMS:
        return ""

    # Build recency map from feedback log (newer = larger index)
    recency = {p: -1 for p in PRIORITY_PROGRAMS}
    try:
        if _UPLOADS_LOG.exists():
            uploads = json.loads(_UPLOADS_LOG.read_text(encoding="utf-8"))
            for i, u in enumerate(uploads[-20:]):
                p = u.get("affiliate_program", "")
                if p in recency:
                    recency[p] = i
    except Exception:
        pass

    # Lowest recency wins (never-used = -1, oldest used = small int)
    return min(recency, key=recency.get)


def _pick_topic_angle(program: str, product: dict, used_topics: list) -> str | None:
    """Pick the next-up topic angle for this product, skipping ones already used."""
    angles = product.get("topic_angles", [])
    if not angles:
        return None

    used_lc = {t.get("topic", "").lower() for t in used_topics}
    # Also check against angles already used recently for THIS program
    for angle in angles:
        if angle.lower() not in used_lc and not any(angle.lower() in u for u in used_lc):
            return angle

    # All angles used recently — return the oldest one (cycle restart)
    return angles[0] if angles else None


def _build_product_fact_sheet(program: str, product: dict) -> str:
    """Render a structured fact sheet so the LLM cannot hallucinate the product."""
    if not product:
        return ""

    features_str = "\n  - ".join(product.get("key_features", []))
    angles_str = "\n  - ".join(product.get("topic_angles", []))

    return f"""━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🎯 PRODUCT FACT SHEET — YOU MUST FEATURE THIS PRODUCT
   (program key: {program})
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

NAME: {product.get('name', program)}
CATEGORY: {product.get('category', '')}

WHAT IT ACTUALLY DOES (do NOT invent features beyond this):
{product.get('what_it_does', '')}

TARGET AUDIENCE (write FOR these people):
{product.get('audience', '')}

REAL FEATURES (only mention these):
  - {features_str}

PAIN IT SOLVES (lead with this in the hook):
{product.get('pain_solved', '')}

PRICING:
{product.get('pricing', '')}

PROVEN TOPIC ANGLES (your script must align with the chosen one):
  - {angles_str}

⚠️  HARD CONSTRAINTS:
  - Do NOT claim {product.get('name', program)} does anything outside the
    "WHAT IT ACTUALLY DOES" description. No hallucinated features.
  - The script must make sense to someone who already uses this product.
  - Set "affiliate_program" in your output to exactly: "{program}"
"""


def generate_script(topic: str = None) -> dict:
    """Dispatch to the active content mode.

    RESET (2026-05-31): the channel is reverting to pure curiosity
    content (see RESET_BUILD_SPEC.md). The affiliate / product-first
    generator is preserved but dormant behind MONETIZATION_ENABLED.

      MONETIZATION_ENABLED=False → curiosity flow (restored Phase 0)
      MONETIZATION_ENABLED=True  → legacy product-first affiliate flow
    """
    if MONETIZATION_ENABLED:
        return _generate_script_monetized(topic)
    return _generate_script_curiosity(topic)


def _generate_once(prompt: str, attempts: int = 3) -> dict:
    """Generate the script once. Retries ONLY on unparseable output.

    Replaces the old `_generate_with_hook_gate`, which regenerated the whole
    script up to 4 times chasing `_score_hook` >= 7. Measured 2026-08-23,
    that gate was selecting on noise:
      - r = -0.06 (p=0.86) against real 3-second retention, n=11 videos
      - sd = 1.22 over 150 logged hooks; 39% scored exactly 7
      - two of its four rules fired on <5% of hooks, leaving little more
        than "contains a digit" + "contains the word you"
    It missed its target on ~49% of runs, so it cost ~3 extra generations
    half the time and bought nothing measurable. That call budget moved to
    `_critique_and_revise`, which edits the writing instead of re-rolling it.

    The retry loop is kept for PARSE failures only — the old gate provided
    that resilience as a side effect, and a bare single call would have made
    one malformed response fatal.

    `hook_score` is still computed and logged so the feedback record stays
    continuous across the change, but it no longer decides anything.
    """
    last_err = None
    for attempt in range(attempts):
        try:
            data = _parse_json(_call_llm(prompt))
        except (json.JSONDecodeError, ValueError, KeyError, TypeError) as e:
            last_err = e
            print(f"   ⚠️  Unparseable script JSON (try {attempt + 1}/{attempts}): {str(e)[:80]}")
            continue
        if not isinstance(data, dict) or not (data.get("script") or "").strip():
            last_err = ValueError("no 'script' field in response")
            print(f"   ⚠️  Script field missing (try {attempt + 1}/{attempts})")
            continue
        data["hook_score"] = _score_hook(data.get("hook", ""))
        print(f"   📊 Hook score {data['hook_score']}/10 (logged only — no longer gates)")
        return data
    raise RuntimeError(
        f"Script generation returned no usable JSON after {attempts} tries: {last_err}"
    )


def _critique_and_revise(data: dict) -> dict:
    """Second LLM pass: find the single weakest line and rewrite it.

    This is where the old hook-gate's call budget went. The gate threw away
    entire scripts to chase a keyword score; this keeps everything that
    already works and repairs only the worst line.

    Aimed at the measured trough. Averaging the full 100-point retention
    curve across 57 videos (2026-08-23) gives a clean U against peers:

        1% of runtime    0.538   (opening already beats peers)
        36% of runtime   0.382   <- trough
        100% of runtime  0.579   (ending already beats peers)

    The steepest absolute drop-off sits around 6-9s, which in a ~26s script
    is words 15-25 - lines 2-4, the stretch just after the hook. Notably the
    generation prompt specified the opening line in detail and the ending in
    detail, and said nothing at all about this window.

    CAVEAT, deliberately recorded: the trough LOCATION is solid (57 averaged
    curves), but no text feature explains it. Nine were tested and none
    cleared p=0.26. The best remaining signal is full stops in the 6-9.5s
    window: r=+0.22, p=0.098, monotonic (0 stops -> 0.246 mean loss,
    1 -> 0.290, 2 -> 0.365). Suggestive, NOT proven. The wording below acts
    on it because it is cheap and reversible, not because it is established.
    Retention is instrumented now, so this is measurable in ~3 weeks - check
    before trusting it.

    An earlier n=11 read said the hook was the weak spot and was wrong: that
    subset was filtered to >=100 views, which selects for videos whose body
    holds up. See LESSONS.md 3c.

    Deliberately ONE line. A whole-script rewrite loses the parts that work,
    and every extra edit is another chance for the model to invent a fact —
    the exact failure `_fix_verbatim_loop` already had to defend against.
    Runs BEFORE the loop repair, since it can change the first or last line.
    """
    if not CRITIQUE_AND_REVISE:
        return data

    sents = _sentences(data.get("script") or "")
    if len(sents) < 3:
        return data  # too short for "weakest line" to mean anything

    numbered = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(sents))
    prompt = (
        f"You are a ruthless script editor for a ~35-second science Short.\n\n"
        f"SCRIPT (one sentence per line):\n{numbered}\n\n"
        f"Exactly ONE line is the weakest — the one most likely to make a viewer "
        f"swipe away. This channel loses viewers in the first 10 seconds; the ending "
        f"already works. Weight lines 2-4 most heavily: a line there that stacks short closed "
        f"sentences, re-poses the question the hook already asked, or states "
        f"something abstract instead of concrete is the weakest line. Pick line 1 "
        f"only if the opening is genuinely vague.\n\n"
        f"Rewrite that ONE line so it is sharper, more concrete and more specific.\n"
        f"RULES:\n"
        f"- ⛔ Introduce NO new facts, numbers, mechanisms or terminology. Use ONLY "
        f"what the script already establishes. Rephrasing is allowed; inventing is not.\n"
        f"- Keep it close to the original length — never more than a few words longer.\n"
        f"- Plain spoken English. Banned openers: 'did you know', 'imagine if', "
        f"'what if I told you', 'believe it or not'.\n"
        f"- Do not say subscribe or follow.\n\n"
        f'Return ONLY JSON: {{"line": <line number>, "replacement": "<new sentence>"}}'
    )

    try:
        out = _parse_json(_call_llm(prompt))
        idx = int(out.get("line", 0)) - 1
        new = (out.get("replacement") or "").strip().strip('"').split("\n")[0].strip()
    except Exception as e:
        print(f"   ⚠️  Critique pass failed ({str(e)[:60]}) — keeping original script")
        return data

    if not (0 <= idx < len(sents)) or not new:
        print("   ⚠️  Critique returned an unusable line — keeping original script")
        return data

    old = sents[idx]
    ow, nw = len(old.split()), len(new.split())
    # Length guard: a much longer line eats the runtime budget, a much
    # shorter one usually means the model dropped the substance.
    if nw < 3 or nw > max(ow + 5, int(ow * 1.5)):
        print(f"   ⚠️  Rewrite length off ({ow}w → {nw}w) — keeping original line")
        return data
    if new.lower().rstrip(".!?") == old.lower().rstrip(".!?"):
        print("   ✅ Critique found nothing to change")
        return data

    revised = sents[:]
    revised[idx] = new
    trial = " ".join(revised)

    # Don't let the edit create the very problem _fix_verbatim_loop exists for.
    if _loop_overlap(trial) >= 0.5 and _loop_overlap(" ".join(sents)) < 0.5:
        print("   ⚠️  Rewrite made the ending echo the hook — keeping original line")
        return data

    data["script"] = trial
    if idx == 0:
        data["hook"] = new          # script starts with the hook; keep them in sync
    if idx == len(sents) - 1:
        data["loop_point"] = new
    where = "hook" if idx == 0 else f"line {idx + 1}"
    print(f"   ✍️  Revised {where}: {new[:70]}")
    data["revised_line"] = idx
    return data


def _sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if len(s.split()) >= 3]


def _loop_overlap(script: str) -> float:
    """Word overlap between the first and last sentence (0-1)."""
    s = _sentences(script)
    if len(s) < 2:
        return 0.0
    a, b = set(s[0].lower().split()), set(s[-1].lower().split())
    return len(a & b) / max(len(a | b), 1)


def _fix_verbatim_loop(data: dict, threshold: float = 0.5) -> dict:
    """Rewrite the closing line when it just replays the opening.

    The prompt used to ask the script to "loop back to the hook" and the
    model took that literally — measured at 4 of 6 scripts repeating the
    opening word-for-word, which a viewer called out ("You said the same
    thing like 3 times"). In a ~35s script that's a third of the runtime
    spent saying nothing new. Prompt wording alone doesn't reliably stop it,
    so this repairs the final sentence with one cheap targeted call.
    """
    script = data.get("script", "")
    overlap = _loop_overlap(script)
    if overlap < threshold:
        return data

    sents = _sentences(script)
    print(f"   🔁 Closing line repeats the hook ({overlap:.0%}) — rewriting it")
    body = " ".join(sents[:-1])
    prompt = (
        f'This short science script ends by repeating its own opening line.\n\n'
        f'FULL SCRIPT (without the bad ending):\n"{body}"\n\n'
        f'OPENING LINE: "{sents[0]}"\n\n'
        f'Write ONE replacement closing sentence that resolves or sharpens the '
        f'idea and moves the thought forward.\n'
        f'RULES:\n'
        f'- Never reuse the opening line\'s wording\n'
        f'- ⛔ Introduce NO new facts, mechanisms or terminology. Use ONLY what '
        f'the script above already established. Do not invent capabilities '
        f'(e.g. do not claim an animal uses sonar if the script never said so).\n'
        f'- Max 14 words. Do not say subscribe or follow.\n'
        f'Return ONLY the sentence, no quotes, no preamble.'
    )
    try:
        new_last = _call_llm(prompt).strip().strip('"').split("\n")[0].strip()
        # Guard the repair itself: reject a fix that is empty, too long, or
        # still just the hook again.
        if new_last and len(new_last.split()) <= 20:
            trial = " ".join(sents[:-1] + [new_last])
            if _loop_overlap(trial) < threshold:
                data["script"] = trial
                data["loop_point"] = new_last
                print(f"   ✅ New ending: {new_last[:70]}")
                return data
        print("   ⚠️  Rewrite still echoed the hook — dropping the closing line instead")
    except Exception as e:
        print(f"   ⚠️  Loop rewrite failed ({e}) — dropping the closing line instead")

    # Fallback: a script that simply stops is better than one that repeats.
    if len(sents) >= 3:
        data["script"] = " ".join(sents[:-1])
    return data


def _ensure_hook_spoken(data: dict) -> dict:
    """Make the narration actually START with the hook.

    The prompt returns `hook` and `script` separately and nothing checked
    they agreed: by Nov-Dec 2026 only ~37% of scripts opened with their own
    hook (90% in Jul-Aug). The rest opened on scene-setting and the hook was
    never heard or seen. Also strips "!" from the hook: hooks with one
    measured worse in the first 3s (0.383 vs 0.454, n=12 vs 165).
    """
    hook = re.sub(r"\s*!+(?=\s|$)", ".", (data.get("hook") or "").strip().strip('"'))
    script = (data.get("script") or "").strip()
    if not hook or not script:
        return data
    if hook[-1] not in ".?…":
        hook += "."

    def toks(t):
        return re.findall(r"[a-z0-9]+", t.lower())

    h = toks(hook)
    # Compare against as many opening sentences as the hook has (it may be two).
    n = max(1, len(re.findall(r"[.!?…](?=\s|$)", hook)))
    parts = re.split(r"(?<=[.!?…])\s+", script)
    lead, rest = " ".join(parts[:n]), " ".join(parts[n:])
    a, b = set(h), set(toks(lead))
    if a and len(a & b) / len(a | b) >= 0.6:
        # Same line, maybe lightly reworded: speak the hook, don't say it twice.
        data["script"] = f"{hook} {rest}".strip()
    elif toks(script)[:len(h)] != h:
        print(f"   🎣 Hook was missing from the narration — now spoken first: {hook[:60]}")
        data["script"] = f"{hook} {script}"
    data["hook"] = hook
    return data


def _finalize_script(data: dict) -> dict:
    """Shared post-processing: repair a repeated closing line, save the topic
    for dedup, build caption lines.

    Order matters: critique-and-revise runs first (it can rewrite the first
    or last line), then the loop repair judges the result, then captions are
    built from the final text.
    """
    if OPENING_V2:
        data = _ensure_hook_spoken(data)
    data = _critique_and_revise(data)
    data = _fix_verbatim_loop(data)
    _save_used_topic(data.get("topic", "unknown"))
    words = data["script"].split()
    data["caption_lines"] = [
        " ".join(words[i:i + CAPTION_WORDS_PER_LINE])
        for i in range(0, len(words), CAPTION_WORDS_PER_LINE)
    ]
    print(f"   ✅ \"{data['title']}\" — {len(words)} words")
    return data


# ── Curiosity archetypes (B3): how each one shapes the script ──
# Keys should match config.CONTENT_ARCHETYPES. Unknown keys fall back
# to a generic curiosity instruction so the pipeline never breaks if
# the archetype list and this map drift.
_CURIOSITY_ARCHETYPE_INSTRUCTIONS = {
    "mind_blowing_fact":   "Reveal a single, true, genuinely astonishing fact. Build to it, then hit it. The viewer should immediately want to tell someone.",
    "how_does_it_work":    "Explain how something surprising actually works, step by step, in plain vivid language. Demystify it so the viewer feels smarter in 35 seconds.",
    "unsolved_mystery":    "Pose a real unsolved question (science, history, the universe) and walk through why it's so baffling. End on the open mystery, not a neat answer.",
    "counterintuitive_truth": "Take ONE specific, widely-held belief and show why the truth is the opposite, with a concrete real fact. Name the exact belief and the exact surprising truth — never vague ('the hidden truth about reality' is banned). E.g. 'You are not solid — atoms are 99.9999% empty space.'",
    "what_if":             "Explore ONE vivid, concrete 'what if' grounded in real science, with a specific named scenario and a specific consequence (not abstract). Stay scientifically honest. E.g. 'What if you fell into the ocean's deepest point — the pressure would crush you to half your size.'",
}
_CURIOSITY_FALLBACK_INSTRUCTION = (
    "Reveal something true and genuinely fascinating about the topic — the kind of "
    "fact or idea that stops the scroll and makes the viewer want to share it."
)

# Archetype selection weights (from config; empty dict → uniform).
try:
    _ARCHETYPE_WEIGHTS = dict(CONTENT_ARCHETYPE_WEIGHTS)
except NameError:
    _ARCHETYPE_WEIGHTS = {}


_LONGFORM_LOG = BASE_DIR / "feedback" / "longform.json"


def _latest_longform() -> dict | None:
    """Most recent published long-form video, for the Shorts bridge."""
    if not LONGFORM_ENABLED:
        return None  # paused: never send Shorts viewers to a stale or duplicate documentary
    try:
        entries = json.loads(_LONGFORM_LOG.read_text(encoding="utf-8"))
    except Exception:
        return None
    for e in reversed(entries):
        vid = (e.get("id") or "").strip()
        if vid and vid != "local":
            return {"id": vid, "title": e.get("title", "the latest deep dive")}
    return None


def _build_bridge_comment(script: dict) -> str | None:
    """Pinned comment pointing Shorts viewers at the weekly documentary.

    The pinned comment is the clickable surface on Shorts (description
    links stopped being clickable there in 2024), and it costs nothing in
    retention because it never touches the video.
    """
    lf = _latest_longform()
    if not lf:
        return None
    series = script.get("series", "")
    line = f"Full documentary: {lf['title']} 👇\nhttps://youtube.com/watch?v={lf['id']}"
    if series:
        line += f"\n\n{series} drops daily. New deep dive every Sunday."
    return line


def _series_for(archetype: str) -> dict:
    """Series identity (voice/captions/structure/title) for an archetype."""
    try:
        return CONTENT_SERIES.get(archetype, DEFAULT_SERIES)
    except NameError:
        return {"name": "", "voice": VOICE, "rate": VOICE_RATE,
                "caption_hex": "&H0000FFFF", "promise": "", "structure": ""}


def _episode_number(series_name: str) -> int:
    """Next episode number for a series, counted from the upload log."""
    if not series_name:
        return 0
    try:
        uploads = json.loads(_UPLOADS_LOG.read_text(encoding="utf-8"))
        return sum(1 for u in uploads if u.get("series") == series_name) + 1
    except Exception:
        return 1


def _pick_curiosity_domain(used: list) -> str:
    """Rotate curiosity domains: pick one NOT used in the last few videos.

    Keeps topics from collapsing onto the same subject (the batch did
    'black holes' 4 of 8 times). Matches recent topic strings against
    domain keywords and prefers a domain that hasn't appeared lately.
    """
    domains = list(CURIOSITY_DOMAINS) if CURIOSITY_DOMAINS else []
    if not domains:
        return ""

    recent_blob = " ".join(t.get("topic", "").lower() for t in used[-8:])
    # First keyword of each domain (rough subject) for recency matching
    def _key(d: str) -> str:
        return re.split(r"[ &(,]", d.strip())[0].lower()

    fresh = [d for d in domains if _key(d) not in recent_blob]
    pool = fresh or domains
    return random.choice(pool)


def _recent_subjects(used: list, n: int = 15) -> str:
    """Comma list of recent topics to explicitly ban for variety."""
    subs = [t.get("topic", "") for t in used[-n:] if t.get("topic")]
    return ", ".join(subs) if subs else "none yet"


# Content words to ignore when comparing topic subjects for repetition.
# These are FRAMING words that appear across unrelated topics — matching on
# them would reject fresh subjects. Real subject nouns must NOT be listed.
_SUBJECT_STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "to", "is", "are", "what", "why",
    "how", "if", "you", "your", "and", "or", "for", "with", "that", "this",
    "happens", "get", "stuck", "into", "inside", "vs", "mystery", "mysteries",
    "survival", "truth", "secret", "secrets", "myth", "facts", "fact",
    # Added 2026-07-25: recurring title/framing words that were letting
    # real subject repeats hide (they matched on the framing, not the noun).
    "dark", "darkest", "hidden", "forbidden", "knowledge", "revealed",
    "science", "unknown", "strange", "weird", "amazing", "shocking",
    "explained", "behind", "real", "reality", "world", "universe",
    "discovery", "discovered", "found", "baffling", "unexplained",
    "phenomenon", "phenomena", "effect", "theory", "question", "questions",
}


def _subject_recently_used(topic: str, used: list, n: int = 20) -> bool:
    """True if `topic` shares a meaningful keyword with a recent topic.

    Catches subject-level repeats that exact-string dedup misses
    (e.g. "Black Hole Survival" vs "stuck in a black hole?" both → "black hole").

    Window widened 6 → 20 on 2026-07-25. Measured leak at n=6: "Ball
    Lightning" ran twice 9 days apart and both flopped (13 and 34 views —
    the two worst in the cohort); "black holes" recurred across 7 videos
    (median 98). Repeats reliably underperform, so the lookback now spans
    ~3 weeks of daily uploads.
    """
    def keys(s: str) -> set:
        words = re.findall(r"[a-z]+", s.lower())
        return {w for w in words if len(w) > 3 and w not in _SUBJECT_STOPWORDS}

    new_keys = keys(topic)
    if not new_keys:
        return False
    for t in used[-n:]:
        if new_keys & keys(t.get("topic", "")):
            return True
    return False


def _generate_script_curiosity(topic: str = None) -> dict:
    """CURIOSITY content path (restored & upgraded from Phase 0).

    No affiliate, no product, no CTA. Topics come from, in priority order:
      1. An explicit `topic` argument
      2. The analyzer brief (seeded from science/curiosity channels)
      3. A curiosity archetype + the channel niche, LLM-generated
    """
    target_words = int(TARGET_DURATION * WORDS_PER_SECOND)

    used = _load_used_topics()
    used_list = "\n".join(f"- {t['topic']}" for t in used[-50:]) if used else "None yet."

    # Pick a curiosity archetype — weighted toward proven winners
    # (unsolved_mystery / how_does_it_work) with a small exploration
    # slice on the rest. Falls back to uniform if weights are missing.
    if CONTENT_ARCHETYPES:
        # A weight of 0 disables an archetype (see config). If every weight
        # is 0 or missing, fall back to uniform so we never crash on a
        # zero-total weight vector.
        _weights = [max(0, _ARCHETYPE_WEIGHTS.get(a, 1)) for a in CONTENT_ARCHETYPES]
        if sum(_weights) <= 0:
            _weights = [1] * len(CONTENT_ARCHETYPES)
        archetype = random.choices(CONTENT_ARCHETYPES, weights=_weights, k=1)[0]
    else:
        archetype = "unsolved_mystery"
    archetype_instruction = _CURIOSITY_ARCHETYPE_INSTRUCTIONS.get(
        archetype, _CURIOSITY_FALLBACK_INSTRUCTION
    )

    # Series identity: each archetype is a named show with its own
    # narrator, caption colour and script shape (anti-template + gives
    # viewers something to subscribe TO).
    series = _series_for(archetype)
    series_name = series.get("name", "")
    series_structure = series.get("structure", "") or archetype_instruction

    # Anti-repetition: rotate to a domain not used recently + ban recent subjects
    domain = _pick_curiosity_domain(used)
    recent_subjects = _recent_subjects(used)

    # ── Topic selection ────────────────────────────────────────────
    if not topic:
        # Take the first usable analyzer suggestion. The analyzer now
        # returns backups as well as a primary, because a single stale
        # suggestion used to discard the whole analysis (~10 of 12 runs).
        candidates = []
        try:
            from analyzer import get_brief_candidates
            candidates = get_brief_candidates() or []
        except Exception:
            try:
                from analyzer import get_latest_brief
                one = get_latest_brief() or {}
                candidates = [one] if one.get("topic") else []
            except Exception:
                candidates = []

        # A suggestion is usable only if it is non-affiliate AND not a
        # repeat of a recent subject. The affiliate check catches Phase-1
        # residue; the recency check catches the niche's greatest hits.
        brief, brief_topic, brief_is_clean = {}, "", False
        for cand in candidates:
            c_topic = cand.get("topic", "")
            c_blob = {"hook": cand.get("hook", ""), "script": c_topic}
            if not c_topic:
                continue
            if _is_affiliate_tainted(c_blob):
                print(f"   🚫 Brief candidate affiliate-tainted: \"{c_topic}\"")
                continue
            if _subject_recently_used(c_topic, used):
                print(f"   🔁 Brief candidate repeats a recent subject: \"{c_topic}\"")
                continue
            brief, brief_topic, brief_is_clean = cand, c_topic, True
            break

        if brief_is_clean:
            print(f"   📊 Using Analyzer brief: {brief_topic}")
            topic_part = (
                f'The topic is: "{brief_topic}"\n'
                f'Suggested hook direction: "{brief.get("hook", "")}"\n'
                f'Script direction: {brief.get("script_direction", "")}'
            )
        else:
            # Per-candidate rejection reasons were already logged above.
            if candidates:
                print(f"   ⚠️  All {len(candidates)} analyzer suggestion(s) unusable")
            print(f"   🧪 Fresh curiosity topic — domain: {domain}")
            topic_part = (
                f'Pick a UNIQUE, surprising, genuinely curiosity-provoking topic from '
                f'THIS DOMAIN: {domain}.\n'
                f'It must be something people are intrinsically curious about and would '
                f'stop scrolling to learn. Absolutely NO software, apps, AI tools, '
                f'business, money, or productivity topics.\n'
                f'⛔ DO NOT make a video about any of these recently-covered subjects '
                f'(pick something clearly different): {recent_subjects}.\n'
                f'Especially avoid black holes unless you have a genuinely novel angle.'
            )
    else:
        topic_part = f'The topic is: "{topic}"'

    # ── Image prompts (only when the slideshow is the visual source) ─
    image_prompt_instructions = ""
    image_prompt_json = ""
    if not USE_BACKGROUND_VIDEO:
        if IMAGE_SOURCE == "pexels":
            # Short, concrete search queries for a stock-photo library.
            image_prompt_instructions = f'''
Also generate {IMAGES_PER_VIDEO} STOCK-PHOTO SEARCH QUERIES, one per beat of
the script (they play as a slideshow with slow pan-zoom). These are fed to a
stock photo library, so:
- Use SHORT, CONCRETE visual subjects of 1-3 words (e.g. "black hole",
  "galaxy", "human brain", "ocean depths", "lightning storm", "dna")
- Each query must match the concrete thing the narration describes at that beat
- Prefer dramatic, cinematic natural/scientific subjects that exist as photos
- Queries 1-{OPENING_BEATS} all play in the FIRST 10 SECONDS, about {OPENING_BEAT_SEC:g}s each. They must
  show the actual subject of the hook and second sentence, from different angles
- Query 1 is the first frame: the hook's subject itself, instantly recognisable
- If the real subject is too rare or tiny for stock footage (e.g. a tardigrade),
  query its closest real-world setting or tool ("microscope", "moss macro")
- NO sentences, NO abstract concepts, NO text/UI/logos, NO specific named people'''
        else:
            image_prompt_instructions = f'''
Also generate {IMAGES_PER_VIDEO} image prompts for AI-generated visuals,
one per beat of the script (they play as a slideshow with slow pan-zoom).
- Image 1 MUST be the most visually ARRESTING (it's the first frame — it stops the swipe)
- Each prompt should illustrate what the narration is describing at that moment
- Style: dark cinematic, high contrast, deep blues/purples, hyper-realistic
- Think: cosmic scales, microscopic zooms, impossible physics visualized, dramatic lighting
- NO text, NO watermarks, NO realistic human faces'''
        image_prompt_json = ',\n    "image_prompts": [' + ", ".join(
            f'"query{n + 1}"' for n in range(IMAGES_PER_VIDEO)) + "]"

    prompt = f"""You are the world's most viral YouTube Shorts scriptwriter. Your scripts have generated billions of views by making people feel awe, curiosity, and the urge to share.

CONTENT ARCHETYPE FOR THIS VIDEO: {archetype.upper().replace('_', ' ')}
{archetype_instruction}

{topic_part}

Write a {TARGET_DURATION}-second script (~{target_words} words).
Language: {LANGUAGE}. Tone: {CONTENT_TONE}.

TOPICS ALREADY USED — DO NOT REPEAT THESE:
{used_list}

{_build_few_shot_examples()}

THE OPENING LINE (first 2-3 seconds — decides everything):
- Open with a JARRING, disruptive statement that stops the scroll
- NEVER start with "Did you know", "What if I told you", or any cliche
- Be CONCRETE and SPECIFIC, not vague. It must name a real, vivid thing
  or pose a sharp, irresistible question.
  GOOD (specific, makes you NEED the answer):
    • "Fire a gun on the Moon and the bullet could hit you in the back."
    • "A radio telescope caught a 72-second signal in 1977. It never came back."
    • "A storm on Saturn has six straight sides, and it is wider than Earth."
  BAD (vague, no pull): "Reality is a mirror." "The darkest truth." "Space is strange."
- If it could be the title of ten different videos, it's too vague — make it sharper.
- Measured on 177 of this channel's videos: hooks about a strange THING, PLACE or
  EVENT hold viewers better than hooks about "you" or "your". Prefer the thing.
  A real number, year or place name in the hook also helps, if you are certain of it.
- No exclamation marks. State it flat and let the fact do the work.
- Max 14 words. The "script" MUST begin with the hook, word for word.

THE SECOND BEAT (seconds 3-10 — where this channel actually loses people):
- Viewers leave here, not at the end. The sentence right after the hook must
  raise the stakes of the hook. Do NOT back up to explain, define or set a scene.
- By second 4 the viewer has accepted the premise and is deciding one thing:
  "is this actually going somewhere?" Answer it before second 10.
- ⛔ Do NOT stack short closed sentences here. Every full stop is an exit
  ramp, and this window is where they cost the most.
    BAD: "Stars implode. Mesocyclones create them. Rotating, they touch ground."
    BAD: "Lungs dissolve, skin burns. The atmosphere is hostile."
- ⛔ Do NOT re-pose the question the hook already asked. "But why?" and
  "The question remains..." spend the window without advancing.
- ✅ Instead, use ONE continuous sentence that names the specific thing that
  makes this strange, and leaves the payoff visibly still coming.
    GOOD: "The impact was so powerful that it flattened 80 million trees —
           and left no crater at all."
    GOOD: "Multiply by 3, add 1, halve it when even, and every number ever
           tested collapses to the same loop."
- The test: at second 10, the viewer should know something concrete they
  didn't know at second 3, AND be aware there is more coming.

STRUCTURE FOR THIS EPISODE — "{series_name}":
{series_structure}

Follow THAT structure. Do NOT fall back on a generic
hook/escalation/reveal template — each series in this channel is
deliberately shaped differently, and episodes must not feel
interchangeable with one another.

THE ENDING:
- Close the way this series closes (see the structure above)
- ⛔ NEVER repeat the opening line word-for-word. A real viewer commented
  "You said the same thing like 3 times" — in a ~35 second script, replaying
  the hook verbatim wastes a third of the video and reads as padding.
- The final line must ADD something: answer the question the hook asked,
  invert it, or land the consequence. It may echo the hook's IDEA, but it
  must use different words and move the thought forward.
  Hook: "A great white just crossed the Pacific without a map."
    ✅ "It wasn't navigating by sight — it was reading the planet itself."
    ❌ "A great white just crossed the Pacific without a map."
- Do NOT say "follow for more" or "subscribe"

CRITICAL RULES:
- ZERO filler words. Every word must earn its place.
- The script must sound like a movie trailer, not a lecture.
- Every fact must be TRUE and well-established — no invented science, no fabricated numbers.
- If you are unsure a claim is accurate, choose a different angle you are certain about.
- Think: if someone reads this at a party, people would go silent.
{image_prompt_instructions}

Return ONLY valid JSON (no markdown, no backticks):
{{
    "topic": "topic in 5-10 words",
    "archetype": "{archetype}",
    "hook": "the opening hook line only",
    "script": "the COMPLETE narration from hook through loop ending as one paragraph",
    "loop_point": "the closing phrase — must NOT reuse the hook's wording",
    "title": "YouTube title with emoji, max 70 chars — feel like revealed/forbidden knowledge",
    "description": "YouTube description, max 200 chars",
    "tags": ["tag1", "tag2", "tag3", "tag4", "tag5"],
    "hashtags": ["#shorts", "#science", "#mindblown"]{image_prompt_json}
}}"""

    print(f"   🧠 Writing script (series: {series_name or archetype})...")
    data = _generate_once(prompt)
    data.setdefault("archetype", archetype)

    # ── Series branding: title prefix + episode number + promise ──
    # A recognisable, numbered show is what converts a viewer into a
    # subscriber (nobody subscribes to "a fact"). Also carries the
    # per-series voice/caption colour down to the render stages.
    if series_name:
        episode = _episode_number(series_name) if SERIES_EPISODE_NUMBERS else 0
        label = f"{series_name} #{episode}" if episode else series_name
        raw_title = re.sub(r"^(UNSOLVED|HOW IT WORKS|MIND BENDER|WHAT IF|ACTUALLY)\s*#?\d*\s*[:|-]*\s*",
                           "", data.get("title", "").strip(), flags=re.I)
        data["title"] = f"{label} | {raw_title}"[:100]
        data["series"] = series_name
        data["episode"] = episode
        # NOTE: the series promise + subscribe ask are appended later by
        # _plain_description (which also carries the long-form bridge link),
        # so don't add them here — it duplicated the promise in the live
        # description.
        data["description"] = data.get("description", "").strip()[:4900]
    data["voice"] = series.get("voice", VOICE)
    data["voice_rate"] = series.get("rate", VOICE_RATE)
    data["caption_hex"] = series.get("caption_hex", "&H0000FFFF")
    return _finalize_script(data)


def _generate_script_monetized(topic: str = None) -> dict:
    """LEGACY product-first affiliate flow — DORMANT (MONETIZATION_ENABLED).

    Preserved verbatim from the Phase 1 build so monetization can be
    revived later without a rebuild. Not reached while the kill-switch
    is off. See RESET_BUILD_SPEC.md.
    """
    target_words = int(TARGET_DURATION * WORDS_PER_SECOND)

    # Load previously used topics for deduplication
    used = _load_used_topics()
    used_list = "\n".join(f"- {t['topic']}" for t in used[-50:]) if used else "None yet."

    # ── Load the full analyzer report for market intelligence ─────
    analysis      = _load_full_brief()          # market_pulse, competitor_intel, diagnosis, opportunities
    market_intel  = _build_market_intel_section(analysis)  # formatted LLM block
    brief         = analysis.get("next_video_brief", {})   # the specific video recommendation

    # Preferred title + tags from analyzer research (LLM refines, not reinvents)
    preferred_title    = brief.get("title", "")
    preferred_tags     = brief.get("tags", [])
    preferred_hashtags = brief.get("hashtags", [])

    # ── PRODUCT-FIRST topic selection ──────────────────────────────
    # We invert the old "pick random topic, jam an affiliate in" flow
    # (which produced "ElevenLabs optimises recipes" hallucinations).
    # Now: pick the affiliate first, then pick a topic from its
    # pre-vetted angle list. The LLM gets a real product fact sheet
    # so it cannot hallucinate what the product does.
    featured_program = _pick_featured_program(used)
    product = AFFILIATE_PRODUCTS.get(featured_program, {})
    product_fact_sheet = _build_product_fact_sheet(featured_program, product)

    if not topic:
        # Pick a topic angle from the product's curated list (rotate)
        chosen_angle = _pick_topic_angle(featured_program, product, used)
        if chosen_angle:
            print(f"   🎯 Featuring {product.get('name', featured_program)} — angle: \"{chosen_angle}\"")
            topic_part = (
                f'The topic angle for this video is: "{chosen_angle}"\n'
                f'This angle was hand-picked because it fits the featured product.\n'
                f'You may rephrase the angle into a sharper hook, but keep its direction.'
            )
        else:
            # Last-resort fallback: let LLM pick from product's domain
            print(f"   ⚠️  No fresh angle for {featured_program} — letting LLM riff within product's domain")
            topic_part = (
                f'Come up with a topic that genuinely fits the featured product\'s category: '
                f'"{product.get("category", CHANNEL_NICHE)}".\n'
                f'The topic MUST be different from anything in the "TOPICS ALREADY USED" list below.'
            )
    else:
        topic_part = f'The topic is: "{topic}"'

    image_prompt_instructions = ""
    image_prompt_json = ""
    # Need image prompts when EITHER:
    #  - not using brainrot background (images are the slideshow), OR
    #  - mascot overlay is on (mascot images sit on top of brainrot)
    needs_images = (not USE_BACKGROUND_VIDEO) or USE_MASCOT_OVERLAY
    if needs_images:
        if USE_MASCOT_OVERLAY:
            image_prompt_instructions = f'''
Also generate {IMAGES_PER_VIDEO} image prompts. Each prompt MUST feature
the channel's mascot character (see CHANNEL_MASCOT below) doing
something relevant to the script's beat at that moment.

CHANNEL MASCOT (use the SAME character in every prompt — do not redesign her):
{CHANNEL_MASCOT}

For each of the {IMAGES_PER_VIDEO} prompts:
- Show ARIA in a different scene that matches what the script is saying at that moment
  (e.g. Aria looking shocked at her laptop, Aria celebrating with arms raised,
  Aria pointing at a chart on screen, Aria sipping coffee while typing, etc.)
- Keep her appearance, outfit, and Pixar-style 3D rendering CONSISTENT across all 5
- The setting should vary slightly (different desk angle, different window light)
  but the character must be unmistakably the SAME Aria
- NO text overlays, NO watermarks
- Image 1 must be the MOST eye-catching (it's the swipe-stopper)'''
        else:
            image_prompt_instructions = f'''
Also generate {IMAGES_PER_VIDEO} image prompts for AI-generated backgrounds.
- Image 1 MUST be the most visually ARRESTING (this is the first frame — it prevents the swipe)
- Style: clean tech UI, dark mode software dashboards, app interfaces, modern glassmorphism
- Think: software screenshots, AI tool interfaces, productivity dashboards, revenue charts
- Show the RESULT the tool delivers (e.g. a dashboard showing $5k revenue, an AI interface generating content)
- NO text, NO watermarks, NO realistic human faces'''
        image_prompt_json = ',\n    "image_prompts": ["prompt1", "prompt2", "prompt3", "prompt4", "prompt5"]'

    # Pick a content archetype that fits the chosen product
    # (listicle is the only one that doesn't naturally feature ONE product —
    # so we exclude it when product-first to keep the affiliate front and centre)
    product_friendly_archetypes = [a for a in CONTENT_ARCHETYPES if a != "listicle"]
    archetype = random.choice(product_friendly_archetypes)

    product_name = product.get("name", featured_program)
    archetype_instructions = {
        "tool_review": f"Write a SHORT, punchy review of {product_name}. Stick to what it ACTUALLY does (see PRODUCT FACT SHEET below). Name it naturally. Do not invent features it doesn't have.",
        "tool_comparison": f"Compare {product_name} against ONE direct competitor in its space. Use ONLY real features from the PRODUCT FACT SHEET. Create drama through the comparison.",
        "workflow_tutorial": f"Reveal a workflow that uses {product_name} as the centrepiece. You may mention 1-2 other tools, but {product_name} must be the hero. Stay within its real capabilities (PRODUCT FACT SHEET).",
        "money_hack": f"Reveal how {product_name} saves real money or generates income. Lead with the dollar amount. Use only the real value props from the PRODUCT FACT SHEET.",
        "myth_buster": f"Bust a common myth in {product_name}'s category. Use {product_name} as the truth reveal. Stay grounded in its real capabilities.",
        "news_update": f"Frame {product_name} as a recent discovery — something the audience just needs to know about. Use only its real features from the PRODUCT FACT SHEET.",
    }

    # Build preferred title/tags hint for the prompt
    preferred_output_hint = ""
    if preferred_title:
        preferred_output_hint += f'\nPREFERRED TITLE (from market research — refine but keep the direction): "{preferred_title}"'
    if preferred_tags:
        preferred_output_hint += f'\nPREFERRED TAGS (from trending data — use these): {json.dumps(preferred_tags)}'
    if preferred_hashtags:
        preferred_output_hint += f'\nPREFERRED HASHTAGS (from trending data): {json.dumps(preferred_hashtags)}'

    prompt = f"""You are the world's most viral YouTube Shorts scriptwriter specializing in AI tools and tech reviews. Your scripts generate millions of views and drive affiliate conversions.

{product_fact_sheet}

CONTENT ARCHETYPE FOR THIS VIDEO: {archetype.upper().replace('_', ' ')}
{archetype_instructions[archetype]}

{topic_part}

Write a {TARGET_DURATION}-second script (~{target_words} words).
Language: {LANGUAGE}. Tone: {CONTENT_TONE}.
{market_intel}
TOPICS ALREADY USED — DO NOT REPEAT THESE:
{used_list}
{preferred_output_hint}
{_build_few_shot_examples()}

YOU MUST FOLLOW THIS EXACT 4-PART STRUCTURE:

PART 1 — THE HOOK (first 2-3 seconds, ~8 words):
- Open with a JARRING statement about money saved, time saved, or a tool discovery
- Use specific numbers: "$500/month", "3 minutes", "replaced 4 tools"
- NEVER start with "Did you know", "What if I told you", or any cliche
- Make viewers feel they're about to discover a secret advantage
- MATCH the winning hook styles from the MARKET INTELLIGENCE above

PART 2 — THE PROOF (next 15-17 seconds, ~42 words):
- Show exactly what the tool does, how fast, and the result
- Use before/after comparisons or specific test results
- Short punchy sentences (max 8 words each)
- Each sentence must build credibility
- ADDRESS the retention problem identified in MARKET INTELLIGENCE

PART 3 — THE REVEAL (next 10 seconds, ~28 words):
- Drop the game-changing insight — the thing most people don't know
- This is the "wait, WHAT?" moment that triggers shares
- Contrast against the expensive/slow/manual alternative

PART 4 — THE CTA LOOP (final 3-5 seconds, ~10 words):
- End with a natural call-to-action that ALSO loops back to the hook
- Mention "link in the pinned comment" naturally, not forced
- Do NOT say "subscribe" or "follow for more"
- The ending should make viewers want to rewatch AND click

CRITICAL RULES:
- ZERO filler words. Every word must earn its place.
- Name the actual tool(s) — don't say "this tool" without naming it.
- Sound like a friend sharing a discovery, NOT a salesperson.
- Include enough value that viewers learn something even WITHOUT clicking.
- The script must pass as genuine, human insight — NOT templated AI content.
- Use the MARKET INTELLIGENCE data above — do not ignore it.
{image_prompt_instructions}

Return ONLY valid JSON (no markdown, no backticks):
{{
    "topic": "topic in 5-10 words",
    "archetype": "{archetype}",
    "affiliate_program": "the primary tool/program featured (lowercase, e.g. pictory, systeme, elevenlabs)",
    "hook": "the opening hook line only",
    "script": "the COMPLETE narration from hook through CTA loop ending as one paragraph",
    "cta_text": "the call-to-action text, e.g. Try Pictory free — link in pinned comment",
    "title": "YouTube title with emoji, max 70 chars — refine the PREFERRED TITLE if given, keep its direction",
    "description": "YouTube description, max 200 chars — mention the tool name",
    "tags": ["tag1", "tag2", "tag3", "tag4", "tag5"],
    "hashtags": ["#shorts", "#aitools", "#makemoneyonline"]{image_prompt_json}
}}"""

    print(f"   🧠 Writing script (archetype: {archetype}, featured: {featured_program})...")

    # Generate script with hook quality gating — max 2 attempts
    data = None
    for attempt in range(2):
        raw = _call_llm(prompt)
        data = _parse_json(raw)

        # Ensure archetype and affiliate_program are set
        if "archetype" not in data:
            data["archetype"] = archetype
        # Clamp affiliate_program to active (filled-in) programs only —
        # prevents the LLM from picking a pending one like "pictory"
        # and leaking a broken YOUR_ID link into the pinned comment.
        if data.get("affiliate_program") not in PRIORITY_PROGRAMS:
            data["affiliate_program"] = featured_program
        if "cta_text" not in data:
            data["cta_text"] = f"Link in pinned comment 👇"

        hook = data.get("hook", "")
        hook_score = _score_hook(hook)
        print(f"   📊 Hook score: {hook_score}/10  \"{hook[:60]}\"")

        if hook_score >= 6:
            break  # Good hook — proceed

        if attempt == 0:
            print(f"   🔄 Hook too weak (score {hook_score}) — regenerating...")
            # Add the weak hook to the prompt so LLM doesn't repeat it
            prompt = prompt.replace(
                "TOPICS ALREADY USED — DO NOT REPEAT THESE:",
                f'REJECTED HOOK (too weak, do NOT use): "{hook}"\n\nTOPICS ALREADY USED — DO NOT REPEAT THESE:'
            )

    # Save topic to deduplication list
    _save_used_topic(data.get("topic", "unknown"))

    # Create caption lines
    words = data["script"].split()
    data["caption_lines"] = [
        " ".join(words[i:i+CAPTION_WORDS_PER_LINE])
        for i in range(0, len(words), CAPTION_WORDS_PER_LINE)
    ]

    print(f"   ✅ \"{data['title']}\" — {len(words)} words | CTA: {data.get('cta_text', 'none')}")
    return data


# ═══════════════════════════════════════════════════════════════
#  AGENT 2: EYES — AI Image Generation (Pollinations.ai, FREE)
# ═══════════════════════════════════════════════════════════════

def _download_ai_image(prompt: str, path: str, index: int) -> bool:
    """Download one AI image from Pollinations.ai (free, no key)."""
    # Belt-and-suspenders: prepend the mascot string even if the LLM
    # forgot to include it, so the character stays consistent across
    # all 5 scenes. Use the same seed within a video for character
    # consistency (just bump it per index for scene variation).
    if USE_MASCOT_OVERLAY:
        full_prompt = f"{CHANNEL_MASCOT}. Scene: {prompt}. {IMAGE_STYLE}, vertical 9:16, no text, no watermark"
    else:
        full_prompt = f"{prompt}, {IMAGE_STYLE}, vertical 9:16, no text, no watermark"
    encoded = urllib.parse.quote(full_prompt)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width={VIDEO_WIDTH}&height={VIDEO_HEIGHT}"
        f"&seed={int(time.time()) + index}&nologo=true&model=flux"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "You-Agent/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            with open(path, "wb") as f:
                f.write(resp.read())
        size_kb = Path(path).stat().st_size / 1024
        print(f"      🎨 Scene {index+1} ready ({size_kb:.0f} KB)")
        return True
    except Exception as e:
        print(f"      ⚠️  Scene {index+1} failed: {e}")
        return False


def _pick_stock(pool: list, query: str, index: int, text_of) -> dict:
    """Choose a search result. For the opening beats, take the one whose own
    description best matches the query; the old `pool[index]` handed beat 4
    the FOURTH-best result. Falls back to that when nothing matches."""
    if OPENING_V2 and index < OPENING_BEATS:
        want = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", query.lower())}

        def score(item):
            return len(want & {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", (text_of(item) or "").lower())})

        best = max(pool, key=score)      # max() keeps search order on ties
        if score(best):
            return best
    return pool[index % len(pool)]


def _download_pexels_image(query: str, path: str, index: int, used_ids: set) -> bool:
    """Download one portrait stock photo from Pexels (free API key).

    Pollinations' free image gen monetized (HTTP 402), so this is the
    current $0 visual source. Progressively broadens the query if the
    first search returns nothing, and avoids reusing the same photo
    within a single video for visual variety.
    """
    if not PEXELS_API_KEY:
        print(f"      ⚠️  Scene {index+1}: PEXELS_API_KEY not set — using fallback")
        return False

    # Build short, search-friendly queries (Pexels prefers concrete nouns)
    cleaned = re.sub(r"[^\w\s]", " ", query).strip()
    words = cleaned.split()
    candidates = [" ".join(words[:5]), " ".join(words[:3]), " ".join(words[:1]) or "space"]

    for attempt_q in candidates:
        if not attempt_q:
            continue
        try:
            # Orientation follows the output format: Shorts are portrait,
            # long-form is landscape. Asking for the wrong one means every
            # image gets heavily cropped.
            _orient = "landscape" if VIDEO_WIDTH >= VIDEO_HEIGHT else "portrait"
            url = ("https://api.pexels.com/v1/search?" + urllib.parse.urlencode({
                "query": attempt_q, "orientation": _orient,
                "size": "large", "per_page": 15,
            }))
            req = urllib.request.Request(url, headers={
                "Authorization": PEXELS_API_KEY,
                # Pexels 403s the default Python-urllib UA — send a real one.
                "User-Agent": "Mozilla/5.0 (YouShorts/1.0)",
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())

            photos = data.get("photos", [])
            fresh = [p for p in photos if p.get("id") not in used_ids]
            pool = fresh or photos
            if not pool:
                continue

            photo = _pick_stock(pool, attempt_q, index, lambda p: p.get("alt"))
            used_ids.add(photo.get("id"))
            src = photo.get("src", {})
            img_url = src.get("portrait") or src.get("large2x") or src.get("original")
            if not img_url:
                continue

            ireq = urllib.request.Request(img_url, headers={"User-Agent": "You-Agent/1.0"})
            with urllib.request.urlopen(ireq, timeout=60) as iresp:
                with open(path, "wb") as f:
                    f.write(iresp.read())
            size_kb = Path(path).stat().st_size / 1024
            print(f"      🖼️  Scene {index+1} ready — Pexels \"{attempt_q}\" ({size_kb:.0f} KB)")
            return True
        except Exception as e:
            print(f"      ⚠️  Pexels '{attempt_q}' failed: {e}")
            continue
    return False


def _make_fallback_image(path: str):
    """Create a solid dark background as fallback."""
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c=0x1a1a2e:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:d=1",
        "-frames:v", "1", path,
    ], capture_output=True)


# ── A/B variant B: Pexels stock VIDEO clips ───────────────────────

def _pick_visual_variant() -> str:
    """A/B assignment for the visual layer (photos vs video clips).

    Deterministic by day-of-year parity so the daily cron alternates
    arms with no stored state and no mid-batch drift. Override with
    env VISUAL_VARIANT=photos|videos for testing.
    """
    forced = os.environ.get("VISUAL_VARIANT", "").lower()
    if forced in ("photos", "videos"):
        return forced
    if not globals().get("AB_VISUAL_TEST", False):
        return "photos"
    return "videos" if datetime.now().timetuple().tm_yday % 2 else "photos"


def _download_pexels_video(query: str, path: str, index: int, used_ids: set) -> bool:
    """Download one portrait stock VIDEO clip from Pexels.

    Picks the smallest file that still covers 1080x1920 (bigger files
    waste CI bandwidth for zero visible gain at Shorts resolution).
    """
    if not PEXELS_API_KEY:
        return False
    cleaned = re.sub(r"[^\w\s]", " ", query).strip()
    words = cleaned.split()
    candidates = [" ".join(words[:5]), " ".join(words[:3]), " ".join(words[:1]) or "space"]

    for attempt_q in candidates:
        if not attempt_q:
            continue
        try:
            url = ("https://api.pexels.com/videos/search?" + urllib.parse.urlencode({
                "query": attempt_q,
                "orientation": "landscape" if VIDEO_WIDTH >= VIDEO_HEIGHT else "portrait",
                "per_page": 10,
            }))
            req = urllib.request.Request(url, headers={
                "Authorization": PEXELS_API_KEY,
                "User-Agent": "Mozilla/5.0 (YouShorts/1.0)",
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())

            videos = data.get("videos", [])
            fresh = [v for v in videos if v.get("id") not in used_ids]
            pool = fresh or videos
            if not pool:
                continue
            video = _pick_stock(pool, attempt_q, index, lambda v: v.get("url"))  # slug describes it
            used_ids.add(video.get("id"))

            # Choose the smallest portrait file that covers our height
            files = [f for f in video.get("video_files", [])
                     if f.get("link") and (f.get("height") or 0) >= (f.get("width") or 1)]
            if not files:
                files = video.get("video_files", [])
            covering = [f for f in files if (f.get("height") or 0) >= VIDEO_HEIGHT]
            pick = (min(covering, key=lambda f: f.get("height") or 10**9) if covering
                    else max(files, key=lambda f: f.get("height") or 0, default=None))
            if not pick:
                continue

            vreq = urllib.request.Request(pick["link"], headers={"User-Agent": "Mozilla/5.0 (YouShorts/1.0)"})
            with urllib.request.urlopen(vreq, timeout=120) as vresp:
                with open(path, "wb") as f:
                    f.write(vresp.read())
            size_mb = Path(path).stat().st_size / (1024 * 1024)
            print(f"      🎞️  Clip {index+1} ready — Pexels \"{attempt_q}\" "
                  f"({pick.get('width')}x{pick.get('height')}, {size_mb:.1f} MB)")
            return True
        except Exception as e:
            print(f"      ⚠️  Pexels video '{attempt_q}' failed: {e}")
            continue
    return False


def generate_video_clips(prompts: list, session_id: str) -> list:
    """Fetch one stock video clip per script beat (A/B variant B)."""
    print(f"   👁️  Fetching {len(prompts)} video clips (Pexels)...")
    clip_dir = TEMP_DIR / session_id
    clip_dir.mkdir(exist_ok=True)
    paths, used_ids = [], set()
    for i, prompt in enumerate(prompts):
        path = str(clip_dir / f"clip_{i:02d}.mp4")
        if _download_pexels_video(prompt, path, i, used_ids):
            paths.append(path)
        if i < len(prompts) - 1:
            time.sleep(0.5)
    print(f"   ✅ {len(paths)}/{len(prompts)} clips ready")
    return paths


def _beat_durations(n: int, duration: float) -> list:
    """Seconds each visual stays up: fast cuts in the opening, slower after.

    Equal beats held the first picture for ~7.5s, i.e. most of the window
    in which viewers decide. With too few visuals, opens with fewer fast
    cuts rather than leaving one picture up for the rest of the video.
    """
    if OPENING_V2:
        for k in range(min(OPENING_BEATS, n - 1), 0, -1):
            rest = (duration - k * OPENING_BEAT_SEC) / (n - k)
            if OPENING_BEAT_SEC <= rest <= 9.0:
                return [OPENING_BEAT_SEC] * k + [rest] * (n - k)
    return [duration / n] * n


def _make_video_montage(clips: list, duration: float, path: str) -> bool:
    """Concatenate stock clips into one 9:16 track, one beat per clip.

    Each clip is looped/trimmed to its _beat_durations slot, scaled+cropped
    to cover 1080x1920, muted (voiceover+BGM are added later, same as
    the slideshow path).
    """
    if not clips:
        return False
    beats = _beat_durations(len(clips), duration)
    inputs, filters, labels = [], [], []
    for i, clip in enumerate(clips):
        t_each = beats[i]
        inputs += ["-stream_loop", "-1", "-t", f"{t_each:.3f}", "-i", clip]
        filters.append(
            f"[{i}:v]scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},fps={VIDEO_FPS},setsar=1[v{i}]"
        )
        labels.append(f"[v{i}]")
    filter_str = ";".join(filters) + ";" + "".join(labels) + f"concat=n={len(clips)}:v=1:a=0[out]"
    result = subprocess.run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", filter_str, "-map", "[out]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-an", path,
    ], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"      ⚠️  Montage failed: {result.stderr[-200:]}")
        return False
    return True


def generate_images(prompts: list, session_id: str) -> list:
    """Fetch one visual per script beat from the configured IMAGE_SOURCE."""
    # Skip image gen ONLY when brainrot is on AND mascot overlay is off.
    # When mascot overlay is on we need the mascot images even if
    # brainrot is also enabled (split-screen layout uses both).
    if USE_BACKGROUND_VIDEO and not USE_MASCOT_OVERLAY:
        return []

    print(f"   👁️  Fetching {len(prompts)} visuals (source: {IMAGE_SOURCE})...")
    img_dir = TEMP_DIR / session_id
    img_dir.mkdir(exist_ok=True)

    paths = []
    used_ids: set = set()
    for i, prompt in enumerate(prompts):
        path = str(img_dir / f"scene_{i:02d}.jpg")
        if IMAGE_SOURCE == "pexels":
            ok = _download_pexels_image(prompt, path, i, used_ids)
        else:
            ok = _download_ai_image(prompt, path, i)
        if not ok:
            _make_fallback_image(path)
        paths.append(path)
        if i < len(prompts) - 1:
            time.sleep(0.5)  # Be nice to the free API

    print(f"   ✅ {len(paths)} visuals ready")
    return paths


# ═══════════════════════════════════════════════════════════════
#  AGENT 3: VOICE — Voiceover (Microsoft Edge TTS, FREE)
# ═══════════════════════════════════════════════════════════════

def _sanitize_tts(text: str) -> str:
    """Remove emojis and special characters that break Edge TTS."""
    import unicodedata
    clean = []
    for ch in text:
        cat = unicodedata.category(ch)
        # Keep letters, numbers, punctuation, spaces — remove symbols/emojis
        if cat.startswith(("L", "N", "P", "Z")) or ch in " \n\t":
            clean.append(ch)
    return "".join(clean).strip()


def generate_voice(text: str, path: str, voice: str = None, rate: str = None) -> tuple:
    """Generate voiceover. Returns (duration_seconds, word_timestamps).

    EFFICIENCY (2026-06-27): word timings now come from Edge TTS's own
    WordBoundary events emitted during synthesis — exact, free, instant.
    This replaced faster-whisper, which re-transcribed audio we had just
    synthesized from a known script (an ML model + 150MB cache + ~30s
    CPU per run to recover information we already had, with occasional
    misrecognitions corrupting captions). The audio post-processing
    below is compressor+EQ only (no tempo change), so the timings
    remain valid on the processed file.
    """
    import edge_tts

    text = _sanitize_tts(text)
    words = []
    # Per-series narrator (falls back to the channel default voice)
    voice = voice or VOICE
    rate = rate or VOICE_RATE

    async def _gen():
        # boundary="WordBoundary" required on edge-tts >= 7.x (default is
        # SentenceBoundary, which yields no per-word events)
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate,
                                    boundary="WordBoundary",
                                    connect_timeout=15, receive_timeout=30)
        with open(path, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    # offset/duration are in 100-nanosecond ticks
                    start = chunk["offset"] / 1e7
                    words.append({
                        "word": chunk["text"].strip(),
                        "start": start,
                        "end": start + chunk["duration"] / 1e7,
                    })

    # Hard wall-clock cap. Observed a stream stall mid-segment that hung the
    # process indefinitely — in the unattended weekly job that silently burns
    # the entire 90-minute budget. edge-tts' own timeouts don't cover a
    # stream that stalls between chunks, so wrap the whole synthesis.
    async def _gen_guarded():
        await asyncio.wait_for(_gen(), timeout=TTS_TIMEOUT_SEC)

    print(f"   🎙️  Recording voiceover ({voice} @ {rate})...")
    last_err = None
    for attempt in range(3):
        words.clear()
        try:
            asyncio.run(_gen_guarded())
            last_err = None
            break
        except Exception as e:
            last_err = e
            print(f"      ⚠️  TTS attempt {attempt+1} failed ({type(e).__name__}) — retrying")
            time.sleep(3 * (attempt + 1))
    if last_err is not None:
        raise RuntimeError(f"TTS failed after 3 attempts: {last_err}")
    print(f"      ⏱️  {len(words)} word timings captured during synthesis")

    # Post-process: add warmth, compression, presence (makes TTS less robotic)
    raw_path = path.replace(".mp3", "_raw.mp3")
    os.rename(path, raw_path)
    subprocess.run([
        "ffmpeg", "-y", "-i", raw_path, "-af",
        "acompressor=threshold=0.08:ratio=3:attack=5:release=80,"
        "equalizer=f=180:width_type=h:width=120:g=2.5,"
        "equalizer=f=3200:width_type=h:width=800:g=2",
        "-c:a", "libmp3lame", "-b:a", "192k", path,
    ], capture_output=True)
    os.remove(raw_path)

    # Get duration
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    duration = float(result.stdout.strip())
    print(f"   ✅ Voiceover ready: {duration:.1f}s")
    return duration, words


def transcribe_words(audio_path: str) -> list:
    """Use faster-whisper to get word-level timestamps from audio.
    Returns list of {'word': str, 'start': float, 'end': float}."""
    try:
        from faster_whisper import WhisperModel
        print("      🔤 Transcribing word timestamps (Whisper)...")
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(audio_path, word_timestamps=True)
        words = []
        for segment in segments:
            if segment.words:
                for w in segment.words:
                    words.append({"word": w.word.strip(), "start": w.start, "end": w.end})
        print(f"      ✅ {len(words)} words timestamped")
        return words
    except Exception as e:
        print(f"      ⚠️  Whisper failed ({e}), using fallback timing")
        return []


def list_voices():
    """List all free English voices available."""
    import edge_tts

    async def _list():
        voices = await edge_tts.list_voices()
        en = [v for v in voices if v["Locale"].startswith("en-")]
        hi = [v for v in voices if v["Locale"].startswith("hi-")]

        print(f"\n  {'Voice':<42} {'Gender':<8} {'Locale'}")
        print("  " + "-" * 65)
        for v in en:
            marker = " <-- current" if v["ShortName"] == VOICE else ""
            print(f"  {v['ShortName']:<42} {v['Gender']:<8} {v['Locale']}{marker}")

        if hi:
            print(f"\n  Hindi voices:")
            print("  " + "-" * 65)
            for v in hi:
                print(f"  {v['ShortName']:<42} {v['Gender']:<8} {v['Locale']}")

        print(f"\n  💡 Set your pick in config.py → VOICE = '...'")
        print(f"  📊 Total: {len(en)} English + {len(hi)} Hindi voices (all FREE)")

    asyncio.run(_list())


# ═══════════════════════════════════════════════════════════════
#  SOUND DESIGN — Dark Ambient BGM (FFmpeg Synthesis, FREE)
# ═══════════════════════════════════════════════════════════════

def generate_bgm(duration: float, path: str) -> bool:
    """Generate dark ambient background music using FFmpeg audio synthesis.

    Creates a layered soundscape: filtered pink noise + sub-bass drone +
    mid-range tremolo pad. Randomized slightly for variety across videos.
    """
    base_freq = random.choice([45, 50, 55, 60])
    mid_freq = base_freq * 2
    noise_amp = round(random.uniform(0.02, 0.04), 3)
    trem_freq = round(random.uniform(0.15, 0.5), 3)
    fade_out = max(0, duration - 2.5)

    try:
        result = subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"anoisesrc=d={duration}:c=pink:r=44100:a={noise_amp}",
            "-f", "lavfi", "-i", f"sine=frequency={base_freq}:duration={duration}",
            "-f", "lavfi", "-i", f"sine=frequency={mid_freq}:duration={duration}",
            "-filter_complex",
            f"[0]lowpass=f=180,highpass=f=20[noise];"
            f"[1]volume=0.25,tremolo=f={trem_freq}:d=0.4[bass];"
            f"[2]volume=0.12,tremolo=f={trem_freq*2:.3f}:d=0.6[mid];"
            f"[noise][bass][mid]amix=inputs=3:duration=first,"
            f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out}:d=2.5,"
            f"equalizer=f=60:width_type=o:width=2:g=3,"
            f"acompressor=threshold=0.05:ratio=4:attack=200:release=1000[out]",
            "-map", "[out]",
            "-c:a", "aac", "-b:a", "128k",
            path
        ], capture_output=True, text=True, timeout=60)
        return result.returncode == 0
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════
#  AGENT 4: DIRECTOR — Video Assembly (FFmpeg, FREE)
# ═══════════════════════════════════════════════════════════════

# Typographic characters the LLM emits (non-breaking hyphen, curly quotes,
# en/em dashes, ellipsis) have no glyph in Impact and render as boxes in the
# burned-in captions. Map them to ASCII for display only — the TTS audio
# keeps the original text.
_CAPTION_CHAR_MAP = {
    "‑": "-", "‐": "-", "‒": "-", "–": "-", "—": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "…": "...", " ": " ", " ": " ",
}


def _caption_safe(text: str) -> str:
    for bad, good in _CAPTION_CHAR_MAP.items():
        text = text.replace(bad, good)
    return text


def _ass_time(sec: float) -> str:
    """Convert seconds to ASS timestamp."""
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec % 1) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _hook_card(hook: str) -> str:
    """ASS event: the hook as big text in the upper third from frame 0, so the
    premise lands with the sound off and before the first word is spoken."""
    words = _caption_safe(hook).upper().split()
    if not words or len(words) > 18:
        return ""                      # too long to read in time
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > 18:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    y = int(VIDEO_HEIGHT * 0.30)
    return (f"Dialogue: 1,{_ass_time(0)},{_ass_time(OPENING_HOOK_CARD_SEC)},Hook,,0,0,0,,"
            rf"{{\an5\pos({VIDEO_WIDTH // 2},{y})\fad(0,150)}}" + r"\N".join(lines) + "\n")


def _make_captions_whisper(word_ts: list, path: str, highlight_hex: str = "&H0000FFFF",
                           hook: str = ""):
    """Word-by-word highlighted ASS captions.

    `highlight_hex` is the per-series accent colour (ASS uses BGR order),
    so each show is visually distinguishable — part of the anti-template
    variation, and it makes a returning viewer recognise the series.
    """
    ass = f"""[Script Info]
Title: You Captions
ScriptType: v4.00+
PlayResX: {VIDEO_WIDTH}
PlayResY: {VIDEO_HEIGHT}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,{CAPTION_FONT},{CAPTION_SIZE},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,8,5,5,80,80,350,1
Style: Hook,{CAPTION_FONT},{int(CAPTION_SIZE * 1.15)},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,9,5,5,60,60,350,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    if hook and OPENING_V2:
        ass += _hook_card(hook)
    cx = VIDEO_WIDTH // 2
    # Lower third, proportional so it sits correctly in both the 9:16
    # Shorts frame and the 16:9 long-form frame.
    cy = int(VIDEO_HEIGHT * 0.76)
    n = CAPTION_WORDS_PER_LINE

    # Group words into chunks
    chunks = [word_ts[i:i+n] for i in range(0, len(word_ts), n)]

    for chunk in chunks:
        chunk_start = chunk[0]["start"]
        chunk_end = chunk[-1]["end"]

        # For each word in the chunk, create a dialogue line showing all words
        # but highlighting the current one in yellow
        for j, current in enumerate(chunk):
            w_start = current["start"]
            w_end = current["end"] if j < len(chunk) - 1 else chunk_end
            fade = r"\fad(60,40)"
            if OPENING_V2:
                # Fading on every word made the captions pulse and blink out
                # in the gaps. Hold the line; only the highlight moves.
                if j < len(chunk) - 1:
                    w_end = chunk[j + 1]["start"]
                fade = ""

            parts = []
            for k, w in enumerate(chunk):
                word_upper = _caption_safe(w["word"]).upper()
                if k == j:
                    # Highlighted word: series accent colour + slightly larger
                    _accent = (highlight_hex or "&H0000FFFF").replace("&H00", "&H").rstrip("&") + "&"
                    parts.append(r"{\c" + _accent + r"\fscx110\fscy110}" + word_upper + r"{\c&HFFFFFF&\fscx100\fscy100}")
                else:
                    parts.append(word_upper)

            text = rf"{{\an5\pos({cx},{cy}){fade}}}" + " ".join(parts)
            ass += f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Main,,0,0,0,,{text}\n"

    # Explicit UTF-8: without it Windows falls back to cp1252 and the
    # write dies on typographic characters the LLM emits (e.g. the
    # non-breaking hyphen ‑). ASS files are UTF-8 by spec anyway.
    with open(path, "w", encoding="utf-8") as f:
        f.write(ass)


def _make_captions_fallback(lines: list, duration: float, path: str):
    """Fallback: evenly-spaced captions when Whisper is unavailable."""
    t = duration / len(lines)
    ass = f"""[Script Info]
Title: You Captions
ScriptType: v4.00+
PlayResX: {VIDEO_WIDTH}
PlayResY: {VIDEO_HEIGHT}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,{CAPTION_FONT},{CAPTION_SIZE},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,8,5,5,80,80,350,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    cx = VIDEO_WIDTH // 2
    # Lower third, proportional so it sits correctly in both the 9:16
    # Shorts frame and the 16:9 long-form frame.
    cy = int(VIDEO_HEIGHT * 0.76)

    for i, line in enumerate(lines):
        s, e = i * t, (i + 1) * t
        text = (
            rf"{{\fad(100,80)\an5\pos({cx},{cy})"
            rf"\fscx115\fscy115\t(0,120,\fscx100\fscy100)}}"
            + line.upper()
        )
        ass += f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Main,,0,0,0,,{text}\n"

    # Explicit UTF-8: without it Windows falls back to cp1252 and the
    # write dies on typographic characters the LLM emits (e.g. the
    # non-breaking hyphen ‑). ASS files are UTF-8 by spec anyway.
    with open(path, "w", encoding="utf-8") as f:
        f.write(ass)


def _make_slideshow(images: list, duration: float, path: str, fast: bool = False) -> bool:
    """Create slideshow with Ken Burns effect.

    `fast=True` is for long-form (8-10 min), where the default settings are
    far too expensive: every frame was being upscaled to 2160x3840 before
    zoompan and then sharpened, which is fine for a 35s Short (~1k frames)
    but means ~13k heavyweight frames on a documentary. Fast mode uses a
    1.3x working scale (still ample headroom for a 1.25x zoom at
    1080x1920), skips the per-frame unsharp, and encodes with a quicker
    preset. Visually indistinguishable after the downscale.
    """
    beats = _beat_durations(len(images), duration)
    # Crossfade between beats. The opening cuts are near-hard: an 0.8s
    # dissolve would eat a third of a 2.5s shot.
    fades = [0.2 if OPENING_V2 and b <= OPENING_BEAT_SEC else 0.8 for b in beats]
    inputs = []
    filters = []
    work_w = int(VIDEO_WIDTH * (1.3 if fast else 2))
    work_h = int(VIDEO_HEIGHT * (1.3 if fast else 2))
    polish = ("eq=contrast=1.15:saturation=1.2:brightness=-0.02,"
              if fast else
              "eq=contrast=1.15:saturation=1.2:brightness=-0.02,unsharp=5:5:1.0:5:5:0.0,")

    for i, img in enumerate(images):
        hold = beats[i] + fades[i]
        inputs.extend(["-loop", "1", "-t", f"{hold:.3f}", "-i", img])
        frames = int(round(hold * VIDEO_FPS))

        # Alternate zoom directions
        if i % 3 == 0:
            zoom = f"zoom='min(1+0.25*on/{frames},1.25)'"
            px = f"x='iw/2-(iw/zoom/2)'"
            py = f"y='ih/2-(ih/zoom/2)'"
        elif i % 3 == 1:
            zoom = f"zoom='max(1.25-0.25*on/{frames},1.0)'"
            px = f"x='iw/2-(iw/zoom/2)'"
            py = f"y='ih/2-(ih/zoom/2)'"
        else:
            zoom = f"zoom='1.15'"
            px = f"x='iw*0.1*on/{frames}'"
            py = f"y='ih*0.1*on/{frames}'"

        filters.append(
            f"[{i}:v]scale={work_w}:{work_h},"
            f"{polish}"
            f"zoompan={zoom}:{px}:{py}:d={frames}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={VIDEO_FPS},"
            f"setpts=PTS-STARTPTS[v{i}]"
        )

    # Chain crossfades
    if len(images) == 1:
        fc = f"{';'.join(filters)};[v0]copy[out]"
    else:
        fc = ";".join(filters) + ";"
        prev = "v0"
        for i in range(1, len(images)):
            label = "out" if i == len(images) - 1 else f"x{i}"
            offset = sum(beats[:i])
            fc += f"[{prev}][v{i}]xfade=transition=fade:duration={fades[i - 1]}:offset={offset:.2f}[{label}];"
            prev = label
        fc = fc.rstrip(";")

    speed = ["-preset", "veryfast", "-crf", "20"] if fast else []
    result = subprocess.run(
        ["ffmpeg", "-y", *inputs, "-filter_complex", fc,
         "-map", "[out]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         *speed, "-r", str(VIDEO_FPS), "-t", str(duration), path],
        capture_output=True, text=True,
    )
    return result.returncode == 0


def _make_simple_slideshow(images: list, duration: float, path: str):
    """Fallback: concat images without effects."""
    t_each = duration / len(images)
    concat = str(TEMP_DIR / "concat.txt")
    with open(concat, "w") as f:
        for img in images:
            f.write(f"file '{img}'\nduration {t_each}\n")
        f.write(f"file '{images[-1]}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat,
        "-vf", f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,"
               f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},fps={VIDEO_FPS}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", str(duration), path,
    ], capture_output=True, check=True)


def assemble_video(audio: str, images: list, captions: list, filename: str,
                   word_timestamps: list = None, video_clips: list = None,
                   caption_hex: str = "&H0000FFFF",
                   preset: str = "medium", crf: str = "18",
                   fast_slideshow: bool = False,
                   prebuilt_track: str = None, hook: str = "") -> str:
    """Assemble final video: visuals + audio + captions → .mp4

    Visual track priority: gameplay (USE_BACKGROUND_VIDEO) → stock video
    montage (A/B variant B, `video_clips`) → Ken Burns photo slideshow.
    """
    print("   🎬 Assembling video...")

    # Get audio duration
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", audio],
        capture_output=True, text=True,
    )
    duration = float(result.stdout.strip()) + 0.3

    # Step 1: Slideshow or Background Video
    slide_path = str(TEMP_DIR / f"{filename}_slides.mp4")
    if prebuilt_track:
        # Caller already composed the visual track (long-form builds a dense
        # per-segment cut). Use it as-is rather than re-encoding.
        print(f"      🎞️  Using pre-built visual track")
        slide_path = prebuilt_track
    elif USE_BACKGROUND_VIDEO:
        print(f"      🎞️  Using background video: {Path(BACKGROUND_VIDEO_FILE).name}")

        # Get duration of the background video
        bg_result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", BACKGROUND_VIDEO_FILE],
            capture_output=True, text=True,
        )
        try:
            bg_duration = float(bg_result.stdout.strip())
        except ValueError:
            raise RuntimeError(f"Could not read duration of {BACKGROUND_VIDEO_FILE}")

        # Two regimes:
        #  (a) bg longer than target → random offset for variety per video
        #  (b) bg shorter than target → loop with -stream_loop -1
        import random
        loop_args = []
        if bg_duration > duration + 1:  # +1s margin to avoid edge frames
            start_time = random.uniform(0, bg_duration - duration)
            print(f"      🔀 Random slice from {start_time:.1f}s to {start_time+duration:.1f}s (of {bg_duration:.0f}s source)")
        else:
            start_time = 0
            loop_args = ["-stream_loop", "-1"]
            print(f"      🔁 Looping {bg_duration:.0f}s clip to fill {duration:.0f}s")

        # Center-crop to 9:16 vertical and scale to target resolution.
        # crop=ih*(9/16):ih covers landscape sources; for already-vertical
        # sources (like Subway Surfers) this just trims sides slightly,
        # then scale brings it to 1080x1920.
        if BACKGROUND_VIDEO_VOLUME > 0:
            audio_args = ["-c:a", "aac"]
        else:
            audio_args = ["-an"]

        subprocess.run([
            "ffmpeg", "-y",
            *loop_args,
            "-ss", str(start_time), "-t", str(duration),
            "-i", BACKGROUND_VIDEO_FILE,
            "-vf", f"crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(VIDEO_FPS),
            *audio_args,
            slide_path
        ], capture_output=True, check=True)
        print("      ✅ Background segment ready")
    elif video_clips:
        print(f"      🎞️  Building stock-footage montage ({len(video_clips)} clips)...")
        if not _make_video_montage(video_clips, duration, slide_path):
            if images:
                print("      ⚠️  Montage failed — falling back to photo slideshow...")
                if not _make_slideshow(images, duration, slide_path):
                    _make_simple_slideshow(images, duration, slide_path)
            else:
                raise RuntimeError("Video montage failed and no photo fallback available")
        print("      ✅ Montage done")
    else:
        print(f"      📸 Creating slideshow with Ken Burns{' (fast)' if fast_slideshow else ''}...")
        if not _make_slideshow(images, duration, slide_path, fast=fast_slideshow):
            print("      ⚠️  Falling back to simple slideshow...")
            _make_simple_slideshow(images, duration, slide_path)
        print("      ✅ Slideshow done")

    # Step 1b: SPLIT-SCREEN COMPOSITE — Aria (top) + brainrot (bottom)
    # Active when both flags are on AND we successfully generated images.
    # Layout: 1080x960 mascot on top, 1080x960 brainrot on bottom.
    # Captions overlay across the seam in step 4.
    if USE_BACKGROUND_VIDEO and USE_MASCOT_OVERLAY and images:
        print("      🪞 Building split-screen: Aria (top) + brainrot (bottom)...")
        half_h = VIDEO_HEIGHT // 2  # 960

        # Build the mascot slideshow at full size (we'll downscale in vstack)
        mascot_path = str(TEMP_DIR / f"{filename}_mascot.mp4")
        if not _make_slideshow(images, duration, mascot_path):
            print("      ⚠️  Mascot slideshow fallback...")
            _make_simple_slideshow(images, duration, mascot_path)

        stacked_path = str(TEMP_DIR / f"{filename}_stacked.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-i", mascot_path,    # input 0: mascot (top)
            "-i", slide_path,     # input 1: brainrot (bottom)
            "-filter_complex",
            f"[0:v]scale={VIDEO_WIDTH}:{half_h}:force_original_aspect_ratio=increase,"
            f"crop={VIDEO_WIDTH}:{half_h}[top];"
            f"[1:v]scale={VIDEO_WIDTH}:{half_h}:force_original_aspect_ratio=increase,"
            f"crop={VIDEO_WIDTH}:{half_h}[bot];"
            f"[top][bot]vstack=inputs=2[v]",
            "-map", "[v]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(VIDEO_FPS),
            "-t", str(duration),
            stacked_path
        ], capture_output=True, check=True)
        slide_path = stacked_path
        print("      ✅ Split-screen composite ready")

    # Step 2: Captions (word-synced via Whisper, or fallback)
    subs_path = str(TEMP_DIR / f"{filename}_subs.ass")
    if word_timestamps:
        _make_captions_whisper(word_timestamps, subs_path, caption_hex, hook=hook)
        print("      ✅ Captions done (word-synced)")
    else:
        _make_captions_fallback(captions, duration - 0.3, subs_path)
        print("      ✅ Captions done (fallback timing)")

    # Step 3: Background music
    bgm_path = str(TEMP_DIR / f"{filename}_bgm.m4a")
    has_bgm = False
    if BGM_ENABLED:
        print("      🎵 Generating dark ambient soundtrack...")
        has_bgm = generate_bgm(duration, bgm_path)
        if has_bgm:
            print("      ✅ Soundtrack ready")
        else:
            print("      ⚠️  BGM failed, continuing without music")

    # Step 4: Final merge (with #ad overlay + CTA overlay)
    out_path = str(OUTPUT_DIR / f"{filename}.mp4")
    subs_escaped = subs_path.replace(os.sep, '/').replace(':', '\\\\:')

    filter_complex = []
    audios = ["[1:a]volume=1.0[voice]"]
    amix_inputs = ["voice"]
    
    if USE_BACKGROUND_VIDEO and BACKGROUND_VIDEO_VOLUME > 0:
        audios.append(f"[0:a]volume={BACKGROUND_VIDEO_VOLUME}[game]")
        amix_inputs.append("game")
        
    if has_bgm:
        audios.append(f"[2:a]volume={BGM_VOLUME}[music]")
        amix_inputs.append("music")
        
    if len(audios) > 1:
        mix_str = f"[{']['.join(amix_inputs)}]amix=inputs={len(amix_inputs)}:duration=first:normalize=0[aout]"
        filter_complex_str = ";".join(audios) + ";" + mix_str
    else:
        filter_complex_str = audios[0] + ";[voice]anull[aout]"

    inputs = ["-i", slide_path, "-i", audio]
    if has_bgm:
        inputs.extend(["-i", bgm_path])

    # Build video filter: subtitles + FTC #ad overlay (first 3s) + CTA overlay (last 3s)
    # Detect font for drawtext
    _win_font = Path("C:/Windows/Fonts/impact.ttf")
    _linux_fonts = [
        Path("/usr/share/fonts/truetype/msttcorefonts/Impact.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    if _win_font.exists():
        _dt_font = "C\\:/Windows/Fonts/impact.ttf"
    else:
        _raw = next((str(f) for f in _linux_fonts if f.exists()), None)
        _dt_font = _raw if _raw else None

    vf_parts = [f"ass={subs_escaped}"]

    # Affiliate-only overlays (FTC #ad badge + typeable Linktree URL).
    # RESET: these belong to the monetization layer and are skipped
    # entirely when MONETIZATION_ENABLED is False. Captions (ass=...)
    # above are always applied.
    if _dt_font and MONETIZATION_ENABLED:
        # FTC disclosure: "#ad" in top-left corner for first 3 seconds
        vf_parts.append(
            f"drawtext=fontfile='{_dt_font}':text='%23ad':"
            f"fontsize=42:fontcolor=white:borderw=3:bordercolor=black@0.8:"
            f"x=30:y=40:enable='lt(t,3)'"
        )
        # On-screen URL overlay (last 7 seconds) — solves the
        # "pinned comment isn't clickable on new channels" problem
        # by giving viewers a short URL they can type. Linktree
        # is the funnel; the featured affiliate is at the top.
        # Strip protocol so it fits and reads as a typeable handle.
        _link_display = LINKTREE_URL.replace("https://", "").replace("http://", "")
        # Escape ':' (FFmpeg drawtext meta-char) so the URL renders cleanly
        _link_display_safe = _link_display.replace(":", r"\:")
        _cta_start = max(0, duration - 7)
        # Yellow eyebrow above the link
        vf_parts.append(
            f"drawtext=fontfile='{_dt_font}':text='ALL TOOLS BELOW':"
            f"fontsize=44:fontcolor=yellow:borderw=4:bordercolor=black:"
            f"x=(w-text_w)/2:y=h-220:enable='gte(t,{_cta_start})'"
        )
        # Big readable URL — typeable when YouTube doesn't make it clickable
        vf_parts.append(
            f"drawtext=fontfile='{_dt_font}':text='{_link_display_safe}':"
            f"fontsize=64:fontcolor=white:borderw=5:bordercolor=black:"
            f"box=1:boxcolor=black@0.55:boxborderw=18:"
            f"x=(w-text_w)/2:y=h-150:enable='gte(t,{_cta_start})'"
        )
        print("      ⚖️  FTC #ad overlay + on-screen URL overlay added")

    vf_str = ",".join(vf_parts)

    result = subprocess.run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", filter_complex_str,
        "-vf", vf_str,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-pix_fmt", "yuv420p", "-r", str(VIDEO_FPS),
        "-movflags", "+faststart",
        out_path,
    ], capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg error: {result.stderr[-300:]}")

    size = Path(out_path).stat().st_size / (1024 * 1024)
    print(f"   ✅ Video ready: {filename}.mp4 ({size:.1f} MB)")
    return out_path


# ═══════════════════════════════════════════════════════════════
#  AGENT 5: PUBLISHER — YouTube Upload (YouTube API, FREE)
# ═══════════════════════════════════════════════════════════════

def generate_thumbnail(image_path: str, hook: str, slug: str) -> str | None:
    """Generate a YouTube thumbnail: first AI image + hook text overlay.

    Uses FFmpeg drawtext with Impact font. Embeds text directly via text=
    parameter to avoid Windows path-in-filtergraph escaping issues.
    """
    if not image_path or not Path(image_path).exists():
        return None

    out_path = str(OUTPUT_DIR / f"thumb_{slug}.jpg")

    # Detect font path — Windows vs Linux (GitHub Actions)
    win_font = Path("C:/Windows/Fonts/impact.ttf")
    linux_fonts = [
        Path("/usr/share/fonts/truetype/msttcorefonts/Impact.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    if win_font.exists():
        # FFmpeg needs the drive colon escaped ONCE inside a filtergraph:
        # C\:/Windows/... . The previous double backslash produced C\\:/...
        # which FFmpeg misparsed, so thumbnails silently failed on Windows.
        # (Linux CI was unaffected — it takes the branch below.)
        font_arg = "C\\:/Windows/Fonts/impact.ttf"
    else:
        raw = next((str(f) for f in linux_fonts if f.exists()), None)
        if not raw:
            print("      ⚠️  No font found for thumbnail — skipping")
            return None
        font_arg = raw

    # Wrap hook to max 32 chars per line, strip non-ASCII (emojis break drawtext)
    hook_ascii = hook.encode("ascii", errors="ignore").decode("ascii").strip()
    words = hook_ascii.split()
    text_lines, cur = [], []
    for w in words:
        if sum(len(x) for x in cur) + len(cur) + len(w) > 32 and cur:
            text_lines.append(" ".join(cur).upper())
            cur = [w]
        else:
            cur.append(w)
    if cur:
        text_lines.append(" ".join(cur).upper())
    text_lines = text_lines[:3]

    # Escape special chars for FFmpeg drawtext text= value.
    # The apostrophe MUST use the close-quote idiom '\'' — a backslash-
    # escaped quote (\') corrupts the filtergraph as soon as more options
    # follow text=, which silently killed the thumbnail for every hook
    # containing "you're", "Gravity's", etc. Verified: with \' those hooks
    # fail and clean hooks pass; with '\'' all pass.
    def _esc(s: str) -> str:
        return (s.replace("\\", "\\\\")
                 .replace(":", "\\:")
                 .replace("'", "'\\''"))

    # Build one drawtext filter per line, positioned vertically within the dark bar
    filters = [
        f"scale=1280:720:force_original_aspect_ratio=increase",
        f"crop=1280:720",
        f"drawbox=x=0:y=ih-170:w=iw:h=170:color=black@0.78:t=fill",
    ]
    n = len(text_lines)
    line_h = 60   # approx pixels per line at fontsize 54
    total_h = n * line_h + (n - 1) * 8
    start_y = f"h-155+((155-{total_h})/2)"
    for i, line in enumerate(text_lines):
        y_expr = f"{start_y}+{i*(line_h+8)}" if i > 0 else start_y
        filters.append(
            f"drawtext=fontfile='{font_arg}':text='{_esc(line)}':"
            f"fontsize=54:fontcolor=yellow:borderw=5:bordercolor=black@0.95:"
            f"x=(w-text_w)/2:y={y_expr}"
        )

    vf = ",".join(filters)

    # Use forward-slash input path (FFmpeg reads these fine on Windows)
    # Use native path for output — forward-slash output paths fail on Windows
    img_path_fwd = str(Path(image_path).resolve()).replace("\\", "/")
    out_path_native = str(Path(out_path).resolve())   # keeps backslashes on Windows

    result = subprocess.run(
        ["ffmpeg", "-y", "-i", img_path_fwd, "-vf", vf, "-q:v", "2", out_path_native],
        capture_output=True, text=True, timeout=30,
    )

    if result.returncode == 0 and Path(out_path).exists():
        size_kb = Path(out_path).stat().st_size / 1024
        print(f"      🖼️  Thumbnail ready ({size_kb:.0f} KB)")
        return out_path
    else:
        print(f"      ⚠️  Thumbnail failed: {result.stderr[-200:]}")
        return None


def _post_pinned_comment(yt, video_id: str, comment_text: str):
    """Post a comment on the video and pin it. Contains the affiliate link.

    Pinned comments are the PRIMARY clickable link surface for Shorts
    (description links became non-clickable Aug 2024).
    """
    try:
        # Post comment
        comment_body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "snippet": {
                        "textOriginal": comment_text,
                    }
                }
            }
        }
        result = yt.commentThreads().insert(
            part="snippet", body=comment_body
        ).execute()
        comment_id = result["snippet"]["topLevelComment"]["id"]
        print(f"   📌 Pinned comment posted (affiliate link)")
        return comment_id
    except Exception as e:
        print(f"   ⚠️  Pinned comment failed: {e}")
        return None


def upload_youtube(video_path: str, title: str, desc: str, tags: list,
                   thumbnail_path: str = None, script: dict = None) -> dict:
    """Upload to YouTube with FTC-compliant description + pinned affiliate comment."""
    if not os.path.exists(YOUTUBE_SECRETS_FILE):
        print("   📤 YouTube not configured — video saved locally")
        print("      (Set up client_secrets.json when ready)")
        return {"status": "local_only", "path": video_path}

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        print("   ⚠️  YouTube libraries not installed. Run:")
        print("      pip install google-auth google-auth-oauthlib google-api-python-client")
        return {"status": "missing_deps", "path": video_path}

    SCOPES = [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.force-ssl",
    ]
    # NOTE: keeping the scope list minimal so it matches what
    # auth_youtube.py grants. Adding scopes here without re-auth
    # would trigger google-auth to request a broader scope at
    # refresh time, and Google rejects with 'invalid_scope'.
    # youtube.upload covers videos.insert; youtube.force-ssl
    # covers thumbnails.set, commentThreads.insert, and comment
    # pinning — that's all we need.
    creds = None

    if os.path.exists(YOUTUBE_TOKEN_FILE):
        # Load with the token's OWN scopes — do NOT pass SCOPES here.
        # Passing an explicit list makes google-auth set creds.scopes to that
        # narrower list, and the refresh writeback below then serialises the
        # NARROWED set back over youtube_token.json. In CI that silently
        # stripped yt-analytics.readonly on every run before the retention
        # step could read it (2026-08-24..09-06: 14 videos, 0 recorded).
        # The grant itself always had all three scopes; only the on-disk copy
        # was being shrunk. A token may hold MORE scopes than the code asks
        # for — never fewer (see LESSONS.md, the May invalid_scope outage).
        creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(YOUTUBE_SECRETS_FILE, SCOPES)
            creds = flow.run_local_server(port=8090)
        with open(YOUTUBE_TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    yt = build("youtube", "v3", credentials=creds)

    all_tags = list(set(tags + YOUTUBE_DEFAULT_TAGS))

    body = {
        "snippet": {"title": title[:100], "description": desc[:5000],
                     "tags": all_tags, "categoryId": YOUTUBE_CATEGORY},
        "status": {"privacyStatus": YOUTUBE_PRIVACY,
                    "selfDeclaredMadeForKids": YOUTUBE_MADE_FOR_KIDS},
    }

    media = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True, chunksize=1024*1024)

    print("   📤 Uploading to YouTube...")
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"      ⏳ {int(status.progress()*100)}%")

    vid = response["id"]
    # Long-form (landscape) isn't a Short — the /shorts/ URL would be
    # misleading in logs. Pick the form that matches the output format.
    url = (f"https://youtube.com/watch?v={vid}" if VIDEO_WIDTH >= VIDEO_HEIGHT
           else f"https://youtube.com/shorts/{vid}")
    print(f"   ✅ Live at: {url}")

    # Upload custom thumbnail
    if thumbnail_path and Path(thumbnail_path).exists():
        try:
            thumb_media = MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
            yt.thumbnails().set(videoId=vid, media_body=thumb_media).execute()
            print(f"   🖼️  Thumbnail set")
        except Exception as e:
            print(f"   ⚠️  Thumbnail upload failed (channel may need verification): {e}")

    # Pinned comment — the only clickable surface on a Short.
    # Bridge (our own documentary) takes priority; the affiliate variant
    # only returns if MONETIZATION_ENABLED is switched back on.
    if script and BRIDGE_ENABLED and not MONETIZATION_ENABLED:
        try:
            bridge = _build_bridge_comment(script)
            if bridge:
                _post_pinned_comment(yt, vid, bridge)
                print("   🌉 Bridge comment pinned (→ latest documentary)")
            else:
                print("   ℹ️  No long-form published yet — bridge comment skipped")
        except Exception as e:
            print(f"   ⚠️  Could not post bridge comment: {e}")
    elif script and MONETIZATION_ENABLED:
        try:
            from compliance import build_pinned_comment
            comment_text = build_pinned_comment(script)
            _post_pinned_comment(yt, vid, comment_text)
        except Exception as e:
            print(f"   ⚠️  Could not post pinned comment: {e}")

    # Log for feedback loop
    if script:
        _log_upload(vid, script, title)

    return {"status": "uploaded", "id": vid, "url": url}


# ═══════════════════════════════════════════════════════════════
#  ORCHESTRATOR — The One Command
# ═══════════════════════════════════════════════════════════════

def _slug(name: str) -> str:
    # Strip non-ASCII first (removes emojis that break FFmpeg on Windows paths)
    ascii_name = name.encode("ascii", errors="ignore").decode("ascii")
    return re.sub(r'[\s]+', '_', re.sub(r'[^\w\s-]', '', ascii_name)).strip('_')[:50].lower()


def _clean_temp():
    if TEMP_DIR.exists():
        for item in TEMP_DIR.iterdir():
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)


def create_video(topic: str = None, upload: bool = True) -> dict:
    """
    THE MAIN PIPELINE — one call creates one complete YouTube Short.

    🧠 Brain   → writes script + image prompts
    👁️ Eyes    → generates AI images
    🎙️ Voice   → records voiceover
    🎬 Director → assembles final video
    📤 Publisher → uploads to YouTube
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    r = {"timestamp": ts}

    try:
        # ── STEP 1: BRAIN ───────────────────────────────────
        print("\n  ┌─ 1/5 ── 🧠 BRAIN ──────────────────────────")
        script = generate_script(topic)
        r["script"] = script
        slug = _slug(script["title"])
        sid = f"{ts}_{slug}"

        # ── STEP 2: EYES ────────────────────────────────────
        print("\n  ┌─ 2/5 ── 👁️  EYES ──────────────────────────")
        image_prompts = script.get("image_prompts")
        if not image_prompts and not USE_BACKGROUND_VIDEO:
            # LLM failed to return prompts — short concrete stock subjects.
            # Lead with the topic, then generic cinematic science fillers
            # that always return strong Pexels results.
            _t = script.get("topic", "galaxy")
            image_prompts = [_t, "galaxy", "nebula", "deep space", "stars"]
            print("      ⚠️  No image prompts from LLM — using stock science fallbacks")

        # A/B: photos (Ken Burns) vs stock video clips, alternating daily.
        # Needs ≥3 clips to run variant B; otherwise falls back to photos
        # and is LOGGED as photos so the readout stays honest.
        images, video_clips = [], []
        visual_variant = "gameplay" if USE_BACKGROUND_VIDEO else _pick_visual_variant()
        if visual_variant == "videos":
            video_clips = generate_video_clips(image_prompts or [], sid)
            if len(video_clips) < 3:
                print("      ⚠️  Too few clips — falling back to photo variant")
                visual_variant, video_clips = "photos", []
        if not video_clips:
            images = generate_images(image_prompts or [], sid)
        script["visual_variant"] = visual_variant
        print(f"      🅰️🅱️  Visual variant: {visual_variant}")
        r["images"] = images

        # ── STEP 3: VOICE (word timings captured during synthesis) ──
        print("\n  ┌─ 3/5 ── 🎙️  VOICE ─────────────────────────")
        audio_path = str(TEMP_DIR / f"{sid}.mp3")
        duration, word_ts = generate_voice(
            script["script"], audio_path,
            voice=script.get("voice"), rate=script.get("voice_rate"))
        r["audio"] = audio_path

        # Emergency fallback only — Edge TTS boundaries are deterministic,
        # but if they ever come back empty, try Whisper (no-ops gracefully
        # if faster-whisper isn't installed).
        if not word_ts:
            word_ts = transcribe_words(audio_path)

        # ── STEP 4: DIRECTOR ────────────────────────────────
        print("\n  ┌─ 4/5 ── 🎬 DIRECTOR ───────────────────────")
        video_path = assemble_video(audio_path, images, script["caption_lines"], sid,
                                    word_timestamps=word_ts, video_clips=video_clips,
                                    caption_hex=script.get("caption_hex", "&H0000FFFF"),
                                    hook=script.get("hook", ""))
        r["video"] = video_path

        # Generate thumbnail from first AI image (must happen before temp cleanup)
        thumb_path = None
        if images:
            print("      🖼️  Generating thumbnail...")
            thumb_path = generate_thumbnail(images[0], script.get("hook", script["title"]), slug)
            r["thumbnail"] = thumb_path

        # ── STEP 4.5: DESCRIPTION ───────────────────────────
        # RESET: with monetization off there are no affiliate links and
        # no FTC disclosure to inject, so we build a plain curiosity
        # description (title blurb + hashtags). The compliance module is
        # only used when MONETIZATION_ENABLED brings affiliates back.
        def _plain_description(s: dict) -> str:
            tags = s.get("hashtags") or ["#shorts", "#science", "#mindblown"]
            parts = [s.get("description", "").strip()]
            # Bridge: send Shorts viewers to the weekly documentary. Also
            # states the reason to subscribe — series identity only converts
            # if something actually names the promise.
            if BRIDGE_ENABLED:
                lf = _latest_longform()
                if lf:
                    parts.append(f"▶ FULL DOCUMENTARY: {lf['title']}\n"
                                 f"https://youtube.com/watch?v={lf['id']}")
                series = s.get("series", "")
                promise = ""
                try:
                    promise = CONTENT_SERIES.get(s.get("archetype", ""), {}).get("promise", "")
                except NameError:
                    pass
                if series:
                    parts.append(f"📺 {series} — {promise}\n"
                                 f"Subscribe for a new episode every day"
                                 + (", plus a full deep dive every Sunday." if LONGFORM_ENABLED else "."))
            parts.append(" ".join(tags))
            return "\n\n".join(p for p in parts if p).strip()

        if MONETIZATION_ENABLED:
            print("\n  ┌─ ⚖️  COMPLIANCE ─────────────────────────────")
            try:
                from compliance import build_compliant_description, validate_compliance
                compliance = validate_compliance(script)
                if compliance["warnings"]:
                    for w in compliance["warnings"]:
                        print(f"      ⚠️  {w}")
                if compliance["errors"]:
                    for e in compliance["errors"]:
                        print(f"      ❌ {e}")
                if compliance["passed"]:
                    print("      ✅ Compliance check passed")
                compliant_desc = build_compliant_description(script)
            except Exception as e:
                print(f"      ⚠️  Compliance module error: {e} — using basic description")
                compliant_desc = _plain_description(script)
        else:
            compliant_desc = _plain_description(script)

        # ── STEP 5: PUBLISHER ───────────────────────────────
        print("\n  ┌─ 5/5 ── 📤 PUBLISHER ──────────────────────")
        if upload:
            # Archive BEFORE the upload so the URL is in the record
            # _log_upload writes, and exists before any cross-post runs.
            script["render_url"] = _archive_render(video_path)
            r["upload"] = upload_youtube(
                video_path, script["title"],
                compliant_desc, script.get("tags", []),
                thumbnail_path=thumb_path, script=script,
            )
            # Auto-delete local video after successful upload to save storage
            if r["upload"].get("status") == "uploaded":
                try:
                    os.remove(video_path)
                    print(f"   🗑️  Local file deleted (saved to YouTube)")
                    r["video"] = r["upload"]["url"]
                except OSError:
                    pass
        else:
            print("   ⏭️  Skipping upload (--no-upload)")
            r["upload"] = {"status": "skipped"}

        r["status"] = "success"

    except Exception as e:
        r["status"] = "error"
        r["error"] = str(e)
        print(f"\n   ❌ Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Always clean temp files to save storage
        _clean_temp()

    return r


def _run_analyzer_refresh():
    """Run the Analyzer in autopilot mode to refresh the content brief."""
    print("\n  ┌─ 📊 ANALYZER — Refreshing content brief...")
    try:
        import argparse as _ap
        from analyzer import run_full_analysis
        _args = _ap.Namespace(trends=False, mine=False, competitors=False, brief=False)
        run_full_analysis(_args)
        print("  └─ ✅ Fresh brief ready")
    except Exception as e:
        print(f"  └─ ⚠️  Analyzer failed: {e} — using last brief")


def run_autopilot(interval: int, upload: bool):
    """Run forever, creating videos at set intervals.
    Refreshes the Analyzer brief every 5 videos so topics stay current.
    """
    print(f"  🚀 AUTOPILOT ENGAGED — 1 video every {interval} min")
    print("  Press Ctrl+C to stop\n")

    count = 0
    while True:
        count += 1

        # Refresh Analyzer brief: on first run, then every 5 videos
        if count == 1 or count % 5 == 0:
            _run_analyzer_refresh()

        print(f"\n{'═'*50}")
        print(f"  🔄 AUTOPILOT — Video #{count} — {datetime.now():%H:%M:%S}")
        print(f"{'═'*50}")

        try:
            create_video(upload=upload)
            _clean_temp()
        except Exception as e:
            print(f"  ❌ {e} — will retry next cycle")
            _clean_temp()  # Always clean up even on error

        nxt = datetime.now().timestamp() + interval * 60
        print(f"\n  💤 Next video at {datetime.fromtimestamp(nxt):%H:%M:%S}")
        time.sleep(interval * 60)


def print_summary(results: list):
    """Print results summary."""
    print("\n  ╔══════════════════════════════════════════╗")
    print("  ║           ✅ MISSION COMPLETE             ║")
    print("  ╚══════════════════════════════════════════╝\n")

    for i, r in enumerate(results):
        title = r.get("script", {}).get("title", "?")
        status = r.get("status", "?")
        print(f"  {'✅' if status == 'success' else '❌'} {title}")
        if r.get("video"):
            print(f"     📁 {r['video']}")
        up = r.get("upload", {})
        if up.get("url"):
            print(f"     🔗 {up['url']}")
        elif up.get("status") == "local_only":
            print(f"     💾 Saved locally")
        if r.get("error"):
            print(f"     ❌ {r['error']}")
        print()

    # Save log
    log = OUTPUT_DIR / f"log_{results[0]['timestamp']}.json"
    with open(log, "w") as f:
        json.dump([{
            "timestamp": r.get("timestamp"), "status": r.get("status"),
            "title": r.get("script", {}).get("title"), "video": r.get("video"),
            "youtube": r.get("upload", {}).get("url"),
        } for r in results], f, indent=2)
    print(f"  📋 Log: {log}\n")


# ═══════════════════════════════════════════════════════════════
#  CLI
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="YOU — Your AI agent for YouTube Shorts",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
  EXAMPLES:
    python you.py                       One video, random topic
    python you.py "quantum physics"     Specific topic
    python you.py --batch 5             Make 5 videos
    python you.py --no-upload           Save locally only
    python you.py --autopilot           Run forever
    python you.py --autopilot --every 120  Every 2 hours
    python you.py --voices              List available voices
        """,
    )
    parser.add_argument("topic", nargs="?", help="Specific topic (optional)")
    parser.add_argument("--batch", type=int, help="Number of videos")
    parser.add_argument("--no-upload", action="store_true", help="Don't upload")
    parser.add_argument("--autopilot", action="store_true", help="Run forever")
    parser.add_argument("--every", type=int, default=AUTOPILOT_INTERVAL, help="Minutes between runs")
    parser.add_argument("--voices", action="store_true", help="List voices")
    parser.add_argument("--force", action="store_true",
                        help="Upload even if today's cadence (MAX_UPLOADS_PER_DAY) is already met")

    args = parser.parse_args()

    # ── List voices ──────────────────────────────────────────
    if args.voices:
        list_voices()
        return

    # ── Banner ───────────────────────────────────────────────
    print()
    print("  ╔══════════════════════════════════════════╗")
    print("  ║          YOU v2.0 — Online                ║")
    print("  ║   AI Tools Affiliate · Zero effort.       ║")
    print("  ╚══════════════════════════════════════════╝")

    # ── Check API key ────────────────────────────────────────
    if not GEMINI_API_KEY:
        print("\n  ❌ GEMINI_API_KEY not set!\n")
        print("  Do this once (30 seconds):")
        print("    1. Go to: https://aistudio.google.com/apikey")
        print("    2. Click 'Create API Key'")
        print("    3. Run:  export GEMINI_API_KEY='your-key'")
        print("       Or paste it in config.py")
        sys.exit(1)

    # ── Check FFmpeg ─────────────────────────────────────────
    if not shutil.which("ffmpeg"):
        print("\n  ❌ FFmpeg not found!\n")
        print("  Install it:")
        print("    Ubuntu/Debian: sudo apt install ffmpeg")
        print("    Mac:           brew install ffmpeg")
        print("    Windows:       choco install ffmpeg")
        sys.exit(1)

    # ── Check edge-tts ───────────────────────────────────────
    try:
        import edge_tts
    except ImportError:
        print("\n  ❌ edge-tts not installed!\n")
        print("  Run: pip install edge-tts")
        sys.exit(1)

    upload = not args.no_upload

    # ── Cadence guard (slot-aware runs) ──────────────────────
    # The workflow fires more than once a day so a failed slot gets a
    # second chance (2026-09-11: apt timeout, day lost). Each slot counts
    # today's uploads and stands down once MAX_UPLOADS_PER_DAY is met.
    # Only the default single-video path is gated: --batch and --autopilot
    # are explicit multi-run intents, --no-upload never counts, and
    # --force is the deliberate override.
    if upload and not args.force and not args.autopilot and not args.batch:
        done = _uploads_today()
        if done >= MAX_UPLOADS_PER_DAY:
            print(f"\n  ⏭️  Already at cadence: {done}/{MAX_UPLOADS_PER_DAY} upload(s) today "
                  f"(UTC{CADENCE_TZ_OFFSET_HOURS:+g}). Standing down.")
            print("     (pass --force to upload anyway)\n")
            return

    # ── Run ──────────────────────────────────────────────────
    if args.autopilot:
        run_autopilot(args.every, upload)

    elif args.batch:
        results = []
        for i in range(args.batch):
            print(f"\n{'═'*50}")
            print(f"  📹 VIDEO {i+1} OF {args.batch}")
            print(f"{'═'*50}")
            results.append(create_video(upload=upload))
            if i < args.batch - 1:
                print("\n  ⏳ Cooling down 10s...")
                time.sleep(10)
        print_summary(results)
        _exit_with_status(results, upload)

    else:
        result = create_video(topic=args.topic, upload=upload)
        print_summary([result])
        _exit_with_status([result], upload)


def _exit_with_status(results: list, upload: bool):
    """Exit non-zero if any video failed or (when uploading) failed to upload.

    Without this, create_video()'s try/except would swallow upload errors
    silently and the GitHub Actions job would falsely report success — which
    is exactly how we missed 10 days of revoked-token failures.
    """
    if not results:
        return
    failed = [r for r in results if r.get("status") == "error"]
    if upload:
        not_uploaded = [
            r for r in results
            if r.get("status") != "error"
            and r.get("upload", {}).get("status") not in ("uploaded", "skipped")
        ]
    else:
        not_uploaded = []

    if failed or not_uploaded:
        print("\n  ❌ Pipeline finished with failures:")
        for r in failed:
            print(f"     · pipeline error: {r.get('error', 'unknown')}")
        for r in not_uploaded:
            print(f"     · upload failed: {r.get('upload', {})}")
        sys.exit(1)


if __name__ == "__main__":
    main()
