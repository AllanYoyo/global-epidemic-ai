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


def build_world(world):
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
        feats.append({
            "type": "Feature",
            "properties": {"name": label, "tag": tag},
            "geometry": round_geo(geom),
        })
    return {
        "type": "FeatureCollection",
        "meta": {
            "kind": "world",
            "built": time.strftime("%Y-%m-%d"),
            "source": "ECharts 4.9.0 world.json (npmmirror/unpkg)",
            "note": "已剔除 China 要素(中国面以 DataV 分省数据为准); 争议要素 tag=disputed",
        },
        "features": feats,
    }


def build_cn(cn):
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
        feats.append({
            "type": "Feature",
            "properties": {"name": label, "adcode": ad, "tag": tag},
            "geometry": round_geo(geom),
        })
    return {
        "type": "FeatureCollection",
        "meta": {
            "kind": "china",
            "built": time.strftime("%Y-%m-%d"),
            "source": "DataV.GeoAtlas 全国分省边界 100000_full.json",
            "note": "含中国台湾省(带钓鱼岛/赤尾屿)、香港、澳门、南海诸岛十段线; "
                    "西藏含藏南地区, 新疆含阿克赛钦, 海南含三沙市",
        },
        "features": feats,
    }


def check():
    ok = True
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
        size = os.path.getsize(p) / 1024
        print("%-16s 要素=%-4d 分类=%s  体积=%.0fKB %s"
              % (fn, len(d.get("features", [])), tags, size,
                 "缺失分类: %s" % missing if missing else "OK"))
        if missing:
            ok = False
    return ok


def main():
    ap = argparse.ArgumentParser(description="构建地图底图 GeoJSON")
    ap.add_argument("--check", action="store_true", help="只校验产物, 不联网")
    args = ap.parse_args()
    if args.check:
        sys.exit(0 if check() else 1)
    os.makedirs(OUT_DIR, exist_ok=True)
    world, wurl = _fetch(WORLD_URLS)
    cn, curl = _fetch(CN_URLS)
    print("世界底图来源: %s" % wurl)
    print("中国底图来源: %s" % curl)
    for fn, data in (("world.geojson", build_world(world)),
                     ("china.geojson", build_cn(cn))):
        p = os.path.join(OUT_DIR, fn)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        print("写出 %s (%.0fKB, %d 要素)" % (p, os.path.getsize(p) / 1024, len(data["features"])))
    if not check():
        sys.exit(1)


if __name__ == "__main__":
    main()
