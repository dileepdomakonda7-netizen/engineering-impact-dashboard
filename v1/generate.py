#!/usr/bin/env python3
"""
PostHog Engineering Impact Dashboard v1
3 dimensions: Delivery (40%), Code Quality (35%), Team Leverage (25%)
Reads from ../_data_cache.json, outputs index.html
"""
import json, math, os, sys

CACHE = os.path.join(os.path.dirname(__file__), "..", "_data_cache.json")
ISSUE_RE = __import__("re").compile(r'\b(closes?|fixes?|resolves?)\s+#\d+', __import__("re").IGNORECASE)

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
                merged_prs=0, complexity_scores=[], cr_received=0,
                reviews_given=0, review_chars=0, top_prs=[])
        elif avatar and not data[login]["avatar_url"]:
            data[login]["avatar_url"] = avatar
        return data[login]

    for pr in prs:
        login = pr["user"]["login"]
        c = get_c(login, pr["user"]["avatar_url"])
        c["merged_prs"] += 1
        c["complexity_scores"].append(pr_complexity(pr))
        pr_revs = reviews_by_pr.get(pr["number"], [])
        others  = [r for r in pr_revs if r["user"]["login"] != login and not is_bot(r["user"]["login"])]
        crs = sum(1 for r in others if r.get("state") == "CHANGES_REQUESTED")
        c["cr_received"] += crs
        c["top_prs"].append(dict(
            number=pr["number"], title=pr["title"], url=pr["html_url"],
            files=pr.get("changed_files",0), complexity=pr_complexity(pr),
            merged_at=pr["merged_at"][:10],
            clean=(crs == 0)
        ))

    pr_lookup = {pr["number"]: pr for pr in prs}
    for pr_num, rev_list in reviews_by_pr.items():
        pr = pr_lookup.get(pr_num)
        if not pr: continue
        author = pr["user"]["login"]
        for rev in rev_list:
            rv = rev["user"]["login"]
            if is_bot(rv) or rv == author: continue
            c = get_c(rv, rev["user"]["avatar_url"])
            c["reviews_given"] += 1
            c["review_chars"] += len(rev.get("body") or "")

    return data

def compute_scores(data):
    active = {k:v for k,v in data.items() if v["merged_prs"] >= 2 or v["reviews_given"] >= 5}
    if not active: active = data

    for c in active.values():
        complexity = sum(c["complexity_scores"])
        avg_cr = c["cr_received"] / max(c["merged_prs"], 1)
        c["d_delivery"] = complexity
        c["d_quality"]  = 100 / (1 + avg_cr * 2)
        lev_mult = 1 + min(c["review_chars"] / max(c["reviews_given"],1) / 300, 2.0)
        c["d_leverage"] = c["reviews_given"] * lev_mult
        c["top_prs"].sort(key=lambda p: p["complexity"], reverse=True)
        c["top_prs"] = c["top_prs"][:3]
        del c["complexity_scores"]

    for dim in ("d_delivery", "d_quality", "d_leverage"):
        mx = max(c[dim] for c in active.values()) or 1
        for c in active.values():
            c[f"{dim}_n"] = round(c[dim] / mx * 100, 1)

    for c in active.values():
        c["impact"] = round(
            0.40 * c["d_delivery_n"] +
            0.35 * c["d_quality_n"]  +
            0.25 * c["d_leverage_n"], 1)

    ranked = sorted(active.values(), key=lambda c: c["impact"], reverse=True)
    for i, c in enumerate(ranked):
        c["rank"] = i + 1
    return ranked

def generate(prs, reviews_by_pr):
    from datetime import datetime, timedelta, timezone
    raw    = build_metrics(prs, reviews_by_pr)
    ranked = compute_scores(raw)
    top5   = ranked[:5]

    stats = dict(
        total_prs=len(prs),
        contributors=len(ranked),
        since=(datetime.now(timezone.utc) - timedelta(days=90)).date(),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M UTC"),
    )

    html = HTML_TEMPLATE
    for marker, value in [
        ("%%TOP5%%",         json.dumps(top5, indent=2, default=str)),
        ("%%TOTAL_PRS%%",    str(stats["total_prs"])),
        ("%%CONTRIBUTORS%%", str(stats["contributors"])),
        ("%%SINCE%%",        str(stats["since"])),
        ("%%GENERATED%%",    stats["generated"]),
    ]:
        html = html.replace(marker, value)

    out = os.path.join(os.path.dirname(__file__), "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅  v1 dashboard → {out}")
    print("\nTop 5:")
    for c in top5:
        print(f"  #{c['rank']} {c['login']:25s} impact={c['impact']:5.1f}  "
              f"D={c['d_delivery_n']:5.1f} Q={c['d_quality_n']:5.1f} L={c['d_leverage_n']:5.1f}")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PostHog · Engineering Impact v1</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f4f5f7;color:#1a1a2e;font-size:13px}
