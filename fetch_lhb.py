#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""龙虎榜云端抓取（GitHub Actions 定时运行，纯标准库，无任何本机依赖）。

数据源：东方财富 datacenter 公开接口（收盘后发布）
    RPT_DAILYBILLBOARD_DETAILS        当日上榜个股
    RPT_ORGANIZATION_TRADE_DETAILS    机构专用席位统计
    RPT_BILLBOARD_DAILYDETAILSBUY/SELL 买卖席位明细

产出（写入 docs/data/，供 GitHub Pages 静态查询页读取）：
    d{YYYY-MM-DD}.json   当日完整数据（stocks / inst / seats / multi）
    index.json           所有已有日期的索引与汇总（KPI）
    hist.json            个股上榜历史（code -> [[date, name, chg, net], ...]）

用法:
    python fetch_lhb.py                   # 默认取北京时间今天
    python fetch_lhb.py --date 2027-01-04
    python fetch_lhb.py --date 2027-01-04 --wait 480   # 无数据时最多轮询等待秒数
退出码: 0 成功或当日无数据(NO_DATA)；9 连不上东财(NET_FAIL)
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

BASE = os.environ.get("LHB_BASE_OVERRIDE") or "https://datacenter-web.eastmoney.com/api/data/v1/get"
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "docs", "data")
os.makedirs(OUT, exist_ok=True)

R_STOCK = "RPT_DAILYBILLBOARD_DETAILS"
R_INST = "RPT_ORGANIZATION_TRADE_DETAILS"
R_BUY = "RPT_BILLBOARD_DAILYDETAILSBUY"
R_SELL = "RPT_BILLBOARD_DAILYDETAILSSELL"
NOT_SEATS = {"其他自然人", "中小投资者", "自然人", "机构", "沪股通", "深股通"}
BJ = dt.timezone(dt.timedelta(hours=8))


class NetError(RuntimeError):
    pass


def fetch(report, date, page_size=500):
    rows, page = [], 1
    while True:
        params = {
            "reportName": report, "columns": "ALL", "pageNumber": page,
            "pageSize": page_size, "filter": "(TRADE_DATE='%s')" % date,
            "sortColumns": "", "sortTypes": "",
        }
        url = BASE + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        last, d = None, None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    d = json.loads(r.read().decode("utf-8"))
                if not isinstance(d, dict) or ("result" not in d and "success" not in d):
                    raise ValueError("unexpected response: %s" % str(d)[:120])
                last = None
                break
            except Exception as e:  # noqa
                last = e
                time.sleep(2 + attempt)
        if last is not None:
            raise NetError("fetch %s failed: %s: %s" % (report, type(last).__name__, last))
        res = d.get("result")
        if not res:
            break
        rows.extend(res.get("data") or [])
        if page >= int(res.get("pages") or 1):
            break
        page += 1
    return rows


def fnum(v):
    try:
        return float(v)
    except Exception:
        return 0.0


def is_special(seat):
    return seat.endswith("专用") or seat in ("机构专用",)


