"""cache/ のHTMLを解析して data/races.json と data/horses.json を作る。"""
import glob
import html as H
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
OUT = os.path.join(HERE, "data")
os.makedirs(OUT, exist_ok=True)

VENUES = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"]
tag = re.compile(r"<[^>]+>")


def txt(s):
    return re.sub(r"\s+", " ", H.unescape(tag.sub(" ", s or ""))).strip()


def secs(t):
    m = re.match(r"(?:(\d+):)?(\d+)\.(\d)", t or "")
    if not m:
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2)) + int(m.group(3)) / 10


def class_level(name, grade_alt=""):
    g = H.unescape(grade_alt)
    if "GⅠ" in g or "JpnⅠ" in g:
        return 7
    if "GⅡ" in g or "JpnⅡ" in g:
        return 6
    if "GⅢ" in g or "JpnⅢ" in g:
        return 5
    if "新馬" in name or "未勝利" in name:
        return 0
    for k, v in (("1勝", 1), ("2勝", 2), ("3勝", 3), ("500万", 1), ("1000万", 2), ("1600万", 3)):
        if k in name:
            return v
    return 4  # オープン特別・リステッド・地方交流など


def parse_race(path):
    s = open(path, encoding="utf-8").read()
    m = re.search(r"pw01sde10(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})/", s[s.find("race-num"):] if "race-num" in s else s)
    cur = re.search(r'<li class="current">\s*<a href="/JRADB/accessS\.html\?CNAME=(pw01sde10\d{20}/[0-9A-F]{2})', s)
    if not cur:
        return None
    cname = cur.group(1)
    rid = cname[9:21]  # 場(2)年(4)回(2)日(2)R(2)
    date = cname[21:29]
    head = s[s.find('class="race_header"'):s.find("<tbody")]
    dtxt = txt(re.search(r'<div class="cell date">(.*?)</div>', head, re.S).group(1))
    venue = next((v for v in VENUES if v in dtxt), "")
    weather = txt((re.search(r'<li class="weather">.*?<span class="txt">(.*?)</span>', head, re.S) or [None, ""])[1])
    sg = re.findall(r'<li class="(turf|durt|dirt)"><span class="inner"><span class="cap">(.*?)</span><span class="txt">(.*?)</span>', head)
    course = re.search(r'<div class="cell course">(.*?)</div>', head, re.S)
    ctext = txt(course.group(1)) if course else ""
    dist = int(re.sub(r"[^\d]", "", ctext.split("メートル")[0]) or 0)
    detail = re.search(r"（(.*?)）", ctext)
    detail = detail.group(1) if detail else ""
    if "障害" in ctext or "障" in detail:
        return None
    surface = "芝" if detail.startswith("芝") else "ダート"
    going = ""
    for _, cap, val in sg:
        if (cap == "芝") == (surface == "芝"):
            going = txt(val)
    if not going and sg:
        going = txt(sg[0][2])
    cls_txt = txt((re.search(r'<div class="cell class">(.*?)</div>', head, re.S) or [None, ""])[1])
    name = txt((re.search(r'<span class="race_name">(.*?)</span>\s*</span>', head, re.S) or [None, ""])[1]) or cls_txt
    galt = (re.search(r'class="grade_icon lg"><img[^>]*alt="([^"]*)"', head) or [None, ""])[1]
    lvl = class_level(cls_txt + name, galt)
    odds_c = (re.search(r"pw151ou10\d{20}Z/[0-9A-F]{2}", s) or [None])[0]

    body = s[s.find("<tbody"):s.find("</tbody>")]
    runners = []
    for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        def cell(c):
            mm = re.search(r'<td class="%s"[^>]*>(.*?)</td>' % c, row, re.S)
            return mm.group(1) if mm else ""
        hc = re.search(r"CNAME=(pw01dud\d+/[0-9A-F]{2})\">(.*?)</a>", row)
        if not hc:
            continue
        sa = txt(cell("age"))
        hw = txt(cell("h_weight"))
        mw = re.match(r"(\d+)\s*\(([+-]?\d+)\)", hw)
        corners = [int(x) for x in re.findall(r"<li[^>]*>(\d+)</li>", cell("corner"))]
        place = txt(cell("place"))
        runners.append({
            "hid": hc.group(1).split("/")[0][9:], "hc": hc.group(1), "name": txt(hc.group(2)),
            "place": int(place) if place.isdigit() else None, "status": place if not place.isdigit() else "",
            "waku": int((re.search(r"枠(\d)", cell("waku")) or [0, 0])[1]), "no": int(txt(cell("num")) or 0),
            "sex": sa[:1], "age": int(re.sub(r"\D", "", sa) or 0), "kin": float(txt(cell("weight")) or 0),
            "jockey": txt(cell("jockey")), "trainer": txt(cell("trainer")),
            "time": secs(txt(cell("time"))), "corners": corners,
            "agari": float(txt(cell("f_time"))) if re.match(r"^\d+\.\d$", txt(cell("f_time"))) else None,
            "bw": int(mw.group(1)) if mw else None, "bwd": int(mw.group(2)) if mw else None,
            "pop": int(txt(cell("pop"))) if txt(cell("pop")).isdigit() else None,
        })
    pay = {}
    ra = s[s.find('class="refund_area'):]
    for dt, dd in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", ra, re.S):
        lines = re.findall(r'<div class="num">(.*?)</div>\s*<div class="yen">([\d,]+)', dd, re.S)
        pay[txt(dt)] = [[txt(a), int(b.replace(",", ""))] for a, b in lines]
    return {"rid": rid, "cname": cname, "date": date, "venue": venue, "weather": weather, "surface": surface,
            "going": going, "dist": dist, "dir": detail, "name": name, "cls": cls_txt, "lvl": lvl,
            "odds_c": odds_c, "runners": runners, "pay": pay}


