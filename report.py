#!/usr/bin/env python3
"""Turn occupancy.csv into a single HTML page with three views:

  1. Live now      - latest head count, today's curve vs. a typical day, quick stats
  2. Last 7 days   - day x hour heatmap (average occupancy per hour) + typical-day bars
  3. Best time     - the quietest two hours per weekday, flagged where a slot varies a lot

School holidays and public holidays (holidays.csv) are kept out of "typical" and "best time".

Usage: python3 report.py [--csv occupancy.csv] [--out report.html] [--days 7] [--xmas auto|on|off]
"""
import argparse, csv, html, os, sys
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
FULL_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
LEVELS = {0: "empty", 25: "quiet", 50: "busy", 75: "full", 100: "at capacity"}
OPEN_FROM, OPEN_TO = 6, 22  # opening hours (Zurich time)
CLOSED_MAX, CLOSED_SPAN_H = 5, 3  # a day that never exceeds 5 guests over 3+ hours counts as closed
BEST_FROM = 8  # 'best time' only looks at 08:00 onwards (06:00 is quiet but not realistic)


def load(path):
    rows = []
    with open(path, newline="") as f:
        for line, r in enumerate(csv.DictReader(f), start=2):
            try:
                ts, cur, mx = datetime.fromisoformat(r["timestamp"]), int(r["current"]), int(r["max"])
                if ts.tzinfo is None or mx <= 0 or cur < 0 or not r["name"]:
                    raise ValueError("incomplete or impossible values")
            except (KeyError, TypeError, ValueError) as e:  # one damaged line must not stop the page
                print(f"warning: skipped {os.path.basename(path)} line {line}: {e}", file=sys.stderr)
                continue
            rows.append((ts, cur, mx, r["name"]))
    return sorted(rows, key=lambda r: r[0])


def closed_days(rows):
    """Dates that look closed (holiday, maintenance): left out of 'typical' and 'best time'."""
    by_day = defaultdict(list)
    for ts, cur, _, _ in rows:
        by_day[ts.date()].append((ts, cur))
    return {d for d, v in by_day.items()
            if max(c for _, c in v) <= CLOSED_MAX
            and max(t for t, _ in v) - min(t for t, _ in v) >= timedelta(hours=CLOSED_SPAN_H)}


def load_holidays(path):
    """holidays.csv (start,end,name; dates inclusive) -> {date: name}. School holidays and school-free
    days of the city of Zurich (stadt-zuerich.ch/schulferien) plus public holidays outside them.
    These days are left out of 'typical' and 'best time', and get their own 'typical holiday' once there are enough."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for line, r in enumerate(csv.DictReader(f), start=2):
            try:
                d, end = datetime.strptime(r["start"], "%Y-%m-%d").date(), datetime.strptime(r["end"], "%Y-%m-%d").date()
            except (KeyError, TypeError, ValueError) as e:
                print(f"warning: skipped {os.path.basename(path)} line {line}: {e}", file=sys.stderr)
                continue
            while d <= end:
                out[d] = r["name"]
                d += timedelta(days=1)
    return out


def word(p):
    """Same quarter steps as the legend, cut at the midpoints."""
    return ("empty" if p < 12.5 else "quiet" if p < 37.5 else "busy" if p < 62.5
            else "full" if p < 87.5 else "at capacity" if p <= 100 else "over capacity")


def colour(p):
    if p > 100:  # the city's feed allows over-capacity
        return "hsl(5 70% 45%)", "#fff"
    l = 96 - 58 * (p / 100)
    return f"hsl(210 75% {l:.0f}%)", ("#fff" if l < 58 else "#123")


def mean(v):
    return sum(v) / len(v)


def median(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def quantile(v, q):
    """Linear-interpolated quantile, q in 0..1."""
    v = sorted(v)
    i = q * (len(v) - 1)
    lo = int(i)
    return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (i - lo)


def day_hour_means(rows):
    """(date, hour) -> mean guests. One value per day, so a day with more samples doesn't weigh more."""
    acc = defaultdict(list)
    for ts, cur, _, _ in rows:
        acc[(ts.date(), ts.hour)].append(cur)
    return {k: mean(v) for k, v in acc.items()}


# Next-hour forecast = what this weekday usually does in the next 60 min, shifted by FORECAST_K x how far
# today is above/below usual right now. Back-tested on Nov-Dec 2026 (every sample, leaving its own day out):
# K=0.7 had a median error of 7 guests and 80% of forecasts within 14 (typical alone: 11 / 21).
FORECAST_K, FORECAST_PM = 0.7, 15
VARIES = 0.25  # 'varies a lot': the middle half of days spans more than 25% of capacity in that slot
MATURE_DAYS = 4  # 'best time' stops being a preview once every weekday has this many normal days


