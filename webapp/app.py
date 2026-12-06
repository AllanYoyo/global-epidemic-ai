#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""疫见全球 · 动植物检疫政策监测面板(Flask, 只读展示 + 一键生成政策日报)。

用法:
  python webapp/app.py                                   # 默认 0.0.0.0:8000
  DASHBOARD_HOST=127.0.0.1 DASHBOARD_PORT=8080 python webapp/app.py

页面三块:
  政策影响地图   按发布/涉及国家标注政策影响范围,按对华影响着色
  政策台账       按动作/领域/核验/影响/时间筛选,关键字搜索
  政策日报       生成并查看 Markdown / Word / Excel 政策监测报告

本页面只处理外国政府动植物检疫政策变化记录。
Agent 全流程(搜索→抽取→核验→研判)仍由 Hermes 执行,可用 RADAR_GENERATE_CMD 接管。

安全: 面板只读; 生产环境建议经 Tailscale 或反向代理访问, 不要裸暴露公网。
事件坐标: 优先用事件自带经纬度, 缺失时按国名取坐标 —— 内置离线质心表
(webapp/geo_centroids.json, 2026-11-21 起) > 磁盘缓存 > Nominatim 在线兜底
(RADAR_GEO=0 关闭; 同国多点做确定性偏移避免重叠)。
"""
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from flask import Flask, Response, jsonify, request, send_file

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import report  # noqa: E402
from normalize import DATA_DIR, REPO, biz_today  # noqa: E402

REPORTS_DIR = os.path.join(DATA_DIR, "reports")
GEO_CACHE = os.path.join(DATA_DIR, "geocache.json")
GEO_ENABLED = os.environ.get("RADAR_GEO", "1") != "0"
RISK_COLOR = {"high": "#ff4d4f", "medium": "#faad14", "low": "#52c41a", None: "#8c8c8c"}

_geo_lock = threading.Lock()
_geo_cache = None
_geo_last_call = 0.0
# ---- 在线兜底的失败处置(2026-11-21 地图空打点修复) ----
# 旧实现把查不到的结果(含网络失败的 None)**永久写进 geocache.json** —— 一次网络故障
# 就把该国从地图上永久抹掉, 网络恢复也不自愈(生产实证: 内置表上线前, 中国侧网络
# 够不着 nominatim.openstreetmap.org, 新国家的点整批消失)。现在:
#   · 失败一律**不落盘**; 加载时丢弃历史 None 条目(存量坏缓存自愈);
#   · 网络级失败(超时/拒答)触发全局闸门 —— 闸门期内不再逐国烧 8s 超时,
#     /api/events 不会被打点查询卡死几十秒;
#   · 有应答但确实查不到的名字走进程内负缓存(不落盘, TTL 后自动重试)。
_GEO_NEG_TTL = 3600.0    # 单名查询失败后的进程内重试间隔
_GEO_DOWN_TTL = 600.0    # 网络级不可达闸门的有效期
_geo_neg = {}            # name -> 失败时刻(进程内, 不落盘)
_geo_down_until = 0.0    # 网络闸门: 到该时刻之前所有在线查询直接放弃
_BUILTIN_GEO_PATH = os.path.join(HERE, "geo_centroids.json")
_builtin_geo = None


def _load_geo_cache():
    global _geo_cache
    if _geo_cache is None:
        try:
            with open(GEO_CACHE, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = {}
        # 历史遗留的 None 条目直接丢弃: 旧版把它们当结果存了下来, 命中即
        # "该国永远没有坐标"。丢弃后本轮起自动重查或落到内置质心表。
        # 只留**坐标形态**的条目([lat, lon]): 这个 dict 只装坐标, 混入别的
        # 类型(底图 bytes 之类)会让落盘 json.dump 崩掉, 崩在 /api/events 的
        # 请求线程里就是整个接口 500(2026-12-06 审计 H4 的教训)。
        _geo_cache = {k: v for k, v in raw.items()
                      if isinstance(v, (list, tuple)) and len(v) == 2}
    return _geo_cache


def _save_geo_cache():
    """把内存里的坐标缓存落盘。

    **只序列化坐标形态的条目**(2026-12-06 审计 H4 修复): 原来这里把整个 dict
    交给 json.dump, 而该 dict 曾被底图接口塞进 geojson **bytes** → TypeError
    抛在 /api/events 的请求线程 → 整个接口 500。现在即使将来又有别的类型混进
    来, 也只丢那一条, 不影响接口可用。
    """
    payload = {k: list(v) for k, v in _geo_cache.items()
               if isinstance(v, (list, tuple)) and len(v) == 2}
    try:
        os.makedirs(os.path.dirname(GEO_CACHE), exist_ok=True)
        with open(GEO_CACHE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except (OSError, TypeError, ValueError) as exc:
        # 落盘失败不该带走 /api/events: 缓存只是加速手段, 丢了只是下次重查
        print("[WARN] 地理缓存落盘失败: %s" % exc)


def _builtin_centroid(country_en):
    """内置离线质心表(2026-11-21 新增): 键为小写国名, 含 WTO/ISO 长格式别名。

    为什么不直接全走 Nominatim: 地理编码发生在 /api/events 请求线程里, 而
    nominatim.openstreetmap.org 从中国侧网络经常整体不可达(实测 12s 超时)。
    内置表覆盖 ePing 全部 189 个通报成员名(100% 命中)与常见写法, 离线确定出点;
    表里没有的名字才走在线查询。坐标只用于打点, 展示名仍是台账里的
    country_cn(涉台表述为「中国台湾省」, 不受本表影响)。
    """
    global _builtin_geo
    if _builtin_geo is None:
        try:
            with open(_BUILTIN_GEO_PATH, encoding="utf-8") as f:
                _builtin_geo = json.load(f)
        except (OSError, ValueError):
            _builtin_geo = {}
    key = str(country_en or "").strip().lower()
    if not key:
        return None
    if key in _builtin_geo:
        return tuple(_builtin_geo[key])
    # "Taiwan, China" / "Bolivia, Plurinational State of" 这类长格式: 逗号前主干
    # 再试一次。歧义名(如 "Korea, ...")在别名表里显式分派, 不会落到主干误配。
    head = key.split(",")[0].strip()
    if head and head != key and head in _builtin_geo:
        return tuple(_builtin_geo[head])
    return None


def _nominatim_query(q):
    """单次 Nominatim 查询。返回 (pos, net_fail); net_fail=True 表示网络级失败
    (超时/拒答), 调用方据此关闸门 —— 与"有应答但查不到"(net_fail=False)分开处置。"""
    global _geo_last_call
    if time.time() - _geo_last_call < 1.1:
        time.sleep(1.1 - (time.time() - _geo_last_call))
    _geo_last_call = time.time()
    qs = urllib.parse.urlencode({"q": q, "format": "jsonv2", "limit": 1})
    req = urllib.request.Request(
        "https://nominatim.openstreetmap.org/search?%s" % qs,
        headers={"User-Agent": "GlobalEpidemicRadar/0.1 (country centroid lookup)"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None, True
    pos = (float(data[0]["lat"]), float(data[0]["lon"])) if data else None
    return pos, False


def country_centroid(country_en):
    """国名 -> (lat, lon)。查找顺序: 磁盘缓存(只存成功结果) -> 内置质心表(离线,
    不联网不落盘) -> Nominatim 在线(表外名字的兜底, 限速 1 req/s)。

    失败的查询一律不落盘(2026-11-21 修复): 旧版把 None 也写进缓存, 一次网络
    故障 = 该国从地图上永久消失。
    """
    global _geo_down_until
    if not GEO_ENABLED or not country_en:
        return None
    with _geo_lock:
        cache = _load_geo_cache()
        if country_en in cache:
            return cache[country_en]
        pos = _builtin_centroid(country_en)
        if pos:
            return pos
        neg = _geo_neg.get(country_en)
        if neg and time.time() - neg < _GEO_NEG_TTL:
            return None
        if time.time() < _geo_down_until:
            return None
        pos, net_fail = _nominatim_query(country_en)
        if pos is None and not net_fail:
            # 有应答但查不到: 换逗号前主干再问一次("Taiwan, China" -> "Taiwan")
            head = str(country_en).split(",")[0].strip()
            if head and head != country_en:
                pos, net_fail = _nominatim_query(head)
        if pos:
            cache[country_en] = pos
            _save_geo_cache()
            _geo_neg.pop(country_en, None)
            _geo_down_until = 0.0
            return pos
        if net_fail:
            _geo_down_until = time.time() + _GEO_DOWN_TTL
        else:
            _geo_neg[country_en] = time.time()
        return None


def _jitter(event_id):
    """同国多点确定性偏移 ±0.8°, 避免打点重叠。"""
    h = int(event_id, 16)
    return ((h % 100) / 50.0 - 1.0) * 0.8, (((h >> 7) % 100) / 50.0 - 1.0) * 0.8


def _as_list(v):
    """运行时归一 products/target_countries 到数组(2026-11-21 生产事故修复)。

    存量记录(fill_defaults 的数组归一 2026-10-28 才加, 之前入库的在 DB payload
    里就是逗号/顿号分隔字符串; 生产实测 21 条 products + 9 条 target_countries,
    全是 10-18 入库) —— 前端 renderTable 对字符串 .join 当场 TypeError, 而
    renderTable 一死 refresh 就死, renderMap 永远执行不到 → **地图整块空白**。
    展示层在这里归一, 不改写存量行(可溯源字段不重写); 拆分口径与
    normalize.fill_defaults 一致(逗号/分号/顿号)。
    """
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.strip():
        return [p.strip() for p in re.split(r"[,，;；、]", v) if p.strip()]
    if v in (None, "", []):
        return []
    return [str(v)]


def slim_event(e):
    impact_level = e.get("impact_level")
    level_code = {"高影响": "high", "中影响": "medium", "低影响": "low"}.get(impact_level)
    lat, lon, coord_src = None, None, None
    if e.get("latitude") is not None and e.get("longitude") is not None:
        lat, lon, coord_src = float(e["latitude"]), float(e["longitude"]), "point"
    elif e.get("country_en"):
        pos = country_centroid(e["country_en"])
        if pos:
            dlat, dlon = _jitter(e["event_id"])
            lat, lon, coord_src = pos[0] + dlat, pos[1] + dlon, "country"
    src = e.get("source") or {}
    return {
        "event_id": e.get("event_id"),
        "record_type": e.get("record_type"),
        "title_cn": e.get("title_cn"), "title_en": e.get("title_en"),
        "action_type": e.get("action_type"), "policy_domain": e.get("policy_domain"),
        "policy_status": e.get("policy_status"), "issuer_cn": e.get("issuer_cn"),
        "issuer_en": e.get("issuer_en"), "target_countries": _as_list(e.get("target_countries")),
        "products": _as_list(e.get("products")), "effective_date": e.get("effective_date"),
        "effective_until": e.get("effective_until"), "legal_basis": e.get("legal_basis"),
        "scope": e.get("scope"),
        "disease_name_cn": e.get("disease_name_cn"),
        "disease_name_en": e.get("disease_name_en"), "category": e.get("category"),
        "country_cn": e.get("country_cn"), "country_en": e.get("country_en"),
        "region": e.get("region"), "event_date": e.get("event_date"),
        # 日期异常标记: 存量脏数据入库时可能被污染, 面板上别让读者误以为是真实日期
        "date_invalid": report.policy_date(e) == "日期异常",
        "first_seen": str(e.get("first_seen", ""))[:10],
        "published_date": e.get("published_date") or e.get("report_date") or (e.get("source") or {}).get("publish_date"),
        "quantity": e.get("quantity"), "host_species": e.get("host_species"),
        "verification_status": e.get("verification_status"),
        "summary_cn": e.get("summary_cn"),
        "impact_type": e.get("impact_type"), "impact_level": impact_level,
        "impact_score": e.get("impact_score"), "china_relevance": e.get("china_relevance"),
        "impact_focus": e.get("impact_focus"), "impact_rationale": e.get("impact_rationale"),
        "dimension_scores": e.get("dimension_scores") or {},
        "recommended_action": e.get("recommended_action"), "impact_code": level_code,
        "source_name": src.get("name"), "source_url": src.get("url"),
        "cross_count": len(e.get("cross_sources") or []),
        "lat": lat, "lon": lon, "coord_src": coord_src,
    }


app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")


def _conditional_json(resp):
    """ETag/304 条件响应(2026-11-21 生产事故修复)。

    生产实证: 台账涨到 454 条后 /api/events 裸响应 1.2MB+, 在劣化传输路径
    (Tailscale 中继)下 90 秒只能传出 700KB —— 浏览器 fetch 永远等不完,
    refresh() 不完成, 统计/台账/地图整块不渲染("地图无法显示")。
    gzip 解决首拉, ETag 解决之后的每一次: 数据没变(绝大多数日子里页面打开
    都撞上没变的数据)→ If-None-Match 命中 → 304 空响应, 零传输。
    ETag 取**未压缩**响应体的 sha1 —— 它标识资源本身, 与传输编码无关。
    """
    body = resp.get_data()
    etag = '"%s"' % hashlib.sha1(body).hexdigest()
    resp.headers["ETag"] = etag
    resp.headers["Cache-Control"] = "no-cache"   # 每次都问(304), 但命中就不传 body
    if (request.headers.get("If-None-Match") or "").strip() == etag:
        resp.status_code = 304
        resp.set_data(b"")
        resp.headers.pop("Content-Length", None)
    return resp


@app.after_request
def _gzip_json_response(resp):
    """JSON 大响应 gzip(2026-11-21 生产事故修复): 1.21MB -> 0.20MB(-84%)。

    只压 200 的 application/json(304 空响应/文件下载不受影响); >=1KB 才压
    (小响应压缩收益抵不上开销)。stdlib gzip, 不加新依赖。
    """
    try:
        if resp.status_code == 200 and not resp.direct_passthrough \
                and (resp.mimetype or "") == "application/json" \
                and "gzip" in (request.headers.get("Accept-Encoding") or "").lower():
            data = resp.get_data()
            if len(data) >= 1024:
                buf = io.BytesIO()
                with gzip.GzipFile(mode="wb", compresslevel=6, fileobj=buf) as gz:
                    gz.write(data)
                resp.set_data(buf.getvalue())
                resp.headers["Content-Encoding"] = "gzip"
                resp.headers["Vary"] = "Accept-Encoding"
    except Exception:
        pass  # 压缩失败按未压缩原样交付, 不因锦上添花弄坏主流程
    return resp


# ---- 地图底图(国家/中国边界)静态数据 ----
# 2026-11-26 新增: 面板原先只有 Esri 栅格底图 + 事件圆点, 没有国家面层 ——
# 想把中国(含中国台湾省、香港、澳门、南海诸岛)与争议领土画成红色, 必须有边界矢量。
# 在线 CDN 在中国侧不可靠(jsdelivr 实测被重置, 与 nominatim 同一类问题),
# 故把底图**固化进仓库**(webapp/static/geo/*.geojson), 由 scripts/build_map_geo.py
# 按固定来源可复现生成 —— 生产不依赖任何外部地图服务。
GEO_FILES = {"world": "world.geojson", "china": "china.geojson"}
# 底图 geojson 的进程内缓存。**必须与地理编码缓存分开命名**(2026-12-06 审计
# H4 修复): 原来这里也叫 `_geo_cache`, 覆盖了上面地理编码缓存的 `None` 哨兵 ——
# 于是 ①`_load_geo_cache()` 的"是 None 就读盘"分支永不成立 → 磁盘 geocache.json
# 彻底失效; ②底图接口把 geojson **bytes** 塞进地理编码那个 dict → 下一个国家
# 走在线命中时 `_save_geo_cache()` 的 json.dump 撞 bytes → TypeError →
# **整个 /api/events 500**(台账+地图全空, 与 2026-11-21「地图无法显示」同形)。
_geojson_cache = {}


@app.get("/api/geo/<name>")
def api_geo(name):
    fn = GEO_FILES.get(name)
    if not fn:
        return jsonify({"ok": False, "error": "unknown dataset"}), 404
    data = _geojson_cache.get(name)
    if data is None:
        try:
            with open(os.path.join(HERE, "static", "geo", fn), "rb") as f:
                data = f.read()
        except OSError:
            return jsonify({"ok": False, "error": "dataset missing"}), 404
        _geojson_cache[name] = data      # 进程内缓存: 文件不变, 每次请求不再读盘
    # 走既有的 gzip/ETag 通道: 底图约 480KB, 未压缩在劣化链路上传不完
    # (与 2026-11-21 台账接口那次事故同构)。_conditional_json 负责 304 空响应。
    return _conditional_json(Response(data, mimetype="application/json"))


@app.get("/")
def index():
    return Response(INDEX_HTML, mimetype="text/html")


@app.get("/api/summary")
def api_summary():
    events = report.collect(biz_today())
    if events is None:
        return jsonify({"record_type": "policy", "total": 0, "today_new": 0,
                        "focus_now": 0, "high": 0, "unverified": 0,
                        "tighten": 0, "relax": 0, "countries": 0,
                        "constraints": 0, "opportunities": 0, "neutral": 0})
    today = biz_today()
    all_e = [e for e in events["all"] if e.get("verification_status") != "merged"]
    covered = [e for e in all_e if str(e.get("first_seen", ""))[:10] == today]
    countries = {e.get("country_cn") for e in all_e if e.get("country_cn")}
    levels = [report.policy_impact_level(e) for e in all_e]
    # focus_now = 关注档"立即关注"的条数(可执行口径), high = 影响等级"高影响"的条数。
    # 2026-10-19 修正: 两者原本算的是同一个东西(focus_now 直接数"高影响"),
    # 字段名不同值相同, 看的人会以为是两个不同指标。
    focus_now = sum(1 for e in all_e if e.get("impact_focus") == "立即关注")
    high = sum(1 for level in levels if level == "高影响")
    constraints = sum(1 for e in all_e if e.get("impact_type") == "约束")
    opportunities = sum(1 for e in all_e if e.get("impact_type") == "机会")
    neutral = sum(1 for e in all_e if e.get("impact_type") == "中性")
    return _conditional_json(jsonify({
        "record_type": "policy", "total": len(all_e), "today_new": len(covered),
        "focus_now": focus_now, "high": high,
        "unverified": sum(1 for e in all_e if e.get("verification_status") == "unverified"),
        "tighten": sum(1 for e in all_e if e.get("action_type") == "收紧"),
        "relax": sum(1 for e in all_e if e.get("action_type") in ("放松", "恢复")),
        "constraints": constraints, "opportunities": opportunities, "neutral": neutral,
        "countries": len(countries),
    }))


@app.get("/api/events")
def api_events():
    from normalize import load_events, open_db
    con = open_db()
    all_events = load_events(con)
    con.close()
    out = [slim_event(e) for e in all_events
           if e.get("verification_status") != "merged"
           and e.get("record_type") == "policy"]
    return _conditional_json(jsonify(out))


@app.get("/api/reports")
def api_reports():
    if not os.path.isdir(REPORTS_DIR):
        return jsonify([])
    items = []
    for name in os.listdir(REPORTS_DIR):
        path = os.path.join(REPORTS_DIR, name)
        if os.path.isfile(path) and not name.startswith("."):
            items.append({"name": name, "size": os.path.getsize(path),
                          "mtime": int(os.path.getmtime(path))})
    items.sort(key=lambda x: -x["mtime"])
    return jsonify(items)


@app.get("/api/report/<name>")
def api_report(name):
    name = os.path.basename(name)
    if not name.endswith(".md"):
        return jsonify({"error": "only .md"}), 400
    path = os.path.join(REPORTS_DIR, name)
    if not os.path.isfile(path):
        return jsonify({"error": "not found"}), 404
    with open(path, encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/plain; charset=utf-8")


@app.get("/api/report-file/<name>")
def api_report_file(name):
    name = os.path.basename(name)
    if not name.endswith((".docx", ".xlsx", ".csv")):
        return jsonify({"error": "not downloadable"}), 400
    path = os.path.join(REPORTS_DIR, name)
    if not os.path.isfile(path):
        return jsonify({"error": "not found"}), 404
    return send_file(path, as_attachment=True)


@app.post("/api/generate")
def api_generate():
    date = biz_today()
    # 政策监测是默认产品:旧 RADAR_GENERATE_CMD 不再覆盖政策命令,避免服务器旧配置导致返回码 1。
    # 如确需自定义政策生成流程,请显式设置 RADAR_POLICY_GENERATE_CMD。
    cmd = os.environ.get("RADAR_POLICY_GENERATE_CMD")
    try:
        if cmd:
            p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600, cwd=REPO)
        else:
            p = subprocess.run(
                [sys.executable, os.path.join(REPO, "scripts", "report.py"),
                 "--date", date, "--excel", "--docx"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=600, cwd=REPO)
        log = (p.stdout or "") + ("\n" + p.stderr if p.stderr and p.stderr.strip() else "")
        return jsonify({"ok": p.returncode == 0, "returncode": p.returncode,
                        "log": log[-4000:]})
    except Exception as exc:
        return jsonify({"ok": False, "log": str(exc)}), 500


INDEX_HTML = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>疫见全球 · 动植物检疫政策监测</title>
<link rel="stylesheet" href="/static/leaflet.css">
<script src="/static/leaflet.js"></script>
<script src="/static/marked.min.js"></script>
<style>
:root{--bg:#0b1220;--panel:#121a2b;--line:#1f2a44;--txt:#dbe4f3;--dim:#8493ab;
--accent:#3b82f6;--high:#ff4d4f;--med:#faad14;--low:#52c41a;}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--txt);font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{display:flex;align-items:center;gap:16px;flex-wrap:wrap;padding:14px 20px;border-bottom:1px solid var(--line);background:var(--panel)}
.brand{font-size:17px;font-weight:700}
.brand .sub{font-size:12px;color:var(--dim);font-weight:400}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--high);margin-right:8px;box-shadow:0 0 0 0 rgba(255,77,79,.7);animation:pulse 2s infinite}
@keyframes pulse{70%{box-shadow:0 0 0 10px rgba(255,77,79,0)}100%{box-shadow:0 0 0 0 rgba(255,77,79,0)}}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin-left:auto}
.chip{background:#0e1730;border:1px solid var(--line);border-radius:8px;padding:4px 12px;font-size:12px}
.chip b{font-size:15px;margin-left:4px}
button{cursor:pointer;border:1px solid var(--line);background:#0e1730;color:var(--txt);border-radius:8px;padding:7px 14px;font-size:13px}
button:hover{border-color:var(--accent)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
button:disabled{opacity:.5;cursor:wait}
nav{display:flex;gap:8px;padding:10px 20px;border-bottom:1px solid var(--line)}
nav button.active{border-color:var(--accent);color:var(--accent);font-weight:600}
main{padding:14px 20px}
section[hidden]{display:none}
#map{height:calc(100vh - 190px);border-radius:10px;border:1px solid var(--line);background:#0b1220}
.legend{position:absolute;bottom:26px;left:34px;z-index:500;background:rgba(10,16,30,.85);border:1px solid var(--line);border-radius:8px;padding:8px 12px;font-size:12px;display:flex;gap:14px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px}
/* 南海诸岛插图(官方地图惯例: 主图右下角另置南海诸岛小图) */
#scs{position:absolute;right:12px;bottom:26px;width:186px;height:206px;z-index:500;border:1px solid var(--line);border-radius:8px;background:#0b1220;overflow:hidden}
#scs .cap{position:absolute;top:0;left:0;right:0;text-align:center;font-size:11px;color:var(--dim);background:rgba(10,16,30,.8);z-index:501;padding:2px 0}
#scs .map{position:absolute;inset:0;background:#0b1220}
.filters{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px;align-items:center}
select,input[type=text]{background:#0e1730;border:1px solid var(--line);color:var(--txt);border-radius:8px;padding:6px 10px;font-size:13px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{color:var(--dim);font-weight:500;position:sticky;top:0;background:var(--panel)}
tr:hover td{background:#0e1730}
.tag{display:inline-block;padding:1px 8px;border-radius:20px;font-size:11.5px;border:1px solid}
.tag.high{color:var(--high);border-color:var(--high)} .tag.medium{color:var(--med);border-color:var(--med)}
.tag.low{color:var(--low);border-color:var(--low)} .tag.none{color:var(--dim);border-color:var(--dim)}
.tag.focus{color:#ff7875;border-color:#ff7875} .tag.watch{color:var(--med);border-color:var(--med)}
a{color:#7ab3ff;text-decoration:none} a:hover{text-decoration:underline}
#reports{display:grid;grid-template-columns:280px 1fr;gap:14px}
#reportList{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:8px;max-height:calc(100vh - 190px);overflow:auto}
#reportList div{padding:8px 10px;border-radius:8px;cursor:pointer;font-size:13px;display:flex;justify-content:space-between;gap:8px}
#reportList div:hover,#reportList div.on{background:#0e1730;color:var(--accent)}
#reportList .dl{font-size:11px;color:var(--dim)}
#mdView{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:24px 30px;overflow:auto;max-height:calc(100vh - 190px)}
#mdView h1{font-size:20px;margin:8px 0} #mdView h2{font-size:16px;margin:14px 0 6px;color:#9cc3ff}
#mdView table{border:1px solid var(--line)} #mdView td,#mdView th{border:1px solid var(--line)}
#mdView blockquote{border-left:3px solid var(--line);padding-left:10px;color:var(--dim)}
#genLog{margin-top:8px;background:#0a0f1c;border:1px solid var(--line);border-radius:8px;padding:10px;font:12px/1.5 Consolas,monospace;color:#9fb4d8;white-space:pre-wrap;display:none;max-height:200px;overflow:auto}
.toast{position:fixed;right:20px;bottom:20px;background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:8px;padding:10px 16px;display:none;z-index:999}
</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span>疫见全球 · 全球动植物检疫政策监测
    <div class="sub">只跟踪外国政府动植物疫情管控政策变化</div></div>
  <div class="stats" id="stats"></div>
  <button class="primary" id="genBtn">⚙ 生成今日政策日报(Word / Excel / Markdown)</button>
</header>
<nav>
  <button class="tab active" data-tab="map">🗺 政策影响地图</button>
  <button class="tab" data-tab="list">📋 政策台账</button>
  <button class="tab" data-tab="reports">📄 政策日报</button>
</nav>
<main>
<section id="tab-map">
  <div style="position:relative">
    <div id="map"></div>
    <div class="legend">
      <span><i style="background:#ff4d4f"></i>高影响</span>
      <span><i style="background:#faad14"></i>中影响</span>
      <span><i style="background:#52c41a"></i>低影响</span>
      <span><i style="background:#8c8c8c"></i>未研判</span>
    </div>
    <div id="scs"><div class="cap">南海诸岛</div><div class="map" id="scsMap"></div></div>
  </div>
  <div id="genLog"></div>
</section>
<section id="tab-list" hidden>
  <div class="filters">
    <select id="fCat"><option value="">全部政策领域</option><option value="animal">动物卫生</option><option value="plant">植物保护</option><option value="trade">进出口贸易</option><option value="measures">口岸措施</option></select>
    <select id="fRisk"><option value="">全部影响</option><option value="high">高影响</option><option value="medium">中影响</option><option value="low">低影响</option><option value="none">未研判</option></select>
    <select id="fImpactType"><option value="">全部影响类型</option><option value="约束">约束</option><option value="机会">机会</option><option value="中性">中性</option></select>
    <select id="fAction"><option value="">全部动作</option><option value="收紧">收紧</option><option value="放松">放松</option><option value="调整">调整</option><option value="恢复">恢复</option></select>
    <select id="fStatus"><option value="">全部核验状态</option><option value="verified">verified</option><option value="single_source">single_source</option><option value="unverified">unverified</option><option value="false_positive">false_positive</option></select>
    <select id="fDays"><option value="0">全部时间</option><option value="7">近7天</option><option value="30">近30天</option><option value="90">近90天</option></select>
    <input type="text" id="fQ" placeholder="搜索政策/国家/机构/商品…">
    <span id="rowCount" style="color:var(--dim);font-size:12px"></span>
  </div>
  <div style="overflow:auto;max-height:calc(100vh - 230px);border:1px solid var(--line);border-radius:10px">
    <table><thead><tr>
      <th>政策标题</th><th>动作</th><th>领域</th><th>国家/地区</th><th>商品/病害</th>
      <th>生效日期</th><th>政策状态</th><th>核验</th><th>影响类型/等级</th><th>来源</th>
    </tr></thead><tbody id="tbody"></tbody></table>
  </div>
</section>
<section id="tab-reports" hidden>
  <div id="reports">
    <div id="reportList"></div>
    <div id="mdView">选择左侧日报查看…</div>
  </div>
</section>
</main>
<div class="toast" id="toast"></div>
<script>
const RISK_COLOR={high:'#ff4d4f',medium:'#faad14',low:'#52c41a',null:'#8c8c8c'};
const $=s=>document.querySelector(s);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const chip=(cls,text)=>'<span class="tag '+cls+'">'+esc(text)+'</span>';
// ---- 渲染安全(2026-11-20 巡检闭环, known-issues H6-②) ----
// 日报 Markdown 里的标题/摘要/来源名都来自**外部网页**(LLM 抽取), 不是我们自己写的:
//   ① marked 默认放行内联 HTML, 直接 innerHTML 就是 stored XSS
//      (标题里一个 <img src=x onerror=...> 打开日报就执行);
//   ② markdown 链接不查 scheme, [x](javascript:alert(1)) 会渲染成可点的脚本链接。
// 修法: 覆盖 marked 的 html/link/image 渲染器 —— 原始 HTML 一律转义, 链接只放行
// http/https/mailto 与站内相对路径; 台账里的 source.url 同样过一遍 safeUrl。
const safeUrl=u=>{const s=String(u==null?'':u).trim();const low=s.toLowerCase();
  if(low.startsWith('http://')||low.startsWith('https://')||low.startsWith('mailto:'))return s;
  if(s.startsWith('/')||s.startsWith('#'))return s;
  return '';};
if(window.marked){
  marked.use({renderer:{
    html:h=>esc(String(h==null?'':h)),
    image:(href,title,text)=>esc(String(text==null?'':text)),
    link:(href,title,text)=>{const u=safeUrl(href);if(!u)return text;
      return '<a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+
             (title?' title="'+esc(title)+'"':'')+text+'</a>';}
  }});
}
let EVENTS=[],MAP=null,MARKERS=null,MAP_READY=false;

async function jget(u,timeoutMs){
  // 超时兜底(2026-11-21 生产事故修复): 劣化路径下 fetch 可能几十秒不出头,
  // 不设超时 = 界面永远空着且无提示。超时按失败走 refresh 的分块降级。
  const c=window.AbortController?new AbortController():null;
  const t=c?setTimeout(()=>c.abort(),timeoutMs||45000):null;
  try{const r=await fetch(u,{signal:c?c.signal:undefined});
    if(!r.ok)throw new Error('HTTP '+r.status);return await r.json();}
  finally{if(t)clearTimeout(t);}}

function renderStats(s){
  $('#stats').innerHTML=
   '<span class="chip">政策记录<b>'+s.total+'</b></span>'+
   '<span class="chip">今日新增<b>'+s.today_new+'</b></span>'+
   '<span class="chip">收紧<b style="color:#ff7875">'+(s.tighten||0)+'</b></span>'+
   '<span class="chip">约束<b style="color:#ff7875">'+(s.constraints||0)+'</b></span>'+
   '<span class="chip">机会<b style="color:#52c41a">'+(s.opportunities||0)+'</b></span>'+
   '<span class="chip">涉及国家<b>'+ (s.countries||0)+'</b></span>'+
   '<span class="chip">待核实<b>'+s.unverified+'</b></span>';
}

function initMap(){
  if(typeof L==='undefined'){
    $('#map').innerHTML='<div style="padding:40px;color:#8493ab">Leaflet 未加载: 请确认服务器 webapp/static/ 存在且未被拦截(刷新或查看浏览器控制台)</div>';
    return;
  }
  MAP=L.map('map',{center:[28,45],zoom:2,worldCopyJump:true,minZoom:2,attributionControl:false});
  // 底图分层: 栅格(200) < 国界矢量(350/360) < 事件打点(overlayPane 400) ——
  // 打点永远压在国界之上, 不会被面层盖住。
  MAP.createPane('geoBase'); MAP.getPane('geoBase').style.zIndex=350;
  MAP.createPane('geoChina'); MAP.getPane('geoChina').style.zIndex=360;
  L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',{
    maxZoom:16,attribution:'Tiles © Esri — Esri, HERE, Garmin, USGS, NGA'}).addTo(MAP);
  MARKERS=L.layerGroup().addTo(MAP);
  MAP_READY=true;
  loadGeo();   // 国界矢量底图: 拉不到就继续用栅格底图, 不影响打点
}

// ---- 国界矢量底图(2026-11-26) ----
// 中国(含中国台湾省、香港、澳门、南海诸岛)与争议领土一律红色; 其余国家灰蓝。
// 边界数据固化在仓库里(webapp/static/geo/*.geojson, 由 scripts/build_map_geo.py 生成),
// 生产不依赖任何外部地图服务 —— 与取数段的教训一致: 中国侧网络够不着的外部依赖
// 一律内化。拉取失败只退回栅格底图, 不让地图整块空白。
const GEO_STYLE={
  country:{color:'rgba(150,172,208,.42)',weight:.5,fillColor:'rgba(112,140,186,.12)',fillOpacity:1,interactive:false},
  china:{color:'#ff8b8a',weight:1,fillColor:'#ff4d4f',fillOpacity:.62},
  disputed:{color:'#ff9a99',weight:1,dashArray:'3 2',fillColor:'#ff4d4f',fillOpacity:.62},
  dash:{color:'#ff4d4f',weight:1.8,fillColor:'#ff4d4f',fillOpacity:.9,interactive:false}
};
// 要素 tag → 样式。**必须显式映射**: 未命中的 tag 会让 style() 返回 undefined,
// Leaflet 退回默认蓝色(#3388ff) —— 中国就不是红色了(踩过一次)。
const GEO_TAG_STYLE={country:'country',province:'china',taiwan:'china',hk:'china',
                      mo:'china',dash:'dash',disputed:'disputed'};
const geoStyle=f=>{
  const tag=((f&&f.properties&&f.properties.tag)||'');
  return GEO_STYLE[GEO_TAG_STYLE[tag]||'china'];
};
let GEO_STATE='idle',SCS=null;

// 底图取数带一次重试: 劣化链路(中国侧→海外 VPS 实测 <3KB/s)首拉容易超时,
// 重试一次能救回大部分; 仍失败就退回栅格底图(不白屏)。
async function fetchGeo(url,ms){
  for(let i=0;i<2;i++){
    try{return await jget(url,ms||60000);}
    catch(e){if(i===1)throw e;await new Promise(r=>setTimeout(r,3000));}
  }
}

async function loadGeo(){
  if(GEO_STATE==='loading'||GEO_STATE==='done')return;
  GEO_STATE='loading';
  try{
    // 中国面优先: 红色中国是本面板的关键信息, 不必等世界底图
    const c=await fetchGeo('/api/geo/china',60000);
    if(!c||!c.features)throw new Error('底图数据为空');
    drawChina(c);
    GEO_STATE='partial';
    const w=await fetchGeo('/api/geo/world',90000);
    if(w&&w.features)drawWorld(w);
    GEO_STATE='done';
  }catch(e){
    GEO_STATE=GEO_STATE==='partial'?'partial':'failed';
    console.warn('geo base map failed',e);
    toast('国界底图加载失败, 已退回栅格底图',false);
  }
}

function drawWorld(w){
  L.geoJSON(w,{pane:'geoBase',
    style:geoStyle,
    onEachFeature:(f,ly)=>{
      const p=f.properties||{};
      if(p.tag==='disputed'&&p.name)ly.bindTooltip(p.name,{sticky:true});
    }}).addTo(MAP);
}

function drawChina(c){
  L.geoJSON(c,{pane:'geoChina',
    style:geoStyle,
    onEachFeature:(f,ly)=>{
      const p=f.properties||{};
      if(p.name)ly.bindTooltip(p.name,{sticky:true});
    }}).addTo(MAP);
  initSCS(c);
}

// 南海诸岛插图(官方地图惯例: 主图右下角另置一张南海诸岛小图)
function initSCS(cn){
  const el=document.getElementById('scsMap');
  if(!el||typeof L==='undefined')return;
  try{
    SCS=L.map(el,{center:[13.5,113.5],zoom:3.7,zoomSnap:.1,minZoom:3,maxZoom:7,
      zoomControl:false,attributionControl:false,dragging:false,scrollWheelZoom:false,
      doubleClickZoom:false,boxZoom:false,keyboard:false,touchZoom:false,fadeAnimation:false});
  }catch(e){console.warn('scs inset failed',e);return;}
  const feats=(cn.features||[]).filter(f=>{
    const p=f.properties||{};
    return p.adcode==='460000'||p.tag==='dash';   // 海南省(含三沙市) + 十段线
  });
  L.geoJSON({type:'FeatureCollection',features:feats},{
    style:f=>{
      const p=f.properties||{};
      if(p.tag==='dash')return GEO_STYLE.dash;
      return {color:'#ff8b8a',weight:.8,fillColor:'#ff4d4f',fillOpacity:.6};
    },
    onEachFeature:(f,ly)=>{const n=(f.properties||{}).name;if(n)ly.bindTooltip(n,{sticky:true});}
  }).addTo(SCS);
}

function popupHtml(e){
  const title=e.title_cn||e.title_en||e.summary_cn||'（无标题）';
  const sub='🛃政策'+(e.action_type?' · '+e.action_type:'');
  return '<div style="min-width:260px">'+
   '<b style="font-size:14px">'+esc(title)+'</b> <span style="color:#8493ab">'+esc(sub)+'</span><br>'+
   esc(e.country_cn)+(e.region?(' · '+esc(e.region)):'')+' | '+esc(e.event_date)+
   ' <span style="color:#60a5fa">🛃政策</span><br>'+
   chip(e.impact_code||'none','影响 '+(e.impact_level||'未研判'))+' '+
   chip('none',e.verification_status)+'<br>'+
   '<span style="color:#b9c6dd">'+esc(e.summary_cn||'')+'</span>'+
   (e.impact_type?'<br><span style="color:#8493ab">影响类型: '+esc(e.impact_type)+(e.china_relevance?' · '+esc(e.china_relevance):'')+'</span>':'')+
   (e.impact_rationale?'<br><span style="color:#b9c6dd">依据: '+esc(e.impact_rationale)+'</span>':'')+
   (e.dimension_scores&&Object.keys(e.dimension_scores).length?'<br><span style="color:#8493ab">四维: '+esc(Object.entries(e.dimension_scores).map(([k,v])=>k+' '+v).join(' / '))+(e.impact_score!=null?' → '+esc(e.impact_score)+'分':'')+'</span>':'')+
   (e.recommended_action?'<br><span style="color:#8493ab">建议动作: '+esc(e.recommended_action)+'</span>':'')+
   (e.source_url&&safeUrl(e.source_url)?'<br>来源: <a href="'+esc(safeUrl(e.source_url))+'" target="_blank" rel="noopener noreferrer">'+esc(e.source_name||'链接')+'</a>':'')+
   '</div>';
}

function renderMap(evts){
  if(!MAP_READY)initMap();
  MAP.invalidateSize();
  MARKERS.clearLayers();
  const pts=[];
  evts.forEach(e=>{
    if(e.lat==null)return;
    const c=RISK_COLOR[e.impact_code===null||e.impact_code===undefined?'null':e.impact_code];
    L.circleMarker([e.lat,e.lon],{radius:7,color:c,weight:1.5,fillColor:c,fillOpacity:.55})
     .bindPopup(popupHtml(e)).addTo(MARKERS);
    pts.push([e.lat,e.lon]);
  });
  if(pts.length)MAP.fitBounds(pts,{padding:[40,40],maxZoom:6});
}

function renderTable(){
  const cat=$('#fCat').value,risk=$('#fRisk').value,st=$('#fStatus').value,
        impactType=$('#fImpactType').value, action=$('#fAction').value,
        days=+$('#fDays').value,q=$('#fQ').value.trim().toLowerCase();
  const limit=days?Date.now()-days*864e5:0;
  const rows=EVENTS.filter(e=>{
    if(cat&&e.policy_domain!==cat)return false;
    const lv=e.impact_code||'none';
    if(risk&&lv!==risk)return false;
    if(action&&e.action_type!==action)return false;
    if(impactType&&e.impact_type!==impactType)return false;
    if(st&&e.verification_status!==st)return false;
    if(limit&&new Date(e.event_date).getTime()<limit)return false;
    if(q&&!(JSON.stringify(e).toLowerCase().includes(q)))return false;
    return true;
  });
  const order={'立即关注':0,'持续观察':1,'常规记录':2};
  const act={'收紧':0,'调整':1,'放松':2,'恢复':3};
  const impactOrder={'高影响':0,'中影响':1,'低影响':2};
  rows.sort((a,b)=>((act[a.action_type]??9)-(act[b.action_type]??9))||
                   ((impactOrder[a.impact_level]??3)-(impactOrder[b.impact_level]??3)));
  $('#rowCount').textContent=rows.length+' 条';
  $('#tbody').innerHTML=rows.map(e=>{
    const name=e.title_cn||e.title_en||e.summary_cn||'（无标题）';
    const products=Array.isArray(e.products)?e.products.join('、'):
                   (e.products?String(e.products):'')||e.disease_name_cn||'-';
    const effective=e.date_invalid?'日期异常':(e.effective_date||e.event_date||'-');
    const srcHref=safeUrl(e.source_url);
    return '<tr>'+
    '<td><b>'+esc(name)+'</b></td>'+
    '<td>'+esc(e.action_type||'-')+'</td>'+
    '<td>'+esc(e.policy_domain||'-')+'</td>'+
    '<td>'+esc(e.country_cn)+(e.region?' · '+esc(e.region):'')+'</td>'+
    '<td>'+esc(products)+'</td>'+
    '<td>'+esc(effective)+'</td>'+
    '<td>'+esc(e.policy_status||'已生效')+'</td>'+
    '<td>'+chip('none',e.verification_status)+'</td>'+
    '<td>'+chip(e.impact_code||'none',(e.impact_type||'未研判')+'·'+(e.impact_level||'未研判'))+'</td>'+
    '<td>'+(srcHref?'<a href="'+esc(srcHref)+'" target="_blank" rel="noopener noreferrer">'+esc(e.source_name||'链接')+'</a>':'-')+
    (e.cross_count?' <span style="color:#8493ab">+'+e.cross_count+'</span>':'')+'</td>';
  }).join('');
}

async function loadReports(){
  const items=await jget('/api/reports');
  const mds=items.filter(i=>i.name.endsWith('.md'));
  $('#reportList').innerHTML=mds.map(i=>{
    const base=i.name.replace('.md','');
    const dl=items.filter(x=>x.name.startsWith(base)&&!x.name.endsWith('.md'))
      .map(x=>'<a class="dl" href="/api/report-file/'+esc(x.name)+'">'+esc(x.name.split('.').pop())+'</a>').join(' ');
    return '<div data-name="'+esc(i.name)+'"><span>'+esc(i.name.replace('-policy-report.md','').replace('-daily-report.md',''))+'</span><span>'+dl+'</span></div>';
  }).join('')||'<div>暂无日报</div>';
  $('#reportList').querySelectorAll('div[data-name]').forEach(d=>d.onclick=()=>{
    $('#reportList').querySelectorAll('div').forEach(x=>x.classList.remove('on'));
    d.classList.add('on');
    fetch('/api/report/'+d.dataset.name).then(r=>r.text()).then(t=>{
      $('#mdView').innerHTML=window.marked?marked.parse(t):'<pre style="white-space:pre-wrap">'+esc(t)+'</pre>';
    });
  });
  if(mds.length)$('#reportList').querySelector('div[data-name]').click();
}

function toast(msg,ok){
  const t=$('#toast');t.textContent=msg;t.style.display='block';
  t.style.borderLeftColor=ok?'#52c41a':'#ff4d4f';
  setTimeout(()=>t.style.display='none',3500);
}

async function refresh(){
  // 两个接口各自隔离(2026-11-21 修复): 原实现是裸 Promise.all —— 任一接口
  // 500/超时, 整个 refresh 中断, 统计/台账/**地图**一个都不渲染, 页面看起来
  // 就是"地图无法显示"且无任何提示。现在分块兜底: 哪个成功渲染哪个,
  // 全挂才提示, 已渲染的部分不动。
  let s=null,ev=null,failed=false;
  try{s=await jget('/api/summary');}catch(e){failed=true;console.warn('summary error',e);}
  try{ev=await jget('/api/events');}catch(e){failed=true;console.warn('events error',e);}
  if(s)renderStats(s);
  if(ev){EVENTS=ev;
    try{renderTable();}catch(e){console.warn('table error',e);}}
  try{renderMap(evtsFiltered());}catch(err){console.warn('map error',err);}
  if(failed)toast('部分面板数据加载失败(接口异常), 显示的可能是上次结果',false);
}
function evtsFiltered(){return EVENTS;}

$('#genBtn').onclick=async()=>{
  const b=$('#genBtn');b.disabled=true;b.textContent='⏳ 生成中…';
  const log=$('#genLog');log.style.display='block';
    log.innerHTML='<b>正在生成今日政策日报(Markdown / Excel / Word)…</b>';
  try{
    const r=await fetch('/api/generate',{method:'POST'});
    const j=await r.json();
    if(j.ok){
      const m=(j.log.match(/本期: ([^\n]+)/)||[])[1]||'';
      log.innerHTML='<b style="color:#52c41a">✅ 日报已更新</b>'+(m?' — '+esc(m):'')+
        '<details style="margin-top:6px"><summary style="cursor:pointer;color:#8493ab;font-size:12px">运行日志</summary>'+
        '<pre style="white-space:pre-wrap;margin:6px 0 0;font:11px/1.5 Consolas,monospace;color:#9fb4d8">'+esc(j.log||'')+'</pre></details>';
      toast('日报已更新',true);
      await refresh();
    }else{
      log.innerHTML='<b style="color:#ff4d4f">❌ 生成失败(返回码 '+esc(j.returncode)+')</b>'+
        '<details style="margin-top:6px" open><summary style="cursor:pointer;color:#8493ab;font-size:12px">运行日志</summary>'+
        '<pre style="white-space:pre-wrap;margin:6px 0 0;font:11px/1.5 Consolas,monospace;color:#9fb4d8">'+esc(j.log||'')+'</pre></details>';
      toast('生成失败, 展开"运行日志"查看原因',false);
    }
  }catch(e){
    log.innerHTML='<b style="color:#ff4d4f">❌ 请求失败: '+esc(String(e))+'</b>';
    toast('请求失败',false);
  }
  b.disabled=false;b.textContent='⚙ 生成今日政策日报(Word / Excel / Markdown)';
};

document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  t.classList.add('active');
  ['map','list','reports'].forEach(id=>$('#tab-'+id).hidden=(t.dataset.tab!==id));
  if(t.dataset.tab==='map'){if(MAP_READY)MAP.invalidateSize();if(SCS)SCS.invalidateSize();}
  if(t.dataset.tab==='reports')loadReports();
});
['fCat','fRisk','fImpactType','fAction','fStatus','fDays'].forEach(id=>$('#'+id).onchange=renderTable);
$('#fQ').oninput=renderTable;

refresh();
setInterval(async()=>{try{const s=await jget('/api/summary');renderStats(s);}catch(e){/* 下个周期再试 */}},300000);
</script>
</body>
</html>"""


def main():
    import argparse
    ap = argparse.ArgumentParser(description="疫见全球 · 疫情雷达面板")
    ap.add_argument("--host", default=os.environ.get("DASHBOARD_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("DASHBOARD_PORT", "8000")))
    args = ap.parse_args()
    print("疫见全球 · 疫情雷达: http://%s:%d  (数据: %s)" % (args.host, args.port, DATA_DIR))
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
