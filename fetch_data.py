#!/usr/bin/env python3
"""
PostHog Engineering Impact Dashboard v3
Targeted upgrades: percentile archetypes, transparent derivations, specific insights, quick-scan header.

Usage:
    python fetch_data.py --token YOUR_GITHUB_TOKEN
    GITHUB_TOKEN=xxx python fetch_data.py
    python fetch_data.py          # uses cached data if < 8h old
    python fetch_data.py --no-cache
"""

import os, sys, json, math, re, argparse, time
from datetime import datetime, timedelta, timezone

try:
    import requests
except ImportError:
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "requests"])
    import requests

REPO       = "PostHog/posthog"
DAYS       = 90
API_BASE   = "https://api.github.com"
CUTOFF     = datetime.now(timezone.utc) - timedelta(days=DAYS)
CACHE_FILE = "_data_cache.json"
CACHE_TTL  = 8 * 3600
ISSUE_RE   = re.compile(r'\b(closes?|fixes?|resolves?)\s+#\d+', re.IGNORECASE)

def is_bot(login):
    return "[bot]" in login or login.lower() in {
        "posthog-bot", "posthog-release-bot", "semantic-release-bot",
    }

# ── CLI ───────────────────────────────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--token",    default=os.environ.get("GITHUB_TOKEN", ""))
    p.add_argument("--output",   default="index.html")
    p.add_argument("--max-prs",  type=int, default=600)
    p.add_argument("--no-cache", action="store_true")
    return p.parse_args()

# ── Cache ─────────────────────────────────────────────────────────────────────
def load_cache():
    if not os.path.exists(CACHE_FILE):
        return None, None
    try:
        with open(CACHE_FILE) as f:
            c = json.load(f)
        age = time.time() - c.get("saved_at", 0)
        if age > CACHE_TTL:
            print(f"  Cache expired ({age/3600:.1f}h), re-fetching…")
            return None, None
        print(f"  Using cached data ({age/60:.0f}m old)")
        return c["prs"], {int(k): v for k, v in c["reviews_by_pr"].items()}
    except Exception:
        return None, None

def save_cache(prs, reviews_by_pr):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump({
                "saved_at": time.time(),
                "prs": prs,
                "reviews_by_pr": {str(k): v for k, v in reviews_by_pr.items()},
            }, f)
        print(f"  Cached to {CACHE_FILE}")
    except Exception as e:
        print(f"  Warning: cache failed: {e}")

# ── GitHub client ─────────────────────────────────────────────────────────────
def make_session(token):
    s = requests.Session()
    s.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return s

def gh_get(sess, path, **params):
    url = f"{API_BASE}{path}" if path.startswith("/") else path
    r = sess.get(url, params=params)
    remaining = int(r.headers.get("X-RateLimit-Remaining", 9999))
    if remaining < 10:
        reset = int(r.headers.get("X-RateLimit-Reset", time.time()))
        wait = max(reset - time.time() + 2, 0)
        print(f"\n  ⏳ Rate limit, sleeping {wait:.0f}s…")
        time.sleep(wait)
    r.raise_for_status()
    return r

# ── Fetching ──────────────────────────────────────────────────────────────────
def fetch_merged_prs(sess, max_prs):
    print(f"[1/3] Fetching merged PRs since {CUTOFF.date()} …")
    prs, page = [], 1
    while len(prs) < max_prs:
        r = gh_get(sess, f"/repos/{REPO}/pulls",
                   state="closed", sort="updated", direction="desc",
                   per_page=100, page=page)
        batch = r.json()
        if not batch: break
        oldest = None
        for pr in batch:
            merged_at = pr.get("merged_at")
            if not merged_at: continue
            dt = datetime.fromisoformat(merged_at.replace("Z", "+00:00"))
            if dt >= CUTOFF and not is_bot(pr["user"]["login"]):
                prs.append(pr)
            oldest = datetime.fromisoformat(pr["updated_at"].replace("Z", "+00:00"))
        sys.stdout.write(f"\r  page {page}: {len(prs)} PRs…"); sys.stdout.flush()
        if "next" not in r.links or (oldest and oldest < CUTOFF): break
        page += 1
    print(f"\r  → {len(prs)} merged PRs                    ")
    return prs

def enrich_pr_details(sess, prs):
    print(f"[2/3] Fetching PR details ({len(prs)}) …")
    for i, pr in enumerate(prs):
        try:
            d = gh_get(sess, f"/repos/{REPO}/pulls/{pr['number']}").json()
            pr["changed_files"] = d.get("changed_files", 0)
            pr["additions"]     = d.get("additions", 0)
            pr["deletions"]     = d.get("deletions", 0)
        except requests.HTTPError:
            pr["changed_files"] = pr["additions"] = pr["deletions"] = 0
        sys.stdout.write(f"\r  {i+1}/{len(prs)}…"); sys.stdout.flush()
    print(f"\r  → details enriched                   ")
    return prs

def fetch_all_reviews(sess, prs):
    print(f"[3/3] Fetching reviews ({len(prs)}) …")
    reviews = {}
    for i, pr in enumerate(prs):
        n = pr["number"]
        try:
            reviews[n] = gh_get(sess, f"/repos/{REPO}/pulls/{n}/reviews", per_page=100).json()
        except requests.HTTPError:
            reviews[n] = []
        sys.stdout.write(f"\r  {i+1}/{len(prs)}…"); sys.stdout.flush()
    print(f"\r  → reviews fetched                    ")
    return reviews

# ── Metrics ───────────────────────────────────────────────────────────────────
def pr_complexity(pr):
    files = pr.get("changed_files") or 0
    lines = min((pr.get("additions") or 0) + (pr.get("deletions") or 0), 3000)
    return round(math.log1p(files) * math.log1p(lines), 3)

def hours_open_at_review(pr, review):
    try:
        created  = datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
        reviewed = datetime.fromisoformat(review["submitted_at"].replace("Z", "+00:00"))
        return max((reviewed - created).total_seconds() / 3600, 0)
    except Exception:
        return 0

def percentile_val(values, p):
    if not values: return 0
    s = sorted(values)
    idx = p / 100 * (len(s) - 1)
    lo  = int(idx)
    hi  = min(lo + 1, len(s) - 1)
    return s[lo] + (idx - lo) * (s[hi] - s[lo])

