#!/usr/bin/env python3
"""Refreshes the public data files. `refresh.py prices|drugs|world`.

A source that cannot be read leaves its old values in place and the script
exits 1, so the failed workflow run emails the repo owner.
"""
import datetime
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request

IPT = "https://www.iptgroup.com.lb/ipt/en/our-stations/fuel-prices"
# WordPress search of two news sites that reprint the ministry statement in full.
NEWS = ["https://www.imlebanon.org/wp-json/wp/v2/posts", "https://alhadeel.net/wp-json/wp/v2/posts"]
MOPH = ("https://www.moph.gov.lb/view/20121/" + urllib.parse.quote("الدليل-الوطني-للأدوية-المسجّلة-في-لبنان")
        + "-20000?page=")
WORLD = [("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"),
         ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml")]
MONTHS = ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران",
          "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"]


def get(url):
    req = urllib.request.Request(url, headers={"user-agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def text(markup):
    plain = html.unescape(re.sub(r"<[^>]+>", " ", markup)).replace("\u0640", "")  # tatweel
    return re.sub(r"\s+", " ", plain).strip()


def parse_fuel(page):
    t = text(page)

    def price(label):
        m = re.search(label + r" ([0-9][0-9,]*) L\.L", t)
        return int(m[1].replace(",", "")) if m else None

    date = re.search(r"Weekly Fuel Prices (\d\d / \d\d / \d{4})", t)
    fuel = {"95": price("UNL 95"), "98": price("UNL 98"), "diesel": price("Diesel"), "gas": price(r"Gas \(LPG\)")}
    if not date or None in fuel.values():
        raise ValueError("IPT page changed")
    return {**fuel, "date": date[1].replace(" ", ""), "source": "IPT"}


def parse_generator(title, body, published):
    """The ministry's monthly statement, or None if this post is something else."""
    t = text(body)
    title = text(title)
    month = next((i + 1 for i, name in enumerate(MONTHS) if name in title), None)
    rates = list(dict.fromkeys(re.findall(r"(\d{2}[.,]\d{3}) ?ل\.ل\.? عن كل كيلو?واط", t)))
    five = re.search(r"5 أمبير ?: ?(\d{3}[.,]\d{3})", t)
    ten = re.search(r"10 أمبير ?: ?(\d{3}[.,]\d{3})", t)
    per = re.search(r"(\d{3}[.,]\d{3}) ?ل\.ل\.? على الشطر الثابت", t)
    if "تسعيرة المولدات" not in title or not (month and len(rates) == 2 and five and ten and per):
        return None
    n = lambda s: int(s.replace(".", "").replace(",", ""))
    if n(ten[1]) - n(five[1]) != n(per[1]):
        return None
    year, published_month = int(published[:4]), int(published[5:7])
    if month == 12 and published_month == 1:
        year -= 1
    low, high = sorted(map(n, rates))
    return {"month": "%d-%02d" % (year, month), "kwh": low, "kwh_high": high, "fixed5": n(five[1]),
            "per5": n(per[1]), "source": "Ministry of Energy and Water, " + published[:10]}


def fetch_generator():
    query = urllib.parse.urlencode({"search": "تسعيرة المولدات الخاصة", "per_page": 10, "orderby": "date"})
    found = []
    for site in NEWS:
        try:
            for post in json.loads(get(site + "?" + query)):
                g = parse_generator(post["title"]["rendered"], post["content"]["rendered"], post["date"])
                if g:
                    found.append(g)
        except Exception as e:
            print(site, e, file=sys.stderr)
    if not found:
        raise ValueError("no generator tariff statement found")
    return max(found, key=lambda g: g["month"])


def parse_drugs(page):
    drugs = []
    for row in re.findall(r"<tr[\s\S]*?</tr>", page):
        c = [text(x) for x in re.findall(r"<td[\s\S]*?</td>", row)]
        if len(c) != 7:
            continue
        price = re.sub(r"\D", "", c[6])
        drugs.append({"name": c[1], "bg": c[2], "ingredients": c[3].rstrip(" -"), "dose": c[4],
                      "form": c[5], "price": int(price) if price else None})
    return drugs


def fetch_drugs():
    drugs = []
    last = max(int(p) for p in re.findall(r"\?page=(\d+)", get(MOPH + "1")))
    for page in range(1, last + 1):
        rows = parse_drugs(get(MOPH + str(page)))
        if not rows:
            raise ValueError("drug page %d has no rows" % page)
        drugs += rows
        time.sleep(1)
    if len(drugs) < 1000:
        raise ValueError("only %d drugs, table changed" % len(drugs))
    return drugs


def fetch_world():
    items = []
    for source, url in WORLD:
        try:
            for item in re.findall(r"<item>([\s\S]*?)</item>", get(url))[:10]:
                tag = lambda n: text(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(
                    r"<%s[^>]*>([\s\S]*?)</%s>" % (n, n), item) or [0, ""])[1]))
                items.append({"title": tag("title"), "link": tag("link"), "published": tag("pubDate"),
                              "source": source})
        except Exception as e:
            print(source, e, file=sys.stderr)
    if not items:
        raise ValueError("no world feed answered")
    return items


def save(name, data):
    with open(name, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


def main(what):
    today = datetime.date.today().isoformat()
    if what == "world":
        save("world.json", {"updated": today, "items": fetch_world()})
    elif what == "drugs":
        save("drugs.json", {"updated": today, "source": "https://www.moph.gov.lb/en/Drugs/index/3/4848",
                            "drugs": fetch_drugs()})
    elif what == "prices":
        with open("prices.json", encoding="utf-8") as f:
            data = json.load(f)
        failed = []
        for key, fetch in (("fuel", lambda: parse_fuel(get(IPT))), ("generator", fetch_generator)):
            try:
                data[key] = fetch()
            except Exception as e:
                failed.append("%s: %s" % (key, e))
        data["updated"] = today
        save("prices.json", data)
        if failed:
            sys.exit("; ".join(failed))
    else:
        sys.exit("usage: refresh.py prices|drugs|world")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