def parse_odds(path):
    s = open(path, encoding="utf-8").read()
    out = {}
    for row in re.findall(r"<tr>(.*?)</tr>", s, re.S):
        n = re.search(r'<td class="num">(\d+)</td>', row)
        o = re.search(r'<td class="odds_tan">(.*?)</td>', row, re.S)
        if n and o:
            v = txt(o.group(1))
            out[int(n.group(1))] = float(v) if re.match(r"^\d+(\.\d+)?$", v) else None
    return out


def parse_fuku(path):
    """複勝オッズ（下限, 上限）。"""
    s = open(path, encoding="utf-8").read()
    out = {}
    for row in re.findall(r"<tr>(.*?)</tr>", s, re.S):
        n = re.search(r'<td class="num">(\d+)</td>', row)
        m = re.search(r'<span class="min">([\d.]+)</span>.*?<span class="max">([\d.]+)</span>', row, re.S)
        if n and m:
            out[int(n.group(1))] = (float(m.group(1)), float(m.group(2)))
    return out


def parse_horse(path):
    s = open(path, encoding="utf-8").read()
    prof = {}
    for dt, dd in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", s[s.find('class="profile'):s.find('id="race_unit"')], re.S):
        prof[txt(dt)] = txt(dd).replace("産駒", "").strip()
    unit = s[s.find('id="race_unit"'):]
    body = unit[unit.find("<tbody"):unit.find("</tbody>")]
    hist = []
    for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(tds) < 13:
            continue
        d = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", txt(tds[0]))
        if not d:
            continue
        rc = re.search(r"CNAME=pw01sde10(\d{12})", tds[2])
        galt = (re.search(r'alt="([^"]*)"', tds[2]) or [None, ""])[1]
        dist_t = txt(tds[3])
        dm = re.match(r"(芝|ダ|障)\D*(\d+)", dist_t)
        pl = txt(tds[7])
        hist.append({
            "date": f"{d.group(1)}{int(d.group(2)):02d}{int(d.group(3)):02d}", "venue": txt(tds[1]),
            "rid": rc.group(1) if rc else None, "race": txt(tds[2]), "lvl": class_level(txt(tds[2]), galt),
            "surface": {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(dm.group(1)) if dm else "",
            "dist": int(dm.group(2)) if dm else 0, "going": txt(tds[4]),
            "heads": int(txt(tds[5])) if txt(tds[5]).isdigit() else None,
            "pop": int(txt(tds[6])) if txt(tds[6]).isdigit() else None,
            "place": int(pl) if pl.isdigit() else None, "status": "" if pl.isdigit() else pl,
            "jockey": txt(tds[8]), "time": secs(txt(tds[11])),
        })
    return {"sire": prof.get("父", ""), "damsire": prof.get("母の父", ""), "trainer": re.sub(r"（.*?）", "", prof.get("調教師名", "")).strip(),
            "sex": prof.get("性別", ""), "hist": hist}


def main():
    races = {}
    for p in glob.glob(os.path.join(CACHE, "race", "*.html")):
        r = parse_race(p)
        if r and r["runners"]:
            races[r["rid"]] = r
    odds_files = {os.path.basename(p): p for p in glob.glob(os.path.join(CACHE, "odds", "*.html"))}
    n_odds = 0
    for r in races.values():
        if not r["odds_c"]:
            continue
        safe = re.sub(r"[^0-9A-Za-z]", "_", r["odds_c"])
        hit = [p for k, p in odds_files.items() if k.startswith(safe + "_")]
        if hit:
            od = parse_odds(hit[0])
            for x in r["runners"]:
                x["odds"] = od.get(x["no"])
            n_odds += 1
    horses = {}
    for p in glob.glob(os.path.join(CACHE, "horse", "*.html")):
        hid = re.search(r"pw01dud\d{2}(\d{10})_", os.path.basename(p))
        if hid:
            horses[hid.group(1)] = parse_horse(p)
    json.dump(races, open(os.path.join(OUT, "races.json"), "w"), ensure_ascii=False)
    json.dump(horses, open(os.path.join(OUT, "horses.json"), "w"), ensure_ascii=False)
    print("races", len(races), "with odds", n_odds, "horses", len(horses))


if __name__ == "__main__":
    main()