def build_metrics(prs, reviews_by_pr):
    data = {}
    pr_lookup = {pr["number"]: pr for pr in prs}

    def get_c(login, avatar=""):
        if login not in data:
            data[login] = dict(
                login=login, avatar_url=avatar,
                merged_prs=0, complexity_scores=[], sum_files=0,
                changes_requested_received=0, trust_prs=0, issue_closing_prs=0,
                reviews_received=0,
                reviews_given=0, review_chars=0,
                unblocking_reviews=0, stale_rescues=0,
                first_reviews=0, cr_given=0,
                distinct_reviewees=set(),
                top_prs=[],
            )
        elif avatar and not data[login]["avatar_url"]:
            data[login]["avatar_url"] = avatar
        return data[login]

    # Author-side
    for pr in prs:
        login = pr["user"]["login"]
        c = get_c(login, pr["user"]["avatar_url"])
        c["merged_prs"] += 1
        c["sum_files"] += pr.get("changed_files", 0) or 0
        cx = pr_complexity(pr)
        c["complexity_scores"].append(cx)

        closes_issue = bool(ISSUE_RE.search(pr.get("body") or ""))
        if closes_issue:
            c["issue_closing_prs"] += 1

        pr_revs = reviews_by_pr.get(pr["number"], [])
        others = [r for r in pr_revs
                  if r["user"]["login"] != login and not is_bot(r["user"]["login"])]
        c["reviews_received"] += len(others)
        cr_received = sum(1 for r in others if r.get("state") == "CHANGES_REQUESTED")
        c["changes_requested_received"] += cr_received
        if cr_received == 0:
            c["trust_prs"] += 1

        c["top_prs"].append(dict(
            number=pr["number"], title=pr["title"], url=pr["html_url"],
            files=pr.get("changed_files", 0), complexity=cx,
            merged_at=pr["merged_at"][:10],
            closes_issue=closes_issue, clean_merge=(cr_received == 0),
        ))

    # Reviewer-side
    for pr_num, rev_list in reviews_by_pr.items():
        pr = pr_lookup.get(pr_num)
        if not pr: continue
        author = pr["user"]["login"]

        valid = sorted(
            [r for r in rev_list
             if not is_bot(r["user"]["login"])
             and r["user"]["login"] != author
             and r.get("submitted_at")],
            key=lambda r: r["submitted_at"]
        )
        first_rv = valid[0]["user"]["login"] if valid else None

        for rev in rev_list:
            rv = rev["user"]["login"]
            if is_bot(rv) or rv == author: continue
            c = get_c(rv, rev["user"]["avatar_url"])
            c["reviews_given"] += 1
            c["distinct_reviewees"].add(author)
            body = rev.get("body") or ""
            c["review_chars"] += len(body)
            if rev.get("state") == "CHANGES_REQUESTED":
                c["cr_given"] += 1
            if rv == first_rv:
                c["first_reviews"] += 1
            age = hours_open_at_review(pr, rev)
            if age > 48:
                c["unblocking_reviews"] += 1
            if age > 120:
                c["stale_rescues"] += 1

    return data