CSS = """
:root{--bg:#fff;--fg:#1a2530;--mut:#6b7885;--none:#eceff2;--card:#f4f6f8;--line:hsl(210 75% 50%);--warn:#b7791f;--ov:#d9730d}
@media(prefers-color-scheme:dark){:root{--bg:#12171c;--fg:#e4e9ee;--mut:#8c98a4;--none:#222a31;--card:#1a2128;--warn:#e0a63a;--ov:#f0a24a}}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif;margin:0 auto;padding:24px 16px 48px;max-width:1000px}
h1{font-size:22px;margin:0 0 4px}p.s{color:var(--mut);margin:0 0 24px}
h2{font-size:16px;margin:36px 0 10px}h2 small{font-weight:400;color:var(--mut);font-size:13px;margin-left:6px}
.mut{color:var(--mut);font-size:13px}
.card{background:var(--card);border-radius:12px;padding:14px 16px}
.live{display:grid;grid-template-columns:minmax(0,230px) minmax(0,1fr);gap:14px}
.hero{display:flex;flex-direction:column;justify-content:space-between;gap:10px}
.big{font:500 56px/1.05 "Iowan Old Style",Georgia,"Times New Roman",serif;font-variant-numeric:tabular-nums lining-nums}
.meter{height:8px;border-radius:4px;background:var(--none)}.meter i{display:block;height:8px;border-radius:4px;background:var(--line)}
.stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-top:14px}
.stat b{display:block;font-weight:500;font-size:16px;margin-top:2px}
.stat .bt{color:var(--fg);font-weight:500}.hero .vs{margin-bottom:8px;color:var(--fg)}.stat small{display:block;color:var(--mut);font-size:13px;margin-top:2px}.stat.warn{outline:1.5px solid var(--warn)}.stat.warn #ago::after{content:" - delayed";color:var(--warn)}
.lg{display:flex;gap:14px;font-size:12px;color:var(--mut);margin-bottom:4px}
.lg i{display:inline-block;width:14px;height:0;border-top:2px solid var(--line);vertical-align:middle;margin-right:5px}
.lg i.d{border-top:2px dashed var(--mut)}.lg i.y{border-top:3px dotted var(--ov)}.lg i.a{border-top:3px solid var(--ov)}
.wrap{overflow-x:auto}
table{width:100%;table-layout:fixed;border-collapse:separate;border-spacing:2px;font-variant-numeric:tabular-nums}
th{font-weight:500;font-size:12px;color:var(--mut);padding:2px 4px}th.d{width:100px;text-align:left;white-space:nowrap;padding:2px 0}
td{height:30px;text-align:center;font-size:12px;border-radius:4px}td.none{background:var(--none)}td.city{outline:1.5px dashed currentColor;outline-offset:-3px}
.key{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:14px;font-size:13px}
.key .k{display:flex;align-items:center;gap:6px}.key i{width:16px;height:16px;border-radius:4px;display:inline-block}
.key em{color:var(--mut);font-style:normal}.key em::before{content:"- "}
.leg{margin-top:10px;color:var(--mut);font-size:12px}
.chart{width:100%;height:auto;display:block}.chart text{fill:var(--mut);font-size:12px}
.chart .grid{stroke:var(--none);stroke-width:1}
.chart .ln{fill:none;stroke:var(--line);stroke-width:2.5;stroke-linejoin:round}
.chart .ty{fill:none;stroke:var(--mut);stroke-width:1.5;stroke-dasharray:4 3}
.chart .yd{fill:none;stroke:var(--ov);stroke-width:2.5;stroke-linecap:round;stroke-dasharray:.1 5.5}
.chart .av{fill:none;stroke:var(--ov);stroke-width:2.5;stroke-linejoin:round}.chart .avp{fill:var(--ov);stroke:var(--bg);stroke-width:1.5}
.chart .pt{fill:var(--line);stroke:var(--bg);stroke-width:1.5}.chart .col{fill:var(--line)}
.chart .hv{fill:var(--fg);font-size:9px}.chart .nowl{font-size:11px;font-weight:500;fill:var(--line)}
.chart .pt.now{stroke:var(--line);stroke-width:2;fill:var(--bg)}
.hm-m{display:none}.pm{display:none}
table.m th{font-size:11px;line-height:1.25}table.m th.h{width:34px;text-align:right;padding-right:6px}
table.m td{height:28px;font-size:13px}
.verdict{display:flex;gap:12px;align-items:center;margin-bottom:12px}
.verdict .t{font-size:16px;font-weight:500}
.best{display:grid;gap:6px;margin-top:6px}
.best .r{display:flex;align-items:center;gap:10px;font-size:13px}
.best .d{width:32px}.best .w{width:100px;font-variant-numeric:tabular-nums}
.best .bar{flex:1;height:10px;border-radius:5px;background:var(--card)}.best .bar i{display:block;height:10px;border-radius:5px;background:var(--line)}
.best .v{width:92px;text-align:right;color:var(--mut);font-size:12px}.best .v.top{color:var(--line)}
.note{background:var(--card);border-radius:8px;padding:8px 12px;font-size:13px;color:var(--mut);margin-bottom:12px}
.note.hol{color:var(--fg);border-left:3px solid var(--ov)}
.fc{margin-bottom:8px;font-size:13px}.fc b{font-weight:500}.fc .mut{font-size:12px}
.meter i.over{background:var(--ov)}.ovl{color:var(--ov);font-weight:500}
th.hol::after{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--ov);margin-left:5px;vertical-align:1px}
.chart .iqr{stroke:var(--fg);stroke-width:1.5;opacity:.5}
.lg i.q{width:0;height:12px;border-top:0;border-left:1.5px solid var(--fg);opacity:.5;margin:0 6px}
.lg i.h{width:6px;height:6px;border:0;border-radius:50%;background:var(--ov)}
.best .vr{font-style:normal;font-size:11px;color:var(--warn);margin-left:6px}
@media(max-width:640px){.live{grid-template-columns:1fr}.stats{grid-template-columns:1fr}.big{font-size:48px}
.hm-d{display:none}.hm-m{display:block}
.chart .pc{display:none}.chart.t text{font-size:19px}.chart.t .hv{font-size:13px}.chart.t .nowl{font-size:15px}
.hv.odd{display:none}.pd{display:none}.pm{display:block}.chart.pm text{font-size:13px}
.best .w{width:84px}.best .v{width:76px}
div.lg{flex-wrap:wrap;gap:4px 14px}div.lg>span{white-space:nowrap}}
"""

