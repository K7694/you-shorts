# YOU — Weekly Report · 2026-12-27 05:30 UTC

Read the **Falsifiers** table first. Everything else is context.

## Channel
- **104 subs** · 97,957 views · 245 videos (lifetime)
- last 30 d Shorts: **9,619 views** · 8 subs · **0.83 subs/1k**

## Shorts — views at 48 h (equal-age cohorts)
| cohort | n | median | mean | ≥50 | max | window |
|---|---|---|---|---|---|---|
| last 30 | 30 | **232** | 339 | 25 | 1134 | 2026-11-25 → 2026-12-24 |
| prior 30 | 30 | 192 | 400 | 23 | 1190 | 2026-10-26 → 2026-11-24 |

last/prior median ratio: **×1.21** (the falsifier bar is ×0.53; anything between 0.53 and 1.88 is noise at n=30)

last 10 uploads: 12-15 **520** UNSOLVED · 12-15 **136** HOW IT WORKS · 12-17 **883** UNSOLVED · 12-18 **414** UNSOLVED · 12-19 **59** UNSOLVED · 12-20 **1134** WHAT IF · 12-21 **520** HOW IT WORKS · 12-22 **23** UNSOLVED · 12-23 **118** UNSOLVED · 12-24 **252** WHAT IF

## Geography (90 d)
- top: **US** · US+UK+CA+AU **76.5%** · India 4.9% · fetched 2026-09-12
- US 70.0% · PH 9.5% · IN 4.9% · GB 3.2% · DE 3.0%

## Retention (peer-relative, 0.50 = median comparable video)
- recorded **175 / 272** eligible (≥72 h old)
- last 30 recorded: opening 0.378 · middle **0.4** · final 0.653 · overall 0.48 (n=30)

## Long-form
- 9 uploads · 30 d: 5 views · **0.0 watch-hours** (of 4,000)
  - 2026-08-30 The Unsolved Mysteries That Could Rewrite Physics
  - 2026-09-06 The Unsolved Mysteries That Could Rewrite Physics
  - 2026-09-13 What the Universe Hides: 6 Unsolved Mysteries That

## Pipeline
- CI last 7: 12-27 ✅ · 12-26 ✅ · 12-26 ✅ · 12-25 ✅ · 12-25 ✅ · 12-24 ✅ · 12-24 ✅
- scheduled start delay vs nominal cron: min 2h53 · median **6h36** · max 9h22
- render archive: **30 / 30** of records since the archive shipped have a URL
- LLM chain: groq → gemini → cerebras → openrouter (Cerebras 402 — billing; probe at session open)

## Falsifiers
| ID | claim | checkpoint | current | status |
|---|---|---|---|---|
| F1 | 2×/day does not halve per-video reach | 30 videos post-switch | — | not started |
| F2 | CTA overlay does not repeat May | 30 videos post-overlay | — | not started |
| F3 | The kit is sellable | 30 d post-launch | sales not tracked here | not started |
| F4 | Clone reaches like the original | clone week 8 | other repo | not started |
| F5 | Compilations get watched | after 3 monthly uploads | long-form 30d views 5 | not started |
| F6 | Meta reach worth the engineering | day 60 | not live | not started |
| F7 | Portfolio can become income | month 6 | cash not tracked here | manual |
| F8 | No termination exposure | continuous | CI failures last 7: 0 | manual — check Studio for notices |
| F9 | Affiliate accounts survive | day 150 per account | n/a | not started |

Milestone dates live in `config.MILESTONES`; a falsifier starts watching the day its milestone is set.

## Not live yet
- Meta reach (Phase 4) · Kit sales (Phase 7) · Clone (Phase 6)
