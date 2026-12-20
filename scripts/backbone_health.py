#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""疫见全球 · 骨干源健康台账(2026-12-19 引入, 闭环 known-issues M54) —— 连续失败必须可见。

为什么要有一份台账: ePing(WTO API) 与 EUR-Lex(CELLAR) 在 run_scan.sh 里是
fail-open 的"骨干增强" —— 未配 key / 拉取失败都不阻塞主取数, 只打一行 WARN 就
返回。于是**结构性断流**与**单日抖动**在账面上完全等价: M53 那种每轮必挂的故障
(stdin 传 bytes)在生产连跑 7 天没人发现, 日报照出、闸门全绿, 只是欧盟面的记录
断了。国别源同理: au-agriculture 连续 51 天探活即死(2026-10-30 ~ 12-19), 死因
每天都写在 fetch-status.json 里, 却没有任何一处把它端到人眼前。

做什么(全部只读, 除 --record 写当天的一个小状态文件):
  · --record  取数段收尾时登记本轮两个骨干的成败(写 data/raw/<日期>/backbone-status.json);
  · --check   跑批终检时打印台账: 两个骨干近 N 天逐日状态与**连续失败天数**,
              任一骨干连续失败 ≥ 阈值(默认 2) → 退出码 1(run_scan 计入产物校验
              MISSING —— 报告照常出, 但这一轮明确标红, 不再静默);
              同时打印国别源里连续 ≥ N 天死亡的清单, 只提示不判失败。

用法:
  python scripts/backbone_health.py --record --date 2026-12-19 --source eping --rc 0
  python scripts/backbone_health.py --record --date 2026-12-19 --source eping --rc skipped
  python scripts/backbone_health.py --check  --date 2026-12-19 [--streak 2] [--days 14]
退出码: 0 = 正常 / 1 = 存在连续失败达阈值的骨干源 / 2 = 参数或环境错误。
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from normalize import biz_today, biz_now  # 业务时区口径一致

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("EPIDEMIC_DATA_DIR") or os.path.join(REPO, "data")

SOURCES = ("eping", "eurlex")
SOURCE_NAMES = {"eping": "ePing(WTO API)", "eurlex": "EUR-Lex(CELLAR)"}
STATUS_FILE = "backbone-status.json"
# 连续失败多少轮算断流。2 = "昨天挂了、今天还挂" —— 单日抖动不报, 连续两轮必报。
DEFAULT_ALERT_STREAK = int(os.environ.get("BACKBONE_ALERT_STREAK", "2") or 2)
# 国别源连续多少天死亡算"长期死源"(只提示)。取 14: 偶发超时不会攒到两周。
DEFAULT_DEAD_DAYS = int(os.environ.get("BACKBONE_DEAD_DAYS", "14") or 14)

_SYMBOL = {"ok": "○", "fail": "×", "skipped": "-"}


def _raw_dir(data_dir=None):
    return os.path.join(data_dir or DATA_DIR, "raw")


def _status_path(data_dir, date_str):
    return os.path.join(_raw_dir(data_dir), date_str, STATUS_FILE)


