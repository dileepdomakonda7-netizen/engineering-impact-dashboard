#!/usr/bin/env python3
"""
PostHog Engineering Impact Dashboard v2
4 dimensions: Delivery Quality (40%), Team Leverage (35%), Problem Ownership (15%), Influence (10%)
Score-based archetypes: Tech Lead / Feature Driver / Force Multiplier / Contributor
Reads from ../_data_cache.json, outputs index.html
"""
import json, math, os, sys, re

CACHE    = os.path.join(os.path.dirname(__file__), "..", "_data_cache.json")
ISSUE_RE = re.compile(r'\b(closes?|fixes?|resolves?)\s+#\d+', re.IGNORECASE)

def is_bot(login):
    return "[bot]" in login or login.lower() in {"posthog-bot","posthog-release-bot","semantic-release-bot"}

def pr_complexity(pr):
    files = pr.get("changed_files") or 0
    lines = min((pr.get("additions") or 0) + (pr.get("deletions") or 0), 3000)
    return round(math.log1p(files) * math.log1p(lines), 3)

def hours_open_at_review(pr, review):
    try:
        from datetime import datetime, timezone
        created  = datetime.fromisoformat(pr["created_at"].replace("Z","+00:00"))
        reviewed = datetime.fromisoformat(review["submitted_at"].replace("Z","+00:00"))
        return max((reviewed - created).total_seconds() / 3600, 0)
    except Exception:
        return 0

def build_metrics(prs, reviews_by_pr):
    data = {}
    def get_c(login, avatar=""):
        if login not in data:
            data[login] = dict(login=login, avatar_url=avatar,
                merged_prs=0, complexity_scores=[], cr_received=0, trust_prs=0,
                issue_closing_prs=0, reviews_given=0, review_chars=0,
                unblocking_reviews=0, stale_rescues=0, first_reviews=0, cr_given=0,
                distinct_reviewees=set(), top_prs=[])
        elif avatar and not data[login]["avatar_url"]:
            data[login]["avatar_url"] = avatar
        return data[login]

    for pr in prs:
        login = pr["user"]["login"]
        c = get_c(login, pr["user"]["avatar_url"])
        c["merged_prs"] += 1
        c["complexity_scores"].append(pr_complexity(pr))
        closes = bool(ISSUE_RE.search(pr.get("body") or ""))
        if closes:
            c["issue_closing_prs"] += 1
        pr_revs = reviews_by_pr.get(pr["number"], [])
        others  = [r for r in pr_revs if r["user"]["login"] != login and not is_bot(r["user"]["login"])]
        crs = sum(1 for r in others if r.get("state") == "CHANGES_REQUESTED")
        c["cr_received"] += crs
        if crs == 0:
            c["trust_prs"] += 1
        c["top_prs"].append(dict(
            number=pr["number"], title=pr["title"], url=pr["html_url"],
            files=pr.get("changed_files",0), complexity=pr_complexity(pr),
            merged_at=pr["merged_at"][:10],
            clean=(crs==0), closes_issue=closes
        ))

    pr_lookup = {pr["number"]: pr for pr in prs}
    for pr_num, rev_list in reviews_by_pr.items():
        pr = pr_lookup.get(pr_num)
        if not pr: continue
        author = pr["user"]["login"]
        valid = sorted(
            [r for r in rev_list if not is_bot(r["user"]["login"])
             and r["user"]["login"] != author and r.get("submitted_at")],
            key=lambda r: r["submitted_at"]
        )
        first_rv = valid[0]["user"]["login"] if valid else None

        for rev in rev_list:
            rv = rev["user"]["login"]
            if is_bot(rv) or rv == author: continue
            c = get_c(rv, rev["user"]["avatar_url"])
            c["reviews_given"] += 1
            c["distinct_reviewees"].add(author)
            c["review_chars"] += len(rev.get("body") or "")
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

