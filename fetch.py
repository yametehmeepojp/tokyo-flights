"""东京出发往返机票缓存价 → 静态 HTML。

数据源：Travelpayouts（Aviasales）Data API v3 prices_for_dates（缓存价，非实时）。
用法：
  TRAVELPAYOUTS_TOKEN=xxx python fetch.py            # 抓取并生成 site/index.html
  python fetch.py --mock                             # 不联网，用假数据预览页面
只用标准库，GitHub Actions 上直接跑。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
CITIES_URL = "https://api.travelpayouts.com/data/en/cities.json"
AIRLINES_URL = "https://api.travelpayouts.com/data/en/airlines.json"
JST = timezone(timedelta(hours=9))
WEEK = "一二三四五六日"
SLEEP_SEC = 0.4


# ---------------------------------------------------------------- 日期工具

def month_list(today: date, n: int) -> list[str]:
    """从当月起 n 个月的 YYYY-MM。"""
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m += 1
    if m == 13:
        y, m = y + 1, 1
    return f"{y:04d}-{m:02d}"


def parse_day(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def search_age_days(link: str, today: date) -> int | None:
    """v3 没有 found_at，链接里的 search_date=DDMMYYYY 是缓存的搜索日。"""
    m = re.search(r"search_date=(\d{2})(\d{2})(\d{4})", link or "")
    if not m:
        return None
    try:
        d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    return max(0, (today - d).days)


# ---------------------------------------------------------------- 抓取

def api_get(params: dict, token: str, retries: int = 3) -> list[dict]:
    q = dict(params, token=token)
    url = f"{API}?{urllib.parse.urlencode(q)}"
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.load(r)
            if isinstance(body, dict) and body.get("success") is False:
                print(f"  ! API error {params}: {body.get('error')}", file=sys.stderr)
                return []
            return body.get("data", []) if isinstance(body, dict) else []
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(3 * (i + 1))
                continue
            print(f"  ! HTTP {e.code} {params}", file=sys.stderr)
            return []
        except Exception as e:  # 网络抖动
            print(f"  ! {e} {params}", file=sys.stderr)
            time.sleep(2 * (i + 1))
    return []


def get_static(url: str):
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return json.load(r)
    except Exception as e:
        print(f"  ! static data {url}: {e}", file=sys.stderr)
        return []


def normalize(item: dict, today: date) -> dict | None:
    d1 = parse_day(item.get("departure_at"))
    d2 = parse_day(item.get("return_at"))
    price = item.get("price")
    dest = item.get("destination")
    if not (d1 and d2 and price and dest):
        return None
    return {
        "dest": dest,
        "oa": item.get("origin_airport") or item.get("origin") or "TYO",
        "da": item.get("destination_airport") or dest,
        "price": int(round(float(price))),
        "airline": item.get("airline") or "",
        "flight": item.get("flight_number") or "",
        "d1": d1.isoformat(),
        "d2": d2.isoformat(),
        "transfers": item.get("transfers"),
        "rtransfers": item.get("return_transfers"),
        "link": item.get("link") or "",
        "age": search_age_days(item.get("link") or "", today),
    }


def keep(o: dict, today: date, end: date, smin: int, smax: int) -> bool:
    d1, d2 = date.fromisoformat(o["d1"]), date.fromisoformat(o["d2"])
    stay = (d2 - d1).days
    return today <= d1 <= end and smin <= stay <= smax


def is_direct(o: dict) -> bool:
    return o["transfers"] == 0 and o["rtransfers"] == 0


def direct_ok(o: dict, cfg: dict) -> bool:
    """direct_only 时只留去回都直飞的报价（API 的 direct 参数之外再在本地过滤一次）。"""
    return not cfg.get("direct_only") or is_direct(o)


def api_base(cfg: dict) -> dict:
    return {"origin": cfg["origin"], "currency": cfg["currency"], "one_way": "false",
            "direct": "true" if cfg.get("direct_only") else "false",
            "sorting": "price", "unique": "false"}


def month_pairs(months: list[str]) -> list[tuple[str, str]]:
    """停留最多 15 天 → 返程在去程当月或次月。"""
    return [(m, r) for m in months for r in (m, next_month(m))]


def collect(cfg: dict, token: str, today: date) -> list[dict]:
    months = month_list(today, cfg["months_ahead"])
    end = today + timedelta(days=31 * cfg["months_ahead"])
    pairs = month_pairs(months)
    base = api_base(cfg)
    targets = [f["code"] for f in cfg["fixed"]]
    for rg in cfg["regions"]:
        targets += rg.get("probe", [])
    targets = list(dict.fromkeys(targets))

    raw: list[dict] = []
    for code in targets:
        print(f"- {cfg['origin']}->{code}")
        for dep, ret in pairs:
            raw += api_get(dict(base, destination=code, departure_at=dep,
                                return_at=ret, limit=100), token)
            time.sleep(SLEEP_SEC)
    print("- 自动发现（只传出发地）")
    for dep, ret in pairs:
        raw += api_get(dict(base, departure_at=dep, return_at=ret, limit=1000), token)
        time.sleep(SLEEP_SEC)

    seen, offers = set(), []
    for it in raw:
        o = normalize(it, today)
        if (not o or not direct_ok(o, cfg)
                or not keep(o, today, end, cfg["stay_min_days"], cfg["stay_max_days"])):
            continue
        k = (o["dest"], o["d1"], o["d2"], o["price"], o["airline"])
        if k not in seen:
            seen.add(k)
            offers.append(o)
    return offers


# ---------------------------------------------------------------- 长假

def holiday_span(h: dict) -> tuple[date, date]:
    """长假的起止日。春节（eve=除夕）：除夕前一周的周六〜除夕下一周的周日。"""
    if h.get("eve"):
        mon = date.fromisoformat(h["eve"]) - timedelta(days=date.fromisoformat(h["eve"]).weekday())
        return mon - timedelta(days=2), mon + timedelta(days=13)
    return date.fromisoformat(h["start"]), date.fromisoformat(h["end"])


def holiday_visible(h: dict, today: date, lookahead: int) -> bool:
    """长假开始日在 today+lookahead 以内，且还没结束。"""
    s, e = holiday_span(h)
    return e >= today and s <= today + timedelta(days=lookahead)


def date_range(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1)]


def holiday_windows(h: dict, today: date) -> tuple[list[date], list[date]]:
    """普通长假：去程＝放假前 lead_max_days 天〜放假第 1 天，返程＝最后一天 + return_offsets。
    春节：去程＝除夕前一周的周六〜除夕前 3 天，返程＝下一周的周六、周日 + return_offsets（以周日为基准）。"""
    if h.get("eve"):
        eve = date.fromisoformat(h["eve"])
        sat, sun = holiday_span(h)
        a, b = min(sat, eve - timedelta(days=4)), max(sat, eve - timedelta(days=3))
        deps = date_range(a, b)
        rets = sorted({sun - timedelta(days=1)} | {sun + timedelta(days=k) for k in h["return_offsets"]})
    else:
        s, e = holiday_span(h)
        deps = [s - timedelta(days=i) for i in range(h["lead_max_days"], -1, -1)]
        rets = [e + timedelta(days=k) for k in h["return_offsets"]]
    return [d for d in deps if d > today], rets


def leave_days(d1: date, d2: date, h: dict, jp_off: set[str]) -> int:
    """去程日〜返程日之间，日本的工作日数（＝要请的年假）。"""
    n, d = 0, d1
    while d <= d2:
        if d.weekday() < 5 and d.isoformat() not in jp_off:
            n += 1
        d += timedelta(days=1)
    return n


def holiday_targets(h: dict, cfg: dict) -> list[str]:
    if h["dest"] == "all":
        codes = [f["code"] for f in cfg["fixed"]] + [c for rg in cfg["regions"] for c in rg.get("probe", [])]
        return list(dict.fromkeys(codes))
    return list(h["dest"])


def holiday_match(o: dict, h: dict, today: date, jp_off: set[str]) -> int | None:
    """符合该长假的去返日期组合时返回请假天数，否则 None。"""
    deps, rets = holiday_windows(h, today)
    d1, d2 = date.fromisoformat(o["d1"]), date.fromisoformat(o["d2"])
    if d1 not in deps or d2 not in rets:
        return None
    lv = leave_days(d1, d2, h, jp_off)
    return lv if lv <= h["leave_max_days"] else None


def collect_holidays(cfg: dict, token: str, today: date) -> list[dict]:
    """长假票价高，按月查的前 100 条里排不进 → 按具体去程日单独查。"""
    base = api_base(cfg)
    raw: list[dict] = []
    for h in cfg.get("holidays", []):
        if not holiday_visible(h, today, cfg["holiday_lookahead_days"]):
            continue
        deps, rets = holiday_windows(h, today)
        ret_months = sorted({r.isoformat()[:7] for r in rets})
        print(f"- 长假 {h['name']}")
        dests: list[str | None] = holiday_targets(h, cfg)
        if h["dest"] == "all":
            dests.append(None)  # 自动发现
        for code in dests:
            for d in deps:
                for rm in ret_months:
                    p = dict(base, departure_at=d.isoformat(), return_at=rm,
                             limit=1000 if code is None else 100)
                    if code:
                        p["destination"] = code
                    raw += api_get(p, token)
                    time.sleep(SLEEP_SEC)
    return [o for o in (normalize(it, today) for it in raw) if o and direct_ok(o, cfg)]


def build_holidays(cfg: dict, offers: list[dict], today: date, country_of: dict,
                   city_en: dict) -> list[dict]:
    jp_off = set(cfg.get("jp_days_off", []))
    names = cfg["city_names"]
    out = []
    for h in cfg.get("holidays", []):
        if not holiday_visible(h, today, cfg["holiday_lookahead_days"]):
            continue
        targets = holiday_targets(h, cfg)
        best: dict[str, dict] = {}
        for o in offers:
            if h["dest"] == "all":
                if o["dest"] not in targets and region_of(o["dest"], cfg, country_of) is None:
                    continue
            elif o["dest"] not in targets:
                continue
            lv = holiday_match(o, h, today, jp_off)
            if lv is None:
                continue
            cur = best.get(o["dest"])
            if cur is None or o["price"] < cur["price"]:
                best[o["dest"]] = dict(o, leave=lv)
        codes = list(dict.fromkeys(targets + list(best)))
        rows = [{"code": c, "name": names.get(c) or city_en.get(c) or c,
                 "region": region_of(c, cfg, country_of) or "指定城市",
                 "best": best.get(c)} for c in codes]
        rows.sort(key=lambda r: (r["best"] is None, r["best"]["price"] if r["best"] else 0))
        s, e = holiday_span(h)
        out.append({"name": h["name"], "start": s.isoformat(), "end": e.isoformat(),
                    "eve": h.get("eve"), "confirmed": h.get("confirmed", True), "rows": rows})
    return out


# ---------------------------------------------------------------- 汇总

def region_of(code: str, cfg: dict, country_of: dict) -> str | None:
    for rg in cfg["regions"]:
        if code in rg.get("cities", []) or code in rg.get("probe", []):
            return rg["name"]
        if country_of.get(code) in rg.get("countries", []):
            return rg["name"]
    return None


def summarize(offers: list[dict], months: list[str]) -> dict:
    """目的地 → {best, by_month{YYYY-MM: offer}}。"""
    out: dict[str, dict] = {}
    for o in offers:
        s = out.setdefault(o["dest"], {"best": None, "by_month": {}})
        if s["best"] is None or o["price"] < s["best"]["price"]:
            s["best"] = o
        ym = o["d1"][:7]
        if ym in months:
            cur = s["by_month"].get(ym)
            if cur is None or o["price"] < cur["price"]:
                s["by_month"][ym] = o
    return out


def build_model(cfg: dict, offers: list[dict], today: date, now: datetime,
                country_of: dict, city_en: dict, airline_name: dict,
                hol_offers: list[dict] | None = None) -> dict:
    hol_offers = hol_offers or []
    end = today + timedelta(days=31 * cfg["months_ahead"])
    holiday_pool = offers + hol_offers
    offers = offers + [o for o in hol_offers
                       if keep(o, today, end, cfg["stay_min_days"], cfg["stay_max_days"])]
    months = month_list(today, cfg["months_ahead"])
    summ = summarize(offers, months)
    names = cfg["city_names"]

    def card(code: str, discovered: bool = False) -> dict:
        s = summ.get(code, {"best": None, "by_month": {}})
        return {"code": code, "name": names.get(code) or city_en.get(code) or code,
                "best": s["best"], "by_month": s["by_month"], "discovered": discovered}

    fixed = [card(f["code"]) for f in cfg["fixed"]]
    regions = []
    for rg in cfg["regions"]:
        probes = set(rg.get("probe", []))
        codes = set(probes)
        for code in summ:
            if region_of(code, cfg, country_of) == rg["name"]:
                codes.add(code)
        cards = [card(c, c not in probes) for c in codes]
        cards = [c for c in cards if c["best"]] + [c for c in cards if not c["best"] and not c["discovered"]]
        cards.sort(key=lambda c: (c["best"] is None, c["best"]["price"] if c["best"] else 0))
        regions.append({"name": rg["name"], "cards": cards})
    ranking = [c for rg in regions for c in rg["cards"] if c["best"]]
    ranking.sort(key=lambda c: c["best"]["price"])
    holidays = build_holidays(cfg, holiday_pool, today, country_of, city_en)
    for c in fixed + [c for rg in regions for c in rg["cards"]]:
        c["holidays"] = [(h["name"], r["best"]) for h in holidays for r in h["rows"]
                         if r["code"] == c["code"] and r["best"]]
    return {"cfg": cfg, "months": months, "fixed": fixed, "regions": regions,
            "ranking": ranking[:10], "holidays": holidays, "now": now,
            "airline_name": airline_name, "count": len(offers)}


# ---------------------------------------------------------------- 链接

def links(o: dict) -> list[tuple[str, str]]:
    oa, da = o["oa"].upper(), o["da"].upper()
    d1, d2 = o["d1"], o["d2"]
    y1 = d1[2:4] + d1[5:7] + d1[8:10]
    y2 = d2[2:4] + d2[5:7] + d2[8:10]
    gq = urllib.parse.quote(f"Flights from {oa} to {da} on {d1} through {d2}")
    out = [
        ("Google", f"https://www.google.com/travel/flights?q={gq}&curr=JPY&hl=zh-CN"),
        ("Skyscanner", f"https://www.skyscanner.jp/transport/flights/{oa.lower()}/{da.lower()}/{y1}/{y2}/"
                       f"?adultsv2=1&cabinclass=economy&rtn=1"),
        ("Trip.com", "https://jp.trip.com/flights/showfarefirst?" + urllib.parse.urlencode(
            {"dcity": oa.lower(), "acity": da.lower(), "ddate": d1, "rdate": d2,
             "triptype": "rt", "class": "y", "quantity": 1, "curr": "JPY"})),
    ]
    if o.get("link"):
        out.append(("Aviasales", "https://www.aviasales.com" + o["link"]))
    return out


# ---------------------------------------------------------------- HTML

def yen(n: int) -> str:
    return f"¥{n:,}"


def md(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x.month}/{x.day}({WEEK[x.weekday()]})"


def transfers_label(t) -> str:
    if t is None:
        return ""
    return "直飞" if t == 0 else f"转{t}次"


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def offer_line(o: dict, airline_name: dict) -> str:
    stay = (date.fromisoformat(o["d2"]) - date.fromisoformat(o["d1"])).days
    al = airline_name.get(o["airline"], "")
    al_txt = f"{o['airline']} {al}".strip()
    tr = " / ".join(x for x in (transfers_label(o["transfers"]), transfers_label(o["rtransfers"])) if x)
    age = "" if o["age"] is None else ("今天的数据" if o["age"] == 0 else f"{o['age']} 天前的数据")
    meta = " · ".join(x for x in (f"{o['oa']}⇄{o['da']}", al_txt, f"去/回 {tr}" if tr else "", age) if x)
    lk = "".join(f'<a href="{esc(u)}" target="_blank" rel="noopener">{esc(n)}</a>' for n, u in links(o))
    return (f'<div class="dates">{md(o["d1"])} → {md(o["d2"])} <span class="stay">{stay}天</span></div>'
            f'<div class="meta">{esc(meta)}</div><div class="links">{lk}</div>')


def month_chips(card: dict, months: list[str], sel: str) -> str:
    """点月份格子 → 卡片上方切换成该月最低价的日期和链接（JS 见 SCRIPT）。"""
    cells = []
    prices = [o["price"] for o in card["by_month"].values()]
    low = min(prices) if prices else None
    for ym in months:
        o = card["by_month"].get(ym)
        label = f"{int(ym[5:7])}月"
        if o:
            cls = "chip low" if o["price"] == low else "chip"
            if ym == sel:
                cls += " on"
            cells.append(f'<button type="button" class="{cls}" data-m="{ym}" data-p="{yen(o["price"])}">'
                         f'<b>{label}</b>{yen(o["price"])}</button>')
        else:
            cells.append(f'<span class="chip none"><b>{label}</b>—</span>')
    return f'<div class="chips">{"".join(cells)}</div>'


def card_html(c: dict, months: list[str], airline_name: dict) -> str:
    badge = '<span class="badge">新发现</span>' if c["discovered"] else ""
    head = f'<div class="head"><span class="city">{esc(c["name"])}</span><span class="code">{esc(c["code"])}</span>{badge}'
    if not c["best"]:
        return (f'<div class="card empty">{head}<span class="price na">暂无缓存价</span></div>'
                f'<div class="meta">近期没有人搜过这条航线，点下面的链接看实时价。</div>'
                f'{generic_links(c["code"])}</div>')
    o = c["best"]
    sel = o["d1"][:7]
    # 最低价的去程月可能在月份格子范围外 → 默认显示的一定是 best
    by_m = dict(c["by_month"], **{sel: o})
    opts = "".join(
        f'<div class="opt" data-m="{ym}"{"" if ym == sel else " hidden"}>{offer_line(mo, airline_name)}</div>'
        for ym, mo in sorted(by_m.items()))
    return (f'<div class="card">{head}<span class="price">{yen(o["price"])}</span></div>'
            f'{opts}{month_chips(c, months, sel)}{holiday_chips(c)}</div>')


def holiday_chips(c: dict) -> str:
    items = c.get("holidays") or []
    if not items:
        return ""
    cells = "".join(
        f'<a class="hchip" href="{esc(links(o)[0][1])}" target="_blank" rel="noopener">'
        f'<b>{esc(n)}</b> {md(o["d1"])}→{md(o["d2"])} · 请假{o["leave"]}天 · {yen(o["price"])}</a>'
        for n, o in items)
    return f'<div class="hchips">{cells}</div>'


def holiday_section(h: dict, airline_name: dict) -> str:
    s, e = md(h["start"]), md(h["end"])
    warn = '<span class="badge">日期待确认</span>' if not h["confirmed"] else ""
    if h.get("eve"):
        s = f"除夕 {md(h['eve'])} · {s}"
    rows = []
    for r in h["rows"]:
        head = (f'<div class="head"><span class="city">{esc(r["name"])}</span>'
                f'<span class="code">{esc(r["region"])} · {esc(r["code"])}</span>')
        o = r["best"]
        if not o:
            rows.append(f'<div class="card empty">{head}<span class="price na">暂无缓存价</span></div>'
                        f'{generic_links(r["code"])}</div>')
            continue
        rows.append(f'<div class="card">{head}<span class="price">{yen(o["price"])}</span></div>'
                    f'<div class="leave">需请假 {o["leave"]} 天</div>{offer_line(o, airline_name)}</div>')
    return f'<h2>{esc(h["name"])} <span class="code">{s}〜{e}</span> {warn}</h2>{"".join(rows)}'


def generic_links(code: str) -> str:
    gq = urllib.parse.quote(f"Flights from TYO to {code}")
    sk = f"https://www.skyscanner.jp/transport/flights/tyoa/{code.lower()}/"
    return (f'<div class="links"><a href="https://www.google.com/travel/flights?q={gq}&curr=JPY&hl=zh-CN" '
            f'target="_blank" rel="noopener">Google</a><a href="{sk}" target="_blank" rel="noopener">Skyscanner</a></div>')


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2230;--sub:#667085;--line:#e4e7ec;--acc:#1f6feb;--low:#e7f6ec;--lowfg:#127a3a;--badge:#fff3d6;--badgefg:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#181c24;--fg:#e6e8ee;--sub:#98a2b3;--line:#2a303c;--acc:#58a6ff;--low:#12301e;--lowfg:#6fdc95;--badge:#3a2e10;--badgefg:#f2c94c}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans","Microsoft YaHei",sans-serif}
main{max-width:860px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}
.sub{color:var(--sub);font-size:13px;margin-bottom:12px}
.tabs input{display:none}
.tabs label{display:inline-block;padding:8px 14px;border:1px solid var(--line);border-radius:999px;margin:0 6px 12px 0;cursor:pointer;background:var(--card)}
.panel{display:none}
#t1:checked~.p1,#t2:checked~.p2,#t3:checked~.p3{display:block}
#t1:checked~label[for=t1],#t2:checked~label[for=t2],#t3:checked~label[for=t3]{background:var(--acc);color:#fff;border-color:var(--acc)}
h2{font-size:16px;margin:18px 0 8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px}
.head{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.city{font-size:17px;font-weight:600}
.code{color:var(--sub);font-size:12px}
.badge{background:var(--badge);color:var(--badgefg);font-size:12px;padding:1px 8px;border-radius:999px}
.price{margin-left:auto;font-size:20px;font-weight:700}
.price.na{font-size:14px;font-weight:400;color:var(--sub)}
.dates{margin-top:4px}
.stay{color:var(--sub);font-size:13px}
.meta{color:var(--sub);font-size:13px;word-break:break-word}
.links{margin-top:6px;display:flex;gap:6px;flex-wrap:wrap}
.links a{font-size:13px;color:var(--acc);text-decoration:none;border:1px solid var(--line);border-radius:6px;padding:2px 8px}
.chips{display:grid;grid-template-columns:repeat(6,1fr);gap:4px;margin-top:8px}
.chip{display:flex;flex-direction:column;align-items:center;font-size:12px;padding:4px 2px;border-radius:6px;border:1px solid var(--line);color:var(--fg);text-decoration:none}
.chip b{font-weight:500;color:var(--sub)}
.chip.low{background:var(--low);color:var(--lowfg);border-color:transparent}
.chip.none{color:var(--sub)}
button.chip{font:inherit;font-size:12px;background:var(--card);cursor:pointer}
button.chip.low{background:var(--low)}
.chip.on{outline:2px solid var(--acc);outline-offset:-1px}
[hidden]{display:none!important}
.rank{display:flex;gap:8px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}
.rank .n{width:22px;color:var(--sub)}
.rank .r{color:var(--sub);font-size:12px}
.rank .p{margin-left:auto;font-weight:600}
.note{color:var(--sub);font-size:12px;margin-top:20px}
.hchips{display:flex;flex-direction:column;gap:4px;margin-top:8px}
.hchip{font-size:13px;color:var(--fg);text-decoration:none;border:1px dashed var(--line);border-radius:6px;padding:4px 8px}
.hchip b{color:var(--acc);font-weight:600}
.leave{color:var(--acc);font-size:13px;margin-top:2px}
#t4:checked~.p4{display:block}
#t4:checked~label[for=t4]{background:var(--acc);color:#fff;border-color:var(--acc)}
@media (max-width:480px){.chips{grid-template-columns:repeat(3,1fr)}}
"""