def build_day(date, stocks, inst, buys, sells):
    # 个股：同股多原因 → 保留净买额最大的一条，原因合并
    per, reasons = {}, {}
    for r in stocks:
        code = r["SECURITY_CODE"]
        cur = per.get(code)
        if cur is None or fnum(r.get("BILLBOARD_NET_AMT")) > fnum(cur.get("BILLBOARD_NET_AMT")):
            per[code] = r
    for r in stocks:
        reasons.setdefault(r["SECURITY_CODE"], set()).add(r.get("EXPLANATION") or "")

    stock_rows = []
    for code, r in per.items():
        net = fnum(r.get("BILLBOARD_NET_AMT"))
        amt = fnum(r.get("ACCUM_AMOUNT"))
        stock_rows.append({
            "code": code, "name": r.get("SECURITY_NAME_ABBR", ""),
            "close": round(fnum(r.get("CLOSE_PRICE")), 2), "chg": round(fnum(r.get("CHANGE_RATE")), 2),
            "turnover": round(fnum(r.get("TURNOVERRATE")), 2), "net": round(net, 0),
            "buy": round(fnum(r.get("BILLBOARD_BUY_AMT")), 0), "sell": round(fnum(r.get("BILLBOARD_SELL_AMT")), 0),
            "amount": round(amt, 0), "ratio": round(net / amt * 100, 2) if amt else 0.0,
            "reasons": " | ".join(sorted(x for x in reasons[code] if x)),
            "inst_net": 0.0, "has_inst": False,
        })
    stock_rows.sort(key=lambda x: -x["net"])

    # 机构专用席位
    inst_dedupe = {}
    for r in inst:
        code = r.get("SECURITY_CODE", "")
        size = fnum(r.get("BUY_AMT")) + fnum(r.get("SELL_AMT"))
        cur = inst_dedupe.get(code)
        if cur is None or size > (fnum(cur.get("BUY_AMT")) + fnum(cur.get("SELL_AMT"))):
            inst_dedupe[code] = r
    inst_rows = []
    for code, r in inst_dedupe.items():
        amt = fnum(r.get("ACCUM_AMOUNT"))
        inst_rows.append({
            "code": code, "name": r.get("SECURITY_NAME_ABBR", ""),
            "close": round(fnum(r.get("CLOSE_PRICE")), 2), "chg": round(fnum(r.get("CHANGE_RATE")), 2),
            "net": round(fnum(r.get("NET_BUY_AMT")), 0),
            "buy": round(fnum(r.get("BUY_AMT")), 0), "sell": round(fnum(r.get("SELL_AMT")), 0),
            "ratio": round(fnum(r.get("NET_BUY_AMT")) / amt * 100, 2) if amt else 0.0,
        })
    inst_rows.sort(key=lambda x: -x["net"])

    imap = {i["code"]: i for i in inst_rows}
    for s in stock_rows:
        if s["code"] in imap:
            s["inst_net"] = imap[s["code"]]["net"]
            s["has_inst"] = True

    # 席位（同股同席同方向去重取最大，剔除投资者分类行）
    seat_map = {}
    for side, rows, col in (("买", buys, "BUY"), ("卖", sells, "SELL")):
        for r in rows:
            code = r.get("SECURITY_CODE", "")
            seat = (r.get("OPERATEDEPT_NAME") or "").strip()
            if code not in per or not seat or seat in NOT_SEATS:
                continue
            v = fnum(r.get(col))
            key = (code, seat, side)
            if key not in seat_map or v > seat_map[key][0]:
                seat_map[key] = (v, {
                    "code": code, "name": per[code].get("SECURITY_NAME_ABBR", ""),
                    "seat": seat, "side": side,
                    "buy": round(fnum(r.get("BUY")), 0), "sell": round(fnum(r.get("SELL")), 0),
                    "net": round(fnum(r.get("NET")), 0),
                })
    seat_rows = sorted((v[1] for v in seat_map.values()),
                       key=lambda x: (x["code"], x["side"] != "买", -x["buy"]))

    # 买一集中度 = 第一大买入席位 ÷ 买榜席位合计
    bb = {}
    for s in seat_rows:
        if s["side"] == "买":
            bb.setdefault(s["code"], []).append(s["buy"])
    for s in stock_rows:
        b = bb.get(s["code"], [])
        tot = sum(b)
        s["conc"] = round(max(b) / tot * 100, 1) if tot else 0.0

    # 同席多股：买侧 ≥3000 万且 ≥2 只（不含专用席位）
    sm = {}
    for s in seat_rows:
        if s["side"] == "买" and s["buy"] >= 3e7 and not is_special(s["seat"]):
            sm.setdefault(s["seat"], {})[s["code"]] = {"code": s["code"], "name": s["name"], "buy": s["buy"]}
    multi = [{"seat": k, "stocks": list(v.values()), "total": sum(x["buy"] for x in v.values())}
             for k, v in sm.items() if len(v) >= 2]
    multi.sort(key=lambda x: -x["total"])

    return {"date": date, "stocks": stock_rows, "inst": inst_rows, "seats": seat_rows, "multi": multi}


