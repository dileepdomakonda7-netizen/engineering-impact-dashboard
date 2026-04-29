# Dashboard Version History

| Version | Live URL | Key additions |
|---------|----------|---------------|
| **v3** | https://posthog-impact-dashboard-one.vercel.app | Rank-based archetypes · quick-scan strip · transparent derivations · hiring manager notes |
| **v2** | https://v2-five-henna.vercel.app | 4-dimension model · score-based archetypes · 2×2 scatter map · insight callouts |
| **v1** | https://v1-tau-orpin.vercel.app | 3-dimension baseline · engineer cards · grouped bar chart |

---

## v3 — Discernment, transparency, and hiring context
**Live:** https://posthog-impact-dashboard-one.vercel.app  
**Files:** `fetch_data.py` · `index.html` · `vercel.json`

### What changed from v2

- **Quick-scan strip** — dark header band answers "who matters most and why" before any scrolling. Shows all 5 engineers in one line: rank · avatar · name · archetype pill · score · one-sentence why.
- **Rank-based archetypes** — rewritten with rank position logic (not score thresholds) to prevent skewed distributions collapsing everyone into one label. Full-Stack Force requires top-quartile rank AND score ≥ 40 in both D and L — genuinely rare. Previous score-based threshold collapsed most of the contributor pool into Feature Driver.
- **Transparent score derivation** — clicking a card opens a two-column detail panel. Right column shows the exact formula with real numbers: `18 PRs × avg 4.1 files/PR × 1.26× trust mult (87% clean-merge rate)`. Fully reversible by any reviewer.
- **Archetype rationale** — detail panel explains *why this label, not another*, citing specific percentile rank and absolute dimension scores.
- **Specific insights** — replaced generic callouts with three data-driven named insights: review bottleneck (% of reviews concentrated in 2 engineers), hidden leader (highest discussion depth per PR vs. team median), cross-team glue (widest author reach). All cite real numbers.
- **Impact definition** — verbatim in methodology panel: *"Impact is the degree to which an engineer changes what ships, what holds up, and how fast everyone else moves."*
- **Quadrant labels** — scatter map quadrants labeled with archetype names: Full-Stack Force / Feature Driver / Team Amplifier / Quiet Workhorse.
- **Hiring Manager Notes** — button in the header opens a confidential modal with a strengths/development-areas breakdown for each of the top 5 engineers. Every bullet is derived from a real GitHub signal (e.g. "87% clean-merge rate — code trusted on first read, reduces reviewer cost significantly" or "Minimal team investment — low review volume and narrow author reach; works largely in isolation"). Designed for a hiring manager or engineering lead reviewing the output.

### Archetype rules (v3)

| Archetype | Rule |
|-----------|------|
| Full-Stack Force | Top-quartile rank in D AND L, both absolute scores ≥ 40 |
| Team Amplifier | L is dominant dimension, top-30% rank in L, L ≥ 25 |
| Feature Driver | D is dominant dimension, top-30% rank in D |
| Reliable Closer | O is dominant, top-30% rank in O |
| Quiet Workhorse | All others |

### Top 5 results (v3)

| Rank | Engineer | Archetype | Impact | D | L | O | I |
|------|----------|-----------|--------|---|---|---|---|
| #1 | webjunkie | Feature Driver | 63.9 | 100.0 | 28.7 | 52.9 | 59.5 |
| #2 | richardsolomou | Team Amplifier | 57.4 | 11.7 | 100.0 | 73.5 | 66.7 |
| #3 | Gilbert09 | Feature Driver | 56.9 | 86.8 | 27.1 | 29.4 | 83.3 |
| #4 | pauldambra | Feature Driver | 44.2 | 87.5 | 13.9 | 0.0 | 42.9 |
| #5 | rnegron | Feature Driver | 38.8 | 46.9 | 30.9 | 23.5 | 57.1 |

*D = Delivery Quality · L = Team Leverage · O = Problem Ownership · I = Influence. All scores normalized 0–100.*

### Scoring formula (v3)

```
complexity    = Σ log(1 + files_changed) × log(1 + min(lines, 3000))
rev_eff       = 1 / (1 + changes_requested_received × 0.3 / merged_prs)
trust_mult    = 1 + 0.3 × (trust_prs / merged_prs)

Delivery   = complexity × rev_eff × trust_mult
Leverage   = (unblocking_reviews × 2 + other_reviews) × depth_mult × log(1 + distinct_authors)
Ownership  = issue_closing_prs × 3 + stale_rescues × 2
Influence  = first_reviews + cr_given × 0.5

Impact = 0.40 × Delivery_n + 0.35 × Leverage_n + 0.15 × Ownership_n + 0.10 × Influence_n
```

All dimensions normalized 0–100 relative to the active contributor pool.

---

## v2 — Archetypes, contextual metrics, insight callouts
**Live:** https://v2-five-henna.vercel.app  
**Files:** `v2/generate.py` · `v2/index.html` · `v2/vercel.json`

### What changed from v1