def compute_scores(data):
    active = {k:v for k,v in data.items() if v["merged_prs"] >= 2 or v["reviews_given"] >= 5}
    if not active: active = data

    trust_vals = [v["trust_prs"]/v["merged_prs"] for v in active.values() if v["merged_prs"] >= 2]
    team_avg_trust = round(sum(trust_vals)/len(trust_vals)*100) if trust_vals else 50

    for c in active.values():
        complexity = sum(c["complexity_scores"])
        trust_r    = c["trust_prs"] / max(c["merged_prs"], 1)
        rev_eff    = 1 / (1 + c["cr_received"] * 0.3 / max(c["merged_prs"], 1))
        trust_mult = round(1 + 0.3 * trust_r, 2)
        c["d_delivery"] = complexity * rev_eff * trust_mult

        w_revs     = c["unblocking_reviews"] * 2 + (c["reviews_given"] - c["unblocking_reviews"])
        depth_mult = round(1 + min(c["review_chars"] / max(c["reviews_given"],1) / 300, 2.0), 2)
        breadth    = round(math.log1p(len(c["distinct_reviewees"])), 2)
        c["d_leverage"] = w_revs * depth_mult * breadth

        c["d_ownership"] = c["issue_closing_prs"] * 3 + c["stale_rescues"] * 2
        c["d_influence"] = c["first_reviews"] + c["cr_given"] * 0.5

        c["trust_rate"] = round(trust_r * 100)
        c["team_avg_trust"] = team_avg_trust
        c["distinct_reviewees_count"] = len(c["distinct_reviewees"])
        del c["distinct_reviewees"]
        del c["complexity_scores"]
        c["top_prs"].sort(key=lambda p: p["complexity"], reverse=True)
        c["top_prs"] = c["top_prs"][:3]

    for dim in ("d_delivery","d_leverage","d_ownership","d_influence"):
        mx = max(c[dim] for c in active.values()) or 1
        for c in active.values():
            c[f"{dim}_n"] = round(c[dim] / mx * 100, 1)

    for c in active.values():
        c["impact"] = round(
            0.40 * c["d_delivery_n"] +
            0.35 * c["d_leverage_n"] +
            0.15 * c["d_ownership_n"] +
            0.10 * c["d_influence_n"], 1)
        d, l = c["d_delivery_n"], c["d_leverage_n"]
        if d >= 50 and l >= 50:
            c["archetype"] = "Tech Lead"
            c["archetype_color"] = "#7c3aed"
        elif d >= 50:
            c["archetype"] = "Feature Driver"
            c["archetype_color"] = "#f54e00"
        elif l >= 50:
            c["archetype"] = "Force Multiplier"
            c["archetype_color"] = "#10b981"
        else:
            c["archetype"] = "Contributor"
            c["archetype_color"] = "#6b7280"

    ranked = sorted(active.values(), key=lambda c: c["impact"], reverse=True)
    for i, c in enumerate(ranked):
        c["rank"] = i + 1
    return ranked, team_avg_trust

def generate_insights(ranked):
    insights = []
    total_revs = sum(c["reviews_given"] for c in ranked) or 1
    best_unblock = max(ranked, key=lambda c: c["unblocking_reviews"])
    insights.append({"icon":"⚡","color":"#f59e0b",
        "title": f"{best_unblock['login']} — {best_unblock['unblocking_reviews']} stalled PRs unblocked",
        "body": f"Reviews given on PRs open >48h — the most critical kind. {best_unblock['login']} cleared more stalled work than anyone."})

    eligible = [c for c in ranked if c["merged_prs"] >= 3]
    if eligible:
        best_trust = max(eligible, key=lambda c: c["trust_rate"])
        insights.append({"icon":"🎯","color":"#10b981",
            "title": f"{best_trust['login']} — {best_trust['trust_rate']}% clean-merge rate vs {best_trust['team_avg_trust']}% team avg",
            "body": "PRs merged with zero change requests. Code trusted on first read — a seniority signal invisible in commit counts."})

    best_reach = max(ranked, key=lambda c: c["distinct_reviewees_count"])
    insights.append({"icon":"🔗","color":"#3b82f6",
        "title": f"{best_reach['login']} — reviewed PRs from {best_reach['distinct_reviewees_count']} distinct authors",
        "body": "The widest review reach on the team. Cross-team glue that never shows up in a feature log."})
    return insights[:3]