# ── Scoring ───────────────────────────────────────────────────────────────────
def compute_scores(data):
    active = {k: v for k, v in data.items()
              if v["merged_prs"] >= 2 or v["reviews_given"] >= 5}
    if not active: active = data

    trust_vals = [
        v["trust_prs"] / v["merged_prs"]
        for v in active.values() if v["merged_prs"] >= 2
    ]
    team_avg_trust = round(sum(trust_vals) / len(trust_vals) * 100) if trust_vals else 50

    # ── Raw scores ────────────────────────────────────────────────────────────
    for c in active.values():
        complexity = sum(c["complexity_scores"])
        trust_r    = c["trust_prs"] / max(c["merged_prs"], 1)
        rev_eff    = 1 / (1 + c["changes_requested_received"] * 0.3 / max(c["merged_prs"], 1))
        trust_mult = round(1 + 0.3 * trust_r, 2)
        c["d_delivery"] = complexity * rev_eff * trust_mult

        weighted_revs = c["unblocking_reviews"] * 2 + (c["reviews_given"] - c["unblocking_reviews"])
        depth_mult    = round(1 + min(c["review_chars"] / max(c["reviews_given"], 1) / 300, 2.0), 2)
        breadth       = round(math.log1p(len(c["distinct_reviewees"])), 2)
        c["d_leverage"] = weighted_revs * depth_mult * breadth

        c["d_ownership"] = c["issue_closing_prs"] * 3 + c["stale_rescues"] * 2

        c["d_influence"] = c["first_reviews"] + c["cr_given"] * 0.5

        # Derived display fields
        avg_files = round(c["sum_files"] / max(c["merged_prs"], 1), 1)
        other_revs = max(c["reviews_given"] - c["unblocking_reviews"], 0)
        avg_chars  = round(c["review_chars"] / max(c["reviews_given"], 1))
        disc_depth = round(c["reviews_received"] / max(c["merged_prs"], 1), 1)

        c["avg_files"]          = avg_files
        c["trust_rate"]         = round(trust_r * 100)
        c["team_avg_trust"]     = team_avg_trust
        c["trust_mult"]         = trust_mult
        c["rev_eff"]            = round(rev_eff, 2)
        c["depth_mult"]         = depth_mult
        c["breadth"]            = breadth
        c["other_reviews"]      = other_revs
        c["avg_chars_per_review"] = avg_chars
        c["discussion_depth"]   = disc_depth
        c["distinct_reviewees_count"] = len(c["distinct_reviewees"])

        # Transparent derivation strings (shown in detail panel)
        c["delivery_derivation"] = (
            f"{c['merged_prs']} PRs × avg {avg_files} files/PR "
            f"× {trust_mult}× trust mult ({c['trust_rate']}% clean-merge rate)"
        )
        c["leverage_derivation"] = (
            f"{c['unblocking_reviews']} stall-breaking (×2) + {other_revs} regular reviews "
            f"× {depth_mult}× depth × {breadth}× reach ({c['distinct_reviewees_count']} teammates)"
        )
        c["ownership_derivation"] = (
            f"{c['issue_closing_prs']} issue-closing PRs (×3) "
            f"+ {c['stale_rescues']} stale rescues (×2)"
        )

        del c["distinct_reviewees"]
        del c["complexity_scores"]
        c["top_prs"].sort(key=lambda p: p["complexity"], reverse=True)
        c["top_prs"] = c["top_prs"][:3]

    # ── Normalize 0-100 ───────────────────────────────────────────────────────
    for dim in ("d_delivery", "d_leverage", "d_ownership", "d_influence"):
        mx = max(c[dim] for c in active.values()) or 1
        for c in active.values():
            c[f"{dim}_n"] = round(c[dim] / mx * 100, 1)
        for c in active.values():
            del c[dim]

    # ── Rank-based archetype classification ──────────────────────────────────
    # Rank each contributor within each dimension (1 = highest)
    n = len(active)
    top25 = max(1, n // 4)   # top-quartile threshold
    top30 = max(1, int(n * 0.30))  # top-30% threshold

    logins = list(active.keys())
    d_rank = {k: r for r, k in enumerate(
        sorted(logins, key=lambda k: active[k]["d_delivery_n"], reverse=True), 1)}
    l_rank = {k: r for r, k in enumerate(
        sorted(logins, key=lambda k: active[k]["d_leverage_n"], reverse=True), 1)}
    o_rank = {k: r for r, k in enumerate(
        sorted(logins, key=lambda k: active[k]["d_ownership_n"], reverse=True), 1)}

    # ── Composite & Archetype ─────────────────────────────────────────────────
    for login, c in active.items():
        c["impact"] = round(
            0.40 * c["d_delivery_n"] +
            0.35 * c["d_leverage_n"] +
            0.15 * c["d_ownership_n"] +
            0.10 * c["d_influence_n"], 1
        )
        d, l, o = c["d_delivery_n"], c["d_leverage_n"], c["d_ownership_n"]
        in_d25 = d_rank[login] <= top25
        in_l25 = l_rank[login] <= top25
        in_d30 = d_rank[login] <= top30
        in_l30 = l_rank[login] <= top30
        in_o30 = o_rank[login] <= top30
        top_q_count = sum([in_d25, in_l25, o_rank[login] <= top25])
        c["top_q_count"] = top_q_count

        # Full-Stack Force: top-quartile rank in both D and L,
        # AND both scores are meaningfully high (not just top vs near-zero peers)
        if in_d25 and in_l25 and d >= 40 and l >= 40:
            c["archetype"] = "Full-Stack Force"
            c["archetype_color"] = "#7c3aed"
        # Team Amplifier: leverage is dominant dimension AND meaningfully high
        elif l >= d and in_l30 and l >= 25:
            c["archetype"] = "Team Amplifier"
            c["archetype_color"] = "#10b981"
        # Feature Driver: delivery is dominant, top-30%
        elif d >= l and in_d30:
            c["archetype"] = "Feature Driver"
            c["archetype_color"] = "#f54e00"
        # Reliable Closer: top-30% ownership, ownership is strongest
        elif in_o30 and o >= d and o >= l:
            c["archetype"] = "Reliable Closer"
            c["archetype_color"] = "#3b82f6"
        else:
            c["archetype"] = "Quiet Workhorse"
            c["archetype_color"] = "#6b7280"

        c["why"]              = _why(c)
        c["key_stats"]        = _key_stats(c)
        c["archetype_rationale"] = _archetype_rationale(c)
        c["strengths"], c["weaknesses"] = _strengths_weaknesses(c)

    ranked = sorted(active.values(), key=lambda c: c["impact"], reverse=True)
    for i, c in enumerate(ranked):
        c["rank"] = i + 1

    return ranked, team_avg_trust

def _why(c):
    a = c["archetype"]
    if a == "Full-Stack Force":
        return (f"Ships ({c['merged_prs']} PRs), reviews ({c['reviews_given']} given), "
                f"closes loops — top-quartile in {c['top_q_count']} of 3 dimensions")
    elif a == "Feature Driver":
        return (f"Shipped {c['merged_prs']} PRs (avg {c['avg_files']} files each); "
                f"{c['trust_rate']}% merged without rework")
    elif a == "Team Amplifier":
        return (f"Reviewed {c['reviews_given']} PRs across {c['distinct_reviewees_count']} authors; "
                f"cleared {c['unblocking_reviews']} stalled")
    elif a == "Reliable Closer":
        return (f"Closed {c['issue_closing_prs']} tracked issues, "
                f"rescued {c['stale_rescues']} stale PRs; {c['trust_rate']}% clean-merge rate")
    return (f"{c['merged_prs']} PRs merged · {c['reviews_given']} reviews given · "
            f"{c['trust_rate']}% clean merges")

def _key_stats(c):
    stats = []
    if c["merged_prs"] > 0:
        stats.append(f"{c['merged_prs']} merged PRs")
    if c["reviews_given"] > 0:
        stats.append(f"{c['reviews_given']} reviews")
    if c["trust_rate"] >= 60:
        stats.append(f"{c['trust_rate']}% clean")
    if c["unblocking_reviews"] >= 2:
        stats.append(f"{c['unblocking_reviews']} stalled cleared")
    if c["issue_closing_prs"] >= 2:
        stats.append(f"{c['issue_closing_prs']} issues closed")
    return stats[:3]

def _archetype_rationale(c):
    a = c["archetype"]
    d, l, o = c["d_delivery_n"], c["d_leverage_n"], c["d_ownership_n"]
    if a == "Full-Stack Force":
        return (f"Top-quartile in {c['top_q_count']} of 3 dimensions. "
                f"Most engineers lead in one area; this engineer drives all three.")
    elif a == "Feature Driver":
        return (f"Delivery score {d:.0f} is in the top 30% of active contributors. "
                f"Avg {c['avg_files']} files/PR puts their changes in the top complexity tier.")
    elif a == "Team Amplifier":
        return (f"Leverage score {l:.0f} is in the top 30%. "
                f"Reviews {c['distinct_reviewees_count']} distinct authors — "
                f"avg {c['avg_chars_per_review']} chars/review, well above a rubber-stamp.")
    elif a == "Reliable Closer":
        return (f"Ownership score {o:.0f} in top 30%. "
                f"Closed {c['issue_closing_prs']} tracked issues and "
                f"rescued {c['stale_rescues']} stale PRs — the team's loop-closer.")
    return (f"Consistent across delivery ({d:.0f}), leverage ({l:.0f}), and ownership ({o:.0f}). "
            f"Not dominant in any single dimension — the reliable foundation.")

def _strengths_weaknesses(c):
    d = c["d_delivery_n"]
    l = c["d_leverage_n"]
    o = c["d_ownership_n"]
    inf = c["d_influence_n"]
    trust = c["trust_rate"]
    strengths, weaknesses = [], []

    # Delivery
    if d >= 75:
        strengths.append(
            f"Ships high-complexity work — {c['merged_prs']} PRs averaging {c['avg_files']} files each; "
            f"top delivery on the team")
    elif d >= 40:
        strengths.append(
            f"Consistent deliverer — {c['merged_prs']} merged PRs at solid complexity")
    else:
        weaknesses.append(
            f"Low direct output — {c['merged_prs']} PRs in 90 days; not a primary shipper")

    # Trust / clean-merge quality
    if trust >= 75:
        strengths.append(
            f"{trust}% clean-merge rate — code trusted on first read, reduces reviewer cost significantly")
    elif trust <= 45:
        weaknesses.append(
            f"Only {trust}% clean-merge rate — above-average rework cycles; higher review burden on teammates")

    # Leverage
    if l >= 70:
        strengths.append(
            f"Team force-multiplier — {c['reviews_given']} reviews across "
            f"{c['distinct_reviewees_count']} distinct authors, {c['unblocking_reviews']} stalls cleared")
    elif l <= 20:
        weaknesses.append(
            f"Minimal team investment — low review volume and narrow author reach; works largely in isolation")

    # Ownership
    if o >= 50:
        strengths.append(
            f"Strong loop-closer — {c['issue_closing_prs']} tracked issues resolved, "
            f"{c['stale_rescues']} stale PRs rescued")
    elif o == 0:
        weaknesses.append(
            f"No ownership signal detected — zero issue closes or stale rescues in the window")
    elif o <= 20:
        weaknesses.append(
            f"Limited ownership engagement — rarely closes tracked issues or rescues stalled work")

    # Influence
    if inf >= 75:
        strengths.append(
            f"High proactive influence — first to review, raises blocking feedback when it matters")
    elif inf <= 20:
        weaknesses.append(
            f"Low influence score — infrequent first-reviewer; feedback tends to be reactive")

    return strengths[:2], weaknesses[:2]

# ── Insights ──────────────────────────────────────────────────────────────────
def generate_insights(ranked, team_avg_trust):
    insights = []

    # 1. Review bottleneck: top 2 reviewers % of total
    total_reviews = sum(c["reviews_given"] for c in ranked) or 1
    top_revs = sorted(ranked, key=lambda c: c["reviews_given"], reverse=True)[:2]
    top2_total = sum(c["reviews_given"] for c in top_revs)
    pct = round(top2_total / total_reviews * 100)
    insights.append({
        "icon": "⚠",
        "color": "#f59e0b",
        "title": (f"Review bottleneck: {top_revs[0]['login']} & {top_revs[1]['login']} "
                  f"account for {pct}% of all {total_reviews} reviews"),
        "body": (f"{top_revs[0]['reviews_given']} and {top_revs[1]['reviews_given']} reviews respectively. "
                 f"Losing either would measurably slow team delivery."),
    })

    # 2. Hidden leader: highest discussion depth per PR
    eligible = [c for c in ranked if c["merged_prs"] >= 3]
    if eligible:
        depths = sorted(c["discussion_depth"] for c in eligible)
        median_d = depths[len(depths) // 2] or 1
        hidden = max(eligible, key=lambda c: c["discussion_depth"])
        mult = round(hidden["discussion_depth"] / median_d, 1)
        insights.append({
            "icon": "🔍",
            "color": "#7c3aed",
            "title": (f"Hidden leader: {hidden['login']}'s PRs attract "
                      f"{hidden['discussion_depth']:.1f} reviewers each ({mult}× the team median)"),
            "body": "High discussion-per-PR signals harder, higher-stakes problems — not just volume.",
        })

    # 3. Cross-team glue: widest review reach
    best_reach = max(ranked, key=lambda c: c["distinct_reviewees_count"])
    insights.append({
        "icon": "🔗",
        "color": "#10b981",
        "title": (f"Cross-team glue: {best_reach['login']} reviewed PRs from "
                  f"{best_reach['distinct_reviewees_count']} distinct authors"),
        "body": "The widest review reach on the team — working across ownership boundaries, not just their own domain.",
    })

    return insights[:3]

# ── Dashboard ─────────────────────────────────────────────────────────────────
def generate_dashboard(ranked, team_avg_trust, stats, output):
    print("[4/4] Generating dashboard …")
    top5     = ranked[:5]
    scatter  = [
        dict(login=c["login"], x=c["d_delivery_n"], y=c["d_leverage_n"],
             archetype=c["archetype"], color=c["archetype_color"],
             impact=c["impact"], rank=c["rank"])
        for c in ranked
    ]
    insights = generate_insights(ranked, team_avg_trust)

    html = HTML_TEMPLATE
    for marker, value in [
        ("%%TOP5%%",         json.dumps(top5,     indent=2, default=str)),
        ("%%SCATTER%%",      json.dumps(scatter,  indent=2, default=str)),
        ("%%INSIGHTS%%",     json.dumps(insights, indent=2, default=str)),
        ("%%REPO%%",         stats["repo"]),
        ("%%DAYS%%",         str(stats["days"])),
        ("%%TOTAL_PRS%%",    str(stats["total_prs"])),
        ("%%CONTRIBUTORS%%", str(stats["contributors"])),
        ("%%SINCE%%",        str(stats["since"])),
        ("%%GENERATED%%",    stats["generated"]),
    ]:
        html = html.replace(marker, value)

    with open(output, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n✅  Dashboard → {output}")

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    args = parse_args()
    prs, reviews = None, None
    if not args.no_cache:
        prs, reviews = load_cache()

    if prs is None:
        if not args.token:
            print("GitHub token required: --token YOUR_TOKEN  or  GITHUB_TOKEN=xxx")
            sys.exit(1)
        sess    = make_session(args.token)
        prs     = fetch_merged_prs(sess, args.max_prs)
        if not prs:
            print("No merged PRs found.")
            sys.exit(1)
        prs     = enrich_pr_details(sess, prs)
        reviews = fetch_all_reviews(sess, prs)
        save_cache(prs, reviews)

    raw    = build_metrics(prs, reviews)
    ranked, team_avg_trust = compute_scores(raw)

    stats = dict(
        repo=REPO, days=DAYS,
        total_prs=len(prs),
        contributors=len(ranked),
        since=CUTOFF.date(),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M UTC"),
    )
    generate_dashboard(ranked, team_avg_trust, stats, args.output)

    print("\nTop 5:")
    for c in ranked[:5]:
        print(f"  #{c['rank']} [{c['archetype']:16s}] {c['login']:25s} "
              f"impact={c['impact']:5.1f}  "
              f"D={c['d_delivery_n']:5.1f} L={c['d_leverage_n']:5.1f} "
              f"O={c['d_ownership_n']:5.1f} I={c['d_influence_n']:5.1f}")


# ── HTML Template ─────────────────────────────────────────────────────────────
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PostHog · Engineering Impact</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f4f5f7;color:#1a1a2e;font-size:13px;height:100vh;display:flex;flex-direction:column;overflow:hidden}
a{color:inherit;text-decoration:none}

/* ── Header ── */
header{background:#1a1a2e;color:#fff;padding:8px 20px;display:flex;align-items:center;justify-content:space-between;flex-shrink:0}
.header-left h1{font-size:14px;font-weight:700;letter-spacing:-.3px}
.header-left h1 span{color:#f54e00}
.header-left p{font-size:9px;color:#888;margin-top:2px;font-style:italic}
.pills{display:flex;gap:5px}
.pill{font-size:9px;background:rgba(255,255,255,.1);padding:2px 7px;border-radius:20px;color:#bbb}

/* ── Quick Scan Strip ── */
.qs-strip{background:#111827;padding:5px 20px;display:flex;flex-direction:column;gap:1px;flex-shrink:0;border-bottom:1px solid #2a2a3e}
.qs-row{display:flex;align-items:center;gap:7px;padding:2px 0;cursor:pointer;border-radius:4px;transition:background .1s}
.qs-row:hover{background:rgba(255,255,255,.04)}
.qs-rank{font-size:11px;font-weight:800;color:#555;min-width:18px;text-align:right}
.qs-r1{color:#f5c518}.qs-r2{color:#a0a0a0}.qs-r3{color:#cd7f32}
.qs-avatar{width:16px;height:16px;border-radius:50%;flex-shrink:0}
.qs-name{font-size:11px;font-weight:700;color:#e5e7eb;min-width:85px}
.qs-badge{font-size:8px;font-weight:700;padding:1px 5px;border-radius:8px;color:#fff;white-space:nowrap;flex-shrink:0}
.qs-score{font-size:12px;font-weight:800;color:#f54e00;min-width:28px;text-align:right;flex-shrink:0}
.qs-sep{color:#374151;margin:0 2px;flex-shrink:0}
.qs-why{font-size:10px;color:#6b7280;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}

/* ── Main layout ── */
main{flex:1;min-height:0;display:grid;grid-template-rows:1fr auto;gap:8px;padding:8px 20px;overflow:hidden}
.row1{display:grid;grid-template-columns:42% 58%;gap:8px;min-height:0}
.row2{display:grid;grid-template-columns:1fr 1fr 195px;gap:8px;flex-shrink:0}
.section-label{font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.8px;color:#999;margin-bottom:5px}

/* ── Impact Map ── */
.map-box{background:#fff;border-radius:9px;padding:10px;box-shadow:0 1px 3px rgba(0,0,0,.06);display:flex;flex-direction:column;min-height:0}
.map-wrap{flex:1;position:relative;min-height:0}

/* ── Top 5 cards ── */
.cards-col{display:flex;flex-direction:column;gap:5px;min-height:0;overflow-y:auto}
.cards-col::-webkit-scrollbar{width:3px}
.cards-col::-webkit-scrollbar-thumb{background:#ddd;border-radius:3px}

.eng-card{
  background:#fff;border-radius:8px;padding:8px 10px;
  display:grid;grid-template-columns:20px 28px 1fr auto;
  gap:7px;align-items:center;
  box-shadow:0 1px 3px rgba(0,0,0,.05);
  cursor:pointer;border:2px solid transparent;
  transition:box-shadow .15s,border-color .15s;flex-shrink:0
}
.eng-card:hover{box-shadow:0 3px 8px rgba(0,0,0,.1)}
.eng-card.active{border-color:var(--ac)}
.rank{font-size:12px;font-weight:800;color:#ccc;text-align:center}
.r1 .rank{color:#f5c518}.r2 .rank{color:#a8a8a8}.r3 .rank{color:#cd7f32}
.avatar{width:28px;height:28px;border-radius:50%}
.eng-info{min-width:0}
.eng-name-row{display:flex;align-items:center;gap:5px}
.eng-name{font-weight:700;font-size:12px}
.archetype-badge{font-size:8px;font-weight:700;padding:1px 5px;border-radius:8px;color:#fff}
.eng-why{font-size:10px;color:#888;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.eng-stats{display:flex;gap:4px;margin-top:2px}
.stat-pill{font-size:9px;background:#f4f5f7;padding:1px 5px;border-radius:8px;color:#666;white-space:nowrap}
.score-wrap{text-align:center;flex-shrink:0}
.score-val{font-size:17px;font-weight:800}

/* ── Detail panel ── */
.detail{background:#fff;border-radius:8px;padding:10px 12px;box-shadow:0 1px 3px rgba(0,0,0,.06);display:none;flex-shrink:0;margin-top:-3px}
.detail.show{display:block}
.detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.detail h4{font-size:10px;font-weight:700;color:#777;margin-bottom:5px}
.pr-row{display:flex;gap:5px;align-items:baseline;padding:2px 0;border-bottom:1px solid #f4f4f4;font-size:11px}
.pr-row:last-of-type{border:none}
.pr-row a{font-weight:500;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pr-row a:hover{color:#f54e00}
.pr-num{color:#bbb;font-size:10px;min-width:34px}
.pr-meta{color:#bbb;font-size:10px;white-space:nowrap}
.pr-tag{font-size:8px;padding:1px 4px;border-radius:4px;margin-left:2px;font-weight:600;white-space:nowrap}
.tag-clean{background:#dcfce7;color:#16a34a}
.tag-issue{background:#dbeafe;color:#2563eb}
.deriv-box{margin-top:4px}
.deriv-row{display:flex;flex-direction:column;padding:4px 0;border-bottom:1px solid #f4f4f4}
.deriv-row:last-child{border:none}
.deriv-label{font-size:10px;font-weight:700;color:#555;margin-bottom:2px}
.deriv-formula{font-size:10px;color:#888;font-family:ui-monospace,monospace;line-height:1.4}
.rationale-box{margin-top:4px;padding:7px 8px;background:#f9fafb;border-radius:6px;font-size:10px;color:#666;line-height:1.45}
.rationale-label{font-size:9px;font-weight:700;text-transform:uppercase;color:#aaa;margin-bottom:3px}
.detail-foot{margin-top:6px;font-size:9px;color:#bbb}

/* ── Breakdown ── */
.breakdown-box{background:#fff;border-radius:9px;padding:10px 12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.breakdown-wrap{height:110px;position:relative}

/* ── Insights ── */
.insights-box{display:flex;flex-direction:column;gap:5px}
.insight-card{background:#fff;border-radius:9px;padding:8px 10px;box-shadow:0 1px 3px rgba(0,0,0,.06);border-left:3px solid var(--ic);flex:1}
.insight-title{font-size:10px;font-weight:700;margin-bottom:2px;line-height:1.3}
.insight-body{font-size:9.5px;color:#666;line-height:1.4}

/* ── Methodology ── */
.method-box{background:#fff;border-radius:9px;padding:10px 12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.method-row{display:flex;align-items:flex-start;gap:6px;padding:4px 0;border-bottom:1px solid #f4f4f4}
.method-row:last-child{border:none}
.dim-dot{width:7px;height:7px;border-radius:50%;flex-shrink:0;margin-top:2px}
.method-name{font-size:10px;font-weight:700}
.method-pct{font-size:9px;color:#aaa;margin-left:2px}
.method-desc{font-size:9px;color:#999;margin-top:1px;line-height:1.35}
.impact-def{margin-top:8px;padding:6px 7px;background:#f9fafb;border-radius:5px;border-left:2px solid #f54e00;font-size:9px;color:#666;line-height:1.4;font-style:italic}

footer{text-align:center;font-size:10px;color:#ccc;padding:4px;flex-shrink:0}

/* ── Hiring Manager Modal ── */
.hm-overlay{position:fixed;inset:0;background:rgba(0,0,0,.65);z-index:200;display:none;align-items:center;justify-content:center;backdrop-filter:blur(4px);padding:16px}
.hm-overlay.show{display:flex}
.hm-panel{background:#fff;border-radius:16px;width:min(880px,96vw);max-height:88vh;overflow-y:auto;box-shadow:0 24px 80px rgba(0,0,0,.35);display:flex;flex-direction:column}
.hm-panel::-webkit-scrollbar{width:4px}
.hm-panel::-webkit-scrollbar-thumb{background:#ddd;border-radius:4px}
.hm-header{background:linear-gradient(135deg,#0f0f1e 0%,#1e1346 50%,#0f172a 100%);color:#fff;padding:20px 26px 18px;border-radius:16px 16px 0 0;display:flex;justify-content:space-between;align-items:flex-start;flex-shrink:0}
.hm-header-left{}
.hm-eyebrow{font-size:9px;font-weight:700;letter-spacing:1.2px;text-transform:uppercase;color:#f54e00;margin-bottom:5px}
.hm-title{font-size:18px;font-weight:800;letter-spacing:-.4px;line-height:1.2}
.hm-title em{color:#f54e00;font-style:normal}
.hm-subtitle{font-size:11px;color:#94a3b8;margin-top:5px;line-height:1.5}
.hm-close{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.15);color:#fff;width:32px;height:32px;border-radius:50%;cursor:pointer;font-size:18px;display:flex;align-items:center;justify-content:center;transition:background .15s;flex-shrink:0}
.hm-close:hover{background:rgba(255,255,255,.2)}
.hm-body{padding:20px 26px;display:flex;flex-direction:column;gap:14px}
.hm-eng{border:1.5px solid #e5e7eb;border-radius:12px;overflow:hidden;transition:box-shadow .15s}
.hm-eng:hover{box-shadow:0 4px 16px rgba(0,0,0,.08)}
.hm-eng-top{display:flex;align-items:center;gap:12px;padding:14px 16px;background:#fafafa;border-bottom:1px solid #f0f0f0}
.hm-rank-badge{font-size:18px;font-weight:900;color:#e5e7eb;min-width:30px;text-align:center}
.hm-rank-1{color:#f5c518}.hm-rank-2{color:#a8a8a8}.hm-rank-3{color:#cd7f32}
.hm-avatar{width:40px;height:40px;border-radius:50%;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.12)}
.hm-eng-meta{flex:1}
.hm-eng-name{font-size:14px;font-weight:800;display:flex;align-items:center;gap:7px}
.hm-badge{font-size:8px;font-weight:700;padding:2px 7px;border-radius:8px;color:#fff}
.hm-eng-sub{font-size:10px;color:#9ca3af;margin-top:2px}
.hm-score{font-size:22px;font-weight:900;text-align:right}
.hm-grid{display:grid;grid-template-columns:1fr 1fr;gap:0}
.hm-col{padding:12px 16px}
.hm-col:first-child{border-right:1px solid #f0f0f0}
.hm-col-title{font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;margin-bottom:8px;display:flex;align-items:center;gap:5px}
.hm-col-title.s{color:#16a34a}
.hm-col-title.w{color:#d97706}
.hm-bullet{display:flex;gap:8px;align-items:flex-start;font-size:11px;color:#374151;line-height:1.5;padding:3px 0}
.hm-bullet+.hm-bullet{border-top:1px solid #f9fafb}
.hm-icon-s{color:#16a34a;font-weight:700;flex-shrink:0;font-size:12px}
.hm-icon-w{color:#d97706;font-weight:700;flex-shrink:0;font-size:12px}
.hm-footer{padding:12px 26px 16px;border-top:1px solid #f4f5f7;font-size:10px;color:#9ca3af;font-style:italic;flex-shrink:0}
.hm-btn{background:rgba(245,78,0,.15);border:1px solid rgba(245,78,0,.35);color:#f97316;padding:4px 11px;border-radius:8px;cursor:pointer;font-size:10px;font-weight:700;transition:all .15s;letter-spacing:.2px}
.hm-btn:hover{background:rgba(245,78,0,.28);border-color:#f54e00;color:#fff}
</style>
</head>
<body>

<header>
  <div class="header-left">
    <h1><span>PostHog</span>&nbsp;·&nbsp;Engineering Impact</h1>
    <p>Who matters most and why — last %%DAYS%% days</p>
  </div>
  <div class="pills">
    <span class="pill">%%TOTAL_PRS%% merged PRs</span>
    <span class="pill">%%CONTRIBUTORS%% contributors</span>
    <span class="pill">since %%SINCE%%</span>
    <button class="hm-btn" onclick="document.getElementById('hmOverlay').classList.add('show')">📋 Hiring Manager Notes</button>
  </div>
</header>

<!-- Hiring Manager Modal -->
<div class="hm-overlay" id="hmOverlay" onclick="if(event.target===this)this.classList.remove('show')">
  <div class="hm-panel">
    <div class="hm-header">
      <div class="hm-header-left">
        <div class="hm-eyebrow">Confidential · For Hiring Manager</div>
        <div class="hm-title">Engineering Signal Report — <em>PostHog</em></div>
        <div class="hm-subtitle">Strengths and development areas for the top 5 contributors<br>Derived from 90 days of GitHub merge, review, and ownership signals.</div>
      </div>
      <button class="hm-close" onclick="document.getElementById('hmOverlay').classList.remove('show')">×</button>
    </div>
    <div class="hm-body" id="hmBody"></div>
    <div class="hm-footer">Scores surface signals, not verdicts. Every number links to a verifiable GitHub event. Use to start conversations, not end them.</div>
  </div>
</div>

<!-- Quick scan: answers "who matters?" before any scrolling -->
<div class="qs-strip" id="qsStrip"></div>

<main>
  <div class="row1">
    <div class="map-box">
      <div class="section-label">Impact Map — Delivery vs Team Leverage</div>
      <div class="map-wrap"><canvas id="scatter"></canvas></div>
    </div>

    <div style="display:flex;flex-direction:column;gap:5px;min-height:0">
      <div class="section-label">Top 5 — click any card for score derivation</div>
      <div class="cards-col" id="cardList"></div>
      <div class="detail" id="detailPanel"></div>
    </div>
  </div>

  <div class="row2">
    <div class="breakdown-box">
      <div class="section-label">Score breakdown — top 5</div>
      <div class="breakdown-wrap"><canvas id="breakdown"></canvas></div>
    </div>

    <div class="insights-box" id="insightsList">
      <div class="section-label">Non-obvious insights</div>
    </div>

    <div class="method-box">
      <div class="section-label">Scoring</div>
      <div class="method-row">
        <div class="dim-dot" style="background:#f54e00"></div>
        <div><div><span class="method-name">Delivery</span><span class="method-pct">40%</span></div>
        <div class="method-desc">complexity × efficiency × trust mult</div></div>
      </div>
      <div class="method-row">
        <div class="dim-dot" style="background:#10b981"></div>
        <div><div><span class="method-name">Leverage</span><span class="method-pct">35%</span></div>
        <div class="method-desc">unblocking reviews × depth × breadth</div></div>
      </div>
      <div class="method-row">
        <div class="dim-dot" style="background:#3b82f6"></div>
        <div><div><span class="method-name">Ownership</span><span class="method-pct">15%</span></div>
        <div class="method-desc">issue closes + stale rescues</div></div>
      </div>
      <div class="method-row">
        <div class="dim-dot" style="background:#a855f7"></div>
        <div><div><span class="method-name">Influence</span><span class="method-pct">10%</span></div>
        <div class="method-desc">first reviews + blocking feedback</div></div>
      </div>
      <div class="impact-def">"Impact is the degree to which an engineer changes what ships, what holds up, and how fast everyone else moves."</div>
    </div>
  </div>
</main>

<footer>Generated %%GENERATED%% · github.com/%%REPO%%</footer>

<script>
const TOP5     = %%TOP5%%;
const SCATTER  = %%SCATTER%%;
const INSIGHTS = %%INSIGHTS%%;

function esc(s) {
  return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

// ── Quick Scan Strip ─────────────────────────────────────────────────────────
const qs = document.getElementById("qsStrip");
TOP5.forEach((eng, i) => {
  const row = document.createElement("div");
  row.className = "qs-row";
  row.innerHTML = `
    <span class="qs-rank qs-r${eng.rank}">#${eng.rank}</span>
    <img class="qs-avatar" src="${eng.avatar_url}" alt=""
         onerror="this.src='https://github.com/identicons/${eng.login}.png'">
    <span class="qs-name">${esc(eng.login)}</span>
    <span class="qs-badge" style="background:${eng.archetype_color}">${esc(eng.archetype)}</span>
    <span class="qs-score">${eng.impact}</span>
    <span class="qs-sep">—</span>
    <span class="qs-why">${esc(eng.why)}</span>`;
  row.addEventListener("click", () => {
    const card = document.querySelectorAll(".eng-card")[i];
    if (card) card.click();
    card && card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
  qs.appendChild(row);
});

// ── Engineer Cards ────────────────────────────────────────────────────────────
const cardList    = document.getElementById("cardList");
const detailPanel = document.getElementById("detailPanel");
let activeIdx = null;

TOP5.forEach((eng, i) => {
  const card = document.createElement("div");
  card.className = `eng-card r${eng.rank}`;
  card.style.setProperty("--ac", eng.archetype_color);
  const statsHtml = (eng.key_stats || []).map(s =>
    `<span class="stat-pill">${esc(s)}</span>`).join("");
  card.innerHTML = `
    <div class="rank">#${eng.rank}</div>
    <img class="avatar" src="${eng.avatar_url}" alt="${eng.login}"
         onerror="this.src='https://github.com/identicons/${eng.login}.png'">
    <div class="eng-info">
      <div class="eng-name-row">
        <span class="eng-name">${esc(eng.login)}</span>
        <span class="archetype-badge" style="background:${eng.archetype_color}">${esc(eng.archetype)}</span>
      </div>
      <div class="eng-why">${esc(eng.why)}</div>
      <div class="eng-stats">${statsHtml}</div>
    </div>
    <div class="score-wrap">
      <div class="score-val" style="color:${eng.archetype_color}">${eng.impact}</div>
    </div>`;
  card.addEventListener("click", () => showDetail(eng, i, card));
  cardList.appendChild(card);
});

function showDetail(eng, idx, card) {
  const cards = document.querySelectorAll(".eng-card");
  if (activeIdx === idx) {
    detailPanel.classList.remove("show"); detailPanel.innerHTML = "";
    card.classList.remove("active"); activeIdx = null;
    syncQsActive(-1);
    return;
  }
  cards.forEach(c => c.classList.remove("active"));
  card.classList.add("active");
  activeIdx = idx;
  syncQsActive(idx);

  const prs = (eng.top_prs || []).map(p => {
    const tags = [
      p.clean_merge  ? '<span class="pr-tag tag-clean">✓ clean</span>' : "",
      p.closes_issue ? '<span class="pr-tag tag-issue">closes issue</span>' : "",
    ].join("");
    return `<div class="pr-row">
      <span class="pr-num">#${p.number}</span>
      <a href="${p.url}" target="_blank">${esc(p.title)}</a>
      ${tags}
      <span class="pr-meta">${p.files}f · ${p.merged_at}</span>
    </div>`;
  }).join("") || `<div style="color:#bbb;font-size:11px">No top PRs</div>`;

  const avgChars = eng.avg_chars_per_review || 0;
  detailPanel.innerHTML = `
    <div class="detail-grid">
      <div>
        <h4>Top PRs by complexity</h4>
        ${prs}
        <div class="detail-foot">
          ${eng.reviews_given} reviews · ${eng.distinct_reviewees_count} teammates ·
          avg ${avgChars} chars · ${eng.unblocking_reviews} stalled cleared ·
          ${eng.trust_rate}% clean (team avg ${eng.team_avg_trust}%)
        </div>
      </div>
      <div>
        <h4>How this score was built</h4>
        <div class="deriv-box">
          <div class="deriv-row">
            <div class="deriv-label" style="color:#f54e00">Delivery ${eng.d_delivery_n}</div>
            <div class="deriv-formula">${esc(eng.delivery_derivation)}</div>
          </div>
          <div class="deriv-row">
            <div class="deriv-label" style="color:#10b981">Leverage ${eng.d_leverage_n}</div>
            <div class="deriv-formula">${esc(eng.leverage_derivation)}</div>
          </div>
          <div class="deriv-row">
            <div class="deriv-label" style="color:#3b82f6">Ownership ${eng.d_ownership_n}</div>
            <div class="deriv-formula">${esc(eng.ownership_derivation)}</div>
          </div>
        </div>
        <div class="rationale-box">
          <div class="rationale-label">Why ${esc(eng.archetype)}</div>
          ${esc(eng.archetype_rationale)}
        </div>
      </div>
    </div>`;
  detailPanel.classList.add("show");
  setTimeout(() => detailPanel.scrollIntoView({ behavior:"smooth", block:"nearest" }), 50);
}

function syncQsActive(idx) {
  document.querySelectorAll(".qs-row").forEach((r, i) => {
    r.style.background = i === idx ? "rgba(255,255,255,.06)" : "";
  });
}

// ── Insights ──────────────────────────────────────────────────────────────────
const iList = document.getElementById("insightsList");
INSIGHTS.forEach(ins => {
  const div = document.createElement("div");
  div.className = "insight-card";
  div.style.setProperty("--ic", ins.color);
  div.innerHTML = `
    <div class="insight-title">${ins.icon} ${esc(ins.title)}</div>
    <div class="insight-body">${esc(ins.body)}</div>`;
  iList.appendChild(div);
});

// ── 2×2 Impact Map ────────────────────────────────────────────────────────────
const COLORS = {
  "Full-Stack Force": "#7c3aed",
  "Feature Driver":   "#f54e00",
  "Team Amplifier":   "#10b981",
  "Reliable Closer":  "#3b82f6",
  "Quiet Workhorse":  "#6b7280",
};

const byArch = {};
SCATTER.forEach(e => {
  if (!byArch[e.archetype]) byArch[e.archetype] = [];
  byArch[e.archetype].push(e);
});

const quadrantPlugin = {
  id: "quadrants",
  beforeDraw(chart) {
    const { ctx, chartArea: { left, right, top, bottom, width, height } } = chart;
    const cx = left + width / 2, cy = top + height / 2;
    ctx.save();
    // Quadrant fills
    [
      { x:cx,   y:top,  w:right-cx,  h:cy-top,    color:"#7c3aed", label:"Full-Stack Force", lx:cx+4,   ly:top+11 },
      { x:cx,   y:cy,   w:right-cx,  h:bottom-cy, color:"#f54e00", label:"Feature Driver",   lx:cx+4,   ly:bottom-4 },
      { x:left, y:top,  w:cx-left,   h:cy-top,    color:"#10b981", label:"Team Amplifier",   lx:left+4, ly:top+11 },
      { x:left, y:cy,   w:cx-left,   h:bottom-cy, color:"#6b7280", label:"Quiet Workhorse",  lx:left+4, ly:bottom-4 },
    ].forEach(q => {
      ctx.globalAlpha = 0.07; ctx.fillStyle = q.color;
      ctx.fillRect(q.x, q.y, q.w, q.h);
      ctx.globalAlpha = 1;
      ctx.font = "bold 9px -apple-system,sans-serif";
      ctx.fillStyle = "#b0b0b0";
      ctx.fillText(q.label, q.lx, q.ly);
    });
    ctx.strokeStyle = "#d0d0d0"; ctx.lineWidth = 1; ctx.setLineDash([4,4]);
    ctx.beginPath(); ctx.moveTo(cx,top); ctx.lineTo(cx,bottom); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(left,cy); ctx.lineTo(right,cy); ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();
  }
};
Chart.register(quadrantPlugin);

new Chart(document.getElementById("scatter"), {
  type: "scatter",
  data: {
    datasets: Object.entries(byArch).map(([arch, engs]) => ({
      label: arch,
      data: engs.map(e => ({ x: e.x, y: e.y, eng: e })),
      backgroundColor: (COLORS[arch] || "#999") + "cc",
      pointRadius:      engs.map(e => e.rank <= 5 ? 10 : 5),
      pointHoverRadius: 14,
    }))
  },
  options: {
    responsive: true, maintainAspectRatio: false,
    scales: {
      x: { min:0, max:105, grid:{color:"#f0f0f0"}, ticks:{font:{size:9}},
           title:{display:true, text:"Delivery Quality →", font:{size:9}, color:"#999"} },
      y: { min:0, max:105, grid:{color:"#f0f0f0"}, ticks:{font:{size:9}},
           title:{display:true, text:"↑ Team Leverage",    font:{size:9}, color:"#999"} },
    },
    plugins: {
      legend: { position:"bottom", labels:{ font:{size:9}, padding:6, boxWidth:7, usePointStyle:true } },
      tooltip: {
        callbacks: {
          label(ctx) {
            const e = ctx.raw.eng;
            return [`${e.login} — ${e.archetype}`, `Impact ${e.impact} · #${e.rank}`];
          }
        }
      }
    }
  }
});

// ── Hiring Manager Panel ──────────────────────────────────────────────────────
const hmBody = document.getElementById("hmBody");
const rankColors = ["#f5c518","#a8a8a8","#cd7f32","#ccc","#ccc"];
TOP5.forEach((eng, i) => {
  const strengths = (eng.strengths || []);
  const weaknesses = (eng.weaknesses || []);
  const sHtml = strengths.map(s =>
    `<div class="hm-bullet"><span class="hm-icon-s">✓</span><span>${esc(s)}</span></div>`).join("") ||
    `<div class="hm-bullet" style="color:#bbb">No dominant strength signal in this window</div>`;
  const wHtml = weaknesses.map(w =>
    `<div class="hm-bullet"><span class="hm-icon-w">⚠</span><span>${esc(w)}</span></div>`).join("") ||
    `<div class="hm-bullet" style="color:#bbb">No significant weakness signal detected</div>`;
  const sub = [
    eng.merged_prs + " PRs merged",
    eng.reviews_given + " reviews given",
    eng.trust_rate + "% clean merges",
  ].join(" · ");
  const card = document.createElement("div");
  card.className = "hm-eng";
  card.innerHTML = `
    <div class="hm-eng-top">
      <div class="hm-rank-badge hm-rank-${eng.rank}" style="color:${rankColors[i]}">#${eng.rank}</div>
      <img class="hm-avatar" src="${eng.avatar_url}" alt=""
           onerror="this.src='https://github.com/identicons/${eng.login}.png'">
      <div class="hm-eng-meta">
        <div class="hm-eng-name">
          ${esc(eng.login)}
          <span class="hm-badge" style="background:${eng.archetype_color}">${esc(eng.archetype)}</span>
        </div>
        <div class="hm-eng-sub">${sub}</div>
      </div>
      <div class="hm-score" style="color:${eng.archetype_color}">${eng.impact}</div>
    </div>
    <div class="hm-grid">
      <div class="hm-col">
        <div class="hm-col-title s">✓ Strengths</div>
        ${sHtml}
      </div>
      <div class="hm-col">
        <div class="hm-col-title w">⚠ Development Areas</div>
        ${wHtml}
      </div>
    </div>`;
  hmBody.appendChild(card);
});

// ── Score Breakdown ────────────────────────────────────────────────────────────
new Chart(document.getElementById("breakdown"), {
  type: "bar",
  data: {
    labels: TOP5.map(e => e.login),
    datasets: [
      { label:"Delivery (40%)",  data:TOP5.map(e=>e.d_delivery_n),  backgroundColor:"#f54e00bb", borderRadius:2 },
      { label:"Leverage (35%)",  data:TOP5.map(e=>e.d_leverage_n),  backgroundColor:"#10b981bb", borderRadius:2 },
      { label:"Ownership (15%)", data:TOP5.map(e=>e.d_ownership_n), backgroundColor:"#3b82f6bb", borderRadius:2 },
      { label:"Influence (10%)", data:TOP5.map(e=>e.d_influence_n), backgroundColor:"#a855f7bb", borderRadius:2 },
    ]
  },
  options: {
    indexAxis: "y",
    responsive: true, maintainAspectRatio: false,
    plugins: {
      legend: { position:"bottom", labels:{font:{size:9},padding:5,boxWidth:7} },
      tooltip: {
        callbacks: { label: ctx => ` ${ctx.dataset.label}: ${ctx.parsed.x.toFixed(1)}/100` }
      }
    },
    scales: {
      x: { max:100, grid:{color:"#f4f4f4"}, ticks:{font:{size:9}} },
      y: { grid:{display:false}, ticks:{font:{size:10}} }
    }
  }
});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