- **4 dimensions** — replaced 3-dimension model (Delivery/Quality/Leverage) with: Delivery Quality (40%), Team Leverage (35%), Problem Ownership (15%), Influence (10%).
- **New metrics added:**
  - *Unblocking score* — reviews given on PRs open >48h (counted 2× in leverage formula)
  - *Stale rescue* — reviews on PRs open >5 days
  - *Trust score* — % of merged PRs with 0 change requests from others
  - *First-reviewer rate* — % of reviewed PRs where this engineer was first to review
  - *Issue-closing PRs* — detected via `closes/fixes #N` regex in PR body
  - *Discussion depth* — average reviewers per merged PR (proxy for PR complexity)
- **Archetypes introduced** — Tech Lead / Feature Driver / Force Multiplier / Contributor, assigned by score-based thresholds (D_n ≥ 50 AND L_n ≥ 50 → Tech Lead, etc.). Replaced in v3 with rank-based rules after discovering score thresholds collapsed under skewed distributions.
- **2×2 Impact Map** — Chart.js scatter plot with Delivery vs. Team Leverage axes and quadrant shading.
- **Insight callouts** — three computed insight cards: best unblocking engineer, highest trust rate vs. team average, widest review breadth.
- **Evidence panel** — click-to-expand panel per card showing top 3 PRs with clean-merge and closes-issue badges.
- **Data caching** — raw PR and review data saved to `_data_cache.json` (8h TTL) to avoid re-fetching 1,340 API calls on every run.

### Scoring formula (v2)

```
Delivery  = complexity × revision_efficiency × (1 + 0.3 × trust_rate)
Leverage  = (unblocking_reviews × 2 + other_reviews) × depth_mult × log(1 + breadth)
Ownership = issue_closing_prs × 3 + stale_rescues × 2
Influence = first_reviews + cr_given × 0.5

Impact = 0.40 × Delivery_n + 0.35 × Leverage_n + 0.15 × Ownership_n + 0.10 × Influence_n
```

### Top 5 results (v2)

| Rank | Engineer | Archetype | Impact | D | L | O | I |
|------|----------|-----------|--------|---|---|---|---|
| #1 | webjunkie | Feature Driver | 63.9 | 100.0 | 28.7 | 52.9 | 59.5 |
| #2 | richardsolomou | Force Multiplier | 57.4 | 11.7 | 100.0 | 73.5 | 66.7 |
| #3 | Gilbert09 | Feature Driver | 56.9 | 86.8 | 27.1 | 29.4 | 83.3 |
| #4 | pauldambra | Feature Driver | 44.2 | 87.5 | 13.9 | 0.0 | 42.9 |
| #5 | rnegron | Contributor | 38.8 | 46.9 | 30.9 | 23.5 | 57.1 |

### Known limitations resolved in v3

- Archetypes collapsed under skewed score distributions (e.g. L=13.9 was "top quartile" because most contributors had near-zero leverage). Fixed with rank-based thresholds + score floors.
- No explanation of *why* a label was assigned — added archetype rationale in v3.
- No quick overview — required scrolling to understand who was on the list. Fixed with quick-scan strip.
- No hiring context — no strengths/weaknesses per engineer. Fixed with Hiring Manager Notes modal.

---

## v1 — Initial build (3-dimension baseline)
**Live:** https://v1-tau-orpin.vercel.app  
**Files:** `v1/generate.py` · `v1/index.html` · `v1/vercel.json`

### What was built

- Python script fetching last 90 days of merged PRs and reviews from `PostHog/posthog` via GitHub REST API.
- **3 dimensions:** Delivery (40%), Code Quality (35%), Team Leverage (25%).
- **Metrics:** log-scaled PR complexity (`log(1+files) × log(1+lines)`), average review cycles per PR (`1/(1+avg_CR×2)`), reviews given weighted by comment body length.
- **Dashboard:** 5 engineer cards with inline dimension bars, grouped horizontal bar chart, methodology panel.
- **Bug fixed mid-build:** GitHub PR list endpoint omits `changed_files`/`additions`/`deletions` — added a second-pass fetch of individual PR detail endpoints.
- **Hosting:** Vercel static deploy (`vercel.json` with `buildCommand: null`).

### Scoring formula (v1)

```
Delivery      = Σ log(1 + files_changed) × log(1 + min(lines, 3000))
Code Quality  = 100 / (1 + avg_CR_received × 2)
Team Leverage = reviews_given × (1 + min(avg_chars_per_review / 300, 2.0))

Impact = 0.40 × Delivery_n + 0.35 × Quality_n + 0.25 × Leverage_n
```

### Top 5 results (v1)

| Rank | Engineer | Impact | D | Q | L |
|------|----------|--------|---|---|---|
| #1 | webjunkie | 83.2 | 100.0 | 100.0 | 33.0 |
| #2 | Gilbert09 | 79.6 | 86.8 | 100.0 | 39.6 |
| #3 | pauldambra | 75.1 | 87.5 | 100.0 | 20.4 |
| #4 | richardsolomou | 64.7 | 11.7 | 100.0 | 100.0 |
| #5 | rnegron | 62.4 | 46.9 | 100.0 | 34.5 |

*D = Delivery · Q = Code Quality · L = Team Leverage.*

### Known limitations resolved in v2

- Code Quality score (`1/(1+avg_CR×2)`) was near-100 for almost everyone — minimal differentiation signal.
- Review quality proxied only by body length — no timing signal (stale vs. fresh PR).
- No unblocking or stale-rescue detection.
- Insight section was generic, not data-specific.
- No archetype labeling; composite score conflated very different contribution styles.
