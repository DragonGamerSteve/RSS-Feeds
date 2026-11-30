#!/usr/bin/env python3
"""Mini rss.app. Per-site feeds + master feed + OPML.

Modes (sites.txt, `url | mode [key=value]`, or `url | https://native/feed`):
  auto       blogroll -> wpwidget -> (blogspot: explode) -> native feed -> scrape
  blogroll   Blogger "Blog List" gadget (latest item from many other blogs)
  wpwidget   WordPress RSS widget / WP RSS Aggregator output
  posted_on  pages where every story has "Posted on: <date>" (whatreallyhappened)
  diff       hand-edited link pages (rense): new links = new items
  comments   comment lists (links containing #comment)
  links      any page: every decent link is an item (new ones get first-seen dates)
  explode    each outbound link inside each post of the native feed = one item
  scrape     headline links only
Test one page locally:  python build_feeds.py --inspect URL [mode]
"""
import json, os, re, sys, hashlib, datetime as dt
from time import mktime
from urllib.parse import urlparse, urljoin, urldefrag
from zoneinfo import ZoneInfo
import requests, feedparser
from bs4 import BeautifulSoup
from dateutil import parser as dparse
from feedgen.feed import FeedGenerator

BASE_URL = os.environ.get("BASE_URL", "https://YOURUSER.github.io/YOURREPO").rstrip("/")
OUT = "docs"; FEEDS = f"{OUT}/feeds"; STATE_F = "state.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
NOW = dt.datetime.now(dt.timezone.utc)
state = {"seen": {}, "archive": {}, "init": []}
if os.path.exists(STATE_F):
    state.update(json.load(open(STATE_F)))

# ---------------------------------------------------------------- helpers
def get(url):
    return requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=25)

def soup_of(url):
    return BeautifulSoup(get(url).content, "lxml")

def norm_host(u):
    return urlparse(u).netloc.lower().replace("www.", "")

def slug(url):
    return re.sub(r"[^a-z0-9]+", "-", norm_host(url)).strip("-") + "-" + hashlib.md5(url.encode()).hexdigest()[:6]

def clean(t):
    return " ".join((t or "").split())

def item(title, link, summary="", date=None, source="", est=False, silent=False):
    return dict(title=clean(title), link=link, summary=clean(summary)[:400], date=date,
                source=clean(source), est=est, silent=silent)

UNITS = dict(second=1, minute=60, hour=3600, day=86400, week=604800, month=2592000, year=31536000)
REL = re.compile(r"\b(\d+|an?|one)\s+(second|minute|hour|day|week|month|year)s?\s+ago", re.I)
def rel_to_dt(text):
    t = text or ""
    if re.search(r"just now|less than a minute", t, re.I): return NOW
    m = REL.search(t)
    if not m: return None
    n = m.group(1).lower(); n = 1 if n in ("a", "an", "one") else int(n)
    return NOW - dt.timedelta(seconds=n * UNITS[m.group(2).lower()])

JUNK = re.compile(r"banner|300x250|750x90|115x150|advertis|click here|more\.\.\.|^more$|donate|order now|"
                  r"listen live|homepage|disclaimer|^search|privacy policy|terms of|log ?in|sign ?up|subscribe|"
                  r"terms, conditions|^[•\s]*[\d,]+ words|\bmobile$|creative commons|reply$", re.I)

def not_article(link):
    p = urlparse(link)
    if "creativecommons.org" in p.netloc: return True
    segs = [x for x in p.path.split("/") if x]
    return not p.query and len(segs) <= 1 and (not segs or "." not in segs[-1])

def good_title(t, minlen):
    return len(t) >= minlen and not t.lower().startswith("http") and not JUNK.search(t)

# ---------------------------------------------------------------- native feeds
def to_dt(e):
    for k in ("published_parsed", "updated_parsed"):
        if e.get(k):
            return dt.datetime.fromtimestamp(mktime(e[k]), dt.timezone.utc)

