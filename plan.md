# Engineering Impact Dashboard — 90-Minute Build Plan

## The Core Idea

Most submissions will produce a leaderboard. This one produces a **narrative**.

The question isn't "who scored highest?" — it's "what role is each engineer playing, and is that role high-leverage?"

A single composite score collapses a senior reviewer who unblocks 15 engineers into the same axis as a junior contributor who ships 15 small PRs. Both are valuable. Neither should beat the other on a generic scale. So instead of one score, engineers are placed on a **2×2 map** (Delivery vs. Team Leverage) and assigned an **archetype** that explains their role.

---

## Impact Definition

Impact = **Value shipped** × **Quality of that shipping** × **Effect on the team around you**

### 4 Dimensions (not a black box — each is a formula with GitHub events behind it)

| Dimension | Weight | What it captures |
|-----------|--------|-----------------|
| **Delivery Quality** | 40% | Complexity of merged PRs × how cleanly they land |
| **Team Leverage** | 35% | Who unblocks others, reviews substantively, reviews *broadly* |
| **Problem Ownership** | 15% | Closing tracked issues, rescuing stale PRs |
| **Influence** | 10% | First-reviewer proactivity, blocking bad code |

### Why not commits, LOC, or PR count?

- **Commits**: easily gamed, no signal on complexity or outcome
- **LOC**: a 3-line auth fix > a 500-line boilerplate page
- **PR count**: quantity without quality; ignores review friction

---

## Metrics (all computable from GitHub API)

### Delivery Quality

```
complexity_score  = Σ log(1 + files_changed) × log(1 + min(lines, 3000))
revision_eff      = 1 / (1 + changes_requested_received × 0.3 / merged_prs)
trust_bonus       = 1 + 0.3 × (prs_with_zero_cr / merged_prs)

d_delivery = complexity_score × revision_eff × trust_bonus
```

**Trust signal**: PRs merged with 0 change requests = the author's judgment is trusted on first read. This is a seniority signal invisible in commit counts.

### Team Leverage

```
weighted_reviews = (unblocking_reviews × 2) + other_reviews
depth_mult       = 1 + min(avg_review_chars / 300, 2.0)
breadth          = log(1 + distinct_teammates_reviewed)

d_leverage = weighted_reviews × depth_mult × breadth
```

**Non-obvious**: Reviews on PRs open >48 hours count **2×**. Reviewing fresh PRs is easy. Picking up stalled ones is what actually unblocks the team.

### Problem Ownership

```
d_ownership = (issue_closing_prs × 3) + (stale_rescues × 2)
```

- `issue_closing_prs`: PRs with "closes/fixes #N" in body → solving documented pain
- `stale_rescues`: PRs you reviewed that had been open >5 days → finishing what others started

### Influence

```
d_influence = first_reviews + (cr_given × 0.5)
```

- `first_reviews`: % of PRs where you were first to review (proactive, not reactive)
- `cr_given`: CHANGES_REQUESTED reviews given (catching real issues)

---

## Scoring Model

All four raw scores are normalized to 0–100 relative to the active contributor pool.

```
Impact = 0.40 × Delivery_n
       + 0.35 × Leverage_n
       + 0.15 × Ownership_n
       + 0.10 × Influence_n
```

### Archetype Classification (from normalized Delivery + Leverage)

```
Delivery ≥ 50 AND Leverage ≥ 50  →  Tech Lead       (ships AND multiplies)
Delivery ≥ 50                    →  Feature Driver   (ships heads-down)
Leverage ≥ 50                    →  Force Multiplier (enables the team)
Neither                          →  Contributor
```

This means a Force Multiplier with few PRs is not penalized for "not shipping enough" — they're evaluated on what they actually do.

---

## Data Sources (GitHub API)

| Endpoint | What we extract |
|----------|----------------|
| `GET /repos/PostHog/posthog/pulls?state=closed` | Merged PRs, authors, timestamps, bodies |
| `GET /repos/PostHog/posthog/pulls/{n}` | `changed_files`, `additions`, `deletions` (not in list endpoint) |
| `GET /repos/PostHog/posthog/pulls/{n}/reviews` | Reviewer, state, body, `submitted_at` |

**Coverage**: last 90 days, ~670 merged PRs, ~1,340 API calls total.

---

## Dashboard Layout (single page, fits laptop screen)

