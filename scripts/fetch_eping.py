#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""疫见全球 · ePing 通报骨干(2026-10-31 挂接)—— WTO 官方 API 确定性取数

为什么要有它(2026-10-31 用户拍板): 47 个国别源是「各国网站首页捞新闻」,
入口质量与站点可用性都不可控(17 死源 + 28 假活的实证)。WTO ePing 的
SPS/TBT 通报**本身就是政策法规变化的官方载体**(成员国政府主动通报的措施
草案/最终稿), 一个上游确定性覆盖全部 WTO 成员 —— 这是 measures 面的骨干。

数据源: WTO 官方 API `https://api.wto.org/eping`(开放规格 eping.yaml):
  · GET /notifications/search —— 按 distributionDateFrom/To + countryIds 检索,
    分页(pageSize max 100); 通报自带 title/description/productsFreeText/
    keywords/documentSymbol/notifiedDocumentLink(通报 PDF 直链);
  · GET /members —— 成员码表(countryIds 用 value 字段, 如 C840=美国);
  · 认证: 请求头 Ocp-Apim-Subscription-Key=$EPING_API_KEY(key 放 ~/.hermes/.env,
    **永不入库**, 与 WECHAT_WEBHOOK 同纪律)。

与管线的衔接(不另起口径):
  · 落盘 data/raw/<日期>/eping.json —— 形状就是 API 原始 {items:[...]},
    `parse_eping.py eping.json` 直接可消费(_from_json 本来就认 items 形状);
  · --archive: 经 parse_eping 的同款预筛(_dist/_pdf/_kw/_is_action, 单一来源)
    → 把**API 返回的通报元数据**(title/description/文号/日期/直链)综合成
    通知档案 HTML → collect.py 落盘(溯源链第一环, wto.org 在官方域白名单)
    → candidates.jsonl 追加(source_name=wto-eping, country_en 按成员反查);
  · 只存有 notifiedDocumentLink PDF 直链的通报(溯源硬要求: source.url 必须
    落到真实原文; 无直链的 Addenda 留在 eping.json 当线索)。

红线: **中国成员码被刻意排除** —— 中国自身措施不入台账(AGENTS.md 红线);
非 WTO 成员(塞尔维亚/阿塞拜疆/朝鲜)与聚合站标签自动跳过并留痕。

用法:
  python scripts/fetch_eping.py --date 2026-10-31                # 只拉取+落盘
  python scripts/fetch_eping.py --date 2026-10-31 --archive      # 拉取+预筛+存档
  python scripts/fetch_eping.py --date 2026-10-31 --days 3       # 收窄窗口
  python scripts/fetch_eping.py --selftest                        # 离线自检(不联网)
