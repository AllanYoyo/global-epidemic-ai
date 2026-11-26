#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建面板地图用的国家/中国边界底图(GeoJSON)。

为什么要有这个脚本(2026-11-26 地图着色需求):
  面板原先只有 Esri 栅格底图 + 事件圆点, 没有国家面层 —— 想把中国与争议领土画成红色,
  必须有可离线使用的边界矢量。
  在线 CDN 不可靠(生产在中国侧网络, jsdelivr 实测被重置), 故把底图**固化进仓库**,
  由本脚本按固定来源重新生成, 保证可复现、可审计。

数据来源与口径:
  · 中国(含中国台湾省/香港/澳门/南海诸岛/藏南/阿克赛钦): DataV.GeoAtlas 全国分省
    边界 —— 官方审图口径, 台湾省含钓鱼岛/赤尾屿, 海南省含三沙市(西沙/中沙/南沙/东沙),
    西藏含藏南地区, 新疆含阿克赛钦。
  · 印段十段线: 同源的 100000_JD 要素(DataV 把它存成 10 段细长多边形)。
  · 世界其他国家: ECharts 4.9.0 world.json(217 个要素, 含西撒哈拉/飞地等)。
    该数据里 "China" 要素与 DataV 口径一致(已含藏南、阿克赛钦、台湾), 但为了避免
    两套中国面互相叠画, **世界文件里剔除 China**, 中国一律以 DataV 面为准。
  · 争议领土: world.json 里两个无名要素 + Siachen Glacier —— 中印/印巴未定界区,
    一律按"争议领土"标红。

用法:
  python scripts/build_map_geo.py            # 下载并生成 webapp/static/geo/*.geojson
  python scripts/build_map_geo.py --check    # 只校验现有产物, 不联网