def parse_feed(url):
    try:
        r = get(url)
        if r.status_code != 200: return None
        d = feedparser.parse(r.content)
        its = [item(e.get("title", ""), e["link"], e.get("summary", ""), to_dt(e))
               for e in d.entries if e.get("link")]
        return its or None
    except Exception as ex:
        print("  feed err", url, ex); return None

def candidates(url, soup=None):
    p = urlparse(url); base = f"{p.scheme}://{p.netloc}"; c = []
    if p.netloc.endswith("blogspot.com"):
        c += [f"{base}/feeds/posts/default?alt=rss&max-results=50", f"{base}/feeds/posts/default?max-results=50"]
    if "substack.com" in p.netloc: c.append(f"{base}/feed")
    if "index.php?forums/" in url: c.append(url.rstrip("/") + "/index.rss")
    try:
        soup = soup or soup_of(url)
        for l in soup.find_all("link", rel="alternate"):
            ty = l.get("type") or ""
            if "rss" in ty or "atom" in ty: c.append(urljoin(url, l["href"]))
    except Exception: pass
    if p.path.strip("/"): c.append(url.split("?")[0].rstrip("/") + "/feed/")
    c += [base + x for x in ("/feed", "/feed/", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml")]
    return list(dict.fromkeys(c))

SKIP_HOSTS = ("blogger.com", "blogspot.com", "google.com", "gstatic.com", "feedburner.com",
              "googleusercontent.com", "blogblog.com")
def explode_feed(feed_url, site_host):
    try: d = feedparser.parse(get(feed_url).content)
    except Exception: return []
    out, seen = [], set()
    for e in d.entries:
        html = (e.get("content") or [{}])[0].get("value") or e.get("summary", "")
        for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
            link = a["href"].strip(); h = norm_host(link)
            if not link.startswith("http") or not h or h == site_host or h.endswith(SKIP_HOSTS): continue
            t = clean(a.get_text(" "))
            if len(t) < 12: t = clean(a.parent.get_text(" ") if a.parent else "")[:160] or t
            if len(t) < 8 or link in seen: continue
            seen.add(link)
            out.append(item(t, link, f"via {e.get('title', '')}", to_dt(e), source=h))
    return out

# ---------------------------------------------------------------- page parsers
def parse_blogroll(soup, url, opts=None):
    """Blogger 'Blog List' gadget: <li> = source blog + its newest post + 'N minutes ago'."""
    roots = soup.select("div.BlogList, div[id^=BlogList], div.blog-list-container") or [soup]
    out, seen = [], set()
    for root in roots:
        for li in root.find_all("li"):
            t = li.select_one(".item-title a[href]")
            s = li.select_one(".blog-title a[href]")
            t_el = li.select_one(".item-time")
            txt = clean(li.get_text(" "))
            if not t:                                   # structural fallback (different template)
                if not REL.search(txt): continue
                anchors = [a for a in li.find_all("a", href=True) if clean(a.get_text())]
                if len(anchors) < 2: continue
                s, t = anchors[0], anchors[1]
            link = urljoin(url, t["href"])
            if link in seen: continue
            title = clean(t.get_text()); source = clean(s.get_text()) if s else ""
            sn = li.select_one(".item-snippet, .item-content")
            snippet = clean(sn.get_text(" ")) if sn else txt
            for junk in (source, title, clean(t_el.get_text()) if t_el else ""):
                if junk: snippet = snippet.replace(junk, "", 1)
            snippet = REL.sub("", snippet).strip(" -–—:")
            d = rel_to_dt(clean(t_el.get_text()) if t_el else txt)
            if not title: continue
            seen.add(link)
            out.append(item(title, link, snippet, d, source, est=True))
    return out

def parse_wpwidget(soup, url, opts=None):
    out, seen = [], set()
    for a in soup.select("a.rsswidget[href]"):
        if a.find("img") or a.find_parent(["h1", "h2", "h3", "h4"]): continue
        title = clean(a.get_text())
        if len(title) < 5: continue
        link = urljoin(url, a["href"]); li = a.find_parent("li")
        d = None; summ = ""; src = ""
        if li:
            de = li.select_one(".rss-date")
            if de:
                try: d = dparse.parse(clean(de.get_text())).replace(tzinfo=dt.timezone.utc)
                except Exception: pass
            se = li.select_one(".rssSummary"); summ = clean(se.get_text(" ")) if se else ""
            ce = li.select_one("cite"); src = clean(ce.get_text()) if ce else ""
        if not src:
            w = a.find_parent(class_=re.compile("widget"))
            h = w.find(["h2", "h3"]) if w else None
            src = clean(h.get_text()) if h else ""
        if link not in seen:
            seen.add(link); out.append(item(title, link, summ, d, src, est=d is None))
    for el in soup.select(".wprss-feed-item"):          # WP RSS Aggregator plugin
        a = el.find("a", href=True)
        if not a: continue
        link = urljoin(url, a["href"]); se = el.select_one(".feed-source")
        if link not in seen:
            seen.add(link); out.append(item(a.get_text(), link, "", None, se.get_text() if se else "", est=True))
    return out

POSTED = re.compile(r"Posted on:\s*([A-Za-z]{3,9}\.? \d{1,2}(?:,? \d{4})?(?:\s+\d{1,2}:\d{2}(?:\s*[ap]m)?)?)", re.I)
def parse_posted_on(soup, url, opts=None):
    """Each story block ends with 'Posted on: Nov 27 07:36'; its title link goes to the original article."""
    tz = ZoneInfo((opts or {}).get("tz", "America/Los_Angeles"))
    cands = [t for t in soup.find_all(["div", "span", "p", "li", "time", "small", "em"])
             if len(t.get_text()) < 45 and POSTED.search(clean(t.get_text(" ")))]
    ids = {id(t) for t in cands}
    inner = [t for t in cands if not any(id(d) in ids for d in t.descendants if hasattr(d, "name"))]
    inner_ids = {id(t) for t in inner}
    count = lambda el: sum(1 for d in el.descendants if id(d) in inner_ids)
    out, seen = [], set()
    for node in inner:
        m = POSTED.search(clean(node.get_text(" ")))
        cont = node
        while cont.parent is not None and cont.parent.name not in ("body", "html") and count(cont.parent) == 1:
            cont = cont.parent
        a = next((x for x in cont.find_all("a", href=True)
                  if not re.search(r"/(user|taxonomy)/", x["href"]) and clean(x.get_text())), None)
        if not a: continue
        link = urljoin(url, a["href"])
        if link in seen: continue
        try:
            d = dparse.parse(m.group(1), default=dt.datetime(NOW.year, 1, 1)).replace(tzinfo=tz)
            if d > NOW + dt.timedelta(days=2): d = d.replace(year=d.year - 1)
        except Exception: d = None
        body = clean(cont.get_text(" ")).replace(clean(a.get_text()), "", 1)
        body = re.split(r"\bBy:\s|\bTags:\s|Posted on:", body)[0]
        seen.add(link)
        out.append(item(a.get_text(), link, body, d, norm_host(link), est=d is None))
    return out

def _anchor_items(anchors, url, minlen, silent_after=None, silent_all=False, ext_only=False, keep_frag=False):
    out, seen, host = [], set(), norm_host(url)
    for a in anchors:
        h = a.get("href", "")
        if not h or h.startswith(("javascript:", "mailto:", "#")): continue
        link = urljoin(url, h); link = link if keep_frag else urldefrag(link)[0]
        t = clean(a.get_text(" "))
        if not link.startswith("http") or not good_title(t, minlen) or link in seen: continue
        if link.rstrip("/") == url.rstrip("/"): continue
        if not_article(link): continue
        if ext_only and norm_host(link) == host: continue
        seen.add(link)
        out.append(item(t, link, "", None, norm_host(link),
                        silent=silent_all or (silent_after is not None and len(out) >= silent_after)))
    return out

def parse_diff(soup, url, opts=None):
    """Hand-maintained link page: items = links; new links = new items. Main river first, columnists silent on first run."""
    marker = soup.find(string=re.compile("If you see a story of interest", re.I))
    allA = soup.find_all("a", href=True)
    if marker:
        main = marker.find_all_next("a", href=True); mids = {id(a) for a in main}
        extra = [a for a in allA if id(a) not in mids]
    else:
        main, extra = allA, []
    it = _anchor_items(main, url, 12, silent_after=80)
    seen = {i["link"] for i in it}
    it += [i for i in _anchor_items(extra, url, 12, silent_all=True) if i["link"] not in seen]
    return it

def parse_links(soup, url, opts=None):
    for t in soup.find_all(["nav", "header", "footer"]): t.decompose()
    return _anchor_items(soup.find_all("a", href=True), url, 20, silent_after=100,
                         ext_only=(opts or {}).get("ext") == "1")

COMMENT_HREF = re.compile(r"#comment-?\d+|#c-?\d+|[?&](?:comment|cid)=\d+|/comment-?\d+(?:/|$)|#div-comment-\d+", re.I)

def parse_comments(soup, url, opts=None):
    """One item per INDIVIDUAL comment (permalink has a comment id). Never falls back to article links."""
    out, seen = [], set()
    for a in soup.find_all("a", href=COMMENT_HREF):
        link = urljoin(url, a["href"])
        if link in seen: continue
        box = a
        for _ in range(6):                      # climb until the box holds a real comment body
            par = box.find_parent(["li", "article", "tr", "div", "p"])
            if not par: break
            box = par
            if len(clean(box.get_text(" "))) >= 60: break
        text = clean(box.get_text(" "))
        if len(text) < 25: continue
        text = re.sub(r"\b(Reply|Agree|Disagree|Thanks|LOL|Troll|Insightful|Funny|Share|Permalink|Report)\b\s*", "", text)
        seen.add(link); out.append(item(text[:100], link, text[:600], None, norm_host(url)))
    if not out:                                  # save what we saw so the page layout can be inspected
        try:
            os.makedirs(f"{OUT}/debug", exist_ok=True)
            open(f"{OUT}/debug/{slug(url)}.txt", "w", encoding="utf-8").write(str(soup)[:40000])
        except Exception: pass
    return out

def parse_scrape(soup, url, opts=None):
    heads = [a for h in soup.find_all(["h1", "h2", "h3", "h4", "article"]) for a in h.find_all("a", href=True)]
    it = _anchor_items(heads, url, 15)
    if len(it) < 5:
        have = {i["link"] for i in it}
        it += [i for i in _anchor_items(soup.find_all("a", href=True), url, 35) if i["link"] not in have]
    return it[:60]

PARSERS = dict(blogroll=parse_blogroll, wpwidget=parse_wpwidget, posted_on=parse_posted_on, diff=parse_diff,
               comments=parse_comments, links=parse_links, scrape=parse_scrape)

def mastodon_trends(base):
    r = get(f"{base}/api/v1/trends/links?limit=40"); r.raise_for_status()
    return [item(x["title"], x["url"], x.get("description", ""), None, est=True) for x in r.json()]

# ---------------------------------------------------------------- orchestration
def parse_spec(spec):
    if not spec: return "auto", {}, None
    if spec.startswith("http"): return "auto", {}, spec
    toks = spec.split(); opts = dict(t.split("=", 1) for t in toks[1:] if "=" in t)
    return toks[0], opts, None

def get_items(site, mode, opts, feed_url):
    host = norm_host(site); soup = None
    def page():
        nonlocal soup
        if soup is None: soup = soup_of(site)
        return soup
    if feed_url:
        it = parse_feed(feed_url)
        if it: return it, "native(override)"
    if "mastodon" in host and mode == "auto":
        try: return mastodon_trends(f"{urlparse(site).scheme}://{urlparse(site).netloc}"), "mastodon-api"
        except Exception as ex: print("  mastodon err", ex)
    try:
        if mode in PARSERS: return PARSERS[mode](page(), site, opts), mode
        if mode == "explode":
            for c in candidates(site):
                it = explode_feed(c, host)
                if len(it) >= 3: return it, f"explode({c})"
            return parse_scrape(page(), site), "scrape(fallback)"
    except Exception as ex:
        print("  mode err", mode, ex); return [], "FAILED"
    # ---- auto
    try:
        for name, fn in (("blogroll", parse_blogroll), ("wpwidget", parse_wpwidget)):
            it = fn(page(), site, opts)
            if len(it) >= 5: return it, name
    except Exception as ex: print("  page err", ex)
    if host.endswith("blogspot.com"):
        for c in candidates(site, soup)[:2]:
            it = explode_feed(c, host)
            if len(it) >= 3: return it, "explode"
    for c in candidates(site, soup):
        it = parse_feed(c)
        if it: return it, f"native({c})"
    try:
        it = parse_scrape(page(), site)
        if it: return it, "scrape"
    except Exception as ex: print("  scrape err", ex)
    return [], "FAILED"

def read_sites():
    out, seen = [], set()
    for line in open("sites.txt", encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"): continue
        site, _, spec = [x.strip() for x in line.partition("|")]
        if site not in seen: seen.add(site); out.append((site, spec))
    return out

def ser(i): return {**i, "date": i["date"].isoformat()}
def de(i): return {**i, "date": dt.datetime.fromisoformat(i["date"])}

def assign_dates(items):
    seen, k = state["seen"], 0
    for it in items:
        if it.get("est") or not it["date"]:
            l = it["link"]
            if l in seen: it["date"] = dt.datetime.fromisoformat(seen[l])
            else:
                it["date"] = it["date"] or NOW - dt.timedelta(seconds=k); k += 1
                seen[l] = it["date"].isoformat()
    return items

def write_feed(path, title, link, desc, items, self_url):
    fg = FeedGenerator(); fg.id(self_url); fg.title(title)
    fg.link(href=self_url, rel="self"); fg.link(href=link, rel="alternate")
    fg.description(desc); fg.language("en"); fg.lastBuildDate(NOW)
    for it in reversed(items):
        fe = fg.add_entry(); fe.id(it["link"]); fe.guid(it["link"], permalink=True)
        fe.title(it["title"] or it["link"]); fe.link(href=it["link"])
        fe.description(it.get("summary") or it["title"])
        fe.pubDate(it["date"])
        if re.search(r"\.(mp3|m4a)(\?|$)", it["link"], re.I): fe.enclosure(it["link"], "0", "audio/mpeg")
    fg.rss_file(path, pretty=True)

def process_site(site, spec):
    mode, opts, feed_url = parse_spec(spec)
    items, how = get_items(site, mode, opts, feed_url)
    first = site not in state["init"]; fresh = []
    for it in items:
        if it.get("silent") and (first or it["link"] in state["seen"]):
            state["seen"].setdefault(it["link"], NOW.isoformat()); continue
        fresh.append(it)
    fresh = assign_dates(fresh)
    if items and first: state["init"].append(site)
    by = {i["link"]: i for i in (de(x) for x in state["archive"].get(site, []))}
    for it in fresh: by[it["link"]] = it
    cap = 400 if how == "blogroll" else 150
    merged = sorted(by.values(), key=lambda i: i["date"], reverse=True)[:cap]
    state["archive"][site] = [ser(i) for i in merged]
    return merged, how

def main():
    os.makedirs(FEEDS, exist_ok=True)
    master, outlines, report, newest = [], [], [], []
    for site, spec in read_sites():
        print("->", site)
        try: items, how = process_site(site, spec)
        except Exception as ex: items, how = [], f"ERROR {ex}"
        report.append((site, how, len(items)))
        newest.append(max((i["date"] for i in items), default=None))
        if not items: continue
        try: name = clean(soup_of(site).title.string)[:80]
        except Exception: name = norm_host(site)
        s = slug(site); url = f"{BASE_URL}/feeds/{s}.xml"
        write_feed(f"{FEEDS}/{s}.xml", name, site, f"Auto-generated feed for {site}", items, url)
        outlines.append((name, url, site))
        for i in items:
            if not_article(i["link"]): continue
            listed = norm_host(site); origin = i.get("source") or listed
            tag = origin if origin == listed else f"{origin} via {listed}"
            master.append(dict(i, title=f"[{tag}] {i['title']}",
                               summary=f"Listed on: {listed}. " + (i.get("summary") or i["title"])))
    seen, uniq = set(), []
    for i in sorted(master, key=lambda i: i["date"], reverse=True):
        if i["link"] not in seen: seen.add(i["link"]); uniq.append(i)
    write_feed(f"{OUT}/master.xml", "Master Aggregated Feed", BASE_URL, "All sources combined", uniq[:800], f"{BASE_URL}/master.xml")
    with open(f"{OUT}/feeds.opml", "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0"?><opml version="2.0"><head><title>Feeds</title></head><body>')
        for n, u, h in outlines:
            n = n.replace("&", "&amp;").replace('"', "&quot;")
            f.write(f'<outline type="rss" text="{n}" title="{n}" xmlUrl="{u}" htmlUrl="{h}"/>')
        f.write("</body></opml>")
    with open(f"{OUT}/index.html", "w") as f:
        f.write("<h1>Feeds</h1><p><a href='master.xml'>master.xml</a> | <a href='feeds.opml'>feeds.opml</a> | <a href='status.html'>status</a></p><ul>")
        f.writelines(f"<li><a href='{u}'>{n}</a></li>" for n, u, _ in outlines); f.write("</ul>")
    rows = []
    for (site, how, n), nw in zip(report, newest):
        try: age = (NOW - nw).total_seconds() / 3600 if nw else None
        except Exception: age = None
        ok = n > 0 and not how.startswith(("FAILED", "ERROR"))
        flag = "FAILED" if not ok else ("quiet 48h+" if age is not None and age > 48 else "OK")
        color = {"OK": "#d4f7d4", "FAILED": "#f9c9c9"}.get(flag, "#fff2c2")
        when = nw.strftime("%Y-%m-%d %H:%M UTC") if nw else "-"
        rows.append(f"<tr style='background:{color}'><td>{flag}</td><td><a href='{site}'>{norm_host(site)}</a></td>"
                    f"<td>{how[:40]}</td><td>{n}</td><td>{when}</td></tr>")
    with open(f"{OUT}/status.html", "w", encoding="utf-8") as f:
        f.write("<meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<h1>Feed status</h1><p>Built {NOW:%Y-%m-%d %H:%M} UTC. 'Newest item' is the last time something new appeared from that site.</p>"
                "<table border=1 cellpadding=5 style='border-collapse:collapse'><tr><th>Status</th><th>Site</th><th>Mode</th><th>Items</th><th>Newest item</th></tr>"
                + "".join(rows) + "</table>")
    json.dump(state, open(STATE_F, "w"))
    print("\nSUMMARY"); [print(f"{n:>4} items  {h[:40]:40} {s}") for s, h, n in report]

def inspect(url, spec=""):
    mode, opts, fu = parse_spec(spec)
    items, how = get_items(url, mode, opts, fu)
    print(f"mode used: {how}, {len(items)} items")
    for i in items[:25]:
        print(f"- {i['date'] or '(no date)'} | {i['source']} | {i['title'][:80]}\n    {i['link']}")

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--inspect": inspect(sys.argv[2], " ".join(sys.argv[3:]))
    else: main()