def _jload(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def record(date_str, source, rc, data_dir=None):
    """登记某骨干在本轮的成败。rc: 0=成功 / 非 0 整数=失败 / skipped=未配置没跑。

    返回写入的状态项。同一日期多次登记按骨干各自覆盖(一天跑两轮, 以最后一轮为准)。
    """
    if source not in SOURCES:
        raise ValueError("未知骨干源: %s(可选 %s)" % (source, "/".join(SOURCES)))
    text = str(rc).strip().lower()
    if text in ("skipped", "skip", "none"):
        status, code = "skipped", None
    else:
        code = int(text)
        status = "ok" if code == 0 else "fail"
    path = _status_path(data_dir, date_str)
    data = _jload(path) or {"date": date_str}
    if not isinstance(data, dict):
        data = {"date": date_str}
    data["date"] = date_str
    data[source] = {"status": status, "rc": code, "recorded_at": biz_now()}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return data[source]


def status_of(data_dir, date_str, source):
    """某骨干某天的状态项(没有记录 → None)。"""
    data = _jload(_status_path(data_dir, date_str))
    if not isinstance(data, dict):
        return None
    return data.get(source)


def fail_streak(data_dir, date_str, source, days=30):
    """连续失败天数(从 date_str 往回数)。

    当天没有记录(取数段被跳过 / 还没跑到)不中断计数 —— 看的是"有记录的日子";
    更早的日子没有记录 → 中断(更早的状态不可知, 不外推)。
    """
    try:
        base = datetime.date.fromisoformat(date_str)
    except ValueError:
        return 0
    n = 0
    for back in range(0, max(days, 1)):
        st = status_of(data_dir, (base - datetime.timedelta(days=back)).isoformat(), source)
        if st is None:
            if back == 0:
                continue
            break
        if st.get("status") == "fail":
            n += 1
        else:
            break
    return n


def _day_line(data_dir, date_str, source, days):
    try:
        base = datetime.date.fromisoformat(date_str)
    except ValueError:
        return ""
    out = []
    for back in reversed(range(0, max(days, 1))):
        st = status_of(data_dir, (base - datetime.timedelta(days=back)).isoformat(), source)
        out.append(_SYMBOL.get((st or {}).get("status"), "·"))
    return "".join(out)


def _is_dead(day_status, sid):
    for det in day_status.get("sources_dead_detail") or []:
        if det.get("source_id") == sid:
            return det
    for ps in day_status.get("per_source") or []:
        if ps.get("source_id") == sid and ps.get("status") == "error":
            return {"source_id": sid, "cause": "抓取失败", "probe_code": ps.get("http")}
    return None


def dead_streaks(data_dir, date_str, days=DEFAULT_DEAD_DAYS):
    """国别源里当前仍死着的源及其连续死亡天数。

    返回 [(sid, 连死天数, 死因分类, 码, note)], 按连死天数降序。逐日往回数,
    遇到第一个"活着"的日子中断; 没有状态文件的日子跳过(不计也不中断)。
    """
    try:
        base = datetime.date.fromisoformat(date_str)
    except ValueError:
        return []
    per_day = []
    for back in range(0, max(days, 1)):
        d = (base - datetime.timedelta(days=back)).isoformat()
        s = _jload(os.path.join(_raw_dir(data_dir), d, "fetch-status.json"))
        if isinstance(s, dict):
            per_day.append(s)
    if not per_day:
        return []
    sids = []
    for s in per_day:
        for det in s.get("sources_dead_detail") or []:
            if det.get("source_id") not in sids:
                sids.append(det.get("source_id"))
        for ps in s.get("per_source") or []:
            if ps.get("status") == "error" and ps.get("source_id") not in sids:
                sids.append(ps.get("source_id"))
    out = []
    for sid in sids:
        if not sid:
            continue
        n, last = 0, None
        for s in per_day:
            det = _is_dead(s, sid)
            if det is None:
                break
            n += 1
            last = det
        if n:
            out.append((sid, n, (last or {}).get("cause") or "?",
                        (last or {}).get("probe_code"), (last or {}).get("probe_note") or ""))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


def check(date_str, streak=None, days=DEFAULT_DEAD_DAYS, data_dir=None, out=print):
    """打印台账; 返回 True=没有骨干源连续失败达阈值。"""
    threshold = DEFAULT_ALERT_STREAK if streak is None else streak
    healthy = True
    out("[骨干源台账] %s(近 %d 天: ○ 成功 × 失败 − 未跑 · 无记录)" % (date_str, days))
    for src in SOURCES:
        n = fail_streak(data_dir, date_str, src, days=max(days, 30))
        flag = ""
        if n >= threshold:
            healthy = False
            flag = "  ← 连续失败 %d 轮, 已达断流阈值(%d)" % (n, threshold)
        out("  %-18s %s  连续失败 %d%s" % (SOURCE_NAMES[src], _day_line(data_dir, date_str, src, days), n, flag))
    dead = dead_streaks(data_dir, date_str, days=days)
    if not dead:
        out("  国别源: 近 %d 天没有连续死亡的源" % days)
    else:
        out("  国别源当前死亡 %d 个(连死天数 · 死因 · 最后状态):" % len(dead))
        for sid, n, cause, code, note in dead[:16]:
            mark = "  ⚠ 长期死源(≥%d 天)" % days if n >= days else ""
            out("    %-20s 连死 %2d 天 · %-12s · %s %s%s" % (
                sid, n, cause, code if code not in (None, "") else "连接失败", note[:24], mark))
        if len(dead) > 16:
            out("    …另有 %d 个" % (len(dead) - 16))
    return healthy


def main():
    ap = argparse.ArgumentParser(description="骨干源健康台账(ePing / EUR-Lex 连续失败可见)")
    sub = ap.add_mutually_exclusive_group(required=True)
    sub.add_argument("--record", action="store_true", help="登记本轮骨干成败")
    sub.add_argument("--check", action="store_true", help="打印台账; 骨干连续失败达阈值 → 退出码 1")
    ap.add_argument("--date", default=None, help="业务日期 YYYY-MM-DD(默认东八区今天)")
    ap.add_argument("--source", default=None, help="--record 用: eping | eurlex")
    ap.add_argument("--rc", default=None, help="--record 用: 0 / 非 0 整数 / skipped")
    ap.add_argument("--streak", type=int, default=None,
                    help="断流阈值(默认 %d)" % DEFAULT_ALERT_STREAK)
    ap.add_argument("--days", type=int, default=DEFAULT_DEAD_DAYS, help="回看天数(默认 %d)" % DEFAULT_DEAD_DAYS)
    ap.add_argument("--data-dir", default=None, help="数据目录(缺省=$EPIDEMIC_DATA_DIR 或仓库 data/)")
    args = ap.parse_args()
    date_str = args.date or biz_today()
    try:
        if args.record:
            if args.source is None or args.rc is None:
                ap.error("--record 需要 --source 与 --rc")
            item = record(date_str, args.source, args.rc, data_dir=args.data_dir)
            print("[OK] 已登记 %s · %s: %s%s" % (
                date_str, SOURCE_NAMES.get(args.source, args.source), item["status"],
                "" if item["status"] == "skipped" else "(rc=%s)" % item["rc"]))
            return 0
        return 0 if check(date_str, streak=args.streak, days=args.days, data_dir=args.data_dir) else 1
    except (OSError, ValueError) as exc:
        print("[错误] 骨干源台账失败: %s" % exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