def load_json(name, default):
    p = os.path.join(OUT, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_json(name, obj, indent=None):
    p = os.path.join(OUT, name)
    with open(p, "w", encoding="utf-8") as f:
        if indent is None:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=indent)


def save_day(day):
    date = day["date"]
    save_json("d%s.json" % date, day)
    # index.json
    idx = [x for x in load_json("index.json", []) if x.get("d") != date]
    st, ins = day["stocks"], day["inst"]
    idx.append({
        "d": date, "n": len(st),
        "nb": sum(1 for s in st if s["net"] > 0),
        "ns": sum(1 for s in st if s["net"] <= 0),
        "net": round(sum(s["net"] for s in st), 0),
        "in": sum(1 for s in st if s.get("has_inst")),
        "inet": round(sum(i["net"] for i in ins), 0),
    })
    idx.sort(key=lambda x: x["d"])
    save_json("index.json", idx)
    # hist.json
    hist = load_json("hist.json", {})
    for k in list(hist.keys()):
        hist[k] = [row for row in hist[k] if row[0] != date]
        if not hist[k]:
            del hist[k]
    for s in st:
        hist.setdefault(s["code"], []).append([date, s["name"], s["chg"], s["net"]])
    for k in hist:
        hist[k].sort(key=lambda r: r[0])
    save_json("hist.json", hist)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--wait", type=int, default=0)
    a = ap.parse_args()
    explicit = bool(a.date.strip())
    if explicit:
        date = a.date.strip()
    else:
        today = dt.datetime.now(BJ).date()
        # 周末默认补上一个交易日（周五）：周六 09:00 兜底触发时抓周五的数据
        date = (today - dt.timedelta(days=today.weekday() - 4)).isoformat() if today.weekday() >= 5 else today.isoformat()

    try:
        stocks = fetch(R_STOCK, date)
        if not stocks and a.wait > 0:
            deadline = time.time() + a.wait
            while time.time() < deadline:
                time.sleep(30)
                stocks = fetch(R_STOCK, date)
                if stocks:
                    break
    except NetError as e:
        print("[NET_FAIL] %s 龙虎榜下载失败：%s" % (date, e))
        print("【网络提示】连不上东方财富数据接口 datacenter-web.eastmoney.com：请稍后重试或在 GitHub 页面重新 Run workflow。该提示只代表网络不通，不代表当天没有龙虎榜数据。")
        return 9
    if not stocks:
        print("[NO_DATA] %s 无龙虎榜数据：非交易日，或数据尚未发布（通常 18:00 后）。" % date)
        return 0
    try:
        inst = fetch(R_INST, date)
        buys = fetch(R_BUY, date)
        sells = fetch(R_SELL, date)
    except NetError as e:
        print("[NET_FAIL] %s 龙虎榜明细下载失败：%s" % (date, e))
        return 9

    day = build_day(date, stocks, inst, buys, sells)
    save_day(day)
    st = day["stocks"]
    nb = sum(1 for s in st if s["net"] > 0)
    tot = sum(s["net"] for s in st)
    inet = sum(i["net"] for i in day["inst"])
    print("[OK] %s 上榜 %d 只（净买 %d / 净卖 %d）| 上榜净额 %+.2f 亿 | 含机构 %d 只，机构合计 %+.2f 亿 | 席位 %d 条"
          % (date, len(st), nb, len(st) - nb, tot / 1e8, len(day["inst"]), inet / 1e8, len(day["seats"])))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa
        print("[ERROR] %s: %s" % (type(exc).__name__, exc))
        sys.exit(1)