"""
import argparse
import gzip
import json
import os
import ssl
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OUT_DIR = os.path.join(REPO, "webapp", "static", "geo")

WORLD_URLS = [
    "https://registry.npmmirror.com/echarts/4.9.0/files/map/json/world.json",
    "https://unpkg.com/echarts@4.9.0/map/json/world.json",
]
CN_URLS = [
    "https://geo.datav.aliyun.com/areas_v3/bound/100000_full.json",
]

# 坐标保留位数: 4 位 ≈ 11 米, 面板最大 zoom 6 足够, 体积比原始小一半
ND = 4

# 抽稀参数(度): 世界面可粗(只是邻国轮廓), 中国面要细(边界即本项目的重点)。
# 2026-11-26 生产实测: 不抽稀时底图 gzip 后 370KB, 中国侧→海外 VPS 的劣化链路上
# 前端 90 秒拉不完 → 地图退回栅格底图, 用户要的红色中国根本没出现。
WORLD_EPS = 0.12      # ≈ 13km, zoom 6 下误差 ≈ 2.7px(邻国轮廓只是背景)
CN_EPS = 0.03         # ≈ 3.4km, 边界仍然准
WORLD_MIN_RING = 0.0  # 不丢碎岛/小国: 少一个国界比多几 KB 难看得多
CN_MIN_RING = 0.0      # 中国面不丢碎岛(钓鱼岛/赤尾屿/三沙诸岛都是小岛)

# world.json 里两个无名要素(按几何范围人工判读后命名, 用 bbox 判定而不是特征序号 ——
# 上游若增删要素, 序号会错位):
#   bbox(72.3,33.3)-(77.1,37.0) → 克什米尔地区北部(印巴争议, 含锡亚琴一带)
#   bbox(73.8,32.3)-(79.2,35.5) → 中印边界西段未定界区(喀喇昆仑/拉达克/阿克赛钦一带)
DISPUTED_BY_BBOX = [
    ((72.0, 33.0), (77.2, 37.1), "克什米尔地区（印巴未定界）"),
    ((73.5, 32.0), (79.3, 35.6), "中印边界未定界区（喀喇昆仑·拉达克·阿克赛钦）"),
]
DISPUTED_CN = {
    "Siachen Glacier": "锡亚琴冰川（印巴争议）",
}


def _bbox(geom):
    xs, ys = [], []
    t = geom.get("type")
    co = geom.get("coordinates") or []
    polys = [co] if t == "Polygon" else (co if t == "MultiPolygon" else [])
    for poly in polys:
        for ring in poly:
            for pt in ring:
                xs.append(pt[0])
                ys.append(pt[1])
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _disputed_label(geom):
    b = _bbox(geom)
    if not b:
        return "争议领土（未定界区）"
    for lo, hi, label in DISPUTED_BY_BBOX:
        if b[0] >= lo[0] and b[1] >= lo[1] and b[2] <= hi[0] and b[3] <= hi[1]:
            return label
    return "争议领土（未定界区）"


def _fetch(urls, timeout=90):
    """按候选源依次取数(镜像兜底), 失败抛异常。"""
    last = None
    for u in urls:
        for attempt in range(3):
            try:
                req = urllib.request.Request(u, headers={
                    "User-Agent": "Mozilla/5.0 (compatible; yijian-quanqiu/1.0)",
                    "Accept": "application/json,*/*",
                })
                ctx = ssl.create_default_context()
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    return json.loads(r.read().decode("utf-8")), u
            except Exception as e:      # 网络抖动/镜像不通 → 换源重试
                last = e
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("全部候选源均失败: %s" % last)


def round_geo(obj, nd=ND):
    """坐标四舍五入(递归), 空数组原样返回。"""
    if isinstance(obj, dict):
        return {k: round_geo(v, nd) for k, v in obj.items()}
    if isinstance(obj, list):
        if not obj:
            return obj
        if isinstance(obj[0], (int, float)):
            if len(obj) < 2:
                return obj
            return [round(obj[0], nd), round(obj[1], nd)]
        return [round_geo(x, nd) for x in obj]
    return obj


def _dp_open(pts, eps):
    """Douglas-Peucker 抽稀(开放折线, 首尾点必留)。"""
    if len(pts) < 3 or eps <= 0:
        return pts
    x1, y1 = pts[0]
    x2, y2 = pts[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = (dx * dx + dy * dy) ** 0.5
    dmax, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        x, y = pts[i]
        if norm == 0:
            d = ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
        else:
            d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm
        if d > dmax:
            dmax, idx = d, i
    if dmax > eps:
        left = _dp_open(pts[:idx + 1], eps)
        right = _dp_open(pts[idx:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def simplify_geom(geom, eps, min_ring_deg=0.0):
    """几何抽稀 + 丢弃微型环(小于 min_ring_deg 度的碎岛)。

    为什么必须做(2026-11-26 生产实测): 原始底图 gzip 后 185KB×2 = 370KB,
    在中国侧→海外 VPS 的劣化链路(Tailscale DERP 中继, 实测 <3KB/s)上**拉不完**,
    前端 90 秒超时 → 地图退回栅格底图, 用户要的红色中国根本没出现。
    抽稀后同一张图视觉无差别(缩放上限 zoom 6, 0.03° ≈ 3.4km 误差不足 1px),
    体积能砍掉一半以上。
    """
    t = (geom or {}).get("type")
    co = (geom or {}).get("coordinates") or []
    if t not in ("Polygon", "MultiPolygon") or not co:
        return geom

    def fix_ring(ring):
        pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring[:]
        if len(pts) < 4:
            return ring
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        diag = ((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2) ** 0.5
        if min_ring_deg > 0 and diag < min_ring_deg:
            return None            # 碎岛: 丢(只对世界面用)
        if diag < eps * 20:
            # **小面不抽稀**: 容差相对整块面太大时, DP 会把边界挪动"半个面"
            # (实测澳门 —— 全城 7km, eps 3.4km → 边界被挪了 3km, 点落空)。
            # 小面点数本来就少, 留着不占体积。
            return ring
        simp = _dp_open(pts, eps)
        if len(simp) < 4:
            # **抽稀后塌成一条线 → 保留原环**, 绝不丢弃。
            # 这条规则是回归防线: 小岛(钓鱼岛/赤尾屿/三沙诸岛)与十段线窄条
            # 本身就比容差细, 抽稀会把它们压没 —— 实测第一版就是这么把
            # 钓鱼岛、黄岩岛、曾母暗沙和 5 段十段线抽没了。
            return ring
        return [list(p) for p in simp] + [list(simp[0])]

    polys_in = [co] if t == "Polygon" else co
    out = []
    for poly in polys_in:
        rings = []
        for ring in poly:
            fixed = fix_ring(ring)
            if fixed:
                rings.append(fixed)
        if rings:
            out.append(rings)
    if not out:
        return None
    if t == "Polygon":
        return {"type": "Polygon", "coordinates": out[0]}
    return {"type": "MultiPolygon", "coordinates": out}


def build_world(world, eps=WORLD_EPS, min_ring=WORLD_MIN_RING):
    feats = []
    for ft in world.get("features", []):
        p = ft.get("properties") or {}
        name = (p.get("name") or "").strip()
        geom = ft.get("geometry") or {}
        if not geom.get("coordinates"):
            continue
        if name == "China":
            continue          # 中国面一律用 DataV 口径, 避免两套边界互相叠画
        if name in DISPUTED_CN:
            tag, label = "disputed", DISPUTED_CN[name]
        elif not name:
            tag, label = "disputed", _disputed_label(geom)
        else:
            tag, label = "country", name
        g = simplify_geom(geom, eps, min_ring)
        if not g:
            continue
        feats.append({
            "type": "Feature",
            "properties": {"name": label, "tag": tag},
            "geometry": round_geo(g),
        })
    return {
        "type": "FeatureCollection",
        "meta": {
            "kind": "world",
            "built": time.strftime("%Y-%m-%d"),
            "source": "ECharts 4.9.0 world.json (npmmirror/unpkg)",
            "note": "已剔除 China 要素(中国面以 DataV 分省数据为准); 争议要素 tag=disputed; "
                    "已按 eps=%.3f° 抽稀、丢弃 <%.2f° 碎岛(体积优先)" % (eps, min_ring),
        },
        "features": feats,
    }


def build_cn(cn, eps=CN_EPS, min_ring=0.0):
    feats = []
    for ft in cn.get("features", []):
        p = ft.get("properties") or {}
        geom = ft.get("geometry") or {}
        if not geom.get("coordinates"):
            continue
        ad = str(p.get("adcode") or "")
        name = (p.get("name") or "").strip()
        if ad == "710000":
            tag, label = "taiwan", "中国台湾省"     # 涉台表述统一(用户 2026-11-04 拍板)
        elif ad == "810000":
            tag, label = "hk", "香港特别行政区"
        elif ad == "820000":
            tag, label = "mo", "澳门特别行政区"
        elif ad == "100000_JD":
            tag, label = "dash", "南海诸岛（十段线）"
        else:
            tag, label = "province", name
        g = simplify_geom(geom, eps, min_ring)
        if not g:
            continue
        feats.append({
            "type": "Feature",
            "properties": {"name": label, "adcode": ad, "tag": tag},
            "geometry": round_geo(g),
        })
    return {
        "type": "FeatureCollection",
        "meta": {
            "kind": "china",
            "built": time.strftime("%Y-%m-%d"),
            "source": "DataV.GeoAtlas 全国分省边界 100000_full.json",
            "note": "含中国台湾省(带钓鱼岛/赤尾屿)、香港、澳门、南海诸岛十段线; "
                    "西藏含藏南地区, 新疆含阿克赛钦, 海南含三沙市; 已按 eps=%.3f° 抽稀" % eps,
        },
        "features": feats,
    }


def _geom_polys(geom):
    t = (geom or {}).get("type")
    co = (geom or {}).get("coordinates") or []
    return [co] if t == "Polygon" else (co if t == "MultiPolygon" else [])


def _pt_in_ring(ring, x, y):
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > y) != (y2 > y):
            if x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def _contains(geom, x, y):
    return any(_pt_in_ring(p[0], x, y) for p in _geom_polys(geom) if p)


# 关键点位回归防线: 抽稀参数一旦调过头, 这些点会从图上消失(实测第一版把
# 钓鱼岛/赤尾屿/黄岩岛/曾母暗沙/澳门与 5 段十段线抽没了)。改动抽稀参数后
# 必须重跑 build_map_geo.py --check。
KEY_POINTS = [
    ("710000", "台北", 121.50, 25.03),
    ("710000", "高雄", 120.30, 22.60),
    ("710000", "澎湖", 119.58, 23.57),
    ("710000", "钓鱼岛", 123.47, 25.75),
    ("710000", "赤尾屿", 124.57, 25.92),
    ("810000", "香港", 114.17, 22.32),
    ("820000", "澳门", 113.55, 22.19),
    ("540000", "藏南/达旺", 92.00, 28.00),
    ("540000", "达旺北", 94.50, 29.30),
    ("650000", "阿克赛钦", 78.90, 34.50),
    ("460000", "三亚", 109.51, 18.25),
]

# 各要素的环数下限: 小岛/岛礁是"一环一个", 抽稀不该改变环数
RING_MIN = {
    "710000": 14,     # 台湾省: 台湾本岛+澎湖+钓鱼岛+赤尾屿等
    "810000": 9,      # 香港: 本岛+离岛
    "820000": 2,      # 澳门: 半岛+离岛
    "460000": 130,    # 海南省: 含三沙诸岛礁盘
    "100000_JD": 10,  # 十段线: 10 段
}


def check():
    ok = True
    print('--- 底图自检 ---')
    for fn, kind, need in (("world.geojson", "world", ("country", "disputed")),
                            ("china.geojson", "china", ("province", "taiwan", "hk", "mo", "dash"))):
        p = os.path.join(OUT_DIR, fn)
        if not os.path.exists(p):
            print("缺失: %s" % p)
            ok = False
            continue
        d = json.load(open(p, encoding="utf-8"))
        tags = {}
        for ft in d.get("features", []):
            tags[ft.get("properties", {}).get("tag")] = tags.get(ft.get("properties", {}).get("tag"), 0) + 1
        missing = [t for t in need if t not in tags]
        raw = os.path.getsize(p)
        gz = len(gzip.compress(open(p, "rb").read(), 6))
        print("%-16s 要素=%-4d 分类=%s  raw=%.0fKB gzip=%.0fKB %s"
              % (fn, len(d.get("features", [])), tags, raw / 1024, gz / 1024,
                 "缺失分类: %s" % missing if missing else "OK"))
        if missing:
            ok = False
        if kind == "china":
            by = {str(ft.get("properties", {}).get("adcode")): ft for ft in d.get("features", [])}
            lost = []
            for code, label, x, y in KEY_POINTS:
                f = by.get(code)
                if not f or not _contains(f.get("geometry"), x, y):
                    lost.append(label)
            ring_bad = []
            for code, least in RING_MIN.items():
                f = by.get(code)
                n = len(rings_of(f.get("geometry"))) if f else 0
                if n < least:
                    ring_bad.append("%s(%d<%d)" % (code, n, least))
            print("  关键点位: %s | 环数: %s"
                  % ("全部在位" if not lost else "丢失 " + "/".join(lost),
                     "全部达标" if not ring_bad else "不足 " + "/".join(ring_bad)))
            if lost or ring_bad:
                ok = False
    return ok


def rings_of(geom):
    return [r for poly in _geom_polys(geom) for r in poly]


def main():
    ap = argparse.ArgumentParser(description="构建地图底图 GeoJSON")
    ap.add_argument("--check", action="store_true", help="只校验产物, 不联网")
    ap.add_argument("--world-eps", type=float, default=WORLD_EPS, help="世界面抽稀容差(度)")
    ap.add_argument("--cn-eps", type=float, default=CN_EPS, help="中国面抽稀容差(度)")
    ap.add_argument("--world-min-ring", type=float, default=WORLD_MIN_RING,
                    help="世界面碎岛丢弃阈值(度)")
    args = ap.parse_args()
    if args.check:
        sys.exit(0 if check() else 1)
    os.makedirs(OUT_DIR, exist_ok=True)
    world, wurl = _fetch(WORLD_URLS)
    cn, curl = _fetch(CN_URLS)
    print("世界底图来源: %s" % wurl)
    print("中国底图来源: %s" % curl)
    for fn, data in (("world.geojson", build_world(world, eps=args.world_eps, min_ring=args.world_min_ring)),
                     ("china.geojson", build_cn(cn, eps=args.cn_eps))):
        p = os.path.join(OUT_DIR, fn)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        raw = os.path.getsize(p)
        gz = len(gzip.compress(open(p, "rb").read(), 6))
        print("写出 %s (raw %.0fKB, gzip %.0fKB, %d 要素)" % (p, raw / 1024, gz / 1024, len(data["features"])))
    if not check():
        sys.exit(1)


if __name__ == "__main__":
    main()