a{color:inherit;text-decoration:none}
header{background:#1a1a2e;color:#fff;padding:12px 24px;display:flex;align-items:center;justify-content:space-between}
.header-left h1{font-size:16px;font-weight:700}
.header-left h1 span{color:#f54e00}
.header-left p{font-size:10px;color:#888;margin-top:3px}
.pills{display:flex;gap:6px}
.pill{font-size:10px;background:rgba(255,255,255,.1);padding:3px 9px;border-radius:20px;color:#bbb}
.version-tag{font-size:10px;background:#f54e00;color:#fff;padding:2px 8px;border-radius:10px;font-weight:700}
main{max-width:1100px;margin:20px auto;padding:0 20px;display:grid;grid-template-columns:1fr 1fr;gap:16px}
.section{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 4px rgba(0,0,0,.07)}
.section-label{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.8px;color:#999;margin-bottom:10px}
.eng-card{display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid #f4f4f4;cursor:pointer}
.eng-card:last-child{border:none}
.eng-card:hover .eng-name{color:#f54e00}
.rank{font-size:13px;font-weight:800;color:#ccc;min-width:20px;text-align:center}
.r1 .rank{color:#f5c518}.r2 .rank{color:#a8a8a8}.r3 .rank{color:#cd7f32}
.avatar{width:32px;height:32px;border-radius:50%}
.eng-info{flex:1;min-width:0}
.eng-name{font-weight:700;font-size:12px;margin-bottom:3px}
.dim-bars{display:flex;flex-direction:column;gap:2px}
.dim-bar-row{display:flex;align-items:center;gap:6px}
.dim-name{font-size:9px;color:#999;min-width:48px}
.bar-track{flex:1;height:5px;background:#f0f0f0;border-radius:3px;overflow:hidden}
.bar-fill{height:100%;border-radius:3px}
.dim-val{font-size:9px;color:#999;min-width:24px;text-align:right}
.score-big{font-size:20px;font-weight:800;color:#f54e00;text-align:center;min-width:38px}
.chart-wrap{height:280px;position:relative;margin-top:6px}
.insight-list{display:flex;flex-direction:column;gap:6px;margin-top:4px}
.insight{padding:8px 10px;border-left:3px solid #f54e00;background:#fff8f5;border-radius:5px;font-size:11px;color:#555;line-height:1.4}
.method-row{display:flex;align-items:baseline;gap:8px;padding:5px 0;border-bottom:1px solid #f4f4f4;font-size:11px}
.method-row:last-child{border:none}
.dim-dot{width:8px;height:8px;border-radius:50%;flex-shrink:0;margin-top:2px}
.method-name{font-weight:700;min-width:80px}
.method-pct{color:#aaa;font-size:10px}
.method-desc{color:#999;font-size:10px;flex:1}
.impact-def{margin-top:10px;padding:8px;background:#f9fafb;border-radius:6px;border-left:2px solid #f54e00;font-size:10px;color:#666;line-height:1.5;font-style:italic}
.full-width{grid-column:1/-1}
footer{text-align:center;font-size:10px;color:#bbb;padding:16px;margin-top:8px}
</style>
</head>
<body>
<header>
  <div class="header-left">
    <h1><span>PostHog</span> · Engineering Impact</h1>
    <p>Top contributors — last 90 days · 3-dimension model</p>
  </div>
  <div class="pills">
    <span class="version-tag">v1</span>
    <span class="pill">%%TOTAL_PRS%% merged PRs</span>
    <span class="pill">%%CONTRIBUTORS%% contributors</span>
    <span class="pill">since %%SINCE%%</span>
  </div>
</header>

<main>
  <!-- Top 5 cards -->
  <div class="section">
    <div class="section-label">Top 5 Engineers</div>
    <div id="cardList"></div>
  </div>

  <!-- Score breakdown chart -->
  <div class="section">
    <div class="section-label">Score Breakdown — 3 Dimensions</div>
    <div class="chart-wrap"><canvas id="breakdown"></canvas></div>
  </div>

  <!-- Insights -->
  <div class="section">
    <div class="section-label">Insights</div>
    <div class="insight-list" id="insightList"></div>
  </div>

  <!-- Methodology -->
  <div class="section">
    <div class="section-label">Scoring Methodology</div>
    <div class="method-row">
      <div class="dim-dot" style="background:#f54e00"></div>
      <span class="method-name">Delivery <span class="method-pct">40%</span></span>
      <span class="method-desc">log(1+files) × log(1+lines) — rewards meaningful, complex PRs over trivial churn</span>
    </div>
    <div class="method-row">
      <div class="dim-dot" style="background:#10b981"></div>
      <span class="method-name">Code Quality <span class="method-pct">35%</span></span>
      <span class="method-desc">1/(1+avg_CR×2) — fewer change requests = code trusted on first read</span>
    </div>
    <div class="method-row">
      <div class="dim-dot" style="background:#3b82f6"></div>
      <span class="method-name">Team Leverage <span class="method-pct">25%</span></span>
      <span class="method-desc">reviews_given × depth_mult — weighted by average comment length</span>
    </div>
    <div class="impact-def">"Impact is the degree to which an engineer changes what ships, what holds up, and how fast everyone else moves."</div>
  </div>
</main>

<footer>Generated %%GENERATED%% · github.com/PostHog/posthog</footer>

<script>
const TOP5 = %%TOP5%%;

function esc(s){ return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }

// Engineer cards
const cl = document.getElementById("cardList");
TOP5.forEach(eng => {
  const card = document.createElement("div");
  card.className = `eng-card r${eng.rank}`;
  card.innerHTML = `
    <div class="rank">#${eng.rank}</div>
    <img class="avatar" src="${eng.avatar_url}" alt=""
         onerror="this.src='https://github.com/identicons/${eng.login}.png'">
    <div class="eng-info">
      <div class="eng-name">${esc(eng.login)}</div>
      <div class="dim-bars">
        ${[["Delivery","#f54e00","d_delivery_n"],["Quality","#10b981","d_quality_n"],["Leverage","#3b82f6","d_leverage_n"]].map(([name,color,key])=>`
        <div class="dim-bar-row">
          <span class="dim-name">${name}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${eng[key]}%;background:${color}"></div></div>
          <span class="dim-val">${eng[key]}</span>
        </div>`).join("")}
      </div>
    </div>
    <div class="score-big">${eng.impact}</div>`;
  cl.appendChild(card);
});

// Insights
const insights = [
  { text: `#1 ${TOP5[0].login} — Delivery score ${TOP5[0].d_delivery_n}/100. Highest complexity per PR in the contributor pool.` },
  { text: `#1 Quality: ${TOP5.reduce((a,b)=>a.d_quality_n>b.d_quality_n?a:b).login} leads with quality score ${Math.max(...TOP5.map(e=>e.d_quality_n))} — fewest change requests relative to PRs merged.` },
  { text: `#1 Leverage: ${TOP5.reduce((a,b)=>a.d_leverage_n>b.d_leverage_n?a:b).login} leads review contribution with score ${Math.max(...TOP5.map(e=>e.d_leverage_n))}/100.` },
];
const il = document.getElementById("insightList");
insights.forEach(i => {
  const d = document.createElement("div");
  d.className = "insight";
  d.textContent = i.text;
  il.appendChild(d);
});

// Chart
new Chart(document.getElementById("breakdown"), {
  type:"bar",
  data:{
    labels: TOP5.map(e=>e.login),
    datasets:[
      { label:"Delivery (40%)",      data:TOP5.map(e=>e.d_delivery_n),  backgroundColor:"#f54e00bb", borderRadius:2 },
      { label:"Code Quality (35%)",  data:TOP5.map(e=>e.d_quality_n),   backgroundColor:"#10b981bb", borderRadius:2 },
      { label:"Team Leverage (25%)", data:TOP5.map(e=>e.d_leverage_n),  backgroundColor:"#3b82f6bb", borderRadius:2 },
    ]
  },
  options:{
    indexAxis:"y", responsive:true, maintainAspectRatio:false,
    plugins:{ legend:{position:"bottom",labels:{font:{size:9},padding:5,boxWidth:7}},
      tooltip:{ callbacks:{ label: ctx => ` ${ctx.dataset.label}: ${ctx.parsed.x.toFixed(1)}/100` } } },
    scales:{
      x:{ max:100, grid:{color:"#f4f4f4"}, ticks:{font:{size:9}} },
      y:{ grid:{display:false}, ticks:{font:{size:10}} }
    }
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
