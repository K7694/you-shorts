# YOU — Weekly Report · 2026-11-29 07:09 UTC

Read the **Falsifiers** table first. Everything else is context.

## Channel
- **98 subs** · 88,870 views · 217 videos (lifetime)
- last 30 d Shorts: **9,776 views** · 13 subs · **1.33 subs/1k**

## Shorts — views at 48 h (equal-age cohorts)
| cohort | n | median | mean | ≥50 | max | window |
|---|---|---|---|---|---|---|
| last 30 | 30 | **174** | 339 | 23 | 1190 | 2026-10-28 → 2026-11-26 |
| prior 30 | 30 | 512 | 586 | 26 | 1180 | 2026-09-27 → 2026-10-27 |

last/prior median ratio: **×0.34** (the falsifier bar is ×0.53; anything between 0.53 and 1.88 is noise at n=30)

last 10 uploads: 11-17 **406** UNSOLVED · 11-18 **33** UNSOLVED · 11-19 **1190** HOW IT WORKS · 11-20 **162** UNSOLVED · 11-21 **295** UNSOLVED · 11-22 **1079** UNSOLVED · 11-23 **3** HOW IT WORKS · 11-24 **433** UNSOLVED · 11-25 **348** HOW IT WORKS · 11-26 **54** UNSOLVED

## Geography (90 d)
- top: **US** · US+UK+CA+AU **76.5%** · India 4.9% · fetched 2026-09-12
- US 70.0% · PH 9.5% · IN 4.9% · GB 3.2% · DE 3.0%

## Retention (peer-relative, 0.50 = median comparable video)
- recorded **149 / 244** eligible (≥72 h old)
- last 30 recorded: opening 0.378 · middle **0.382** · final 0.646 · overall 0.472 (n=30)

## Long-form
- 9 uploads · 30 d: 2 views · **0.2 watch-hours** (of 4,000)
  - 2026-08-30 The Unsolved Mysteries That Could Rewrite Physics
  - 2026-09-06 The Unsolved Mysteries That Could Rewrite Physics
  - 2026-09-13 What the Universe Hides: 6 Unsolved Mysteries That

## Pipeline
- CI last 7: 11-29 ✅ · 11-28 ✅ · 11-28 ✅ · 11-27 ✅ · 11-27 ✅ · 11-26 ✅ · 11-26 ✅
- scheduled start delay vs nominal cron: min 4h24 · median **8h53** · max 12h56
- render archive: **30 / 30** of records since the archive shipped have a URL
- LLM chain: groq → gemini → cerebras → openrouter (Cerebras 402 — billing; probe at session open)

## Falsifiers
| ID | claim | checkpoint | current | status |
|---|---|---|---|---|
| F1 | 2×/day does not halve per-video reach | 30 videos post-switch | — | not started |
| F2 | CTA overlay does not repeat May | 30 videos post-overlay | — | not started |
| F3 | The kit is sellable | 30 d post-launch | sales not tracked here | not started |
| F4 | Clone reaches like the original | clone week 8 | other repo | not started |
| F5 | Compilations get watched | after 3 monthly uploads | long-form 30d views 2 | not started |
| F6 | Meta reach worth the engineering | day 60 | not live | not started |
| F7 | Portfolio can become income | month 6 | cash not tracked here | manual |
| F8 | No termination exposure | continuous | CI failures last 7: 0 | manual — check Studio for notices |
| F9 | Affiliate accounts survive | day 150 per account | n/a | not started |

Milestone dates live in `config.MILESTONES`; a falsifier starts watching the day its milestone is set.

## Not live yet
- Meta reach (Phase 4) · Kit sales (Phase 7) · Clone (Phase 6)