SCRIPT = """
document.addEventListener('click', function (e) {
  var b = e.target.closest('button.chip[data-m]');
  if (!b) return;
  var c = b.closest('.card');
  c.querySelectorAll('.chip.on').forEach(function (x) { x.classList.remove('on'); });
  b.classList.add('on');
  c.querySelectorAll('.opt').forEach(function (x) { x.hidden = x.dataset.m !== b.dataset.m; });
  c.querySelector('.price').textContent = b.dataset.p;
});
"""


def render(model: dict) -> str:
    cfg, months, an = model["cfg"], model["months"], model["airline_name"]
    now = model["now"].strftime("%Y-%m-%d %H:%M")
    fixed = "".join(card_html(c, months, an) for c in model["fixed"])
    regs = "".join(f'<h2>{esc(r["name"])}</h2>' + "".join(card_html(c, months, an) for c in r["cards"])
                   for r in model["regions"])
    region_of_card = {c["code"]: r["name"] for r in model["regions"] for c in r["cards"]}
    rank = "".join(
        f'<a class="rank" href="{esc(links(c["best"])[0][1])}" target="_blank" rel="noopener" '
        f'style="color:inherit;text-decoration:none"><span class="n">{i}</span>'
        f'<span>{esc(c["name"])} <span class="r">{esc(region_of_card.get(c["code"], ""))} · '
        f'{md(c["best"]["d1"])}→{md(c["best"]["d2"])}</span></span><span class="p">{yen(c["best"]["price"])}</span></a>'
        for i, c in enumerate(model["ranking"], 1)) or '<div class="meta">暂无数据</div>'
    hols = "".join(holiday_section(h, an) for h in model["holidays"]) or \
        '<div class="meta">近期没有要显示的长假。请在 config.json 的 holidays 里添加下一年的日期。</div>'
    hols += ('<div class="note">请假天数＝去程日到返程日之间的日本工作日数（周末和 jp_days_off 不算）。'
             '去程最早放假前 N 天，返程为放假最后一天的前一天、当天或后一天，请假超过上限的组合不显示。</div>')
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>东京往返机票</title><style>{CSS}</style></head>
<body><main>
<h1>{esc(cfg['origin_name'])}出发 往返机票最低价</h1>
<div class="sub">更新于 {now}（日本时间）· 停留 {cfg['stay_min_days']}〜{cfg['stay_max_days']} 天 · 未来 {cfg['months_ahead']} 个月 · 1 名成人{' · 仅直飞' if cfg.get('direct_only') else ''} · 含税参考价</div>
<div class="tabs">
<input type="radio" name="t" id="t1" checked><label for="t1">指定城市</label>
<input type="radio" name="t" id="t2"><label for="t2">推荐目的地</label>
<input type="radio" name="t" id="t3"><label for="t3">最低价排行</label>
<input type="radio" name="t" id="t4"><label for="t4">长假</label>
<section class="panel p1">{fixed}</section>
<section class="panel p2">{regs}</section>
<section class="panel p3">{rank}</section>
<section class="panel p4">{hols}</section>
</div>
<div class="note">价格来自 Aviasales 用户近几天的搜索缓存，不是实时价；下单前点链接确认。月份格子按去程月份取最低价，绿色为最低月份，点格子可切换上面的日期和链接。本次共 {model['count']} 条有效报价。</div>
</main><script>{SCRIPT}</script></body></html>"""


# ---------------------------------------------------------------- 假数据

def mock_offers(cfg: dict, today: date) -> list[dict]:
    rnd = random.Random(42)
    codes = [f["code"] for f in cfg["fixed"]] + [c for rg in cfg["regions"] for c in rg["probe"]] + ["TSA", "KCH"]
    base = {"DLC": 52000, "SHE": 61000, "HKG": 48000, "TPE": 32000, "KHH": 38000, "SIN": 58000,
            "KUL": 49000, "SPK": 21000, "OKA": 19000, "ISG": 34000}
    out = []
    for code in codes:
        if code in ("RMQ", "OBO", "LGK"):
            continue  # 模拟无数据
        for _ in range(25):
            d1 = today + timedelta(days=rnd.randint(1, 180))
            d2 = d1 + timedelta(days=rnd.randint(cfg["stay_min_days"], cfg["stay_max_days"]))
            p = int(base.get(code, 45000) * rnd.uniform(0.75, 1.5) / 10) * 10
            sd = today - timedelta(days=rnd.randint(0, 4))
            out.append({"dest": code, "oa": rnd.choice(["NRT", "HND"]), "da": "CTS" if code == "SPK" else code,
                        "price": p, "airline": rnd.choice(["NH", "JL", "MM", "CX", "CI", "D7", "TR"]),
                        "flight": "123", "d1": d1.isoformat(), "d2": d2.isoformat(),
                        "transfers": rnd.choice([0, 0, 1]), "rtransfers": rnd.choice([0, 1]),
                        "link": f"/search/TYO{d1:%d%m}{code}{d2:%d%m}1?search_date={sd:%d%m%Y}",
                        "age": (today - sd).days})
    return out


def mock_holiday_offers(cfg: dict, today: date) -> list[dict]:
    rnd = random.Random(7)
    out = []
    for h in cfg.get("holidays", []):
        if not holiday_visible(h, today, cfg["holiday_lookahead_days"]):
            continue
        deps, rets = holiday_windows(h, today)
        for code in holiday_targets(h, cfg):
            if code in ("RMQ", "OBO", "LGK"):
                continue
            for d1 in deps:
                for d2 in rets:
                    if rnd.random() < 0.4:
                        continue
                    out.append({"dest": code, "oa": "NRT", "da": "CTS" if code == "SPK" else code,
                                "price": rnd.randint(60, 160) * 1000, "airline": rnd.choice(["NH", "JL", "MM"]),
                                "flight": "1", "d1": d1.isoformat(), "d2": d2.isoformat(),
                                "transfers": 0, "rtransfers": 0, "link": "", "age": rnd.randint(0, 3)})
    return out


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="不联网，用假数据生成页面")
    ap.add_argument("--out", default=str(ROOT / "site" / "index.html"))
    args = ap.parse_args(argv)

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    now = datetime.now(JST)
    today = now.date()

    if args.mock:
        offers = [o for o in mock_offers(cfg, today) if direct_ok(o, cfg)]
        country_of = {"TSA": "TW", "KCH": "MY"}
        city_en, airline_name = {}, {"NH": "全日空", "JL": "日航", "MM": "乐桃", "CX": "国泰",
                                     "CI": "中华航空", "D7": "亚航X", "TR": "酷航"}
    else:
        token = os.environ.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            print("TRAVELPAYOUTS_TOKEN 未设置", file=sys.stderr)
            return 2
        cities = get_static(CITIES_URL)
        country_of = {c.get("code"): c.get("country_code") for c in cities if isinstance(c, dict)}
        city_en = {c.get("code"): c.get("name") for c in cities if isinstance(c, dict)}
        airlines = get_static(AIRLINES_URL)
        airline_name = {a.get("iata") or a.get("code"): a.get("name") for a in airlines if isinstance(a, dict)}
        offers = collect(cfg, token, today)
        hol_offers = collect_holidays(cfg, token, today)
        if not offers and not hol_offers:
            print("一条报价都没取到，停止发布（保留上一版页面）", file=sys.stderr)
            return 1
    if args.mock:
        hol_offers = mock_holiday_offers(cfg, today)
    # 公开航空公司表里有重复代码（停运公司），名字会取错 → config 优先
    airline_name.update(cfg.get("airline_names", {}))

    model = build_model(cfg, offers, today, now, country_of, city_en, airline_name, hol_offers)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(model), encoding="utf-8")
    print(f"OK {len(offers)} offers -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