def generate(prs, reviews_by_pr):
    from datetime import datetime, timedelta, timezone
    raw    = build_metrics(prs, reviews_by_pr)
    ranked, team_avg_trust = compute_scores(raw)
    top5   = ranked[:5]
    scatter = [dict(login=c["login"], x=c["d_delivery_n"], y=c["d_leverage_n"],
                    archetype=c["archetype"], color=c["archetype_color"],
                    impact=c["impact"], rank=c["rank"]) for c in ranked]
    insights = generate_insights(ranked)

    stats = dict(
        total_prs=len(prs),
        contributors=len(ranked),
        since=(datetime.now(timezone.utc) - timedelta(days=90)).date(),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M UTC"),
    )

    html = HTML_TEMPLATE
    for marker, value in [
        ("%%TOP5%%",         json.dumps(top5, indent=2, default=str)),
        ("%%SCATTER%%",      json.dumps(scatter, indent=2, default=str)),
        ("%%INSIGHTS%%",     json.dumps(insights, indent=2, default=str)),
        ("%%TOTAL_PRS%%",    str(stats["total_prs"])),
        ("%%CONTRIBUTORS%%", str(stats["contributors"])),
        ("%%SINCE%%",        str(stats["since"])),
        ("%%GENERATED%%",    stats["generated"]),
    ]:
        html = html.replace(marker, value)

    out = os.path.join(os.path.dirname(__file__), "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅  v2 dashboard → {out}")
    print("\nTop 5:")
    for c in top5:
        print(f"  #{c['rank']} [{c['archetype']:16s}] {c['login']:25s} "
              f"impact={c['impact']:5.1f}  D={c['d_delivery_n']:5.1f} L={c['d_leverage_n']:5.1f} "
              f"O={c['d_ownership_n']:5.1f} I={c['d_influence_n']:5.1f}")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PostHog · Engineering Impact v2</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f4f5f7;color:#1a1a2e;font-size:13px;height:100vh;display:flex;flex-direction:column;overflow:hidden}
