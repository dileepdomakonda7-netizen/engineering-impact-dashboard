# PostHog Engineering Impact Dashboard

> **Who matters most on the engineering team — and why?**
> A single-page interactive dashboard that turns 90 days of GitHub activity into a ranked, narrative view of engineering contribution. Built for [WorkWeave](https://workweave.io).

**Live demos:**
| Version | URL | What's new |
|---------|-----|-----------|
| v3 (latest) | https://posthog-impact-dashboard-one.vercel.app | Rank-based archetypes · transparent formulas · hiring manager notes |
| v2 | https://v2-five-henna.vercel.app | 4-dimension model · 2×2 scatter map · insight callouts |
| v1 | https://v1-tau-orpin.vercel.app | 3-dimension baseline |

---

## What does it do?

Imagine you're a teacher grading students, but instead of one exam score, you're looking at:
- How hard were the assignments they completed? *(Delivery)*
- How often did they help classmates understand stuck problems? *(Team Leverage)*
- Did they take responsibility and finish things nobody else wanted to finish? *(Problem Ownership)*
- Did they raise their hand first when someone needed feedback? *(Influence)*

This dashboard does exactly that — for software engineers — using real data from GitHub pull requests and code reviews.

---

## How it works — step by step

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         THE PIPELINE                                    │
│                                                                         │
│   STEP 1          STEP 2           STEP 3          STEP 4              │
│                                                                         │
│  GitHub API  ──►  Compute  ──►  Build HTML  ──►  Deploy               │
│  (raw data)       scores         dashboard        to Vercel            │
│                                                                         │
│  670 merged       4 formulas      Chart.js         Public URL          │
│  PRs + reviews    1 composite     scatter plot      in < 10s           │
│                   score           + cards                              │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 1 — Fetch data from GitHub

```mermaid
flowchart LR
    A["GitHub API\n/repos/PostHog/posthog"] -->|"List closed PRs\n(page by page)"| B["670 merged PRs\nlast 90 days"]
    B -->|"Fetch each PR detail\n(for file counts)"| C["PR details\nfiles · lines · body"]
    C -->|"Fetch reviews\nfor every PR"| D["Review events\nreviewer · state · time · length"]
    D -->|"Save everything"| E["_data_cache.json\n(8h TTL — skip re-fetch)"]
```

> **Why so many API calls?**
> GitHub's PR list endpoint is stingy — it doesn't include how many files changed or how many lines were added. We have to ask for each PR individually. 670 PRs × 2 API calls = ~1,340 requests total. The cache saves these so you only pay that cost once.

---

### Step 2 — Compute scores

Think of this like a school report card with 4 subjects, but each grade uses a real formula instead of a teacher's gut feeling.

```
┌──────────────────────────────────────────────────────────────────────┐
│  ENGINEER SCORECARD                                                  │
│                                                                      │
│  📦 DELIVERY (40%)                                                   │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  How complex was the work they shipped?                    │     │
│  │                                                            │     │
│  │  complexity = log(1+files) × log(1+lines)  ← big PRs     │     │
│  │  rev_eff    = 1/(1 + change_requests × 0.3) ← clean code │     │
│  │  trust_mult = 1 + 0.3 × clean_merge_rate   ← first pass  │     │
│  │                                                            │     │
│  │  Delivery = complexity × rev_eff × trust_mult             │     │
│  └────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  🤝 LEVERAGE (35%)                                                   │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  Did they unblock teammates?                               │     │
│  │                                                            │     │
│  │  Reviews on PRs open > 48h → counted 2×  ← stall-breaker │     │
│  │  depth_mult = 1 + avg comment length/300  ← not rubber    │     │
│  │  breadth    = log(1 + distinct authors)   ← cross-team    │     │
│  │                                                            │     │
│  │  Leverage = (unblocking×2 + other) × depth × breadth     │     │
│  └────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  🎯 OWNERSHIP (15%)                                                  │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  Did they close loops?                                     │     │
│  │                                                            │     │
│  │  issue_closing_prs × 3  ← "closes #123" in PR body       │     │
│  │  stale_rescues × 2      ← reviewed PRs open > 5 days     │     │
│  └────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  ⚡ INFLUENCE (10%)                                                  │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  Were they proactive?                                      │     │
│  │                                                            │     │
│  │  first_reviews + cr_given × 0.5                           │     │
│  │  (first to review a PR, or gave "changes requested")      │     │
│  └────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  🏆 COMPOSITE IMPACT SCORE                                           │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  All 4 raw scores normalized 0–100 within the team        │     │
│  │                                                            │     │
│  │  Impact = 0.40×D + 0.35×L + 0.15×O + 0.10×I             │     │
│  └────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────┘
```

---

### Step 3 — Assign archetypes (v3 logic)

Every engineer gets a label that describes *how* they contribute, not just how much.

```mermaid
flowchart TD
    START([Engineer has D, L, O scores]) --> Q1{Top-quartile rank\nin BOTH D and L?\nAND D≥40, L≥40?}
    Q1 -->|Yes| FSF["🔮 Full-Stack Force\nShips AND multiplies the team"]
    Q1 -->|No| Q2{L is dominant\nAND top-30% rank\nAND L≥25?}
    Q2 -->|Yes| TA["🟢 Team Amplifier\nUnblocks everyone, reviews broadly"]
    Q2 -->|No| Q3{D is dominant\nAND top-30% rank?}
    Q3 -->|Yes| FD["🟠 Feature Driver\nConsistently ships complex work"]
    Q3 -->|No| Q4{O is dominant\nAND top-30% rank?}
    Q4 -->|Yes| RC["🔵 Reliable Closer\nCloses issues, rescues stalled PRs"]
    Q4 -->|No| QW["⚫ Quiet Workhorse\nSteady contributor across all areas"]
```

> **Why rank-based?** In v2, score-based thresholds (D ≥ 50 → Feature Driver) failed because the distribution was so skewed that even a leverage score of 13.9 technically fell in the "top quartile." Rank-based rules look at actual position in the sorted list, not absolute score.

---

### Step 4 — Build the dashboard

```
┌──────────────────────────────────────────────────────────────────────┐
│  DASHBOARD LAYOUT (single page, no scrolling)                        │
│                                                                      │
│  ██ HEADER: PostHog · Engineering Impact         [📋 Hiring Notes]  │
│  ████████████████████████████████████████████████████████████████   │
│  #1 webjunkie [Feature Driver] 63.9 — Ships high-complexity work…   │
│  #2 richardsolomou [Team Amplifier] 57.4 — Reviewed 89 PRs…        │
│  ████████████████████████████████████████████████████████████████   │
│                                                                      │
│  ┌─── IMPACT MAP ───┐  ┌──────── TOP 5 CARDS ─────────────────┐    │
│  │  L ↑             │  │  #1 webjunkie  [Feature Driver]  63.9 │    │
│  │  Team Amplifier  │  │  ► click → formula derivation panel   │    │
│  │        ●         │  │                                        │    │
│  │  ─────────────── │  │  #2 richardsolomou [Team Amplifier]   │    │
│  │              ●   │  │  #3 Gilbert09   [Feature Driver]       │    │
│  │  Feature Driver  │  │  #4 pauldambra  [Feature Driver]       │    │
│  │           D →    │  │  #5 rnegron     [Feature Driver]       │    │
│  └──────────────────┘  └────────────────────────────────────────┘   │
│                                                                      │
│  ┌─ BREAKDOWN ──┐  ┌── INSIGHTS ─────────────────┐  ┌─ SCORING ─┐  │
│  │ stacked bars │  │ ⚠ Review bottleneck 2 eng   │  │ D  40%    │  │
│  │ per engineer │  │ 🔍 Hidden leader: depth      │  │ L  35%    │  │
│  │              │  │ 🔗 Cross-team glue           │  │ O  15%    │  │
│  └──────────────┘  └──────────────────────────────┘  └───────────┘  │
└──────────────────────────────────────────────────────────────────────┘
```

The HTML is a **single self-contained file** — no server, no build step. All data is embedded as a JSON blob at the bottom of `index.html`. Chart.js is loaded from a CDN.

---

### Step 5 — The Hiring Manager Notes modal

Click **📋 Hiring Manager Notes** in the top-right to open a confidential panel:

```
┌────────────────────────────────────────────────────────────────────┐
│  Confidential · For Hiring Manager                                 │
│  Engineering Signal Report — PostHog                               │
│  Strengths & development areas · 90 days of GitHub signal         │
│                                                ──────── [×] ────   │
├──── #1  [avatar] webjunkie  [Feature Driver]  63.9 ───────────────┤
│  ✓ Strengths                │  ⚠ Development Areas                │
│  ─────────────────────────  │  ─────────────────────────────────  │
│  Ships high-complexity       │  Minimal team investment —          │
│  work — 18 PRs averaging     │  low review volume and narrow       │
│  8.2 files each              │  author reach; works largely        │
│                              │  in isolation                       │
│  87% clean-merge rate —      │  Limited ownership engagement —     │
│  code trusted on first       │  rarely closes tracked issues       │
│  read; reduces reviewer      │  or rescues stalled work            │
│  cost significantly          │                                     │
├──── #2  richardsolomou  [Team Amplifier]  57.4 ───────────────────┤
│  ...                                                               │
└────────────────────────────────────────────────────────────────────┘
```

Every bullet is derived from a real GitHub signal. No gut-feel opinions.

---

## Why not commits, lines of code, or raw PR count?

```
❌  Commits    — easily gamed; no signal on complexity or outcome
❌  LOC        — a 3-line auth fix beats 500 lines of boilerplate
❌  PR count   — quantity without quality; ignores review friction
❌  Stars/forks — irrelevant for internal team measurement

✅  Log-scaled complexity  — rewards meaningful change, not volume
✅  Trust score            — % merged with zero change requests
✅  Unblocking reviews     — reviews on stale PRs (>48h old) count 2×
✅  Issue-closing PRs      — solves documented pain, not just code
```

---

## How to run it yourself

### Prerequisites
- Python 3.9+
- A GitHub personal access token (Settings → Developer settings → Personal access tokens)

### Install
```bash
pip install -r requirements.txt
```

### Run (generates `index.html`)
```bash
# First run — fetches all data (takes ~5 minutes, ~1,340 API calls)
python fetch_data.py --token YOUR_GITHUB_TOKEN

# Subsequent runs — uses cached data (< 8h old)
python fetch_data.py

# Force re-fetch
python fetch_data.py --token YOUR_TOKEN --no-cache

# Custom output file
python fetch_data.py --output my_dashboard.html
```

### Regenerate v1 / v2 from cache
```bash
python v1/generate.py   # reads ../_data_cache.json, outputs v1/index.html
python v2/generate.py   # reads ../_data_cache.json, outputs v2/index.html
```

### Deploy to Vercel
```bash
# Root (v3)
vercel deploy --prod

# v1
cd v1 && vercel deploy --prod

# v2
cd v2 && vercel deploy --prod
```

---

## File structure

```
ProjectWeave/
│
├── fetch_data.py          # Main script — fetches GitHub data, scores engineers,
│                          # generates index.html. Run this to rebuild v3.
│
├── index.html             # v3 dashboard (generated — do not edit directly)
├── vercel.json            # Vercel config: static site, no build step
├── requirements.txt       # Python deps: requests>=2.31.0
│
├── plan.md                # 90-minute build plan written for reviewers
├── versions.md            # Full version history with formulas and results
│
├── v1/
│   ├── generate.py        # v1 dashboard generator (3-dimension model)
│   ├── index.html         # v1 dashboard (generated)
│   └── vercel.json
│
└── v2/
    ├── generate.py        # v2 dashboard generator (4-dimension + archetypes)
    ├── index.html         # v2 dashboard (generated)
    └── vercel.json
```

> `_data_cache.json` is gitignored — it's 18 MB of raw GitHub API responses, recreated automatically on first run.

---

## Honest limitations

| Gap | Why it matters | Acknowledged in UI |
|-----|---------------|---------------------|
| Informal help is invisible | Slack, pairing, design reviews don't appear in GitHub | ✅ |
| PR difficulty isn't captured | A 3-line routing fix may be harder than 300 lines of CRUD | ✅ |
| Leave/absence skews scores | Out 4 weeks → lower score regardless of quality | ✅ |
| Review depth proxied by length | Long unhelpful comment = same score as short precise one | ✅ |

> **Dashboard disclaimer:** *"Scores surface signals, not verdicts. Every number links to a real GitHub event you can verify. Use to start conversations, not end them."*

---

## Tech stack

| Layer | Choice | Why |
|-------|--------|-----|
| Data fetching | Python + `requests` | Simple, no dependencies beyond stdlib |
| Dashboard | Single-file HTML + Chart.js CDN | Zero build step, instant Vercel deploy |
| Charts | Chart.js 4.4 | Scatter + bar in one library, good customization |
| Hosting | Vercel static | Free, instant, global CDN |
| Caching | Local JSON file (8h TTL) | Avoids re-paying 1,340 API calls on re-runs |