AGO_JS = """
(function(){var h=document.getElementById('dayh');if(!h)return;
if(new Date().toLocaleDateString('en-CA',{timeZone:'Europe/Zurich'})===h.dataset.day)return;
// the newest data is from an earlier day (e.g. before the first sample of the morning): stop calling it today
h.textContent=h.textContent.replace('Today, ','Latest day: ');
var swap=[[/Peak today/,'Peak that day'],[/Quietest so far today/,'Quietest that day'],[/^today$/,'latest day'],[/^yesterday/,'day before']];
document.querySelectorAll('.stat .mut,.lg span').forEach(function(e){var n=e.lastChild;if(!n||n.nodeType!==3)return;
swap.forEach(function(s){n.textContent=n.textContent.replace(s[0],s[1]);});});
document.querySelectorAll('.stat small,.verdict .t,.fc').forEach(function(e){e.style.display='none';});})();
(function(){var el=document.getElementById('ago');if(!el)return;var t=Date.parse(el.dataset.ts);
function up(){var m=Math.max(0,Math.round((Date.now()-t)/60000));
el.textContent=m<1?'just now':m<60?m+' min ago':Math.floor(m/60)+' h '+(m%60)+' min ago';
var h=+new Date().toLocaleString('en-GB',{timeZone:'Europe/Zurich',hour:'2-digit',hour12:false})%24;
el.closest('.stat').classList.toggle('warn',h>=__FROM__&&h<__TO__&&m>30);}
up();setInterval(up,30000);})();
// reload every 5 min with a throwaway query string so the browser cache (max-age=600) is bypassed
setTimeout(function(){location.replace(location.pathname+'?r='+Date.now());},300000);
""".replace("__FROM__", str(OPEN_FROM)).replace("__TO__", str(OPEN_TO))

# ---------- December only: Christmas decorations (lights, tree, snow) ----------
# Purely decorative: the chart colours stay the same, everything is aria-hidden, and the
# animations stop for visitors who ask their device to reduce motion.
XMAS_CSS = """
:root{--xr:#c0392b;--xg:#1e7a4c;--xgold:#d4a017}
@media(prefers-color-scheme:dark){:root{--xr:#e5675a;--xg:#4cb67f;--xgold:#f0c24a}}
.xhead{position:relative;padding-top:26px}
.lights{position:absolute;top:0;left:0;width:100%;height:26px;overflow:visible}
.lights circle{animation:tw 2.4s ease-in-out infinite}
.lights circle:nth-child(3n){animation-delay:.8s}.lights circle:nth-child(3n+1){animation-delay:1.6s}
@keyframes tw{0%,100%{opacity:1}50%{opacity:.35}}
h1 .tree{display:inline-block;margin-left:8px;transform:translateY(1px)}
.greet{display:inline-block;margin:0 0 12px;padding:5px 12px;border-radius:999px;font-size:13px;
  background:color-mix(in srgb,var(--xg) 12%,transparent);color:var(--xg)}
.card{position:relative}
.live .card:first-child::after{content:"";position:absolute;top:-6px;left:10px;right:10px;height:12px;border-radius:8px;
  background:#fff;box-shadow:0 1px 0 rgba(0,0,0,.06);opacity:.95}
@media(prefers-color-scheme:dark){.live .card:first-child::after{background:#dfe7ee;opacity:.85}}
h2::before{content:"\\2744";color:var(--line);opacity:.55;font-size:12px;margin-right:7px;vertical-align:1px}
.snow{position:fixed;inset:0;pointer-events:none;z-index:0;overflow:hidden}
.snow i{position:absolute;top:-10px;border-radius:50%;background:var(--line);opacity:.18;animation:fall linear infinite}
@keyframes fall{to{transform:translate(var(--dx),105vh)}}
body>*:not(.snow){position:relative;z-index:1}
@media(prefers-reduced-motion:reduce){.lights circle{animation:none}.snow{display:none}}
"""