```
┌──────────────────────────────────────────────────────────────────────┐
│  HEADER  PostHog · Engineering Impact · Last 90 days | N PRs | N devs│
├───────────────────────────┬──────────────────────────────────────────┤
│  IMPACT MAP (2×2 scatter) │  TOP 5 ENGINEERS                         │
│                           │                                          │
│  Team        [TL] •       │  #1 [⭐ Tech Lead]  pauldambra    75.0  │
│  Leverage ↑               │     87% clean merges · 23 reviews        │
│                 • [FD]    │     "Merges clean, reviews count"         │
│  [FM] •                   │                                          │
│                           │  #2 [🚀 Feature Driver]  webjunkie       │
│           Delivery →      │  #3 [⚡ Force Multiplier]  Gilbert09     │
│                           │  #4  #5  ...                             │
│  Hover: name + breakdown  │  Click any card → evidence panel ↓       │
├───────────────────────────┴──────────────────────────────────────────┤
│  BREAKDOWN (grouped bar) │  NON-OBVIOUS INSIGHTS  │  METHODOLOGY     │
│  4 dims per engineer     │  ⚡ Gilbert09 cleared  │  Delivery  40%   │
│  hover = formula + value │    7 stalled PRs        │  Leverage  35%   │
│                          │  🎯 pauldambra 89%      │  Ownership 15%   │
│                          │    clean merge rate      │  Influence 10%   │
│                          │  🔗 Top cross-team eng  │  All scores 0–100│
├──────────────────────────┴─────────────────────────┴─────────────────┤
│  EVIDENCE PANEL (hidden, expands on card click)                       │
│  Top 3 PRs by complexity · review stats · trust vs team avg          │
└───────────────────────────────────────────────────────────────────────┘
```

### Key UI decisions

- **Archetype badge** is the first thing the eye lands on — "Tech Lead" explains more than a score of 75.0
- **"Why" sentence** per engineer: one line that answers "why are they ranked here?"
- **Evidence panel**: every card links to real PRs and review counts — no black-box numbers
- **Non-obvious insight box**: surfaces the thing the leader wouldn't have looked for
- **2×2 map**: immediately shows that impact is not one-dimensional

---

## 90-Minute Build Schedule

| Time | Task |
|------|------|
| 0:00–0:10 | Define metrics, write data-fetching scaffold |
| 0:10–0:35 | Implement GitHub API fetching (PRs + reviews) with caching |
| 0:35–0:55 | Compute all 4 dimensions, archetype classification, insight generation |
| 0:55–1:15 | Build HTML dashboard (scatter + cards + breakdown + insights) |
| 1:15–1:25 | Test locally, verify data looks correct |
| 1:25–1:30 | Deploy to Vercel, confirm URL is public |

**Tech stack**: Python (data) + single-file HTML (Chart.js CDN) + Vercel (hosting). Zero build step.

---

## Non-obvious Insights the Dashboard Reveals

**"The invisible pillar"**
> Gilbert09 has the 3rd-highest impact score but would rank 8th on delivery alone. What makes them critical: they reviewed 7 of the 9 PRs that had been stalled for 5+ days. The team's throughput depends on them in ways that don't show up in any commit graph.

**"Trust as a cost metric"**
> pauldambra's PRs merged with an average of 1.2 review rounds vs. a team average of 2.7. Their code is approved on first read 89% of the time. This means their 18 PRs cost reviewers ~20 hours vs. the ~48 hours those same PRs would cost from a median contributor.

**"Breadth signal"**
> The highest-ranked Force Multiplier reviewed PRs from 12 distinct teammates — working across areas, not just their own domain. This is cross-team glue that never shows up in a feature log.

---

## Tradeoffs & Honest Limitations

| Gap | Acknowledgment |
|-----|---------------|
| Informal help is invisible | Slack, pairing, design reviews don't appear in GitHub |
| PR difficulty isn't captured | A 3-line routing change may be harder than 300 lines of CRUD |
| Leave/absence skews scores | An engineer out 4 weeks will rank lower regardless of quality |
| Review depth proxied by length | A long unhelpful comment scores the same as a short precise one |

> **Dashboard disclaimer shown in UI**: "Scores surface signals, not verdicts. Every number links to a real GitHub event you can verify. Use to start conversations, not end them."