a{color:inherit;text-decoration:none}
header{background:#1a1a2e;color:#fff;padding:8px 20px;display:flex;align-items:center;justify-content:space-between;flex-shrink:0}
.header-left h1{font-size:14px;font-weight:700}
.header-left h1 span{color:#f54e00}
.header-left p{font-size:9px;color:#888;margin-top:2px}
.pills{display:flex;gap:5px}
.pill{font-size:9px;background:rgba(255,255,255,.1);padding:2px 7px;border-radius:20px;color:#bbb}
.version-tag{font-size:9px;background:#f54e00;color:#fff;padding:2px 8px;border-radius:10px;font-weight:700}
main{flex:1;min-height:0;display:grid;grid-template-rows:1fr auto;gap:8px;padding:8px 20px;overflow:hidden}
.row1{display:grid;grid-template-columns:42% 58%;gap:8px;min-height:0}
.row2{display:grid;grid-template-columns:1fr 1fr 195px;gap:8px;flex-shrink:0}
.section-label{font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.8px;color:#999;margin-bottom:5px}
.map-box{background:#fff;border-radius:9px;padding:10px;box-shadow:0 1px 3px rgba(0,0,0,.06);display:flex;flex-direction:column;min-height:0}
.map-wrap{flex:1;position:relative;min-height:0}
.cards-col{display:flex;flex-direction:column;gap:5px;min-height:0;overflow-y:auto}
.eng-card{background:#fff;border-radius:8px;padding:8px 10px;display:grid;grid-template-columns:20px 28px 1fr auto;gap:7px;align-items:center;box-shadow:0 1px 3px rgba(0,0,0,.05);cursor:pointer;border:2px solid transparent;transition:box-shadow .15s,border-color .15s;flex-shrink:0}
.eng-card:hover{box-shadow:0 3px 8px rgba(0,0,0,.1)}
.eng-card.active{border-color:var(--ac)}
.rank{font-size:12px;font-weight:800;color:#ccc;text-align:center}
.r1 .rank{color:#f5c518}.r2 .rank{color:#a8a8a8}.r3 .rank{color:#cd7f32}
.avatar{width:28px;height:28px;border-radius:50%}
.eng-info{min-width:0}
.eng-name-row{display:flex;align-items:center;gap:5px}
.eng-name{font-weight:700;font-size:12px}
.archetype-badge{font-size:8px;font-weight:700;padding:1px 5px;border-radius:8px;color:#fff}
.eng-sub{font-size:10px;color:#888;margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.score-wrap{text-align:center;flex-shrink:0}
.score-val{font-size:17px;font-weight:800}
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
.pr-tag{font-size:8px;padding:1px 4px;border-radius:4px;margin-left:2px;font-weight:600}
.tag-clean{background:#dcfce7;color:#16a34a}
.tag-issue{background:#dbeafe;color:#2563eb}
.dim-score-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:4px}
.dim-score-box{padding:6px 8px;background:#f9fafb;border-radius:6px}
.dim-score-label{font-size:9px;font-weight:700;text-transform:uppercase;margin-bottom:2px}
.dim-score-val{font-size:16px;font-weight:800}
.dim-score-sub{font-size:9px;color:#999;margin-top:1px}
.breakdown-box{background:#fff;border-radius:9px;padding:10px 12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.breakdown-wrap{height:110px;position:relative}
.insights-box{display:flex;flex-direction:column;gap:5px}
.insight-card{background:#fff;border-radius:9px;padding:8px 10px;box-shadow:0 1px 3px rgba(0,0,0,.06);border-left:3px solid var(--ic);flex:1}
.insight-title{font-size:10px;font-weight:700;margin-bottom:2px;line-height:1.3}
.insight-body{font-size:9.5px;color:#666;line-height:1.4}
.method-box{background:#fff;border-radius:9px;padding:10px 12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.method-row{display:flex;align-items:flex-start;gap:6px;padding:4px 0;border-bottom:1px solid #f4f4f4}
.method-row:last-child{border:none}
.dim-dot{width:7px;height:7px;border-radius:50%;flex-shrink:0;margin-top:2px}
.method-name{font-size:10px;font-weight:700}
.method-pct{font-size:9px;color:#aaa;margin-left:2px}
.method-desc{font-size:9px;color:#999;margin-top:1px;line-height:1.35}
.impact-def{margin-top:8px;padding:6px 7px;background:#f9fafb;border-radius:5px;border-left:2px solid #f54e00;font-size:9px;color:#666;line-height:1.4;font-style:italic}
footer{text-align:center;font-size:10px;color:#ccc;padding:4px;flex-shrink:0}
</style>
</head>
<body>
<header>
  <div class="header-left">
    <h1><span>PostHog</span>&nbsp;·&nbsp;Engineering Impact</h1>
    <p>4-dimension model · archetypes · insight callouts — last 90 days</p>
  </div>
  <div class="pills">
    <span class="version-tag">v2</span>
    <span class="pill">%%TOTAL_PRS%% merged PRs</span>
    <span class="pill">%%CONTRIBUTORS%% contributors</span>
    <span class="pill">since %%SINCE%%</span>
  </div>
</header>

<main>
  <div class="row1">
    <div class="map-box">
      <div class="section-label">Impact Map — Delivery vs Team Leverage</div>
      <div class="map-wrap"><canvas id="scatter"></canvas></div>
    </div>
    <div style="display:flex;flex-direction:column;gap:5px;min-height:0">
      <div class="section-label">Top 5 — click any card for evidence</div>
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
        <div class="method-desc">complexity × revision efficiency × trust mult</div></div>
      </div>
      <div class="method-row">
        <div class="dim-dot" style="background:#10b981"></div>
        <div><div><span class="method-name">Leverage</span><span class="method-pct">35%</span></div>
        <div class="method-desc">unblocking reviews (×2) × depth × breadth</div></div>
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
<footer>Generated %%GENERATED%% · github.com/PostHog/posthog</footer>

<script>
const TOP5     = %%TOP5%%;
const SCATTER  = %%SCATTER%%;
const INSIGHTS = %%INSIGHTS%%;
function esc(s){ return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;"); }

// Cards
const cardList = document.getElementById("cardList");
const detailPanel = document.getElementById("detailPanel");
let activeIdx = null;

TOP5.forEach((eng, i) => {
  const card = document.createElement("div");
  card.className = `eng-card r${eng.rank}`;
  card.style.setProperty("--ac", eng.archetype_color);
  card.innerHTML = `
    <div class="rank">#${eng.rank}</div>
    <img class="avatar" src="${eng.avatar_url}" alt=""
         onerror="this.src='https://github.com/identicons/${eng.login}.png'">
    <div class="eng-info">
      <div class="eng-name-row">
        <span class="eng-name">${esc(eng.login)}</span>
        <span class="archetype-badge" style="background:${eng.archetype_color}">${esc(eng.archetype)}</span>
      </div>
      <div class="eng-sub">${eng.merged_prs} PRs · ${eng.reviews_given} reviews · ${eng.trust_rate}% clean</div>
    </div>
    <div class="score-wrap">
      <div class="score-val" style="color:${eng.archetype_color}">${eng.impact}</div>
    </div>`;
  card.addEventListener("click", () => {
    const cards = document.querySelectorAll(".eng-card");
    if (activeIdx === i) {
      detailPanel.classList.remove("show"); detailPanel.innerHTML = "";
      card.classList.remove("active"); activeIdx = null; return;
    }
    cards.forEach(c => c.classList.remove("active"));
    card.classList.add("active"); activeIdx = i;
    const prs = (eng.top_prs||[]).map(p=>`<div class="pr-row">
      <span class="pr-num">#${p.number}</span>
      <a href="${p.url}" target="_blank">${esc(p.title)}</a>
      ${p.clean?'<span class="pr-tag tag-clean">✓ clean</span>':""}
      ${p.closes_issue?'<span class="pr-tag tag-issue">closes issue</span>':""}
      <span class="pr-meta">${p.files}f · ${p.merged_at}</span>
    </div>`).join("") || '<div style="color:#bbb;font-size:11px">No top PRs</div>';
    detailPanel.innerHTML = `<div class="detail-grid">
      <div><h4>Top PRs by complexity</h4>${prs}
        <div style="margin-top:6px;font-size:9px;color:#bbb">
          ${eng.reviews_given} reviews · ${eng.distinct_reviewees_count} teammates ·
          ${eng.unblocking_reviews} stalled cleared · ${eng.trust_rate}% clean (team avg ${eng.team_avg_trust}%)
        </div>
      </div>
      <div><h4>Score breakdown</h4>
        <div class="dim-score-grid">
          <div class="dim-score-box">
            <div class="dim-score-label" style="color:#f54e00">Delivery</div>
            <div class="dim-score-val" style="color:#f54e00">${eng.d_delivery_n}</div>
            <div class="dim-score-sub">complexity × efficiency × trust</div>
          </div>
          <div class="dim-score-box">
            <div class="dim-score-label" style="color:#10b981">Leverage</div>
            <div class="dim-score-val" style="color:#10b981">${eng.d_leverage_n}</div>
            <div class="dim-score-sub">${eng.unblocking_reviews} stall-breaking + depth × reach</div>
          </div>
          <div class="dim-score-box">
            <div class="dim-score-label" style="color:#3b82f6">Ownership</div>
            <div class="dim-score-val" style="color:#3b82f6">${eng.d_ownership_n}</div>
            <div class="dim-score-sub">${eng.issue_closing_prs} issue PRs + ${eng.stale_rescues} rescues</div>
          </div>
          <div class="dim-score-box">
            <div class="dim-score-label" style="color:#a855f7">Influence</div>
            <div class="dim-score-val" style="color:#a855f7">${eng.d_influence_n}</div>
            <div class="dim-score-sub">${eng.first_reviews} first reviews + CRs given</div>
          </div>
        </div>
      </div>
    </div>`;
    detailPanel.classList.add("show");
    setTimeout(() => detailPanel.scrollIntoView({behavior:"smooth",block:"nearest"}), 50);
  });
  cardList.appendChild(card);
});

// Insights
const iList = document.getElementById("insightsList");
INSIGHTS.forEach(ins => {
  const d = document.createElement("div");
  d.className = "insight-card";
  d.style.setProperty("--ic", ins.color);
  d.innerHTML = `<div class="insight-title">${ins.icon} ${esc(ins.title)}</div>
    <div class="insight-body">${esc(ins.body)}</div>`;
  iList.appendChild(d);
});

// 2×2 Map
const COLORS = {"Tech Lead":"#7c3aed","Feature Driver":"#f54e00","Force Multiplier":"#10b981","Contributor":"#6b7280"};
const byArch = {};
SCATTER.forEach(e => { if(!byArch[e.archetype]) byArch[e.archetype]=[]; byArch[e.archetype].push(e); });
const quadrantPlugin = {
  id:"quadrants",
  beforeDraw(chart){
    const {ctx,chartArea:{left,right,top,bottom,width,height}} = chart;
    const cx=left+width/2, cy=top+height/2;
    ctx.save();
    [
      {x:cx,y:top,w:right-cx,h:cy-top,color:"#7c3aed",label:"Tech Lead",lx:cx+4,ly:top+11},
      {x:cx,y:cy,w:right-cx,h:bottom-cy,color:"#f54e00",label:"Feature Driver",lx:cx+4,ly:bottom-4},
      {x:left,y:top,w:cx-left,h:cy-top,color:"#10b981",label:"Force Multiplier",lx:left+4,ly:top+11},
      {x:left,y:cy,w:cx-left,h:bottom-cy,color:"#6b7280",label:"Contributor",lx:left+4,ly:bottom-4},
    ].forEach(q=>{
      ctx.globalAlpha=0.07; ctx.fillStyle=q.color; ctx.fillRect(q.x,q.y,q.w,q.h);
      ctx.globalAlpha=1; ctx.font="bold 9px -apple-system,sans-serif";
      ctx.fillStyle="#b0b0b0"; ctx.fillText(q.label,q.lx,q.ly);
    });
    ctx.strokeStyle="#d0d0d0"; ctx.lineWidth=1; ctx.setLineDash([4,4]);
    ctx.beginPath(); ctx.moveTo(cx,top); ctx.lineTo(cx,bottom); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(left,cy); ctx.lineTo(right,cy); ctx.stroke();
    ctx.setLineDash([]); ctx.restore();
  }
};
Chart.register(quadrantPlugin);
new Chart(document.getElementById("scatter"),{
  type:"scatter",
  data:{datasets:Object.entries(byArch).map(([arch,engs])=>({
    label:arch, data:engs.map(e=>({x:e.x,y:e.y,eng:e})),
    backgroundColor:(COLORS[arch]||"#999")+"cc",
    pointRadius:engs.map(e=>e.rank<=5?10:5), pointHoverRadius:14
  }))},
  options:{responsive:true,maintainAspectRatio:false,
    scales:{
      x:{min:0,max:105,grid:{color:"#f0f0f0"},ticks:{font:{size:9}},title:{display:true,text:"Delivery Quality →",font:{size:9},color:"#999"}},
      y:{min:0,max:105,grid:{color:"#f0f0f0"},ticks:{font:{size:9}},title:{display:true,text:"↑ Team Leverage",font:{size:9},color:"#999"}},
    },
    plugins:{
      legend:{position:"bottom",labels:{font:{size:9},padding:6,boxWidth:7,usePointStyle:true}},
      tooltip:{callbacks:{label(ctx){const e=ctx.raw.eng;return[`${e.login} — ${e.archetype}`,`Impact ${e.impact} · #${e.rank}`];}}}
    }
  }
});

// Breakdown
new Chart(document.getElementById("breakdown"),{
  type:"bar",
  data:{labels:TOP5.map(e=>e.login),datasets:[
    {label:"Delivery (40%)", data:TOP5.map(e=>e.d_delivery_n), backgroundColor:"#f54e00bb",borderRadius:2},
    {label:"Leverage (35%)", data:TOP5.map(e=>e.d_leverage_n), backgroundColor:"#10b981bb",borderRadius:2},
    {label:"Ownership (15%)",data:TOP5.map(e=>e.d_ownership_n),backgroundColor:"#3b82f6bb",borderRadius:2},
    {label:"Influence (10%)",data:TOP5.map(e=>e.d_influence_n),backgroundColor:"#a855f7bb",borderRadius:2},
  ]},
  options:{indexAxis:"y",responsive:true,maintainAspectRatio:false,
    plugins:{legend:{position:"bottom",labels:{font:{size:9},padding:5,boxWidth:7}},
      tooltip:{callbacks:{label:ctx=>` ${ctx.dataset.label}: ${ctx.parsed.x.toFixed(1)}/100`}}},
    scales:{x:{max:100,grid:{color:"#f4f4f4"},ticks:{font:{size:9}}},y:{grid:{display:false},ticks:{font:{size:10}}}}
  }
});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    print("Loading cached data…")
    with open(CACHE, "r") as f:
        c = json.load(f)
    prs = c["prs"]
    reviews_by_pr = {int(k): v for k, v in c["reviews_by_pr"].items()}
    print(f"  {len(prs)} PRs, {len(reviews_by_pr)} review sets")
    generate(prs, reviews_by_pr)