退出码: 0=跑完; 2=参数/环境错误(key 缺失/无效)。run_scan.sh 里 fail-open 调用,
ePing 故障不阻塞国别源主取数。
"""
import argparse
import datetime
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from normalize import DATA_DIR
import scan_targets
import collect as collect_mod
import parse_eping

API_BASE = "https://api.wto.org/eping"
PAGE_SIZE = 100
PAGE_CAP = 20                 # 单次运行最多 20 页(2000 条) —— 防御性上限
MEMBERS_TTL_DAYS = 7
API_TIMEOUT = 30

# watch 国别标签(_pick 的 en) → WTO 成员名匹配(对 /members 的 name 归一后 re.search)。
# 欧盟成员(波兰/罗马尼亚)与欧盟委员会统一映射 European Union —— WTO 里以欧盟为成员。
# 刻意不配: China WTO/TBT-SPS notification portals(中国自身措施不入台账, 红线)、
# Eurasian Economic Commission / Germany FLI TSIS / IPPC / WTO ePing(聚合站标签)、
# Serbia / Azerbaijan / North Korea(非 WTO 成员)—— 未匹配标签一律打印留痕, 不算错。
MEMBER_ALIASES = {
    "Argentina": r"^argentina$",
    "Australia": r"^australia$",
    "Bolivia": r"^bolivia",
    "Bosnia and Herzegovina": r"^bosnia",
    "Brazil": r"^brazil$",
    "Bahrain": r"^bahrain",
    "Canada": r"^canada$",
    "Chile": r"^chile$",
    "Chinese Taipei": r"^chinese taipei$",
    "Colombia MinAgricultura": r"^colombia",
    "Dominican Republic": r"^dominican rep",
    "Ecuador": r"^ecuador$",
    "Egypt": r"^egypt$",
    "El Salvador": r"^el salvador",
    "Honduras": r"^honduras$",
    "India": r"^india$",
    "Indonesia": r"^indonesia$",
    "Israel": r"^israel$",
    "Japan": r"^japan$",
    "Jordan": r"^jordan$",
    "Kazakhstan": r"^kazakhstan$",
    "Kuwait": r"^kuwait",
    "Laos": r"^lao\b|^lao people",
    "Malaysia": r"^malaysia$",
    "Mexico": r"^mexico$",
    "Mongolia": r"^mongolia$",
    "Montenegro": r"^montenegro$",
    "Morocco": r"^morocco$",
    "Myanmar": r"^myanmar",
    "New Zealand": r"^new zealand$",
    "Nicaragua": r"^nicaragua$",
    "North Macedonia": r"^north macedonia",
    "Norway": r"^norway$",
    "Oman": r"^oman$",
    "Panama": r"^panama$",
    "Qatar": r"^qatar$",
    "Paraguay": r"^paraguay$",
    "Peru": r"^peru$",
    "European Commission SANTE": r"^european union",
    "Poland": r"^european union",
    "Romania": r"^european union",
    "Philippines": r"^philippines$",
    "Russia": r"^russian federation",
    "Saudi Arabia": r"^saudi",
    "South Africa": r"^south africa$",
    "South Korea": r"^republic of korea|^korea, rep",
    "Switzerland": r"^switzerland$",
    "Thailand": r"^thailand$",
    "Turkey": r"^turkiye|^turkey$",
    "Ukraine": r"^ukraine$",
    "United Arab Emirates": r"^united arab emirates$",
    "United Kingdom": r"^united kingdom$",
    "United States": r"^united states",
    "Uruguay": r"^uruguay$",
    "Vietnam": r"^viet nam|^vietnam$",
}


def _api_get(path, params, key):
    """GET 一个 API 端点, 返回解析后的 JSON。401/403 给出可行动的报错。"""
    url = "%s%s?%s" % (API_BASE, path, urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"Ocp-Apim-Subscription-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        if exc.code in (401, 403):
            raise SystemExit("[fetch_eping][错误] EPING_API_KEY 无效或未订阅 ePing API "
                             "(HTTP %s) —— 去 apiportal.wto.org 检查订阅。%s" % (exc.code, body))
        if exc.code == 429:
            print("[fetch_eping][WARN] 429 限流, 退避 30s 后重试一次", file=sys.stderr)
            time.sleep(30)
            with urllib.request.urlopen(req, timeout=API_TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        raise SystemExit("[fetch_eping][错误] API HTTP %s: %s" % (exc.code, body))


def _load_members(data_dir, key):
    """拉成员码表, 缓存 data/eping-members.json(TTL 7 天)。返回原始列表。"""
    cache = os.path.join(data_dir, "eping-members.json")
    if os.path.isfile(cache):
        age_days = (time.time() - os.path.getmtime(cache)) / 86400.0
        if age_days < MEMBERS_TTL_DAYS:
            with open(cache, encoding="utf-8") as f:
                return json.load(f)
    data = _api_get("/members", {"language": "1"}, key)
    members = data if isinstance(data, list) else data.get("items") or data.get("value") or []
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(members, f, ensure_ascii=False)
    return members


def match_members(labels, members):
    """watch 国别标签 → WTO 成员码。返回 (映射 {label: code}, 反查 {code: label}, 未匹配标签集)。

    反查表: 一个成员被多个标签映射(如欧盟 ← SANTE/Poland/Romania)时取字典序
    最先的标签, 保证 candidates 的 country_en 确定性。
    """
    matched, unmatched = {}, set()
    for label in sorted(labels):
        pat = MEMBER_ALIASES.get(label)
        if not pat:
            unmatched.add(label)
            continue
        rx = re.compile(pat)
        hit = None
        for m in members:
            name = str(m.get("text") or m.get("name") or m.get("description") or m.get("member") or "")
            if rx.search(parse_eping._fold(name)):
                hit = str(m.get("value") or m.get("id") or m.get("code") or "")
                break
        if hit:
            matched[label] = hit
        else:
            unmatched.add(label)
    reverse = {}
    for label in sorted(matched):
        reverse.setdefault(matched[label], label)
    return matched, reverse, unmatched


def search_notifications(date_str, days, codes, key, member_param="comma"):
    """按窗口 + 成员检索通报, 翻页拉全, 按 id 去重。"""
    d = datetime.date.fromisoformat(date_str)
    params = {
        "language": "1",
        "distributionDateFrom": (d - datetime.timedelta(days=days - 1)).isoformat(),
        "distributionDateTo": d.isoformat(),
        "pageSize": str(PAGE_SIZE),
    }
    if member_param == "repeat":
        tail = "".join("&countryIds=%s" % urllib.parse.quote(c) for c in codes)
    else:
        params["countryIds"] = ",".join(codes)
        tail = ""
    items, seen = [], set()
    for page in range(1, PAGE_CAP + 1):
        data = _api_get("/notifications/search", dict(params, page=str(page)), key)
        batch = data.get("items") or []
        for rec in batch:
            rid = str(rec.get("id") or rec.get("documentSymbol") or "")
            if rid and rid not in seen:
                seen.add(rid)
                items.append(rec)
        total = int(data.get("totalCount") or len(items))
        if len(items) >= total or not batch:
            break
    return items


def synth_html(rec):
    """把 API 通报元数据综合成档案 HTML(title/description/文号/日期/直链)。

    description 是 WTO API 原文(HTML 片段) —— **逐字保留**(转义还原一次),
    溯源链上抽取段的 source.quote 必须出自这份原文。

    2026-11-04(P0-1): Add./Corr./Rev. 类通报没有 PDF 附件, 直链用官方通报文档
    (linkToNotification), 存档里如实标注"official document"而不是空着的
    "official PDF" —— 溯源链上不能出现编造的地址。
    """
    sym = str(rec.get("documentSymbol") or "").strip()
    title = str(rec.get("title") or "").strip() or sym or "WTO notification"
    desc = html.unescape(str(rec.get("description") or ""))
    links = [l for l in str(rec.get("notifiedDocumentLink") or "").split(",") if l.strip()]
    kw = parse_eping._kw(rec)
    if links:
        link_label = "official PDF"
        link_text = " , ".join(_clean(l) for l in links)
    else:
        link_label = "official document"
        link_text = _clean(parse_eping._doc_link(rec))
    return ("<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>%s</title></head>"
            "<body><h1>%s</h1>"
            "<p>documentSymbol: %s</p>"
            "<p>notifyingMember: %s | area: %s | type: %s</p>"
            "<p>distributionDate: %s | commentDeadline: %s</p>"
            "<p>products: %s</p>"
            "<p>keywords: %s</p>"
            "<p>%s: %s</p>"
            "<div>%s</div>"
            "<p>(source: WTO ePing API api.wto.org/eping —— 通报元数据存档, "
            "原文以上述链接为准)</p></body></html>"
            % (_clean(title), _clean(title), _clean(sym), _clean(rec.get("notifyingMember") or ""),
               _clean(rec.get("area") or ""), _clean(rec.get("notificationType") or ""),
               _clean(parse_eping._dist(rec) or ""), _clean(str(rec.get("commentDeadlineDate") or "")[:10]),
               _clean(rec.get("productsFreeText") or ""), _clean(kw),
               link_label, link_text, desc))


def _clean(s):
    return re.sub(r"\s+", " ", (s or "").replace('"', "」").replace("`", "").replace("$", "")).strip()


# TBT 面的**检疫**放行白名单: TBT 通报默认剔除(动植物检疫红线), 只有命中真
# 检疫词的才放行。匹配 title + kw + productsFreeText(词根式, _fold 去音标后
# in 匹配)。
#
# 2026-11-02 收紧(用户拍板「只保留动植物检疫主线, 食品类不要」): 原白名单把
# 农药(pesticid)/残留(residue, maximum residue, mrl)/兽医(veterinar)/饲料
# (feed additive)全放行了 —— 这些是**食品安全**口径, 不是动植物检疫。实测这批
# 通报是 ePing 面的高产项(欧盟苯嘧啶不续批、各国 MRL 修订), 大量挤占动检
# 通报的名额并进了日报。现按「检疫主线」重列:
#   · 保留: phytosanitar(植物检疫) / zoosanit(动物卫生) / quarantine(检疫) /
#     animal health / plant health / 有害生物与疫区 / 证书与准入程序类。
#   · 剔除: 农药残留 MRL / 兽药残留 / 饲料与食品添加剂 / 宠物食品 / 种子种苗
#     非检疫类(fertiliz 肥料等农业投入品一并剔除)。
#
# 判定顺序很重要: **先查食品黑名单再查检疫白名单** —— 「农药残留限量 + 检疫
# 证书」这类通报两边都命中, 黑名单优先才能真正挡住。
#
# 仍保留 fail-open: area 字段缺失时不判 TBT(防形状漂移静默清空整个 ePing 面),
# 剔除计数打印留痕。
QUARANTINE_TBT_HINTS = (
    "phytosanitar", "zoosanit", "quarantine", "animal health", "plant health",
    "biosecurity", "plant pest", "pest control", "epidemic", "eradication",
    "infestation", "carcinogen", "contaminat", "surveillance", "inspec",
    "certificat", "phytosanitary certificate", "veterinary certificate",
    # 检疫专有程序词(2026-11-02 补): 「进口许可」「进境」这类是检疫程序主线,
    # 不补会让「进口许可(import permit)」「动物源产品进境要求」被误剔 ——
    # 误剔真检疫通报的代价与漏放食安通报同样大。
    "import permit", "pre-clearance", "border inspection", "animal origin",
)

# 食品/饲料/农业投入品黑名单 —— 优先于上面的检疫白名单判定。
# 命中即剔除, 不管它是否同时命中检疫词(「农药残留限量 + 检疫证书」要挡住)。
#
# ⚠️ **不收 "food safety"**: WTO SPS 通报的 keywords 字段里, "Food safety" 是
# WTO 自己的**主题分类标签**(与 "Pesticides"/"Veterinary drugs" 同级), 几乎
# 每条动检通报都挂着它 —— 把它当食品信号会把真检疫通报整片误剔
# (2026-11-02 自检实测: 一条"植物检疫证书要求"通报因 kw=Food safety 被剔)。
# 标签 ≠ 内容: 判定只看**标题与产品字段**(通报实际讲什么), 不看 kw 分类标签。
FOOD_TBT_BLOCK = (
    "pesticid", "residue", "maximum residue", " mrl", "mrl ",
    "veterinar", "feed additive", "feedstuff", "pet food", "petfood",
    "food additive", "nutrition", "dietary",
    "fertiliz", "fertilis", "veterinary drug", "veterinary medicine",
    "meat product", "dairy", "beverage", "supplement",
)


def _is_tbt(rec):
    """TBT 通报判定(默认剔除; 命中检疫词表且不命中食品黑名单才放行)。

    ePing 按 watch 成员拉的是 SPS+TBT 两种通报, TBT(技术性贸易壁垒)面多数是
    汽车/药品/能源/频谱/消费品标签 —— 与动植物检疫无关(2026-10-31 生产实测:
    越南药品法/汽车组装进口、美国原油天然气/频谱扩容混进日报)。2026-11-02
    再收紧: 原白名单放行的农药/残留/MRL/饲料/宠物食品属**食品安全**口径,
    一并剔除(用户拍板: 只保留动植物检疫主线)。

    判定顺序: 食品黑名单优先 → 检疫白名单放行 → 其余剔除。

    **判定只看标题与产品字段, 不看 kw**: kw 是 WTO 的主题分类标签
    ("Food safety" 几乎每条动检通报都挂), 用它判会把真检疫通报整片误剔。

    area 字段缺失时不是 TBT(fail-open, 防形状漂移静默清空整个 ePing 面),
    剔除计数打印留痕。
    """
    if str(rec.get("area") or "").strip().upper() != "TBT":
        return False
    raw = rec.get("raw") or {}
    hay = parse_eping._fold("%s %s" % (rec.get("title") or "",
                                       raw.get("productsFreeText") or ""))
    # 食品/饲料黑名单优先: 命中即剔除, 不给检疫白名单豁免权。
    if any(h in hay for h in FOOD_TBT_BLOCK):
        return True
    return not any(h in hay for h in QUARANTINE_TBT_HINTS)


def _passes_prescreen(r):
    """存档前的动作预筛: SPS 面免关键词预筛(2026-12-19), 其余照旧。

    为什么 SPS 不再过 `_is_action`(全成员 30 天实测, 截止 2026-12-19):
    201 条 SPS 通报里有 102 条被关键词预筛丢掉, 其中多数是食品类(丢得对, 下游
    食品闸门也会拒), 但**至少 9 条是真检疫政策** —— 菲律宾 BAI 备忘录通函实施
    推迟、萨尔瓦多《植物卫生条例》《动物卫生条例》、泰国 DLD 非洲猪瘟/禽流感
    恢复程序(两份)、智利第 11.094 号决议(进境样品与产品管制)、摩尔多瓦动物卫生
    证书样式与准入国家名单。共同点: 标题是法规名/标准名/文号, 不含任何既有动作
    词; NEGATIVE_HINTS 里的 "notification of"/"circular" 还会把通函类正面命中
    成"非措施"。丢弃不留痕, 事后无从发现。

    SPS 通报按定义就是卫生与植物检疫措施 —— 整面都是本系统的采集对象, 食品类
    由下游确定性闸门(scope_guard)与 LLM 挡。预筛是 Agent 时代省 token 的产物,
    现在每份只是一次直连调用, 且窗口内同一份文档只判一次(台账过滤 + 已拒记忆)。
    TBT 面不变: 仍走「食品黑名单 → 检疫白名单」(`_is_tbt`)加本预筛。
    area 字段缺失时保持旧行为(fail-open 由 _is_action 决定), 不因形状漂移整面放开。
    """
    if str(r.get("area") or "").strip().upper() == "SPS":
        return True
    return parse_eping._is_action(r)


def archive_items(items, date_str, raw_dir, max_archives_per_day, archive_lock):
    """预筛 + 存档 + 追加候选。返回 (存档数, 预筛数, 触顶?)。"""
    json_path = os.path.join(raw_dir, "eping.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False)
    recs = parse_eping._from_json(json_path)
    chosen = [r for r in recs if r["url"] and r["dist"] and _passes_prescreen(r)]
    # 留痕: SPS 面有多少条是旧版关键词预筛会丢掉的(可见性 —— 这道闸曾经静默丢真政策)
    n_sps_rescued = sum(1 for r in chosen
                        if str(r.get("area") or "").strip().upper() == "SPS"
                        and not parse_eping._is_action(r))
    if n_sps_rescued:
        print("[fetch_eping] SPS 免关键词预筛: %d 条标题无动作词(旧版会被丢)" % n_sps_rescued)
    tbt_n = sum(1 for r in chosen if _is_tbt(r))
    chosen = [r for r in chosen if not _is_tbt(r)]
    if tbt_n:
        print("[fetch_eping] TBT 通报剔除 %d 条(动植物检疫红线, 只收 SPS)" % tbt_n)
    # 配额有限: 有 PDF 附件的通报先存(可溯源到原文 PDF), 无附件的 Add./Corr.
    # 往后排 —— 它们的存档正文只有通报元数据综合, 价值次一级, 但不能丢
    # (P0-1: 泰国暂停进口令这类真政策就藏在里面)。排序稳定, 同组保持原序。
    chosen.sort(key=lambda r: 0 if r.get("_has_pdf") else 1)
    n_add = sum(1 for r in chosen if not r.get("_has_pdf"))
    if n_add:
        print("[fetch_eping] 无 PDF 附件通报(Add./Corr./Rev., 回退官方文档直链) %d 条" % n_add)
    # 当日已存过的 URL 去重(重跑不重复占配额; 抽取段另有 done_urls 去重)
    done = set()
    cand_path = os.path.join(raw_dir, "candidates.jsonl")
    if os.path.isfile(cand_path):
        with open(cand_path, encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line).get("url"))
                except ValueError:
                    pass

    tmp_dir = tempfile.mkdtemp(prefix="radar-eping-")
    n_arch = 0
    capped = False
    try:
        for rec in chosen:
            if rec["url"] in done:
                continue
            if max_archives_per_day and \
                    collect_mod.count_archives(raw_dir) >= max_archives_per_day:
                capped = True
                break
            tmp_path = os.path.join(tmp_dir, "eping-%s-%s.html"
                                    % (hashlib_tag(rec["sym"]), uuid_hex()))
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(synth_html(rec["raw"]))
            with archive_lock:
                p = subprocess.run(
                    [sys.executable, os.path.join(REPO, "scripts", "collect.py"),
                     "--file", tmp_path, "--url", rec["url"], "--title", rec["title"][:80],
                     "--kind", "html", "--date", date_str,
                     "--max-archives-per-day", str(max_archives_per_day)],
                    capture_output=True, text=True, timeout=60)
            out = (p.stdout or "") + (p.stderr or "")
            if p.returncode != 0:
                if "[拒绝]" in out:
                    capped = True
                    break
                print("[fetch_eping][WARN] collect 失败(%s): %s" % (rec["sym"], _clean(out)[:80]))
                break     # collect 崩了多半系统性(磁盘/权限), 停止本轮存档
            n_arch += 1
            with archive_lock:
                with open(cand_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "title": (rec["title"] or rec["sym"] or "")[:120],
                        "url": rec["url"],
                        "country_en": rec.get("_country_en") or rec["member"],
                        "publish_date": rec["dist"],
                        "source_name": "wto-eping",
                        "brief": "",
                        "topics": [],
                    }, ensure_ascii=False) + "\n")
    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return n_arch, len(chosen), capped


def hashlib_tag(s):
    import hashlib
    return hashlib.sha1((s or "").encode("utf-8")).hexdigest()[:10]


def uuid_hex():
    import uuid
    return uuid.uuid4().hex[:8]


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# .env 路径可覆盖(与 push_scope.HERMES_ENV_PATH 同纪律): 默认 ~/.hermes/.env,
# 测试与隔离环境可指向别处。
#
# 为什么必须可覆盖(2026-11-02 实测): 路径硬编码时, 任何"断言无 key 时的行为"
# 的用例都会在本机与生产 VPS 上**真的读到 ~/.hermes/.env 里的 key** —— 那两台
# 机器都配了 EPING_API_KEY。于是用例不是断言"无 key 报错", 而是**真的去调
# WTO API**(耗配额、留网络请求), 最后 rc=0 ≠ 2 失败。
# 仓库在 push_scope 上早就踩过同款坑(HERMES_ENV_PATH 就是为此加的), 这里对齐。
HERMES_ENV_PATH = os.path.join(os.path.expanduser("~"), ".hermes", ".env")


def _load_env_key():
    """从 .env 补载 EPING_API_KEY(已存在的同名变量**不覆盖**)。

    与 push_scope.load_hermes_env 同纪律: 只补这一个键, 不把 .env 里其它
    密钥带进进程。两个入口都靠它:
      · 人工直跑(什么都不加载);
      · run_scan.sh 管线路径 —— 它 source .env 但未 set -a, 变量不导出给
        子进程(2026-10-31 实测: 挂接点检查到 key, python 却拿不到)。
    """
    if os.environ.get("EPING_API_KEY"):
        return True
    path = HERMES_ENV_PATH
    if not os.path.isfile(path):
        return False
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "EPING_API_KEY" and v.strip():
                    os.environ["EPING_API_KEY"] = v.strip().strip('"').strip("'")
                    return True
    except OSError:
        pass
    return False


def _selftest():
    """离线自检: 成员别名匹配 / API 形状解析 / 直链提取 / 综合档案, 不联网。"""
    # 形状对齐 API 实测(2026-10-31 真跑): 成员表只有 value/text 两个字段
    members = [
        {"value": "C840", "text": "United States of America"},
        {"value": "C704", "text": "Viet Nam"},
        {"value": "C032", "text": "Argentina"},
        {"value": "C410", "text": "Republic of Korea"},
        {"value": "C764", "text": "Switzerland"},
        {"value": "U918", "text": "European Union"},
    ]
    labels = ["Vietnam", "United States", "South Korea", "European Commission SANTE",
              "China WTO/TBT-SPS notification portals", "Serbia", "WTO ePing"]
    matched, reverse, unmatched = match_members(labels, members)
    ok = True
    def check(cond, msg):
        nonlocal ok
        print("[selftest] %s → %s" % (msg, "通过" if cond else "失败"))
        ok = ok and cond
    check(matched.get("Vietnam") == "C704", "Vietnam → Viet Nam(C704)")
    check(matched.get("United States") == "C840", "United States → C840")
    check(matched.get("South Korea") == "C410", "South Korea → Republic of Korea")
    check(matched.get("European Commission SANTE") == "U918", "欧盟标签 → European Union(U918)")
    check("China WTO/TBT-SPS notification portals" in unmatched
          and "Serbia" in unmatched and "WTO ePing" in unmatched,
          "中国(红线)/非成员/聚合标签 正确跳过并留痕")
    check(reverse.get("C704") == "Vietnam", "反查表 code → 国别标签")
    # 2026-11-04 (P1-2): ePing 专项 watch 的新成员, 名字→成员码匹配。
    # 2026-11-07 增补 3 国(母本疫区国): 黑山/北马其顿/波黑 —— 均在 WTO 码表。
    members_p12 = [
        {"value": "C604", "text": "Peru"},
        {"value": "C600", "text": "Paraguay"},
        {"value": "C218", "text": "Ecuador"},
        {"value": "C158", "text": "Chinese Taipei"},
        {"value": "C376", "text": "Israel"},
        {"value": "C756", "text": "Switzerland"},
        {"value": "C818", "text": "Egypt"},
        {"value": "C784", "text": "United Arab Emirates"},
        {"value": "C068", "text": "Bolivia, Plurinational State of"},
        {"value": "C504", "text": "Morocco"},
        {"value": "C893", "text": "Montenegro"},
        {"value": "C807", "text": "North Macedonia"},
        {"value": "C070", "text": "Bosnia and Herzegovina"},
        {"value": "C414", "text": "Kuwait, the State of"},
        {"value": "C634", "text": "Qatar"},
        {"value": "C048", "text": "Bahrain, Kingdom of"},
        {"value": "C512", "text": "Oman"},
        {"value": "C400", "text": "Jordan"},
        {"value": "C591", "text": "Panama"},
        {"value": "C558", "text": "Nicaragua"},
        {"value": "C340", "text": "Honduras"},
        {"value": "C222", "text": "El Salvador"},
        {"value": "C214", "text": "Dominican Republic"},
    ]
    m_p12, _rev_p12, unmatched_p12 = match_members(
        ["Peru", "Paraguay", "Ecuador", "Chinese Taipei", "Israel", "Switzerland",
         "Egypt", "United Arab Emirates", "Bolivia", "Morocco",
         "Montenegro", "North Macedonia", "Bosnia and Herzegovina",
         "Kuwait", "Qatar", "Bahrain", "Oman", "Jordan",
         "Panama", "Nicaragua", "Honduras", "El Salvador", "Dominican Republic"],
        members_p12)
    check(len(m_p12) == 23 and not unmatched_p12
          and m_p12.get("Chinese Taipei") == "C158" and m_p12.get("Bolivia") == "C068"
          and m_p12.get("United Arab Emirates") == "C784"
          and m_p12.get("Montenegro") == "C893" and m_p12.get("North Macedonia") == "C807"
          and m_p12.get("Bosnia and Herzegovina") == "C070"
          and m_p12.get("Kuwait") == "C414" and m_p12.get("Bahrain") == "C048"
          and m_p12.get("El Salvador") == "C222" and m_p12.get("Dominican Republic") == "C214",
          "P1-2 二十三个 watch 成员全部匹配到 WTO 成员码")
    sample = {
        "id": "19877", "area": "SPS", "notificationType": "Regular notification",
        "distributionDate": "2016-11-29T00:00:00.0000000+00:00",
        "documentSymbol": "G/SPS/N/USA/1234", "notifyingMember": "United States of America",
        "notifyingMemberCode": "C840",
        "title": "Import ban on beef and poultry products",
        "description": "&lt;p&gt;Establishes provisions governing imports.&lt;/p&gt;",
        "productsFreeText": "Beef; Poultry",
        "keywords": [{"id": 29, "name": "Food safety"}],
        "notifiedDocumentLink": "https://members.wto.org/crnattachments/2016/SPS/USA/16_4900_00_e.pdf",
    }
    tmp = tempfile.mkdtemp(prefix="radar-eping-selftest-")
    try:
        path = os.path.join(tmp, "eping.json")
        sample_tbt = dict(sample, area="TBT", id="19878",
                          documentSymbol="G/TBT/N/USA/5678",
                          title="Draft decree on motor vehicle assembly imports")
        sample_tbt_pest = dict(sample, area="TBT", id="19879",
                               documentSymbol="G/TBT/N/EEC/5679",
                               title="Draft Commission Implementing Regulation concerning "
                                     "the non-renewal of the approval of phenmedipham",
                               notifiedDocumentLink="https://members.wto.org/crnattachments/2016/TBT/EEC/16_4901_00_e.pdf",
                               productsFreeText="Phenmedipham (pesticide active substance)")
        # 2026-11-02 收紧后新增: 真检疫 TBT(植物检疫证书)必须放行 ——
        # 收紧食品类不能连带误剔检疫主线(误剔真通报与漏放食安通报同样有害)。
        sample_tbt_phyto = dict(sample, area="TBT", id="19880",
                                documentSymbol="G/TBT/N/EEC/5680",
                                title="Phytosanitary certificate requirements for plants "
                                      "for import",
                                notifiedDocumentLink="https://members.wto.org/crnattachments/2016/TBT/EEC/16_4902_00_e.pdf",
                                productsFreeText="Plants for planting")
        # 2026-11-04 (P0-1): Add./Corr./Rev. 类通报**本来就没有 PDF 附件**
        # (它们是对已通报文件的补充/更正) —— 实锤丢过 G/SPS/N/THA/807/Add.1
        # (泰国 DLD 暂停进口活禽令)。SPS 面回退官方通报文档直链, TBT 面不回落。
        sample_add = dict(sample, id="121011", area="SPS",
                          documentSymbol="G/SPS/N/THA/807/Add.1",
                          title="The DLD order on temporary suspension of importation or transit "
                                "of live poultry and poultry carcasses from the Netherlands "
                                "to prevent the spread of Highly Pathogenic Avian Influenza",
                          notifiedDocumentLink="",
                          linkToNotification="https://docs.wto.org/imrd/directdoc.asp?"
                                             "DDFDocuments/T/G/SPS/NTHA807A1.docx")
        sample_add_tbt = dict(sample_add, id="120845", area="TBT",
                              documentSymbol="G/TBT/N/TUR/71/Rev.1/Add.1",
                              title="The Turkish Food Codex Communique on Distilled Alcoholic Beverages")
        # 2026-12-19 (A1) 新增两条对照: SPS 法规名标题(无动作词, 真检疫政策, 旧版被
        # 关键词预筛静默丢掉 —— 实锤: 萨尔瓦多《植物卫生条例》) 与 TBT 表单类标题
        # (过了检疫白名单但无动作词, TBT 面照旧不收)。
        sample_sps_law = dict(sample, id="19882", documentSymbol="G/SPS/N/SLV/90",
                              notifyingMember="El Salvador", notifyingMemberCode="C222",
                              title="Reglamento de Sanidad Vegetal (Plant Health Regulations)",
                              description="&lt;p&gt;Reglamento de sanidad vegetal&lt;/p&gt;",
                              productsFreeText="Plants",
                              keywords=[{"id": 30, "name": "Plant health"}],
                              notifiedDocumentLink="https://members.wto.org/crnattachments/2016/SPS/SLV/16_4902_00_e.pdf")
        sample_tbt_form = dict(sample, area="TBT", id="19884",
                               documentSymbol="G/TBT/N/EEC/5690",
                               title="Labelling of plant protection equipment and "
                                     "plant health certificate forms",
                               productsFreeText="Labels",
                               notifiedDocumentLink="https://members.wto.org/crnattachments/2016/TBT/EEC/16_4909_00_e.pdf")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"items": [sample, sample_tbt, sample_tbt_pest, sample_tbt_phyto,
                                 sample_add, sample_add_tbt, sample_sps_law,
                                 sample_tbt_form]}, f)
        recs = parse_eping._from_json(path)
        r = recs[0]
        check(len(recs) == 8, "样本八条都解析")
        check(_is_tbt(recs[1]) and _is_tbt(recs[2]),
              "TBT 默认剔除; 农药类 TBT 同样剔除(2026-11-02 收紧: 农药/残留属食安口径)")
        check(not _is_tbt(recs[3]),
              "真检疫 TBT(植物检疫证书)放行, 收紧食品类不误剔检疫主线")
        check(r["url"].startswith("https://members.wto.org/crnattachments"),
              "_pdf 认 API 的 notifiedDocumentLink")
        check(r["dist"] == "2016-11-29", "_dist 归一 API 的 distributionDate")
        check(r["kw"] == "Food safety", "_kw 对象数组取 name")
        check(parse_eping._is_action(r), "Import ban 标题命中动作词")
        check(recs[1]["area"] == "TBT" and _is_tbt(recs[1]),
              "area 字段随 API 落到记录, TBT 可判")
        check(not _is_tbt(r), "area 缺失时放行(fail-open, 防形状漂移清空 ePing 面)")
        # ---- A1: SPS 面免关键词预筛 ----
        check(not parse_eping._is_action(recs[6]) and _passes_prescreen(recs[6]),
              "SPS 法规名标题无动作词 → 仍存档(A1 免关键词预筛; 旧版静默丢弃)")
        check(not _is_tbt(recs[7]) and not _passes_prescreen(recs[7]),
              "TBT 面照旧要动作词(过检疫白名单≠免预筛)")
        no_area = dict(sample_sps_law)
        no_area.pop("area")
        check(not _passes_prescreen(no_area),
              "area 缺失时不整面放开(保持旧的 _is_action 判定)")
        page = synth_html(sample)
        check("G/SPS/N/USA/1234" in page and "crnattachments" in page
              and "Establishes provisions" in page, "综合档案含文号/直链/原文描述")
        # ---- P0-1: 无 PDF 附件的 Add./Corr./Rev. 通报 ----
        check(recs[4]["url"] == "https://docs.wto.org/imrd/directdoc.asp?"
              "DDFDocuments/T/G/SPS/NTHA807A1.docx",
              "SPS 无 PDF 附件 → 回退官方通报文档直链(不编造 URL)")
        check(recs[4]["_has_pdf"] is False, "无附件通报标记正确(配额排序用)")
        check(parse_eping._is_action(recs[4]),
              "Addendum 标题命中动作词(suspension)→ 不被动作词筛掉")
        check(recs[5]["url"] == "", "TBT 无附件不回落(照旧走 TBT 红线)")
        add_page = synth_html(sample_add)
        check("official document" in add_page and "NTHA807A1.docx" in add_page,
              "无附件通报的存档正文标注官方文档直链")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="ePing 通报骨干(WTO 官方 API 确定性取数)")
    ap.add_argument("--date", default=None, help="业务日期 YYYY-MM-DD(默认东八区今天)")
    ap.add_argument("--days", type=int, default=7, help="回看窗口天数(默认 7, 与旧闻窗同口径)")
    ap.add_argument("--archive", action="store_true", help="预筛后经 collect.py 存档并追加候选")
    ap.add_argument("--max-archives-per-day", type=int, default=0,
                    help="当日存档条数上限(默认 0=不限, 通报本身即政策形状)")
    ap.add_argument("--member-param", choices=("comma", "repeat"), default="comma",
                    help="countryIds 传参形状(规格未写明数组形状, 默认逗号连接, 400 时试 repeat)")
    ap.add_argument("--selftest", action="store_true", help="离线自检(不联网)")
    args = ap.parse_args()

    if args.selftest:
        return _selftest()

    date_str = args.date or (datetime.datetime.utcnow()
                             + datetime.timedelta(hours=8)).date().isoformat()
    _load_env_key()
    key = os.environ.get("EPING_API_KEY")
    if not key:
        print("[fetch_eping][错误] 缺 EPING_API_KEY(~/.hermes/.env 配置) —— 不拉取")
        return 2
    raw_dir = os.path.join(DATA_DIR, "raw", date_str)
    os.makedirs(raw_dir, exist_ok=True)

    # watch 标签 = 配置里**全部国别行**的 en + ePing 专项 watch 国别(2026-11-04, P1-2:
    # 这批国家没有国别源, 只进通报面)。
    # 2026-12-21 修: 原来取 _pick() 的 en —— 标签跟着「今天在扫的源」走, 一个国家的
    # 国别源一退役(track 改 background), 它的 WTO 通报就跟着不拉了(澳、越实测)。
    # 现在按国别行取, 与源轨道脱钩; 详见 scan_targets.country_labels()。
    labels = set(scan_targets.country_labels())
    labels.update(scan_targets.eping_watch_labels())
    members = _load_members(DATA_DIR, key)
    matched, reverse, unmatched = match_members(labels, members)
    if unmatched:
        print("[fetch_eping] 未匹配/跳过的标签(%d): %s"
              % (len(unmatched), ", ".join(sorted(unmatched))))
    if not matched:
        print("[fetch_eping][错误] 没有任何 watch 国别匹配到 WTO 成员 —— 成员码表变了? "
              "看 %s" % os.path.join(DATA_DIR, "eping-members.json"))
        return 2
    print("[fetch_eping] watch 成员 %d 个: %s"
          % (len(matched), ", ".join("%s=%s" % kv for kv in sorted(matched.items()))))

    items = search_notifications(date_str, args.days, sorted(set(matched.values())),
                                 key, args.member_param)
    print("[fetch_eping] 窗口 %s±%dd 拉到通报 %d 条"
          % (date_str, args.days, len(items)))
    if not args.archive:
        with open(os.path.join(raw_dir, "eping.json"), "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False)
        return 0

    # 逐条挂 country_en(成员码反查) —— candidates 的国别归属
    for it in items:
        code = str(it.get("notifyingMemberCode") or "")
        it["_country_en"] = reverse.get(code) or str(it.get("notifyingMember") or "-")
    n_arch, n_chosen, capped = archive_items(
        items, date_str, raw_dir, args.max_archives_per_day, threading.Lock())
    print("[fetch_eping] 动作预筛 %d 条 → 存档 %d 条%s"
          % (n_chosen, n_arch, "(触顶停止)" if capped else ""))
    with open(os.path.join(raw_dir, "search-log.md"), "a", encoding="utf-8") as f:
        f.write("\n## ePing 通报(WTO API) %s\n\n| wto-eping | ePing 通报 | 窗口 %d 天, 拉取 %d, "
                "预筛 %d, 存档 %d |\n"
                % (datetime.datetime.now().strftime("%F %T"), args.days, len(items),
                   n_chosen, n_arch))
    return 0


if __name__ == "__main__":
    sys.exit(main())