def xmas_parts():
    """HTML for the December decorations: (snow, lights, tree). Fixed seed, so the page
    doesn't change from one sample to the next just because the snowflakes moved."""
    import random
    rnd = random.Random(4)
    cols = ["var(--xr)", "var(--xgold)", "var(--xg)", "var(--line)"]
    n = 22
    dots = "".join(
        f'<circle cx="{1 + i * 98 / (n - 1):.1f}%" cy="{8 + 7 * abs(((i % 6) - 2.5) / 2.5):.1f}" r="4" fill="{cols[i % 4]}"/>'
        for i in range(n))
    lights = f'<svg class="lights" aria-hidden="true">{dots}</svg>'
    tree = ('<svg class="tree" width="18" height="20" viewBox="0 0 18 20" aria-hidden="true">'
            '<path d="M9 1l2 3h-1.2l3 4h-1.5l3.5 5H3.2l3.5-5H5.2l3-4H7z" fill="var(--xg)"/>'
            '<rect x="7.6" y="13" width="2.8" height="3" fill="#8b5a2b"/>'
            '<circle cx="9" cy="1.3" r="1.3" fill="var(--xgold)"/>'
            '<circle cx="7" cy="10" r=".9" fill="var(--xr)"/><circle cx="11.2" cy="7.5" r=".9" fill="var(--xgold)"/></svg>')
    flakes = []
    for _ in range(40):
        s = rnd.choice([3, 4, 5, 6])
        flakes.append(f'<i style="left:{rnd.uniform(0, 100):.1f}%;width:{s}px;height:{s}px;'
                      f'animation-duration:{rnd.uniform(9, 18):.1f}s;animation-delay:-{rnd.uniform(0, 18):.1f}s;'
                      f'--dx:{rnd.uniform(-40, 40):.0f}px"></i>')
    snow = f'<div class="snow" aria-hidden="true">{"".join(flakes)}</div>'
    return snow, lights, tree


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(HERE, "occupancy.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "report.html"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--xmas", choices=["auto", "on", "off"], default="auto",
                    help="Christmas decorations: auto = in December only (default)")
    ap.add_argument("--holidays", default=os.path.join(HERE, "holidays.csv"),
                    help="school holidays and public holidays (start,end,name)")
    ap.add_argument("--backfill", default=os.path.join(HERE, "backfill_city.csv"),
                    help="city open-data history; used before our own first sample and to fill gaps")
    a = ap.parse_args()

    own = load(a.csv)
    if not own:
        raise SystemExit("no data yet")
    city, filled = [], []
    if os.path.exists(a.backfill):
        series = load(a.backfill)
        own_ts = [r[0] for r in own]
        city = [r for r in series if r[0] < own_ts[0]]  # history from before we started
        # gaps: a city reading is used only if none of our samples is within 10 minutes of it.
        # Never after our latest sample, so "live now" and the delay warning stay about our own data.
        for r in series:
            if own_ts[0] < r[0] < own_ts[-1]:
                i = bisect_left(own_ts, r[0])
                if min(r[0] - own_ts[i - 1], own_ts[i] - r[0]) > timedelta(minutes=10):
                    filled.append(r)
    rows = sorted(city + filled + own, key=lambda r: r[0])
    filled_cells = Counter((r[0].date(), r[0].hour) for r in filled)
    name = rows[0][3]
    cap = rows[-1][2]
    last_ts, last_cur = rows[-1][0], rows[-1][1]
    last_pct = 100 * last_cur / cap
    first_day = (last_ts - timedelta(days=a.days - 1)).date()
    days = [first_day + timedelta(days=i) for i in range(a.days)]
    n_days = len({r[0].date() for r in rows})

    # ---------- shared hour axis (06-22 at least) ----------
    cells = defaultdict(list)  # (date, hour) -> [(current, max)]
    for ts, cur, mx, _ in rows:
        if ts.date() >= first_day:
            cells[(ts.date(), ts.hour)].append((cur, mx))
    used = [h for (_, h) in cells]
    hours = range(min(OPEN_FROM, *used), OPEN_TO) if used else range(OPEN_FROM, OPEN_TO)  # 22:00 = closing, no column
    x0, x1 = hours.start, hours.stop

    # ---------- 1. live now ----------
    today = [r for r in rows if r[0].date() == last_ts.date()]
    closed = closed_days(rows)
    hol = load_holidays(a.holidays)
    today_hol = hol.get(last_ts.date())
    # what 'typical' and 'best time' learn from: normal days only (not closed, not a holiday)
    usual = [r for r in rows if r[0].date() not in closed and r[0].date() not in hol]
    other = [r for r in usual if r[0].date() != last_ts.date()]
    # what today is compared with: earlier holiday days when today is one (once there are 3+), else the same weekday
    hol_rows = [r for r in rows if r[0].date() in hol and r[0].date() not in closed and r[0].date() != last_ts.date()]
    n_hol_days = len({r[0].date() for r in hol_rows})
    use_hol = bool(today_hol) and n_hol_days >= 3
    ref = hol_rows if use_hol else [r for r in other if r[0].weekday() == last_ts.weekday()]
    ref_name = "holiday day" if use_hol else FULL_DAYS[last_ts.weekday()]
    yday = last_ts.date() - timedelta(days=1)
    yest = [r for r in rows if r[0].date() == yday]
    ymax = max(cap, max(r[1] for r in today), max((r[1] for r in yest), default=0))
    W, H, L, R, T, B = 600, 220, 62, 8, 20, 24
    X = lambda t: L + (t - x0) / (x1 - x0) * (W - L - R)
    Y = lambda c: T + (1 - c / ymax) * (H - T - B)
    sv = [f'<svg viewBox="0 0 {W} {H}" class="chart t" role="img" aria-label="Today\'s occupancy">']
    for p in (0, 25, 50, 75, 100):  # y axis: guests, with the percentage on wide screens
        y = Y(cap * p / 100)
        sv.append(f'<line class="grid" x1="{L}" x2="{W-R}" y1="{y:.1f}" y2="{y:.1f}"/>'
                  f'<text x="0" y="{y+4:.1f}"><tspan class="pc">{p}% - </tspan>{round(cap*p/100)}</text>')
    for h in range(x0, x1 + 1, 2):  # x axis: every 2 hours
        sv.append(f'<text x="{X(h):.1f}" y="{H-6}" text-anchor="middle">{h:02d}</text>')
    by_hour_other = defaultdict(list)
    for ts, cur, _, _ in ref:  # earlier days like today (same weekday, or holidays)
        by_hour_other[ts.hour].append(cur)
    typical = [(h + 0.5, median(v)) for h, v in sorted(by_hour_other.items())]
    if len(typical) >= 2:
        sv.append('<polyline class="ty" points="' + " ".join(f"{X(t):.1f},{Y(c):.1f}" for t, c in typical) + '"/>')
    if len(yest) >= 2:  # yesterday's actual curve, dotted
        sv.append('<polyline class="yd" points="' + " ".join(f"{X(ts.hour + ts.minute / 60):.1f},{Y(cur):.1f}" for ts, cur, _, _ in yest) + '"/>')
    pts = [(ts.hour + ts.minute / 60, cur, ts) for ts, cur, _, _ in today]
    sv.append('<polyline class="ln" points="' + " ".join(f"{X(t):.1f},{Y(c):.1f}" for t, c, _ in pts) + '"/>')
    r_dot = 3.5 if len(pts) <= 30 else 2
    for t, c, ts in pts:
        sv.append(f'<circle class="pt" r="{r_dot}" cx="{X(t):.1f}" cy="{Y(c):.1f}"><title>{ts:%H:%M} - {c} guests ({100*c/cap:.0f}%)</title></circle>')
    now_t, now_c = pts[-1][0], pts[-1][1]
    for h in range(x0, x1):  # a number at every full hour (from the sample nearest to it)
        near = min(((abs(t - h), t, c) for t, c, _ in pts), default=None)
        if near and near[0] <= 10 / 60 and abs(near[1] - now_t) > 0.4:
            yy = Y(near[2]) - 7 if Y(near[2]) > T + 10 else Y(near[2]) + 15
            sv.append(f'<text class="hv{" odd" if (h - x0) % 2 else ""}" x="{X(near[1]):.1f}" y="{yy:.1f}" '
                      f'text-anchor="middle">{near[2]}</text>')
    yy = Y(now_c) - 9 if Y(now_c) > T + 12 else Y(now_c) + 17
    sv.append(f'<circle class="pt now" r="5" cx="{X(now_t):.1f}" cy="{Y(now_c):.1f}"/>'
              f'<text class="hv nowl" x="{min(X(now_t), W - R - 14):.1f}" y="{yy:.1f}" text-anchor="middle">{now_c}</text>')
    sv.append("</svg>")
    typ_leg = f'<span><i class="d"></i>typical {ref_name}</span>' if len(typical) >= 2 else ""

    yes_leg = f'<span><i class="y"></i>yesterday ({DAYS[yday.weekday()]})</span>' if len(yest) >= 2 else ""
    # compare with a usual same weekday at this time of day (median of samples within 15 min)
    tod = last_ts.hour * 60 + last_ts.minute
    near = [r[1] for r in ref if abs(r[0].hour * 60 + r[0].minute - tod) <= 15]
    if len(near) >= 3:
        diff = last_cur - round(median(near))
        what = f"a usual {ref_name} at {last_ts:%H:%M}"
        vs = (f"in line with {what}" if abs(diff) < max(5, 0.05 * cap)
              else f"{abs(diff)} {'above' if diff > 0 else 'below'} {what}")
        vs_html = f'<div class="mut vs">{vs}</div>'
    else:
        vs_html = ""

    # next hour: usual next 60 min for days like today, shifted by how far today is off right now
    fc_html = ""
    if tod + 60 <= OPEN_TO * 60:
        per_day = defaultdict(list)
        for ts, cur, _, _ in ref:
            per_day[ts.date()].append((ts.hour * 60 + ts.minute, cur))
        now_v, next_v = [], []
        for v in per_day.values():
            n = [c for m, c in v if abs(m - tod) <= 15]
            x = [c for m, c in v if tod < m <= tod + 60]
            if n:
                now_v.append(median(n))
            if len(x) >= 3:
                next_v.append(mean(x))
        if len(now_v) >= 3 and len(next_v) >= 3:
            f = max(0, round(median(next_v) + FORECAST_K * (last_cur - median(now_v))))
            trend = "rising" if f - last_cur > 10 else "falling" if last_cur - f > 10 else "about the same"
            fc_html = (f'<div class="fc">Next hour: <b>~{f} guests</b> - {trend}'
                       f' <span class="mut">(usually within &plusmn;{FORECAST_PM})</span></div>')
    peak = max(today, key=lambda r: r[1])
    low = min(today, key=lambda r: r[1])
    # quietest two-hour slot still ahead today (from 08:00), from what this weekday usually looks like
    wh_early = defaultdict(list)
    for ts, cur, _, _ in ref:
        wh_early[ts.hour].append(100 * cur / cap)
    ahead = []
    for sh in range(max(BEST_FROM, last_ts.hour + 1), OPEN_TO - 1):
        p1, p2 = wh_early.get(sh), wh_early.get(sh + 1)
        if p1 and p2:
            ahead.append((sh, (median(p1) + median(p2)) / 2))
    best_ahead = min(ahead, key=lambda a: a[1]) if ahead else None
    if best_ahead:
        low8_html = f'<small>Best time to go: <span class="bt">{best_ahead[0]:02d}-{best_ahead[0]+2:02d}h</span> (usually ~{best_ahead[1]:.0f}%)</small>'
    elif last_ts.hour >= OPEN_TO - 2:
        low8_html = '<small>Best time to go: nothing left today</small>'
    else:
        low8_html = '<small>Best time to go: not enough data yet</small>'
    over = last_pct > 100
    lvl = f'<span class="ovl">{word(last_pct)}</span>' if over else word(last_pct)
    hol_note = ""
    if today_hol:
        cmp_ = (f"today is compared with the {n_hol_days} earlier holiday days" if use_hol
                else f"there aren't enough earlier holiday days yet, so today is compared with a usual "
                     f"{FULL_DAYS[last_ts.weekday()]} - expect differences")
        hol_note = (f'<div class="note hol">School holidays ({html.escape(today_hol)}): holidays are left out of '
                    f'"typical" and "best time" below; {cmp_}.</div>')
    live = f"""{hol_note}
<div class="live">
  <div class="card hero">
    <div class="mut">Latest sample, {last_ts:%H:%M}</div>
    <div class="big">{last_cur}</div>
    <div>
      <div class="mut" style="margin-bottom:6px">guests - {last_pct:.0f}% of {cap} - {lvl}</div>
      {vs_html}
      {fc_html}
      <div class="meter"><i{' class="over"' if over else ''} style="width:{min(100,last_pct):.0f}%"></i></div>
    </div>
  </div>
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:baseline">
      <b style="font-weight:500" id="dayh" data-day="{last_ts.date().isoformat()}">Today, {DAYS[last_ts.weekday()]} {last_ts:%d %b}</b>
      <span class="lg"><span><i></i>today</span>{typ_leg}{yes_leg}</span>
    </div>
    {''.join(sv)}
  </div>
</div>
<div class="stats">
  <div class="card stat"><span class="mut">Peak today</span><b>{peak[0]:%H:%M} - {peak[1]} guests{' <span class="ovl">- over capacity</span>' if peak[1] > cap else ''}</b></div>
  <div class="card stat"><span class="mut">Quietest so far today</span><b>{low[0]:%H:%M} - {low[1]} guests</b>{low8_html}</div>
  <div class="card stat"><span class="mut">Last sample</span><b id="ago" data-ts="{last_ts.isoformat()}">{last_ts:%H:%M}</b></div>
</div>"""

    # ---------- 2. heatmap + typical day ----------
    def cell(d, h):
        s = cells.get((d, h))
        if not s:
            return "<td class='none'></td>"
        pct = mean([100 * c / m for c, m in s])
        bg, fg = colour(pct)
        tip = f"{DAYS[d.weekday()]} {d:%d.%m.} {h:02d}:00 - avg {mean([c for c, _ in s]):.0f} guests - {len(s)} sample(s)"
        n_city, mark = filled_cells[(d, h)], ""
        if n_city:
            tip += f" - {n_city} filled from city data"
            if 2 * n_city >= len(s):  # outline the cell when at least half of it is city data
                mark = " class='city'"
        return f"<td{mark} style='background:{bg};color:{fg}' title='{html.escape(tip)}'>{pct:.0f}</td>"

    newest_first = list(reversed(days))  # today first
    hcls = lambda d: " hol" if d in hol else ""  # holiday rows get an orange dot next to the date
    htip = lambda d: f" title='{html.escape(hol[d])}'" if d in hol else ""
    # wide screens: one row per day, hours across
    t = ['<table><thead><tr><th class="d"></th>' + "".join(f"<th>{h:02d}</th>" for h in hours) + "</tr></thead><tbody>"]
    for d in newest_first:
        t.append(f"<tr><th class='d{hcls(d)}'{htip(d)}>{DAYS[d.weekday()]} {d:%d.%m.}</th>" + "".join(cell(d, h) for h in hours) + "</tr>")
    t.append("</tbody></table>")
    # phones: one row per hour, days across (7 wide columns instead of 17 squeezed ones)
    mt = ['<table class="m"><thead><tr><th class="h"></th>'
          + "".join(f"<th class='{hcls(d).strip()}'{htip(d)}>{DAYS[d.weekday()]}<br>{d:%d.%m.}</th>" for d in newest_first) + "</tr></thead><tbody>"]
    for h in hours:
        mt.append(f"<tr><th class='h'>{h:02d}</th>" + "".join(cell(d, h) for d in newest_first) + "</tr>")
    mt.append("</tbody></table>")
    key = "".join(
        f"<span class='k'><i style='background:{colour(p)[0]}'></i><b>{p}%</b> = {round(cap*p/100)} guests<em>{LEVELS[p]}</em></span>"
        for p in LEVELS)

    # typical day = only the same weekday as today (e.g. all Saturdays), so each day shows its own pattern
    wd_today = last_ts.weekday()
    wd_dates = {r[0].date() for r in usual if r[0].weekday() == wd_today}
    by_h = defaultdict(list)
    for ts, cur, _, _ in usual:
        if ts.weekday() == wd_today:
            by_h[ts.hour].append((cur, 100 * cur / cap))
    by_all = defaultdict(list)
    for ts, cur, _, _ in usual:
        by_all[ts.hour].append(cur)
    # how much this weekday varies: middle half (25th-75th percentile) of the daily hour averages
    spread = defaultdict(list)
    for (d, h), m in day_hour_means([r for r in usual if r[0].weekday() == wd_today]).items():
        spread[h].append(m)
    band = {h: (quantile(v, .25), quantile(v, .75)) for h, v in spread.items() if len(v) >= MATURE_DAYS}
    q_leg = f'<span><i class="q"></i>middle half of {FULL_DAYS[wd_today]}s</span>' if band else ""
    typ_title = f"Typical {FULL_DAYS[wd_today]}"
    typ_sub = (f"median of {len(wd_dates)} {FULL_DAYS[wd_today]}s" if len(wd_dates) > 1
               else f"only today so far - each new {FULL_DAYS[wd_today]} refines it")
    def typical_svg(PW, PH, PL, cls, step=1):
        PR = 2
        cw = (PW - PL - PR) / (x1 - x0)
        py = lambda c: 10 + (1 - c / ymax) * (PH - 10 - 30)
        o = [f'<svg viewBox="0 0 {PW} {PH}" class="chart {cls}" role="img" aria-label="Typical day">']
        for p in (0, 25, 50, 75, 100):
            y = py(cap * p / 100)
            o.append(f'<line class="grid" x1="{PL}" x2="{PW-PR}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text x="0" y="{y+4:.1f}"><tspan class="pc">{p}% - </tspan>{round(cap*p/100)}</text>')
        for k, h in enumerate(range(x0, x1)):
            if k % step == 0:
                o.append(f'<text x="{PL+(k+0.5)*cw:.1f}" y="{PH-8}" text-anchor="middle">{h:02d}</text>')
            v = by_h.get(h)
            if v:
                avg = median([c for c, _ in v])
                tip = f"{h:02d}:00 - typical {avg:.0f} guests - {mean([p for _, p in v]):.0f}% - {len(v)} sample(s)"
                if h in band:
                    tip += f" - most {FULL_DAYS[wd_today]}s between {band[h][0]:.0f} and {band[h][1]:.0f}"
                o.append(f'<rect class="col" rx="3" x="{PL+k*cw+1:.1f}" y="{py(avg):.1f}" width="{cw-2:.1f}" '
                         f'height="{PH-30-py(avg):.1f}"><title>{tip}</title></rect>')
                if h in band:  # whisker: middle half of the days, with small caps
                    cx, lo, hi, cap_w = PL + (k + 0.5) * cw, py(band[h][0]), py(band[h][1]), min(6, cw / 4)
                    o.append(f'<path class="iqr" d="M{cx:.1f} {lo:.1f}V{hi:.1f}M{cx-cap_w:.1f} {lo:.1f}h{2*cap_w:.1f}'
                             f'M{cx-cap_w:.1f} {hi:.1f}h{2*cap_w:.1f}"/>')
        ap = [(PL + (k + 0.5) * cw, mean(by_all[h]), h) for k, h in enumerate(range(x0, x1)) if by_all.get(h)]
        if len(ap) >= 2:  # overlay: average of all days
            o.append('<polyline class="av" points="' + " ".join(f"{x:.1f},{py(c):.1f}" for x, c, _ in ap) + '"/>')
            for x, c, h in ap:
                o.append(f'<circle class="avp" r="3" cx="{x:.1f}" cy="{py(c):.1f}"><title>{h:02d}:00 - all days avg {c:.0f} guests</title></circle>')
        o.append("</svg>")
        return "".join(o)

    # wide screens: aligned with the heatmap columns; phones: a taller, simpler version
    ps = [typical_svg(1000, 220, 104, "p pd"), typical_svg(420, 260, 34, "p pm", step=2)]

    # ---------- 3. best time (preview) ----------
    wh = defaultdict(list)  # (weekday, hour) -> [pct]  (medians below)
    for ts, cur, _, _ in usual:
        wh[(ts.weekday(), ts.hour)].append(100 * cur / cap)
    wh_other = defaultdict(list)
    for ts, cur, _, _ in other:
        wh_other[(ts.weekday(), ts.hour)].append(100 * cur / cap)
    tip = "Not enough data for a forecast yet."
    if best_ahead:
        sh, m = best_ahead
        tip = (f"Best slot still ahead today: <b>{sh:02d}-{sh+2:02d}h</b>, usually around {m:.0f}% "
               f"({round(cap*m/100)} guests) on a {ref_name}.")
    elif last_ts.hour >= OPEN_TO - 2:
        tip = "Nothing left today - the pool closes at 22:00."
    wins = []
    for wd in range(7):
        best = None
        for s in range(BEST_FROM, OPEN_TO - 1):
            p1, p2 = wh.get((wd, s)), wh.get((wd, s + 1))
            if p1 and p2:
                m = (median(p1) + median(p2)) / 2
                if best is None or m < best[1]:
                    best = (s, m)
        wins.append(best)
    top = min((w[1] for w in wins if w), default=None)
    # per day, the average of the two hours of a window; a wide middle half = this slot is unpredictable
    dhm = day_hour_means(usual)
    def varies(wd, s):
        v = [(dhm[(d, s)] + dhm[(d, s + 1)]) / 2 for (d, h) in dhm
             if h == s and d.weekday() == wd and (d, s + 1) in dhm]
        if len(v) < MATURE_DAYS:
            return None
        lo, hi = quantile(v, .25), quantile(v, .75)
        return (lo, hi) if hi - lo > VARIES * cap else None
    n_wd = Counter(d.weekday() for d in {r[0].date() for r in usual})
    mature = all(n_wd[wd] >= MATURE_DAYS for wd in range(7))
    rows_html = []
    for wd, w in enumerate(wins):
        if w is None:
            rows_html.append(f'<div class="r"><span class="d">{DAYS[wd]}</span><span class="w mut">no data yet</span>'
                             f'<div class="bar"></div><span class="v"></span></div>')
        else:
            s, m = w
            is_top = m == top
            vr = varies(wd, s)
            vr_html = (f'<em class="vr" title="most {FULL_DAYS[wd]}s between {vr[0]:.0f} and {vr[1]:.0f} guests">varies</em>'
                       if vr else "")
            rows_html.append(
                f'<div class="r"><span class="d">{DAYS[wd]}</span><span class="w">{s:02d}-{s+2:02d}h{vr_html}</span>'
                f'<div class="bar"><i style="width:{min(100,m):.0f}%"></i></div>'
                f'<span class="v{" top" if is_top else ""}">{m:.0f}%{" - best" if is_top else ""}</span></div>')
    preview_note = ("" if mature else
                    f'<div class="note">Preview: based on {n_days} day{"s" if n_days != 1 else ""} of data. '
                    f'It becomes reliable once every weekday has {MATURE_DAYS} normal days.</div>')
    best_sub = f"from {len({r[0].date() for r in usual})} normal days" if mature else "preview"
    vr_leg = (f'<p class="leg">varies = on that weekday the slot swings a lot (the middle half of days spans more than '
              f'{round(VARIES * cap)} guests); hover for the usual range.</p>'
              if any('class="vr"' in r for r in rows_html) else "")
    best_html = f"""
{preview_note}
<div class="card">
  <div class="verdict">
    <div><div class="t">{tip}</div><div class="mut">Right now it's {word(last_pct)} ({last_pct:.0f}%).</div></div>
  </div>
  <div class="mut">Quietest two hours per weekday from 08:00 (typical = median of all normal days, without holidays)</div>
  <div class="best">{''.join(rows_html)}</div>
  {vr_leg}
</div>"""

    city_note = (f'<p class="leg">Before {own[0][0]:%d %b %H:%M} the values come from the city\'s open-data sensor series '
                 f'(Stadt Zürich, CC0) and may read higher than the live feed; from then on they are our own samples, '
                 f'with gaps filled from the same city series where available. Dashed outline = at least half of that hour is city data.</p>'
                 if city or filled else "")

    closed_note = (f'<p class="leg">Left out of "typical" and "best time" because the pool looked closed: '
                   f'{", ".join(f"{d:%d %b %Y}" for d in sorted(closed))}.</p>' if closed else "")
    seen_hol = sorted({r[0].date() for r in rows if r[0].date() in hol})
    if seen_hol:  # group the holiday days we have data for by name, e.g. "Weihnachtsferien (21 Dec - 24 Dec)"
        groups = defaultdict(list)
        for d in seen_hol:
            groups[hol[d]].append(d)
        parts = [f"{html.escape(n)} ({v[0]:%d %b}{f' - {v[-1]:%d %b}' if len(v) > 1 else ''})" for n, v in groups.items()]
        closed_note += (f'<p class="leg">Orange dot = school holiday or public holiday (Stadt Zürich school calendar). '
                        f'Left out of "typical" and "best time": {", ".join(parts)}.</p>')

    # December (by the date of the newest sample, Zurich time) gets the Christmas look; --xmas forces it
    xmas = last_ts.month == 12 if a.xmas == "auto" else a.xmas == "on"
    title = f"<h1>{html.escape(name)} - Occupancy</h1>"
    css = CSS
    if xmas:
        snow, lights, tree = xmas_parts()
        title = (f'{snow}<div class="xhead">{lights}<h1>{html.escape(name)} - Occupancy{tree}</h1></div>\n'
                 f'<span class="greet">Merry Christmas</span>')
        css = CSS + XMAS_CSS

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(name)} Occupancy</title>
<style>{css}</style></head><body>
{title}
<p class="s">Zurich time - {len(own)} own samples{f" + {len(city) + len(filled)} city sensor readings" if city or filled else ""} since {rows[0][0]:%d %b %Y}, last sample {last_ts:%d %b %H:%M}</p>

<h2>Live now</h2>
{live}

<h2>Last {a.days} days <small>average occupancy per hour, in %</small></h2>
<div class="wrap hm-d">{''.join(t)}</div>
<div class="hm-m">{''.join(mt)}</div>
<div class="key">{key}</div>
<p class="leg">Light = empty, dark blue = full, red = over capacity, grey = no sample. A 0 can mean empty or closed.</p>
{city_note}
{closed_note}
<h2>{typ_title} <small>{typ_sub}</small></h2>
<div class="lg"><span><i class="a"></i>average of all days</span><span class="mut">bars = {FULL_DAYS[wd_today]}s only</span>{q_leg}</div>
{''.join(ps)}

<h2>Best time to go <small>{best_sub}</small></h2>
{best_html}
<script>{AGO_JS}</script>
</body></html>"""
    with open(a.out, "w") as f:
        f.write(page)
    print(f"wrote {a.out} ({len(rows)} samples)")


if __name__ == "__main__":
    main()
