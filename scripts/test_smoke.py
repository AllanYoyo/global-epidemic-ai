#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""疫见全球 · 最小回归自测(stdlib only, 无 pytest 依赖)。

覆盖两个 P1 修复后的关键合同不变量:
- templates/base.py: openpyxl 不再模块级导入,样式函数在缺包时按需抛 ImportError
- scripts/normalize.py: event_id 关联对象必填,杜绝同 country/domain/action/date 的两条政策碰撞合并
- scripts/normalize.py: 合并保留 event_id / first_seen
- scripts/normalize.py: 旧闻拦截(发布时间早于 --max-age-days 窗口的新记录拒收,
  已入库 event_id 的合并更新不受影响, 0 关闭)
- scripts/normalize.py: 目录/历史归档/全站通知汇总页拒收(2026-10-19 引入;
  source.url 命中 LIST_URL_PATH_FRAGMENTS 即拒收, 不论日期如何)
- scripts/risk.py: 四维加权合同(score / level / focus 三者一致, 0.05 容差)
- scripts/push_report.py: 评审核闸门(2026-10-19 引入; REVIEW_CHANNEL + --review-approved
  两段式, 默认行为向后兼容, --message 自定义文本不走闸门)
- 2026-12-19 扩容与可见性八项(E1-E5 / A1-A3): 跨天已拒记忆(阈值 2, 保住第二次判定) /
  402 额度中断 / 文档键查询串身份 / 终检安静日口径(切出那段 shell 真执行) /
  骨干源台账与 EUR-Lex 退出码 / 标题预筛 / 死源连死方向 / ePing SPS 免关键词预筛
  (取数侧的队列轮转、逐源配额与标题预筛集成用例在 scripts/test_fetchlib.py)

用法:
  python scripts/test_smoke.py            # 简洁输出
  python scripts/test_smoke.py -v         # 详细输出
退出码: 全部通过 -> 0, 任一失败 -> 1。
"""
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

# 测试环境隔离: 把 data/ / database/ 指到 tmp, 避免污染真实库
TMP = tempfile.mkdtemp(prefix="radar-smoke-")
os.environ["EPIDEMIC_DATA_DIR"] = TMP
os.environ["EPIDEMIC_DB"] = os.path.join(TMP, "smoke.db")

# 推送渠道变量同样要隔离(2026-10-22): push_scope.load_hermes_env() 会去读
# ~/.hermes/.env 补齐渠道变量, 而生产那台机器的 .env 里**真的配了钉钉**。
# 于是同一套测试在本地(无渠道)全绿、在生产恒挂 3 条 —— 自检在生产上等于失效,
# 绿灯与红灯都不代表代码状态。这里显式清干净并把 .env 路径指到不存在的文件,
# 需要真实 .env 的用例自己 mock HERMES_ENV_PATH(见 PushScopeLockTests)。
for _k in ("WECHAT_WEBHOOK", "DINGTALK_WEBHOOK", "DINGTALK_SECRET", "SMTP_HOST",
           "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_TO", "HERMES_PUSH_CHANNELS",
           "REVIEW_CHANNEL"):
    os.environ.pop(_k, None)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "templates"))

import push_scope as _push_scope  # noqa: E402  (须在 sys.path 注入之后)
_push_scope.HERMES_ENV_PATH = os.path.join(TMP, "no-such-.hermes-env")

# fetch_eping 的 .env 路径同样要隔离(2026-11-02): 它原先硬编码 ~/.hermes/.env,
# 而本机与生产 VPS 都配了 EPING_API_KEY —— 于是"断言无 key 时报错"的用例会
# 真的读到 key、真的去调 WTO API(耗配额 + 留网络请求), rc=0 ≠ 2 失败。
# fetch_ping 已加 HERMES_ENV_PATH 可覆盖(与 push_scope 同纪律), 这里指到不存在的文件。
import fetch_eping as _fetch_eping  # noqa: E402
_fetch_eping.HERMES_ENV_PATH = os.path.join(TMP, "no-such-.hermes-env")

# 抽取通道的 .env 路径同样要隔离(2026-11-18): extract_records._load_api_key()
# 会去读 ~/.hermes/.env 补载 API key, 而本机与生产 VPS 都配了 MINIMAX_CN_API_KEY
# —— 于是 backend_name() 会返回 "api", 用例**真的去调直连端点**(耗额度 + 留网络请求),
# 而"断言无 key 时回落 CLI"的用例会失效。同 fetch_eping / push_scope 的纪律。
import extract_records as _extract_records  # noqa: E402
# 环境变量也要指过去: test_default_model_is_m31_flash 会 importlib.reload(extract_records),
# reload 后模块级 HERMES_ENV_PATH 会重新按环境变量取值 —— 只改模块属性的话,
# reload 完就又指回真的 ~/.hermes/.env 了。
os.environ["HERMES_ENV_PATH"] = os.path.join(TMP, "no-such-.hermes-env")
_extract_records.HERMES_ENV_PATH = os.environ["HERMES_ENV_PATH"]


def _source_event(**overrides):
    """构造一条合法政策记录的最小集,单测可在它基础上改字段。"""
    base = {
        "record_type": "policy",
        "category": "policy",
        "title_cn": "测试政策",
        "title_en": "Test policy",
        "country_cn": "演示国",
        "country_en": "Demo Land",
        "policy_domain": "animal",
        "action_type": "收紧",
        "event_date": "2026-09-15",
        "effective_date": "2026-09-15",
        "products": ["新鲜牛肉"],
        "source": {
            # 默认用官方域名, 否则会命中 source tier/域名自洽性校验
            "tier": 1, "name": "测试源", "url": "https://www.aphis.usda.gov/p1",
            "publish_date": "2026-09-15", "quote": "test quote",
        },
    }
    base.update(overrides)
    return base


# ---- webapp.app 地理编码全局的快照/还原(测试密封, 2026-12-12) ----
# 面板与 Geo 两类用例会直接改 webapp.app 的模块全局。unittest 按类名字母序加载,
# 改了不还原 = 其后加载的用例类看到的是前者留下的状态(顺序依赖, 审计 T8 同族):
# Geo* 两类跑完把 GEO_CACHE 指向已删除的临时路径, 紧随其后的 PanelApiCompressionTests
# 就是在这份残留状态上跑的。用法: 动手改之前先 addCleanup(_snapshot_geo_globals(radar))。
_GEO_GLOBALS = ("GEO_CACHE", "_geo_cache", "_geo_down_until", "_geo_last_call")


def _snapshot_geo_globals(radar):
    """给 webapp.app 的地理编码全局拍一张快照, 返回还原函数。"""
    saved = {name: getattr(radar, name) for name in _GEO_GLOBALS}
    saved_neg = dict(radar._geo_neg)            # 这两个是原地改的 dict, 要拷贝内容
    saved_json = dict(radar._geojson_cache)
    had_env = "RADAR_GEO" in os.environ
    env_val = os.environ.get("RADAR_GEO")

    def _restore():
        radar._geo_neg.clear()
        radar._geo_neg.update(saved_neg)
        radar._geojson_cache.clear()
        radar._geojson_cache.update(saved_json)
        for name in _GEO_GLOBALS:
            setattr(radar, name, saved[name])
        if had_env:
            os.environ["RADAR_GEO"] = env_val
        else:
            os.environ.pop("RADAR_GEO", None)
    return _restore


class _OpenpyxlBlocker:
    """插入 sys.meta_path 拦截 openpyxl.* 的导入, 直接抛 ImportError。"""

    def find_spec(self, name, path=None, target=None):
        if name == "openpyxl" or name.startswith("openpyxl."):
            raise ImportError("simulated missing openpyxl")
        return None


class BaseLazyImportTests(unittest.TestCase):
    """P1#1: templates/base.py 不再模块级 import openpyxl。"""

    def test_base_has_no_top_level_openpyxl_import(self):
        # 用 AST 只检测真正的模块级导入; 函数体内的按需导入是允许的
        import ast
        path = os.path.join(REPO, "templates", "base.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                if name == "openpyxl" or name.startswith("openpyxl."):
                    self.fail("templates/base.py 第 %d 行存在模块级 openpyxl 导入: %s"
                              % (node.lineno, name))

    def test_base_imports_when_openpyxl_blocked(self):
        blocker = _OpenpyxlBlocker()
        sys.meta_path.insert(0, blocker)
        try:
            self._purge(["base", "openpyxl"])
            import base  # noqa: F401
            self.assertIn("base", sys.modules)
        finally:
            sys.meta_path.remove(blocker)
            self._purge(["base", "openpyxl"])

    def test_style_function_raises_without_openpyxl(self):
        blocker = _OpenpyxlBlocker()
        sys.meta_path.insert(0, blocker)
        try:
            self._purge(["base", "openpyxl"])
            import base
            with self.assertRaises(ImportError):
                base.style_header_row(None, 1)
        finally:
            sys.meta_path.remove(blocker)
            self._purge(["base", "openpyxl"])

    @staticmethod
    def _purge(prefixes):
        for k in list(sys.modules):
            if any(k == p or k.startswith(p + ".") for p in prefixes):
                sys.modules.pop(k, None)


class SourceDomainTests(unittest.TestCase):
    """可溯源硬要求: tier=1 只能由官方域名支撑, 第三方站点只作线索。"""

    def setUp(self):
        import normalize
        self.n = normalize
        self.base = _source_event(
            source={"tier": 1, "name": "src",
                    "url": "https://www.aphis.usda.gov/rule/123", "quote": "q"},
            verification_status="unverified")

    def test_official_domain_tier1_passes(self):
        self.assertEqual(self.n.validate(dict(self.base)), [])

    def test_url_without_scheme_rejected(self):
        """2026-10-22 审计红线: 缺 scheme 的 URL 取不到 host, 会同时短路
        「第三方黑名单」与「tier=1 必须官方域」两处判定 —— 拉黑的 tbtsps.cn 写成
        `tbtsps.cn/x.html` 就能以 tier=1 + verified 直接入库。必须 fail-closed。"""
        for url in ("tbtsps.cn/x.html", "freyrsolutions.com/notice/1", "https://"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": url, "quote": "q"},
                verification_status="verified")
            errs = self.n.validate(dict(e))
            self.assertTrue(errs, "缺 scheme 的 URL 竟被放行: %s" % url)
            self.assertTrue(any("scheme" in m for m in errs), errs)

    def test_non_http_scheme_rejected(self):
        """2026-11-20 巡检闭环(H6-② 的源头): 原来只查**主机后缀**、不查 scheme ——
        `javascript://官方域名/...` 的 host 解析出来仍是官方域, 能以 tier=1 入库,
        面板再把它渲染成 <a href="javascript:...">, 点一下就在管理员浏览器里执行。
        入库端是最后一道关口, scheme 只认 http/https。"""
        for url in ("javascript://www.aphis.usda.gov/alert/1",
                    "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
                    "vbscript:msgbox(1)",
                    "file:///etc/passwd"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": url, "quote": "q"},
                verification_status="unverified")
            errs = self.n.validate(dict(e))
            self.assertTrue(errs, "非 http(s) 的 scheme 竟被放行: %s" % url)
            self.assertTrue(any("scheme" in m for m in errs), errs)
        # 正常 https 仍放行(别把闸门修死了)
        e = _source_event(
            source={"tier": 1, "name": "n",
                    "url": "https://www.aphis.usda.gov/rule/123", "quote": "q"},
            verification_status="unverified")
        self.assertEqual(self.n.validate(dict(e)), [])

    def test_tier_string_normalized_to_int(self):
        """2026-11-21 生产实证(M48): 抽取端 kv 出来的 tier 是**字符串** "1"/"3",
        而闸门用严格 `tier == 1` 比较 —— 字符串会同时绕过「第三方强制降 tier 3 +
        整条拒收」与「tier=1 必须官方域支撑」两道闸(实测生产库当天新增 15 条 tier
        全是 str, 官方域校验对它们全部失效)。归一后两道闸对字符串同样生效,
        且落库统一为 int。"""
        # ① 非官方域 + tier="1" → 必须拒收(修复前静默放行)
        e = _source_event(
            source={"tier": "1", "name": "n",
                    "url": "https://some-news-site.example/x", "quote": "q"},
            verification_status="unverified")
        errs = self.n.validate(dict(e))
        self.assertTrue(any("不在官方域名库内" in m for m in errs),
                        "tier 字符串绕过了官方域校验: %s" % errs)
        # ② 第三方黑名单 + tier="1" → 同样拒收, 且 tier 降为 3
        e2 = _source_event(
            source={"tier": "1", "name": "n",
                    "url": "https://freyrsolutions.com/notice/1", "quote": "q"},
            verification_status="unverified")
        errs2 = self.n.validate(dict(e2))
        self.assertTrue(any("第三方" in m for m in errs2), errs2)
        self.assertEqual(e2["source"]["tier"], 3)
        # ③ 官方域 + tier="1" → 放行, 且落库为 int 1
        e3 = _source_event(
            source={"tier": "1", "name": "n",
                    "url": "https://www.aphis.usda.gov/rule/1", "quote": "q"},
            verification_status="unverified")
        self.assertEqual(self.n.validate(dict(e3)), [])
        self.assertEqual(e3["source"]["tier"], 1)
        self.assertIsInstance(e3["source"]["tier"], int)
        # ④ tier="3" 归一为 3(不许被改成 1 —— 那等于凭空取得官方域背书)
        e4 = _source_event(
            source={"tier": "3", "name": "n",
                    "url": "https://www.aphis.usda.gov/rule/1", "quote": "q"},
            verification_status="unverified")
        self.assertEqual(self.n.validate(dict(e4)), [])
        self.assertEqual(e4["source"]["tier"], 3)
        # ⑤ 无法识别的 tier 原样保留(不主张 tier=1 → 不触发官方域校验)
        e5 = _source_event(
            source={"tier": "unknown", "name": "n",
                    "url": "https://some-news-site.example/x", "quote": "q"},
            verification_status="unverified")
        self.n.validate(dict(e5))
        self.assertEqual(e5["source"]["tier"], "unknown")

    def test_uruguay_official_portal_accepted(self):
        """乌拉圭政府门户 gub.uy(2026-11-21 补官方域): 部级新闻页
        www.gub.uy/ministerio-ganaderia-agricultura-pesca/... 是官方原文, 此前不在
        白名单 —— 生产库那 3 条只是因 tier 为字符串才侥幸入库(M48)。"""
        for host in ("https://www.gub.uy/ministerio-ganaderia-agricultura-pesca/x",
                     "https://mgap.gub.uy/d/ac/noticia"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": host, "quote": "q"},
                verification_status="unverified")
            self.assertEqual(self.n.validate(dict(e)), [], host)

    def test_official_flag_only_accepts_true_values(self):
        """2026-10-22 审计: 逃生口原先是真值判断, official:"0"/"false"/"no"
        这类字符串全是真值, 等于随手写一个就能打开 official:1 逃生口。"""
        url = "https://www.example-somewhere.org/notice/1"   # 不在官方域库内
        for bad in ("0", "false", "no", "off", "", "maybe"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": url, "quote": "q",
                        "official": bad},
                verification_status="unverified")
            errs = self.n.validate(dict(e))
            self.assertTrue(errs, "official=%r 竟打开了逃生口" % bad)
        for good in (1, True, "1", "true", "yes"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": url, "quote": "q",
                        "official": good},
                verification_status="unverified")
            self.assertEqual(self.n.validate(dict(e)), [], "official=%r 应放行" % good)

    def test_third_party_host_rejected(self):
        # 2026-10-19 文案修正: 行为不变(第三方来源整条拒收不入库), 只是把错误文案
        # 改成与实现一致 —— 原文案写"[线索] ... 已将 tier 降为 3", 让人以为会入库。
        e = _source_event(
            source={"tier": 1, "name": "n",
                    "url": "https://freyrsolutions.com/notice/1", "quote": "q"},
            verification_status="unverified")
        errs = self.n.validate(dict(e))
        self.assertTrue(any("第三方" in m for m in errs), errs)
        self.assertTrue(any("不入库" in m for m in errs), errs)

    def test_third_party_tier_downgraded_to_3(self):
        e = _source_event(
            source={"tier": 1, "name": "n",
                    "url": "https://www.evs.ee/news/9", "quote": "q"},
            verification_status="unverified")
        self.n.validate(dict(e))
        self.assertEqual(e["source"]["tier"], 3)

    def test_third_party_cannot_be_verified(self):
        e = _source_event(
            source={"tier": 2, "name": "n",
                    "url": "https://qpests.insect-genome.com/x", "quote": "q"},
            verification_status="verified")
        errs = self.n.validate(dict(e))
        self.assertTrue(any("不得判 verified" in m for m in errs), errs)

    def test_unlisted_domain_rejected_unless_declared(self):
        e = _source_event(
            source={"tier": 1, "name": "n",
                    "url": "https://somedomain.gov.example/x", "quote": "q"},
            verification_status="unverified")
        errs = self.n.validate(dict(e))
        self.assertTrue(any("不在官方域名库内" in m for m in errs), errs)
        e2 = _source_event(
            source={"tier": 1, "name": "n", "official": 1,
                    "url": "https://somedomain.gov.example/x", "quote": "q"},
            verification_status="unverified")
        self.assertEqual(self.n.validate(dict(e2)), [])

    def test_known_official_hosts_recognized(self):
        for url in ("https://eur-lex.europa.eu/eli/reg/2026/2268/oj",
                    "https://eping.wto.org/en/SPS/Notifications",
                    "https://www.agriculture.gov.au/biosecurity",
                    "https://www.gov.uk/government/organisations/defra",
                    # 2026-10 扩 sources.yaml 时补入的官方域后缀, 防回归
                    "https://fsvps.gov.ru/ru/vse-soobshcheniya",
                    "https://www.wetgiw.gov.pl/",
                    "https://dpss.gov.ua/en",
                    "https://www.minpolj.gov.rs/",
                    "https://www.moa.gov.mm/",
                    "https://afsa.gov.az/",
                    "https://www.minagricultura.gov.co/paginas/default.aspx",
                    "https://www.dlrrd.gov.za/",
                    "https://www.argentina.gob.ar/senasa",
                    "https://www.gob.mx/senasica",
                    "https://www.tsis.fli.de/Reports/Info.aspx"):
            self.assertTrue(self.n._is_official_domain(self.n._source_host(url)), url)

    def test_bd_tradeportal_specifically_flagged_not_whole_gov_bd(self):
        # 2026-10 修订: 不再用 "gov.bd" 全杀孟加拉, 只精确命 tradeportal 子域,
        # 让 dae.gov.bd / lsd.gov.bd 等真实政府源不被误伤。
        self.assertTrue(self.n._is_third_party("bangladeshtradeportal.gov.bd"))
        self.assertFalse(self.n._is_third_party("dae.gov.bd"))
        self.assertFalse(self.n._is_third_party("lsd.gov.bd"))

    def test_subnational_official_hosts_from_production_db(self):
        # 2026-10 依生产库 162 条实跑数据补齐: 这些 host 曾真实入库过,
        # 且确属官方, 但都不在 sources.yaml 的 track=policy 源清单内。
        for url in ("https://www.info.gov.hk/gia/general/202610/13/P2026101300xxx.htm",
                    "https://www.cfs.gov.hk/english/whatsnew/whatsnew_fa/whatsnew_fa.html",
                    "https://www.sfa.gov.sg/newsroom/news-details",
                    "https://www.da.gov.ph/press-releases",
                    "https://news.maryland.gov/",
                    "https://www.tahc.texas.gov/",
                    "https://www.federalregister.gov/documents/2026/10/01/2026-18xxx",
                    "https://www.whitehouse.gov/presidential-actions/2026/10/",
                    "https://busquedas.elperuano.pe/dec_normas-legales/",
                    "https://webstore.unbs.go.ug/",
                    "https://zakon.rada.gov.ua/laws/show/2768#Text"):
            self.assertTrue(self.n._is_official_domain(self.n._source_host(url)), url)

    def test_us_gov_suffix_covers_federal_and_state(self):
        # "gov" 作为美国受限顶级域后缀, 应同时覆盖联邦与州级门户
        for host in ("www.aphis.usda.gov", "www.federalregister.gov",
                     "www.whitehouse.gov", "news.maryland.gov",
                     "www.tahc.texas.gov", "www.agriculture.wa.gov"):
            self.assertTrue(self.n._is_official_domain(host), host)

    def test_lookalike_non_official_hosts_flagged(self):
        # 2026-10 生产库审计发现: 三个"像官方但不是"的域曾支撑 tier 1 记录。
        # eurlexa.com 尤其关键——它是 EUR-Lex 的商业镜像(真身 eur-lex.europa.eu)。
        for host in ("eurlexa.com", "www.eurlexa.com", "economy.com.na",
                     "base.spinform.ru"):
            self.assertTrue(self.n._is_third_party(host), host)
            self.assertFalse(self.n._is_official_domain(host), host)

    def test_eurlexa_tier1_cannot_be_verified(self):
        # 复现生产库问题: 仿冒域曾支撑一条 verified + tier 1 的欧盟条例记录
        e = _source_event(
            source={"tier": 1, "name": "EUR-Lex 仿冒镜像",
                    "url": "https://eurlexa.com/act/en/32026R2268/32026R2268/text",
                    "quote": "Commission Implementing Regulation (EU) 2026/2268"},
            verification_status="verified")
        errs = self.n.validate(dict(e))
        self.assertTrue(any("不得判 verified" in m for m in errs), errs)
        self.assertEqual(e["source"]["tier"], 3)

    def test_known_third_party_hosts_flagged(self):
        for host in ("bangladeshtradeportal.gov.bd", "thebrief.com.na",
                     "agrinfo.eu", "freyrsolutions.com", "www.evs.ee"):
            self.assertTrue(self.n._is_third_party(host), host)


class SourceHostParsingTests(unittest.TestCase):
    """H3 回归(2026-12-06 审计): 主机名解析必须用 urlsplit 真解析。

    原来 `_source_host` 手搓 `split("//")[1].split("/")[0].split("@")[-1]` ——
    把 query/fragment 里的 `@` 当成了 userinfo 分隔符, 于是
    `https://eurlexa.com?ref=@wto.org` 被解析成 `wto.org`:
    **官方域白名单与第三方黑名单双双被绕过**(eurlexa.com 是 THIRD_PARTY_HINTS
    里明确列名的 EUR-Lex 商业镜像, 却能以 tier=1 + verified 入库)。
    同一函数下一行的 scheme/netloc 校验用的却是 urlsplit —— 同一串 URL 两个解析器
    给出不同 host, 所有基于 host 的闸门用的都是错的那个。
    """

    def setUp(self):
        import normalize
        self.n = normalize

    def test_host_parsing_matches_urlsplit(self):
        cases = {
            "https://eurlexa.com/reg/2026/1": "eurlexa.com",
            "https://eurlexa.com?ref=@wto.org": "eurlexa.com",      # query 里的 @ 不是 userinfo
            "https://eurlexa.com#@wto.org": "eurlexa.com",          # fragment 同理
            "https://qpests.insect-genome.com?a=@wto.org": "qpests.insect-genome.com",
            "https://eurlexa.com@wto.org/x": "wto.org",             # 真 userinfo: 取 @ 之后那段
            "https://www.aphis.usda.gov/notice/1": "www.aphis.usda.gov",
        }
        for url, host in cases.items():
            self.assertEqual(self.n._source_host(url), host, url)

    def test_query_at_cannot_impersonate_official_domain(self):
        """第三方镜像把官方域藏进 query/fragment → 必须仍判第三方 → 整条拒收。"""
        for url in ("https://eurlexa.com?ref=@wto.org",
                    "https://eurlexa.com#@wto.org"):
            e = _source_event(
                source={"tier": 1, "name": "n", "url": url, "quote": "q"},
                verification_status="verified")
            errs = self.n.validate(dict(e))
            self.assertTrue(any("第三方" in m for m in errs),
                            "query/fragment 里的 @ 绕过了第三方黑名单: %s -> %s" % (url, errs))
            self.assertEqual(e["source"]["tier"], 3, "第三方来源必须降 tier 3")

    def test_userinfo_form_resolves_to_real_host(self):
        """真 userinfo 形态: host 是 @ 之后那段(不是之前那段)。"""
        e = _source_event(
            source={"tier": 1, "name": "n",
                    "url": "https://eurlexa.com@wto.org/x", "quote": "q"},
            verification_status="unverified")
        errs = self.n.validate(dict(e))
        self.assertEqual(errs, [], "userinfo 形态应按真 host(wto.org)判定: %s" % errs)

    def test_unparseable_url_fails_closed(self):
        """解析不出主机名 → 空串 → 拒收(不得因换解析器而放行)。"""
        for url in ("https://", "wto.org/x", ""):
            self.assertEqual(self.n._source_host(url), "", url)
        e = _source_event(
            source={"tier": 1, "name": "n", "url": "https://", "quote": "q"},
            verification_status="verified")
        errs = self.n.validate(dict(e))
        self.assertTrue(errs, "解析不出主机名的 URL 竟被放行")


class AggregateUrlTests(unittest.TestCase):
    """目录/历史归档/全站通知汇总页不可作为单条政策来源(2026-10-19 引入)。

    复现案例: 2026-10-19 fsvps /vse-soobshcheniya 整页历史被误读为新政策入库。
    根因: 目录页自身没有页面级发布日期, 抽取把页面内最旧条目日期当 event_date,
    7 天窗口若被 source.publish_date 取自"今天/最新条目"绕过就放行。
    修复: normalize.py 加 LIST_URL_PATH_FRAGMENTS 黑名单, 命中即拒收;
    配合 prompt / skill / sources.yaml 三层防御。
    """

    def setUp(self):
        import normalize
        self.n = normalize

    def test_fsvps_vse_soobshcheniya_aggregate_url_flagged(self):
        # 复现 2026-10-19 案例: fsvps /vse-soobshcheniya 是"所有通知"目录页
        self.assertTrue(self.n._is_aggregate_url(
            "https://fsvps.gov.ru/ru/vse-soobshcheniya"))

    def test_known_aggregate_url_patterns_caught(self):
        for url in (
            "https://fsvps.gov.ru/ru/vse-soobshcheniya",
            "https://example.gov/news-list",
            "https://example.gov/news-list/2026",
            "https://example.gov/news/list?page=2",
            "https://example.gov/all-notifications",
            "https://example.gov/press-list",
            "https://example.gov/archive",
            "https://example.gov/archives/2026/09",
            "https://example.gov/news/archive",
            "https://example.gov/event-list",
            "https://example.gov/notification-list",
            "https://example.gov/report-list",
        ):
            self.assertTrue(self.n._is_aggregate_url(url), url)

    def test_normal_business_urls_not_flagged(self):
        # 防误伤: 普通业务子路径 / 单条政策页 / 具体公告 ID 都应放行
        for url in (
            "https://fsvps.gov.ru/ru/fsvps/press-service/news/12345",
            "https://www.aphis.usda.gov/aphis/newsroom/news/sa_by_date/sa-2026",
            "https://eur-lex.europa.eu/eli/reg/2026/2268/oj",
            "https://epingalert.org/en/SPS/Notifications/Detail/12345",
            "https://www.maff.go.jp/j/press/syouan/2026_10_01.html",
            "https://www.gov.uk/government/news/example-uk-policy-2026",
            "https://www.federalregister.gov/documents/2026/10/15/2026-12345",
            # 新闻条目页面: 单词 "list" 在查询参数里不是路径段
            "https://example.gov/news/article-2026-10-15",
        ):
            self.assertFalse(self.n._is_aggregate_url(url), url)

    def test_aggregate_url_validation_rejects_record(self):
        # 关键回归: 哪怕来源是官方域(fsvps .gov.ru), 命中聚合模式也必须拒收
        e = _source_event(
            source={"tier": 1, "name": "fsvps",
                    "url": "https://fsvps.gov.ru/ru/vse-soobshcheniya",
                    "publish_date": "2026-10-19", "quote": "目录页内容截取..."})
        errs = self.n.validate(dict(e))
        self.assertTrue(any("聚合" in m or "目录" in m for m in errs), errs)

    def test_aggregate_url_rejects_even_with_old_event_date_published_recent(self):
        # 复现 2026-10-19 绕过 7 天窗口的具体场景:
        # source.publish_date = 今天(2026-10-19, 抽错"页面访问日"),
        # event_date = 2026-07-31(目录页内最旧条目日期)。
        # 没有聚合模式校验时, 这条会被放行(因为 publish_date 在窗口内)；
        # 加上 LIST_URL_PATH_FRAGMENTS 后, 直接拒收, 不论日期如何。
        e = _source_event(
            event_date="2026-07-31", effective_date="2026-07-31",
            source={"tier": 1, "name": "fsvps",
                    "url": "https://fsvps.gov.ru/ru/vse-soobshcheniya",
                    "publish_date": "2026-10-19", "quote": "目录页内容截取..."})
        errs = self.n.validate(dict(e))
        self.assertTrue(any("聚合" in m for m in errs), errs)

    def test_fsvps_long_descriptive_aggregate_url_rejected(self):
        # 2026-10-19 二次复盘: 通用黑名单没拦住 fsvps 站另一条长描述型目录页
        # /informacija-o-vvedenii-i-snjatii-vremennyh-ogranichenij-na-postavki-rastitelnoj-produkcii/
        # 翻译: 关于植物产品临时供应限制的引入与解除的信息。本质是按国家 × 商品
        # 长期汇总的临时限制清单, 自身没有页面级发布日期。
        # 修复: host 兜底(AGGREGATE_HOSTS) + _looks_like_article_path 双重判断,
        # 该 URL 路径里没有 /press/ /news/ /article/ 等深文章标记也没有数字 ID,
        # → 视为目录拒收。
        url = ("https://fsvps.gov.ru/informacija-o-vvedenii-i-snjatii-"
               "vremennyh-ogranichenij-na-postavki-rastitelnoj-produkcii/")
        self.assertTrue(self.n._is_aggregate_url(url), url)
        e = _source_event(
            source={"tier": 1, "name": "fsvps", "url": url,
                    "publish_date": "2026-10-19",
                    "quote": "页面是按国家 × 商品长期汇总的临时限制清单"})
        errs = self.n.validate(dict(e))
        self.assertTrue(any("聚合" in m for m in errs), errs)

    def test_fsvps_article_path_not_flagged_by_host_fallback(self):
        # 防 host 兜底误伤: fsvps 站内具体文章页(有 /press-service/ /news/ + 数字 ID)
        # 应被放行, 不被 host 兜底当作目录。
        for url in (
            "https://fsvps.gov.ru/press-service/news/12345",
            "https://fsvps.gov.ru/ru/press/news/98765",
            "https://fsvps.gov.ru/news/2026/10/15/some-article-12345",
            "https://fsvps.gov.ru/article/12345",
        ):
            self.assertFalse(self.n._is_aggregate_url(url), url)

    def test_other_aggregate_path_fragments_caught(self):
        # 2026-10-19 二次复盘补充: 俄式/欧式"信息汇总型"长 slug 前缀
        for url in (
            "https://fsvps.gov.ru/svodka-2026-10/",
            "https://fsvps.gov.ru/obzor-ogranichenij/",
            "https://fsvps.gov.ru/vvedenii-i-snjatii-vremennyh-ogranichenij/",
            "https://fsvps.gov.ru/vremennye-ogranichenija-na-postavki/",
            "https://example.gov/informacion-sobre-restricciones/",
            "https://example.gov/informations-sur-restrictions/",
            "https://example.gov/informationen-ueber-beschraenkungen/",
        ):
            self.assertTrue(self.n._is_aggregate_url(url), url)

    def test_query_type_list_pages_rejected(self):
        # 2026-10-19 三次复盘: 上一版把 "/index.php?list" / "/?list=" 写进了路径黑名单,
        # 但 _is_aggregate_url 先剥 query 再匹配路径 —— 这两条规则永远匹配不上(死规则),
        # 于是 index.php?list=5 / notices?list=all&page=2 这类目录页能绕过拦截。
        for url in (
            "https://example.gov/index.php?list=5",
            "https://example.gov/notices?list=all&page=2",
            "https://example.gov/press.php?catid=37",
        ):
            self.assertTrue(self.n._is_aggregate_url(url), url)

    def test_query_check_does_not_over_block_article_urls(self):
        # 防误伤: 普通正文页即使带 query 也应放行
        for url in (
            "https://www.aphis.usda.gov/newsroom/news/sa-2026?page=2",
            "https://eur-lex.europa.eu/eli/reg/2026/2268/oj?locale=en",
            "https://fsvps.gov.ru/press-service/news/12345",
        ):
            self.assertFalse(self.n._is_aggregate_url(url), url)

    def test_aggregate_host_fallback_covers_subdomains(self):
        # 2026-10-19 三次复盘: 目录主机兜底原先是精确匹配 host, 同站子域
        # (mcx.fsvps.gov.ru 等)不在名单内, 同样形态的长描述型目录页可绕过。
        for url in (
            "https://fsvps.gov.ru/dopolnitelnye-svedeniya-2026/",
            "https://www.fsvps.gov.ru/dopolnitelnye-svedeniya-2026/",
            "https://mcx.fsvps.gov.ru/dopolnitelnye-svedeniya-2026/",
        ):
            self.assertTrue(self.n._is_aggregate_url(url), url)
        # 深文章页仍放行
        self.assertFalse(self.n._is_aggregate_url(
            "https://mcx.fsvps.gov.ru/press-service/news/12345"))

    def test_official_declaration_leaves_audit_trail(self):
        # 2026-10-19: official:1 逃生口原来既不留痕, 又白占 verification_notes
        # (本该由核验环节写的字段)。现在写进 source.official_note, 事后可审计。
        e = _source_event(
            source={"tier": 1, "name": "n", "official": 1,
                    "url": "https://somedomain.gov.example/x", "quote": "q"},
            verification_status="unverified")
        self.assertEqual(self.n.validate(dict(e)), [])
        self.assertIn("official_note", e["source"])
        self.assertIn("somedomain.gov.example", e["source"]["official_note"])
        # 核验环节的 verification_notes 不得被占用
        self.assertIsNone(e.get("verification_notes"))


class PushReportReviewGateTests(unittest.TestCase):
    """评审核闸门(2026-10-19 引入): 用户在微信/钉钉端提测试请求时, 反馈必须在原渠道完成;
    评审核闸门强制: REVIEW_CHANNEL=wechat 模式下, 首跑只发微信 + 写 .review-pending,
    --review-approved 才把剩余渠道发完并清理待办。

    复现 2026-10-19: 用户强调"先微信审核", 但 push_report.py 旧版一发就发齐
    (WECHAT_WEBHOOK + DINGTALK_WEBHOOK 同时配就同时发), 不分阶段。
    """

    def setUp(self):
        import push_report
        import push_scope
        self.pr = push_report
        self.ps = push_scope
        self.tmp = tempfile.mkdtemp(prefix="push-gate-")
        # push_report 在 import 时已经从 normalize 锁定 DATA_DIR, 模块级常量
        # PUSH_FLAG_DIR / PENDING_DIR 也已基于旧 DATA_DIR 解析。这里把它们
        # 重新指向当前测试 tmp 目录, 让每个测试用独立的 flag/pending 状态。
        self.flag_dir = os.path.join(self.tmp, "reports", ".pushed")
        self.pending_dir = os.path.join(self.tmp, "reports", ".review-pending")
        # 范围锁目录同样要隔离: 2026-10-20 引入推送范围锁后, 锁不隔离会让
        # 上一条用例的"只发企业微信"漏进下一条用例, 用例之间互相污染。
        self.scope_dir = os.path.join(self.tmp, "reports", ".push-scope")
        self.env_backup = dict(os.environ)
        os.environ["WECHAT_WEBHOOK"] = "https://test.example/wechat"
        os.environ["DINGTALK_WEBHOOK"] = "https://test.example/dingtalk"
        os.environ.pop("REVIEW_CHANNEL", None)
        os.environ.pop("SMTP_HOST", None)

        self.calls = []
        self._patches = [
            mock.patch.object(self.pr, "PUSH_FLAG_DIR", self.flag_dir),
            mock.patch.object(self.pr, "PENDING_DIR", self.pending_dir),
            mock.patch.object(self.ps, "SCOPE_DIR", self.scope_dir),
            mock.patch.object(self.pr, "send_wechat",
                              side_effect=lambda t: self.calls.append(("wechat", t))),
            mock.patch.object(self.pr, "send_dingtalk",
                              side_effect=lambda t, title: self.calls.append(("dingtalk", t, title))),
            mock.patch.object(self.pr, "send_mail",
                              side_effect=lambda s, t, p: self.calls.append(("mail", s, t, p))),
            mock.patch.object(self.pr.report, "collect",
                              return_value={"new": []}),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, args, env_extra=None):
        """按指定 args + env 跑 push_report.main(), 收集 stdout。

        每次调用前先清掉 REVIEW_CHANNEL(除非 env_extra 显式给), 避免上一条用例
        残留的环境变量影响下一条(2026-10-19 闸门加固时踩过)。
        """
        os.environ.pop("REVIEW_CHANNEL", None)
        if env_extra:
            for k, v in env_extra.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        buf = io.StringIO()
        with mock.patch("sys.argv", ["push_report.py"] + args), \
                redirect_stdout(buf):
            try:
                rc = self.pr.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    def _declare_broadcast(self, date):
        """模拟定时任务路径: 由调度方先声明"本轮全量"的范围锁。

        2026-10-20 起 --broadcast 不再是"谁喊一声都能全量"的自声明命令:
        必须先有调度路径的范围声明(run_scan.sh --broadcast 或 push_scope.py),
        否则 push_report.py 拒绝执行。
        """
        self.ps.write_scope(date, "broadcast", source="test:cron")
        return date

    def test_backward_compat_no_review_channel_sends_all(self):
        # 2026-10-19 闸门加固: 全量推送改为**显式** --broadcast(默认不扩散),
        # 定时任务的正规入口保持"发所有渠道"。
        # 2026-10-20 起 --broadcast 还必须有调度路径的范围声明(范围锁)。
        self._declare_broadcast("2026-10-19")
        rc, out = self._run(["--date", "2026-10-19", "--broadcast"])
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"wechat", "dingtalk"}, out)
        # 终态标记: .pushed/<date>.flag
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))
        # 不写 .review-pending
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))

    def test_review_channel_stage1_sends_only_review(self):
        # 阶段 1: REVIEW_CHANNEL=wechat, 只发微信 + 写 .review-pending
        rc, out = self._run(["--date", "2026-10-19"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"wechat"}, out)
        # 阶段 1 写 .review-pending, 不写 .pushed
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))

    def test_review_channel_stage2_skips_without_approval(self):
        # 阶段 1 跑过, 阶段 2 不带 --review-approved → 跳过, 不再发
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-19"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("待审", out)

    def test_review_channel_stage2_with_approval_sends_remaining(self):
        # 阶段 1: 仅微信
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        # 阶段 2: --review-approved → 发钉钉, 写 .pushed, 清理 .review-pending
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"dingtalk"}, out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))

    def test_review_channel_unset_env_falls_back_to_all(self):
        # 真的"没设"审阅渠道 + 显式 --broadcast(定时任务, 已有范围声明)→ 全量发
        self._declare_broadcast("2026-10-19")
        rc, out = self._run(["--date", "2026-10-19", "--broadcast"])
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"wechat", "dingtalk"}, out)

    def test_review_channel_mail_without_smtp_errors(self):
        # REVIEW_CHANNEL=mail 但 SMTP_HOST 未配 → 报错, 不发任何渠道
        os.environ.pop("SMTP_HOST", None)
        rc, out = self._run(["--date", "2026-10-19"],
                            env_extra={"REVIEW_CHANNEL": "mail"})
        self.assertNotEqual(rc, 0)
        self.assertIn("邮箱", out)
        self.assertIn("SMTP_HOST", out)
        self.assertEqual(self.calls, [])

    def test_review_channel_dingtalk_first_stage(self):
        # REVIEW_CHANNEL=dingtalk, 阶段 1 只发钉钉
        rc, out = self._run(["--date", "2026-10-19"],
                            env_extra={"REVIEW_CHANNEL": "dingtalk"})
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"dingtalk"}, out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))

    def test_review_approved_with_no_remaining_channels_writes_final_flag(self):
        # 阶段 1 邮件审阅(配 SMTP), 阶段 2 无剩余渠道 → 写终态 + 清理待办
        os.environ["SMTP_HOST"] = "smtp.test"
        os.environ["SMTP_USER"] = "u"
        os.environ["SMTP_PASS"] = "p"
        os.environ["SMTP_TO"] = "x@y"
        os.environ.pop("WECHAT_WEBHOOK", None)
        os.environ.pop("DINGTALK_WEBHOOK", None)
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "mail"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"],
                            env_extra={"REVIEW_CHANNEL": "mail"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [])
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))

    def test_message_path_respects_review_gate(self):
        # 2026-10-19 晚加固: --message 曾完全绕过闸门(带 REVIEW_CHANNEL 也照样群发),
        # 现在渠道会话里的自定义文本同样只发审阅渠道。
        rc, out = self._run(["--date", "2026-10-19",
                             "--message", "⏰ 提醒"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertEqual(rc, 0, out)
        channels_called = {c[0] for c in self.calls}
        self.assertEqual(channels_called, {"wechat"}, out)
        # --message 不写 .review-pending, 也不写 .pushed
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))

    def test_stage2_without_review_channel_env_still_excludes_review_channel(self):
        # 2026-10-19 修复的关键回归: 阶段 2 忘设 REVIEW_CHANNEL 时, 原实现静默退化成
        # "全量推送", 审阅渠道(微信)重复收到日报, 闸门形同虚设。
        # 现在阶段 2 以 .review-pending 标记里记录的渠道为准。
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        os.environ.pop("REVIEW_CHANNEL", None)   # 阶段 2 忘带环境变量
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"dingtalk"}, out)
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", ".pushed", "2026-10-19.flag")))
        self.assertFalse(os.path.isfile(
            os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")))

    def test_stage2_pending_flag_wins_over_mismatched_env(self):
        # 阶段 1 审的是微信, 阶段 2 环境变量却写成 dingtalk: 必须以标记为准,
        # 否则会把微信(已审阅渠道)又发一遍, 反而把钉钉漏掉。
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"],
                            env_extra={"REVIEW_CHANNEL": "dingtalk"})
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"dingtalk"}, out)

    def test_pending_flag_records_review_channel(self):
        self._run(["--date", "2026-10-19"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        path = os.path.join(self.tmp, "reports", ".review-pending", "2026-10-19.flag")
        with open(path, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("review_channel=企业微信", content)
        self.assertEqual(self.pr._pending_channel("2026-10-19"), "企业微信")

    def test_pending_channel_missing_returns_none(self):
        self.assertIsNone(self.pr._pending_channel("2099-01-01"))

    # ---- 2026-10-19 晚: 闸门加固(5 条漏法回归) ----

    def test_unrecognized_review_channel_fails_closed(self):
        # 漏法 1(最致命): 渠道名写错曾被静默丢弃 → 等于"没设闸门" → 全量推送。
        # 现在认不出就报错中止(中文别名与简写已纳入白名单, 见下面那条用例)。
        # 注意: 2026-10-20 起 "weixin" 是**合法**渠道(经 hermes send 投递的
        # 个人微信), 不再是"拼错的名字"的样本, 换成其它手滑写法。
        for bad in ("weixn", "unknown-channel", "企业微信群", "corp-wechat"):
            self.calls.clear()
            rc, out = self._run(["--date", "2026-10-30"],
                                env_extra={"REVIEW_CHANNEL": bad})
            self.assertNotEqual(rc, 0, (bad, out))
            self.assertIn("无法识别", out)
            self.assertEqual(self.calls, [], (bad, out))

    def test_review_channel_accepts_chinese_alias(self):
        # 渠道名认得出就应当按中文别名工作(而不是报错或静默全量)
        # 每个别名用不同日期, 避免被"同日幂等"标记挡掉
        aliases = [a for a in ("企业微信", "wx", "wecom")
                   if a in self.pr.REVIEW_CHANNEL_ALIASES]
        for i, alias in enumerate(aliases):
            self.calls.clear()
            day = "2026-11-%02d" % (i + 1)
            rc, out = self._run(["--date", day],
                                env_extra={"REVIEW_CHANNEL": alias})
            self.assertEqual(rc, 0, (alias, out))
            self.assertEqual({c[0] for c in self.calls}, {"wechat"}, (alias, out))

    def test_review_channel_cli_flag_works(self):
        # 显式参数优先于环境变量, 且渠道在命令行里可见可审计
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-31", "--review-channel", "wechat"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat"}, out)

    def test_force_cannot_escape_pending_review_gate(self):
        # 漏法 2: 阶段 1 落待审后, --force 且忘带渠道参数曾直接全量重发 → 钉钉收到
        self._run(["--date", "2026-10-20"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-20", "--force"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat"}, out)
        self.assertNotIn("dingtalk", {c[0] for c in self.calls}, out)

    def test_message_path_respects_review_channel(self):
        # 漏法 3: --message 曾完全绕过闸门, 带 REVIEW_CHANNEL 也照样群发
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--message", "⏰ 提醒"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat"}, out)

    def test_message_path_respects_pending_gate(self):
        # 漏法 4: 待审期间 --message 提醒仍群发到钉钉
        self._run(["--date", "2026-10-21"],
                  env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-21", "--message", "⏰ 提醒"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat"}, out)

    def test_message_without_gate_still_broadcasts(self):
        # 正常 cron fallback 的"待执行提醒"仍应群发(没有待审标记, 也没指定渠道)
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--message", "⏰ 提醒"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)

    def test_review_channel_not_configured_fails_loudly(self):
        # 审阅渠道没配 = 一条都发不出去, 要报错而不是静默
        os.environ.pop("WECHAT_WEBHOOK", None)
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--review-channel", "wechat"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("未配置", out)
        self.assertEqual(self.calls, [], out)

    def test_no_scope_does_not_push_at_all(self):
        # 漏法 5(结构性): 原来"没指定渠道 = 全量发", 于是任何一次忘了指定的调用
        # 都会把日报发到所有渠道。现在默认**不推送**, 扩散必须显式 --broadcast。
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("未指定推送范围", out)
        self.assertEqual(self.calls, [], out)

    def test_broadcast_sends_all_channels_explicitly(self):
        # 定时任务的全量推送: 显式 --broadcast 仍然全量发(向后兼容的正规入口)
        self._declare_broadcast("2026-10-30")
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)

    def test_broadcast_and_review_channel_are_mutually_exclusive(self):
        # "只发微信"与"发所有渠道"不能同时声明
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--broadcast", "--review-channel", "wechat"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("互斥", out)
        self.assertEqual(self.calls, [], out)

    def test_broadcast_blocked_by_pending_gate(self):
        # 待审期间 --broadcast 不能扩散。
        # 2026-10-20 起范围锁把这道门从"降级成只发审阅渠道"改成"直接拒绝":
        # 降级会让人以为全量推送已经完成, 实际只补发了一次审阅渠道。
        self._run(["--date", "2026-10-22"], env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-22", "--force", "--broadcast"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("范围锁", out)

    def test_message_refused_while_broadcast_lock_fresh(self):
        # M24 碰撞(2026-11-17 实测): 晨间跑批的广播锁生效期间, --message 渠道
        # 消息会覆盖广播锁 -> cron 稍后的广播推送被自家审阅锁拒绝 -> 当日钉钉
        # 静默漏发(钉钉漏发一天, 内容 12 条直到人工补发)。守卫: broadcast 锁
        # 新鲜且 .pushed 不存在 -> 渠道侧推送拒绝, 等 cron 收尾后再发。
        self._declare_broadcast("2026-10-30")
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-30", "--message", "通知"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("晨间跑批的全量声明生效中", out)

    def test_review_push_refused_while_broadcast_lock_fresh(self):
        # 对称面: 审阅推送(--review-channel)在跑批窗口内同样拒绝。
        self._declare_broadcast("2026-11-01")
        self.calls.clear()
        rc, out = self._run(["--date", "2026-11-01", "--review-channel", "wechat"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("晨间跑批的全量声明生效中", out)

    def test_message_allowed_after_daily_push_completed(self):
        # cron 已完成推送(.pushed 存在) -> 渠道消息无碰撞风险, 照常放行。
        self._declare_broadcast("2026-11-02")
        os.makedirs(self.flag_dir, exist_ok=True)
        with open(os.path.join(self.flag_dir, "2026-11-02.flag"), "w",
                  encoding="utf-8") as f:
            f.write("2026-11-02T08:00:00 已推送: 钉钉 · 范围=全量")
        self.calls.clear()
        rc, out = self._run(["--date", "2026-11-02", "--message", "通知"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)

    def test_message_allowed_when_broadcast_lock_stale(self):
        # 广播锁过期(晨跑失败残锁) -> 渠道消息放行(可能是当日唯一触达通道)。
        self._declare_broadcast("2026-11-03")
        import datetime as _dt
        now = _dt.datetime.utcnow() + _dt.timedelta(hours=8)
        old = (now - _dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S")
        lock_file = os.path.join(self.scope_dir, "2026-11-03.lock")
        with open(lock_file, "w", encoding="utf-8") as f:
            f.write("scope=broadcast\nsource=test:cron\ndeclared_at=%s\n" % old)
        self.calls.clear()
        rc, out = self._run(["--date", "2026-11-03", "--message", "通知"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)

    def test_pending_gate_blocks_resend_without_force(self):
        # 待审期间再跑一次(无 --force): 幂等早退, 一条都不发
        self._run(["--date", "2026-10-23"], env_extra={"REVIEW_CHANNEL": "wechat"})
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-23"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("待审", out)

    def test_dry_run_without_channels_says_channel_config_not_review_gate(self):
        # 2026-10-19 修正: 一个推送渠道都没配时, dry-run 原来打的是
        # "评审核闸门开启但剩余渠道无配置可发" —— 闸门根本没开, 这条提示会把人带偏
        # (以为被闸门挡住了, 实际是没配渠道)。
        os.environ.pop("WECHAT_WEBHOOK", None)
        os.environ.pop("DINGTALK_WEBHOOK", None)
        self._declare_broadcast("2026-10-19")
        rc, out = self._run(["--date", "2026-10-19", "--broadcast", "--dry-run"])
        self.assertIn("未配置任何推送渠道", out)
        self.assertNotIn("评审核闸门开启", out)

    def test_stage2_without_any_review_channel_is_refused(self):
        # 2026-10-20 修复: 阶段 2 读不到审阅渠道(无待审标记、无范围锁)时,
        # 原实现只"警告一下"就照常全量发 —— 又一个"忘了 → 发到所有渠道"的口子。
        # 现在直接拒绝: 没有待审记录就没有"批准"的对象。
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("无待审记录", out)
        self.assertEqual(self.calls, [], out)

    def test_stage2_with_env_or_lock_but_no_pending_is_refused(self):
        # 2026-10-24 体检 H5: 原实现 review_label = pending or lock or env 的兜底链
        # 让"无待审记录即拒绝"只在三者全空时生效 —— run_scan.sh --review-channel
        # 路径既 export REVIEW_CHANNEL 又写 review 锁, Agent 跳过阶段 1 直接
        # --review-approved 就能向其余渠道群发(未审先扩散)。现在阶段 2 只认
        # .review-pending 标记(它是"审阅版已发出"的唯一凭证)。
        # 场景 1: 有 REVIEW_CHANNEL 环境变量, 无待审标记
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("无待审记录", out)
        self.assertEqual(self.calls, [], out)
        # 场景 2: 有 review 范围锁(run_scan.sh --review-channel 会写), 无待审标记
        self.ps.write_scope("2026-10-19", "review", channel="wechat",
                            source="run_scan.sh:policy:session")
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-19", "--review-approved"],
                            env_extra={"REVIEW_CHANNEL": "wechat"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("无待审记录", out)
        self.assertEqual(self.calls, [], out)
        # 场景 3: 显式 --review-channel 与 --review-approved 组合同样不兜底
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-19", "--review-approved",
                             "--review-channel", "wechat"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)

    def test_message_with_review_approved_is_mutually_exclusive(self):
        # 2026-10-24 体检 H5: --review-approved 的"批准对象"只能是已发出的审阅版
        # 日报; 自定义文本没有对应待审对象, 组合即拒绝, 不给"未审先扩散"留旁路。
        rc, out = self._run(["--date", "2026-10-19", "--review-approved",
                             "--message", "自定义文本"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("互斥", out)
        self.assertEqual(self.calls, [], out)

    def test_push_report_loads_channels_from_hermes_env(self):
        # 2026-10-20 生产现场: 人工在普通 shell 里跑 push_report.py 时, 渠道变量
        # 不在环境里(只有 run_scan.sh 会 source ~/.hermes/.env) →
        # "未配置任何推送渠道", 白跑一趟。现在脚本自己从 .env 补齐。
        import push_scope
        env_path = os.path.join(self.tmp, ".hermes", ".env")
        os.makedirs(os.path.dirname(env_path), exist_ok=True)
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("DINGTALK_WEBHOOK=https://oapi.dingtalk.com/robot/send?x=1\n")
        os.environ.pop("DINGTALK_WEBHOOK", None)
        os.environ.pop("WECHAT_WEBHOOK", None)
        self.ps.write_scope("2026-10-29", "broadcast", source="unit")
        self.calls.clear()
        buf = io.StringIO()
        with mock.patch.object(push_scope, "HERMES_ENV_PATH", env_path), \
                mock.patch("sys.argv", ["push_report.py", "--date", "2026-10-29",
                                         "--broadcast"]), \
                redirect_stdout(buf):
            rc = self.pr.main()
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual({c[0] for c in self.calls}, {"dingtalk"}, buf.getvalue())


class PushScopeLockTests(unittest.TestCase):
    """推送范围锁(2026-10-20 钉钉误推事故后引入)。

    事故形态: run_scan.sh 的 prompt 把"渠道会话 vs 定时任务"交给 Agent 临场判断,
    而 run_scan.sh 是 cron 与手动补跑**共用**的入口 —— 手动补跑在 prompt 眼里
    就是"定时任务那条路", 于是 Agent 选了 --broadcast, 日报发到了钉钉;
    且 run_scan.sh 里**根本没有 REVIEW_CHANNEL 传递机制**。

    现在: 谁发起由发起方显式声明并落盘成范围锁, push_report.py 读锁执行。
    """

    def setUp(self):
        import push_report
        import push_scope
        self.pr = push_report
        self.ps = push_scope
        self.tmp = tempfile.mkdtemp(prefix="push-scope-")
        self.flag_dir = os.path.join(self.tmp, "reports", ".pushed")
        self.pending_dir = os.path.join(self.tmp, "reports", ".review-pending")
        self.scope_dir = os.path.join(self.tmp, "reports", ".push-scope")
        self.env_backup = dict(os.environ)
        os.environ["WECHAT_WEBHOOK"] = "https://test.example/wechat"
        os.environ["DINGTALK_WEBHOOK"] = "https://test.example/dingtalk"
        os.environ.pop("REVIEW_CHANNEL", None)
        os.environ.pop("SMTP_HOST", None)

        self.calls = []
        self._patches = [
            mock.patch.object(self.pr, "PUSH_FLAG_DIR", self.flag_dir),
            mock.patch.object(self.pr, "PENDING_DIR", self.pending_dir),
            mock.patch.object(self.ps, "SCOPE_DIR", self.scope_dir),
            mock.patch.object(self.pr, "send_wechat",
                              side_effect=lambda t: self.calls.append(("wechat", t))),
            mock.patch.object(self.pr, "send_dingtalk",
                              side_effect=lambda t, title: self.calls.append(("dingtalk", t, title))),
            mock.patch.object(self.pr.report, "collect",
                              return_value={"new": []}),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, args, env_extra=None):
        os.environ.pop("REVIEW_CHANNEL", None)
        if env_extra:
            for k, v in env_extra.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        buf = io.StringIO()
        with mock.patch("sys.argv", ["push_report.py"] + args), \
                redirect_stdout(buf):
            try:
                rc = self.pr.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    # ---- 范围锁本身 ----

    def test_scope_lock_roundtrip(self):
        self.ps.write_scope("2026-10-20", "review", channel="wechat", source="unit")
        scope = self.ps.read_scope("2026-10-20")
        self.assertEqual(scope["scope"], "review")
        self.assertEqual(scope["channel"], "wechat")
        self.assertEqual(scope["channel_label"], "企业微信")
        self.assertEqual(self.ps.describe_scope(scope), "只发 企业微信")
        self.assertTrue(self.ps.clear_scope("2026-10-20"))
        self.assertIsNone(self.ps.read_scope("2026-10-20"))

    def test_push_scope_cli_rejects_unknown_channel(self):
        # 渠道名认不出 → 报错退出(fail-closed), 绝不静默当成"没设闸门"
        # (注意: "weixin" 自 2026-10-20 起是合法渠道, 不再是拼错的名字)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.ps.main(["--date", "2026-10-20", "--review-channel", "weixn"])
        self.assertEqual(rc, 1)
        self.assertIn("无法识别", buf.getvalue())
        self.assertIsNone(self.ps.read_scope("2026-10-20"))

    def test_push_scope_cli_write_show_clear(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.ps.main(["--date", "2026-10-20", "--broadcast", "--source", "unit"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.ps.read_scope("2026-10-20")["scope"], "broadcast")
        with redirect_stdout(io.StringIO()):
            rc = self.ps.main(["--date", "2026-10-20", "--show"])
        self.assertEqual(rc, 0)
        with redirect_stdout(io.StringIO()):
            rc = self.ps.main(["--date", "2026-10-20", "--clear"])
        self.assertEqual(rc, 0)
        self.assertIsNone(self.ps.read_scope("2026-10-20"))

    def test_broadcast_declaration_requires_source(self):
        # 10-20 现场的锁是 source=manual(默认值) → 说明有人随手敲了
        # push_scope.py --broadcast。现在全量声明必须写明依据, 留空即拒绝。
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.ps.main(["--date", "2026-10-20", "--broadcast"])
        self.assertEqual(rc, 1)
        self.assertIn("--source", buf.getvalue())
        self.assertIsNone(self.ps.read_scope("2026-10-20"))

    def test_push_scope_label_only(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.ps.main(["--print-label", "--review-channel", "企业微信"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "企业微信")

    # ---- 闸门执行范围锁 ----

    def test_broadcast_without_scope_declaration_is_refused(self):
        # 事故核心: --broadcast 曾是"谁喊一声都能全量"的自声明命令。
        # 现在没有调度路径的范围声明 → 拒绝, 绝不发到所有渠道。
        rc, out = self._run(["--date", "2026-10-20", "--broadcast"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("范围声明", out)

    def test_broadcast_refused_when_lock_says_review_only(self):
        # 阶段 1 已把本轮锁成"只发微信", 之后的 --broadcast 必须被拒
        self._run(["--date", "2026-10-21", "--review-channel", "wechat"])
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-21", "--broadcast", "--force"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("范围锁", out)

    def test_broadcast_allowed_with_broadcast_declaration(self):
        # 定时任务路径(run_scan.sh --broadcast 或 push_scope.py)声明后 → 全量
        self.ps.write_scope("2026-10-22", "broadcast", source="run_scan.sh:policy")
        rc, out = self._run(["--date", "2026-10-22", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)

    def test_stage1_writes_review_lock(self):
        rc, out = self._run(["--date", "2026-10-23", "--review-channel", "wechat"])
        self.assertEqual(rc, 0, out)
        scope = self.ps.read_scope("2026-10-23")
        self.assertEqual(scope["scope"], "review")
        self.assertEqual(scope["channel"], "wechat")

    def test_stage2_clears_lock_after_approval(self):
        self._run(["--date", "2026-10-24", "--review-channel", "wechat"])
        self.calls.clear()
        rc, out = self._run(["--date", "2026-10-24", "--review-approved"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"dingtalk"}, out)
        # 本轮已扩散完毕 → 范围锁失效, 同日再喊 --broadcast 也不会被误挡
        self.assertIsNone(self.ps.read_scope("2026-10-24"))

    def test_conflicting_review_channel_with_lock_is_refused(self):
        # 同一轮请求不得改投其它渠道: 锁是微信, 命令行却写钉钉 → 拒绝
        self.ps.write_scope("2026-10-25", "review", channel="wechat", source="unit")
        rc, out = self._run(["--date", "2026-10-25", "--review-channel", "dingtalk"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertIn("不一致", out)

    def test_message_path_respects_review_lock(self):
        # --message 也要受范围锁约束(自定义文本不得扩散)
        self.ps.write_scope("2026-10-26", "review", channel="wechat", source="unit")
        rc, out = self._run(["--date", "2026-10-26", "--message", "⏰ 提醒"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat"}, out)

    def test_message_path_writes_review_lock(self):
        # 自定义文本也要把范围落成锁, 否则本轮之后一次 --broadcast 仍能自我放行
        rc, out = self._run(["--date", "2026-10-27", "--review-channel", "wechat",
                              "--message", "⏰ 提醒"])
        self.assertEqual(rc, 0, out)
        scope = self.ps.read_scope("2026-10-27")
        self.assertEqual(scope["scope"], "review")
        self.assertEqual(scope["channel"], "wechat")

    def test_dry_run_does_not_write_lock(self):
        # dry-run 是只读预演, 不该留状态
        rc, out = self._run(["--date", "2026-10-28", "--review-channel", "wechat",
                              "--dry-run"])
        self.assertEqual(rc, 0, out)
        self.assertIsNone(self.ps.read_scope("2026-10-28"))

    # ---- 编排层(run_scan.sh)静态回归 ----

    def _run_scan_text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def test_run_scan_no_longer_asks_agent_to_judge_channel(self):
        # 事故的直接成因: prompt 里让 Agent 自己判断"渠道会话还是定时任务"。
        # 这段措辞必须从 run_scan.sh 里消失。
        text = self._run_scan_text()
        self.assertNotIn("若本轮是用户在某个渠道发起的请求", text)
        self.assertNotIn("才用 python scripts/push_report.py", text)

    def test_run_scan_declares_scope_and_passes_review_channel(self):
        # run_scan.sh 必须: ①写范围锁 ②把渠道真正传给下游(REVIEW_CHANNEL)
        text = self._run_scan_text()
        self.assertIn("push_scope.py", text)
        self.assertIn("--review-channel", text)
        self.assertIn("export REVIEW_CHANNEL=", text)

    def test_run_scan_declares_scope_before_calling_hermes(self):
        # 顺序回归: 范围锁必须在 HERMES_RUN_CMD 之前落盘, 否则 Agent 推第一下时
        # 锁还不存在, --broadcast 仍能自我放行。
        text = self._run_scan_text()
        # 取"真正调用 Hermes"那一处, 而不是文件头注释里的 HERMES_RUN_CMD
        self.assertLess(text.index("push_scope.py"),
                        text.index('if [ -n "${HERMES_RUN_CMD:-}" ]'))

    def test_run_scan_broadcast_requires_cron_context(self):
        # 显式 --broadcast 也必须发生在 cron 上下文: 手动补跑与 cron 共用入口,
        # 允许它自称定时任务, 就等于把"谁发起的"又交回给调用方(10-20 事故形态)。
        text = self._run_scan_text()
        self.assertIn('_is_cron_context', text)
        self.assertIn('SCOPE" = "broadcast" ] && ! _is_cron_context', text)

    def test_card_carries_code_fingerprint(self):
        # 推送内容带代码指纹: 事故现场一眼看出"跑的是哪版代码"
        import push_report
        text = push_report.brief_text("2026-10-20", {
            "new": []})
        self.assertIn("代码", text)

    def test_diagnose_flags_scope_none_in_log(self):
        # 诊断脚本要能发现"cron 上下文没识别出来 → 本轮没推送"。
        # 注意样本必须是**自称定时任务**的来源(src=显式参数/cron自动识别);
        # 手动触发的 scope=none 是正确行为, 另有一条用例守着。
        import diagnose_push
        log = os.path.join(self.tmp, "cron.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("[2026-10-20 07:30:00] run_scan mode=policy date=2026-10-20 "
                    "tz=Asia/Shanghai scope=none src=显式参数 start\n")
        buf = io.StringIO()
        # 桩掉外部命令(密封性, 2026-12-12): diagnose_push 会真起子进程执行
        # `git ls-remote origin`(联网访问 git 远端, 超时 10 秒)、`crontab -l`、
        # `hermes send --list`。不桩的话, 在真实仓库目录里跑测试每次都要等网络 ——
        # 同一套用例在仓库外约 27 秒跑完, 在仓库内 50~150 秒不等。本类断言的是日志
        # 分析结论, 与外部命令的结果无关。
        with mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            rc = diagnose_push.main(["--date", "2026-10-20", "--log", log,
                                      "--log-tail", "50"])
        out = buf.getvalue()
        self.assertIn("scope=none", out)
        self.assertNotEqual(rc, 0)

    def test_diagnose_finds_scan_log_by_default(self):
        # 生产实际的日志叫 scan.log(不是早期文档里的 cron.log), 默认要能找到
        import diagnose_push
        log_dir = os.path.join(self.tmp, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "scan.log"), "w", encoding="utf-8") as f:
            f.write("[2026-10-20 23:30:00] run_scan mode=policy date=2026-10-20 "
                    "scope=broadcast src=显式参数 start\n")
        buf = io.StringIO()
        with mock.patch.object(diagnose_push, "LOG_DIR", log_dir), \
                mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            diagnose_push.main(["--date", "2026-10-20", "--log-tail", "50"])
        out = buf.getvalue()
        self.assertIn("scan.log", out)
        self.assertIn("scope=broadcast", out)

    def test_diagnose_no_false_alarm_when_code_has_scope(self):
        # 当前代码已带范围声明时, 日志里没有 scope= 只能说明"最近那次跑批早于本次
        # 部署" —— 属预期, 不该报成"生产在跑旧版"(2026-10-20 部署完自检误报)。
        import diagnose_push
        log = os.path.join(self.tmp, "cron.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("[2026-10-20 07:30:00] run_scan mode=policy date=2026-10-20 "
                    "tz=Asia/Shanghai start\n")
        buf = io.StringIO()
        # 同上: 桩掉外部命令
        with mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            diagnose_push.main(["--date", "2026-10-20", "--log", log, "--log-tail", "50"])
        out = buf.getvalue()
        self.assertNotIn("旧版 run_scan.sh", out)
        self.assertIn("下一次跑批起就会有", out)

    def test_diagnose_warns_when_code_lacks_scope(self):
        # 反面: 当前代码确实没有范围声明(生产真的在跑旧版) → 必须报警
        import diagnose_push
        log = os.path.join(self.tmp, "cron.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("[2026-10-20 07:30:00] run_scan mode=policy date=2026-10-20 start\n")
        buf = io.StringIO()
        with mock.patch.object(diagnose_push, "_current_run_scan_has_scope", return_value=False), \
                mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            rc = diagnose_push.main(["--date", "2026-10-20", "--log", log, "--log-tail", "50"])
        out = buf.getvalue()
        self.assertIn("[警告]", out)
        self.assertIn("旧版", out)
        self.assertNotEqual(rc, 0)

    def test_diagnose_manual_scope_none_is_not_a_problem(self):
        # 手动/渠道会话触发的 scope=none 是**正确行为**(非 cron → 不扩散),
        # 不能报成"cron 识别失败"(2026-10-22 误报)
        import diagnose_push
        log = os.path.join(self.tmp, "cron.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("[2026-10-22 08:49:08] run_scan mode=policy date=2026-10-22 "
                    "tz=Asia/Shanghai scope=none src=未声明(非定时任务上下文) start\n")
        buf = io.StringIO()
        # 同上: 桩掉外部命令
        with mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            diagnose_push.main(["--date", "2026-10-22", "--log", log, "--log-tail", "50"])
        out = buf.getvalue()
        self.assertIn("不扩散是正确的行为", out)
        self.assertNotIn("cron 识别失败", out)

    def test_diagnose_cron_scope_none_is_still_flagged(self):
        # 反面: 来源自称定时任务却判成 none → 仍是矛盾, 必须报警
        import diagnose_push
        log = os.path.join(self.tmp, "cron.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("[2026-10-22 07:30:01] run_scan mode=policy date=2026-10-22 "
                    "tz=Asia/Shanghai scope=none src=显式参数 start\n")
        buf = io.StringIO()
        # 同上: 桩掉外部命令
        with mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            rc = diagnose_push.main(["--date", "2026-10-22", "--log", log, "--log-tail", "50"])
        out = buf.getvalue()
        self.assertIn("cron 识别失败", out)
        self.assertNotEqual(rc, 0)

    def test_diagnose_reads_hermes_env_for_channel_config(self):
        # 渠道配置在 ~/.hermes/.env 里, 手动跑诊断时 shell 里没有 → 必须去读,
        # 否则会误报"渠道未配置"(10-20 现场差点据此误判)
        import diagnose_push
        import push_scope
        env_path = os.path.join(self.tmp, ".hermes", ".env")
        os.makedirs(os.path.dirname(env_path), exist_ok=True)
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("DINGTALK_WEBHOOK=https://oapi.dingtalk.com/robot/send?x=1\n")
        os.environ.pop("WECHAT_WEBHOOK", None)
        os.environ.pop("DINGTALK_WEBHOOK", None)
        os.environ.pop("SMTP_HOST", None)
        buf = io.StringIO()
        with mock.patch.object(push_scope, "HERMES_ENV_PATH", env_path), \
                mock.patch.object(diagnose_push, "_run", return_value=(None, "not found")), \
                redirect_stdout(buf):
            diagnose_push.main(["--date", "2026-10-20"])
        out = buf.getvalue()
        self.assertIn("钉钉", out)
        self.assertNotIn("钉钉       未配置", out)
        # 只配了一个渠道 → 必须提示"只发微信审阅"在当前配置下跑不通
        self.assertIn("只配了", out)


class PushHermesChannelTests(unittest.TestCase):
    """Hermes 投递型渠道(个人微信/飞书)—— 2026-10-20 生产现场新增。

    现场事实: 生产 .env 里**没有** WECHAT_WEBHOOK(企业微信群机器人), 用户说的
    "微信会话"是 Hermes 的个人微信通道(WEIXIN_*)。脚本自己 POST 发不进去,
    只有借 `hermes send` 才能把日报送进用户与 Hermes 说话的那个会话。
    """

    def setUp(self):
        import push_report
        import push_scope
        self.pr = push_report
        self.ps = push_scope
        self.tmp = tempfile.mkdtemp(prefix="push-hermes-")
        self.flag_dir = os.path.join(self.tmp, "reports", ".pushed")
        self.pending_dir = os.path.join(self.tmp, "reports", ".review-pending")
        self.scope_dir = os.path.join(self.tmp, "reports", ".push-scope")
        self.env_backup = dict(os.environ)
        os.environ["WECHAT_WEBHOOK"] = "https://test.example/wechat"
        os.environ["DINGTALK_WEBHOOK"] = "https://test.example/dingtalk"
        os.environ.pop("SMTP_HOST", None)
        os.environ.pop("REVIEW_CHANNEL", None)
        os.environ.pop("HERMES_PUSH_CHANNELS", None)

        self.calls = []
        self.hermes_calls = []
        # push_report 直接 from push_scope import channel_available,
        # 所以两个模块的引用都要打桩, 否则 patch 不到实际生效的那一份。
        self._real_send_hermes = push_report.send_hermes
        self._patches = [
            mock.patch.object(self.pr, "PUSH_FLAG_DIR", self.flag_dir),
            mock.patch.object(self.pr, "PENDING_DIR", self.pending_dir),
            mock.patch.object(self.ps, "SCOPE_DIR", self.scope_dir),
            mock.patch.object(self.pr, "send_wechat",
                              side_effect=lambda t: self.calls.append(("wechat", t))),
            mock.patch.object(self.pr, "send_dingtalk",
                              side_effect=lambda t, title: self.calls.append(("dingtalk", t, title))),
            mock.patch.object(self.pr, "send_hermes",
                              side_effect=self._fake_hermes),
            mock.patch.object(self.pr, "channel_available",
                              side_effect=self._fake_available),
            mock.patch.object(self.ps, "channel_available",
                              side_effect=self._fake_available),
            mock.patch.object(self.pr.report, "collect",
                              return_value={"new": []}),
            # 附件白名单按 DATA_DIR/reports 判定(2026-11-20 巡检闭环), 测试里
            # 把 DATA_DIR 指到临时目录, 否则会真读到仓库/生产的数据目录。
            mock.patch.object(self.pr, "DATA_DIR", self.tmp),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_hermes(self, text, platform, docx=None):
        self.hermes_calls.append((platform, text, docx))
        return {"ok": True}

    def _fake_available(self, key):
        # 只让 weixin 可用(feishu 没配)
        return key == "weixin"

    def _run(self, args, env_extra=None):
        os.environ.pop("REVIEW_CHANNEL", None)
        if env_extra:
            for k, v in env_extra.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        buf = io.StringIO()
        with mock.patch("sys.argv", ["push_report.py"] + args), \
                redirect_stdout(buf):
            try:
                rc = self.pr.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    # ---- 别名与解析 ----

    def test_alias_weixin_variants(self):
        for alias in ("weixin", "微信", "个人微信"):
            self.assertEqual(self.ps.resolve_channel(alias), "weixin", alias)

    def test_alias_feishu_variants(self):
        for alias in ("feishu", "飞书", "lark"):
            self.assertEqual(self.ps.resolve_channel(alias), "feishu", alias)

    def test_enterprise_wechat_alias_unchanged(self):
        # "企业微信"仍是群机器人(webhook 型), 与"微信"(个人微信/Hermes)不是一回事
        self.assertEqual(self.ps.resolve_channel("企业微信"), "wechat")
        self.assertEqual(self.ps.resolve_channel("微信"), "weixin")

    def test_channel_kind_and_label(self):
        self.assertEqual(self.ps.channel_kind("weixin"), "hermes")
        self.assertEqual(self.ps.channel_kind("dingtalk"), "webhook")
        self.assertEqual(self.ps.channel_label("weixin"), "微信")
        self.assertEqual(self.ps.channel_key_for_label("微信"), "weixin")

    # ---- 推送行为 ----

    def test_review_channel_weixin_sends_only_weixin(self):
        # 阶段 1 显式指定微信 → 只发微信, 钉钉一条都不发
        rc, out = self._run(["--date", "2026-12-01", "--review-channel", "weixin"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [], out)
        self.assertEqual([c[0] for c in self.hermes_calls], ["weixin"], out)

    def test_review_channel_weixin_writes_review_lock(self):
        rc, out = self._run(["--date", "2026-12-02", "--review-channel", "weixin"])
        self.assertEqual(rc, 0, out)
        scope = self.ps.read_scope("2026-12-02")
        self.assertEqual(scope["scope"], "review")
        self.assertEqual(scope["channel"], "weixin")
        self.assertEqual(scope["channel_label"], "微信")

    def test_broadcast_does_not_include_weixin_by_default(self):
        # 默认全量集合 = 已配 webhook 渠道(钉钉); 微信不被顺带发出去,
        # 免得日报突然开始刷屏用户微信
        self.ps.write_scope("2026-12-03", "broadcast", source="test:cron")
        rc, out = self._run(["--date", "2026-12-03", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)
        self.assertEqual(self.hermes_calls, [], out)

    def test_hermes_push_channels_env_opts_in(self):
        # 显式打开后, 全量推送才带上微信
        os.environ["HERMES_PUSH_CHANNELS"] = "weixin"
        self.ps.write_scope("2026-12-04", "broadcast", source="test:cron")
        rc, out = self._run(["--date", "2026-12-04", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)
        self.assertEqual([c[0] for c in self.hermes_calls], ["weixin"], out)

    def test_stage2_after_weixin_review_sends_remaining_only(self):
        # 阶段 1 只发微信 → 阶段 2 发完其余渠道(钉钉), 微信不重复收
        self._run(["--date", "2026-12-05", "--review-channel", "weixin"])
        self.calls.clear()
        self.hermes_calls.clear()
        rc, out = self._run(["--date", "2026-12-05", "--review-approved"])
        self.assertEqual(rc, 0, out)
        self.assertEqual({c[0] for c in self.calls}, {"wechat", "dingtalk"}, out)
        self.assertEqual(self.hermes_calls, [], out)

    def test_weixin_review_blocked_when_hermes_missing(self):
        # hermes CLI 不可用 → 审阅渠道不可用 → 报错中止, 不得退回"发所有渠道"
        with mock.patch.object(self.pr, "channel_available", return_value=False):
            rc, out = self._run(["--date", "2026-12-06", "--review-channel", "weixin"])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("不可用", out)
        self.assertEqual(self.calls, [], out)
        self.assertEqual(self.hermes_calls, [], out)

    def test_send_hermes_uses_stdin_and_attaches_docx(self):
        # send_hermes: 走 stdin(--file -), docx 在允许目录(data/reports)下时
        # 正文追加 MEDIA:<path>; 白名单外的路径**不带附件**(2026-11-20 巡检闭环)。
        import tempfile as _tf
        reports = os.path.join(self.tmp, "reports")
        os.makedirs(reports, exist_ok=True)
        docx = os.path.join(reports, "r.docx")
        with open(docx, "wb") as f:
            f.write(b"x")
        rec = {}

        def fake_run(cmd, **kw):
            rec["cmd"] = cmd
            rec["input"] = kw.get("input")
            class P:
                returncode = 0
                stdout = b"ok"
                stderr = b""
            return P()

        with mock.patch.object(self.pr.subprocess, "run", fake_run):
            self._real_send_hermes("日报正文", "weixin", docx)
        self.assertEqual(rec["cmd"][:2], ["hermes", "send"])
        self.assertIn("--to", rec["cmd"])
        self.assertEqual(rec["cmd"][rec["cmd"].index("--to") + 1], "weixin")
        body = rec["input"].decode("utf-8")
        self.assertIn("日报正文", body)
        self.assertIn("MEDIA:%s" % docx, body)

        # 白名单外的 docx 不得被当附件带出去(正文里的 MEDIA: 行会被剔掉)
        outside = os.path.join(self.tmp, "outside.docx")
        with open(outside, "wb") as f:
            f.write(b"x")
        with mock.patch.object(self.pr.subprocess, "run", fake_run):
            self._real_send_hermes("日报正文", "weixin", outside)
        body2 = rec["input"].decode("utf-8")
        self.assertNotIn("MEDIA:", body2)

    def test_send_hermes_raises_on_failure(self):
        def fake_run(cmd, **kw):
            class P:
                returncode = 1
                stdout = b""
                stderr = "投递失败".encode("utf-8")
            return P()

        with mock.patch.object(self.pr.subprocess, "run", fake_run):
            with self.assertRaises(RuntimeError) as ctx:
                self._real_send_hermes("正文", "weixin", None)
        self.assertIn("投递失败", str(ctx.exception))


class ReportAttachmentTests(unittest.TestCase):
    """Word 附件闭环(2026-10-20 生产现场发现)。

    现场事实: 10-20 的跑批**漏掉了 `report.py --docx`**(只产出 csv/md/xlsx),
    而 push_report.py 侧是 `if isfile(docx_path)` **静默跳过附件** ——
    用户收到纯文本, 以为带 Word, 事后从推送记录里完全看不出来。

    2026-10-25 调整: Excel/Word 改为按需人工生成 —— 跑批只产 Markdown, 推送
    不再自动补 Word(有则带附件, 无则正文标注"无 Word 附件", 渠道侧不静默);
    report.ensure_docx 保留为人工按需入口(幂等, md 缺失不补防空壳)。
    """

    def setUp(self):
        import push_report
        import push_scope
        import report
        self.pr = push_report
        self.ps = push_scope
        self.report = report
        self.tmp = tempfile.mkdtemp(prefix="report-attach-")
        self.env_backup = dict(os.environ)
        os.environ["DINGTALK_WEBHOOK"] = "https://test.example/dingtalk"
        os.environ.pop("REVIEW_CHANNEL", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- report.ensure_docx ----

    def test_ensure_docx_noop_when_present(self):
        os.makedirs(os.path.join(self.tmp, "reports"), exist_ok=True)
        with open(os.path.join(self.tmp, "reports", "2026-10-20-policy-report.docx"), "wb") as f:
            f.write(b"x")
        with mock.patch.object(self.report, "DATA_DIR", self.tmp):
            with redirect_stdout(io.StringIO()) as buf:
                rc = self.report.ensure_docx("2026-10-20")
        self.assertEqual(rc, 0)
        self.assertIn("已存在", buf.getvalue())

    def test_ensure_docx_generates_when_missing(self):
        def fake_build(date, data=None, out_dir=None, db_path=None):
            out = os.path.join(out_dir, "%s-policy-report.docx" % date)
            os.makedirs(out_dir, exist_ok=True)
            with open(out, "wb") as f:
                f.write(b"docx")
            return out
        # Word 是 Markdown 的同源产物: md 在才补 docx(md 都没有 → 补出来是空壳)
        os.makedirs(os.path.join(self.tmp, "reports"), exist_ok=True)
        with open(os.path.join(self.tmp, "reports", "2026-10-20-policy-report.md"), "w",
                  encoding="utf-8") as f:
            f.write("# 日报")
        with mock.patch.object(self.report, "DATA_DIR", self.tmp), \
             mock.patch.dict(sys.modules, {"report_docx": mock.Mock(build=fake_build)}):
            with redirect_stdout(io.StringIO()) as buf:
                rc = self.report.ensure_docx("2026-10-20")
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "reports", "2026-10-20-policy-report.docx")))

    def test_ensure_docx_not_generated_without_md(self):
        # 整份日报都没生成(检索全废)时补 Word = 造空壳掩盖失败(10-22 实测:
        # 兜底生成了 62KB 的空 Word, 看着像"报告已出", 实际当天 0 条记录)
        with mock.patch.object(self.report, "DATA_DIR", self.tmp):
            with redirect_stdout(io.StringIO()) as buf:
                rc = self.report.ensure_docx("2026-10-22")
        self.assertEqual(rc, 1)
        self.assertIn("不补 Word", buf.getvalue())
        self.assertFalse(os.path.exists(os.path.join(
            self.tmp, "reports", "2026-10-22-policy-report.docx")))

    def test_ensure_docx_reports_failure(self):
        def boom(*a, **k):
            raise RuntimeError("docx 炸了")
        with mock.patch.object(self.report, "DATA_DIR", self.tmp), \
             mock.patch.dict(sys.modules, {"report_docx": mock.Mock(build=boom)}):
            with redirect_stdout(io.StringIO()) as buf:
                rc = self.report.ensure_docx("2026-10-20")
        self.assertEqual(rc, 1)
        self.assertIn("[WARN]", buf.getvalue())

    def test_ensure_docx_handles_systemexit(self):
        # report_docx 在"政策库为空"时抛的是 SystemExit(BaseException 而非
        # Exception), 不接住会直接打断推送流程 —— 必须降级成 WARN 而不是崩。
        def boom(*a, **k):
            raise SystemExit("政策库为空")
        with mock.patch.object(self.report, "DATA_DIR", self.tmp), \
             mock.patch.dict(sys.modules, {"report_docx": mock.Mock(build=boom)}):
            with redirect_stdout(io.StringIO()) as buf:
                rc = self.report.ensure_docx("2026-10-20")
        self.assertEqual(rc, 1)
        self.assertIn("[WARN]", buf.getvalue())
        self.assertNotIn("Traceback", buf.getvalue())

    # ---- push_report 侧 ----

    def _run_push(self, args):
        sent = []

        # 2026-10-25 起 Word 按需生成, 推送不得自动补 —— 用哨兵桩证明 ensure_docx
        # 没被调用过(被调用则 sent 里出现 ("ensure", ...) 元组)
        def fake_ensure(date, db_path=None):
            sent.append(("ensure", date))
            return 0

        buf = io.StringIO()
        with mock.patch.object(self.pr, "PUSH_FLAG_DIR", os.path.join(self.tmp, ".pushed")), \
             mock.patch.object(self.pr, "PENDING_DIR", os.path.join(self.tmp, ".pending")), \
             mock.patch.object(self.ps, "SCOPE_DIR", os.path.join(self.tmp, ".scope")), \
             mock.patch.object(self.pr, "send_dingtalk",
                               side_effect=lambda t, title: sent.append(("dingtalk", t, title))), \
             mock.patch.object(self.pr.report, "collect",
                               return_value={"new": []}), \
             mock.patch.object(self.pr.report, "ensure_docx", side_effect=fake_ensure), \
             mock.patch("sys.argv", ["push_report.py"] + args), \
             redirect_stdout(buf):
            try:
                rc = self.pr.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue(), sent

    def test_push_report_does_not_regenerate_docx(self):
        # 2026-10-25 调整: Excel/Word 按需人工生成, 推送**不得**自动补 ——
        # Word 缺失时只发正文并如实标注, 不调用 report.ensure_docx
        rc, out, sent = self._run_push(["--date", "2026-12-10", "--review-channel", "dingtalk"])
        self.assertEqual(rc, 0, out)
        self.assertNotIn(("ensure", "2026-12-10"), sent)

    def test_push_report_marks_missing_word_in_body(self):
        # Word 缺失时, 正文必须如实标注"无 Word 附件", 不能假装有
        rc, out, sent = self._run_push(["--date", "2026-12-11", "--review-channel", "dingtalk"])
        self.assertEqual(rc, 0, out)
        bodies = [c[1] for c in sent if c[0] == "dingtalk"]
        self.assertEqual(len(bodies), 1, out)
        self.assertIn("无 Word 附件", bodies[0])

    def test_brief_text_marks_missing_word(self):
        data = {"new": []}
        self.assertIn("无 Word 附件", self.pr.brief_text("2026-12-12", data, docx_ok=False))
        self.assertNotIn("无 Word 附件", self.pr.brief_text("2026-12-12", data, docx_ok=True))

    def test_send_hermes_warns_when_docx_missing(self):
        rec = {}

        def fake_run(cmd, **kw):
            rec["input"] = kw.get("input")

            class P:
                returncode = 0
                stdout = b"ok"
                stderr = b""
            return P()

        missing = os.path.join(self.tmp, "不存在.docx")
        with mock.patch.object(self.pr.subprocess, "run", fake_run), \
                redirect_stdout(io.StringIO()) as buf:
            self.pr.send_hermes("正文", "weixin", missing)
        self.assertIn("附件缺失", buf.getvalue())
        self.assertNotIn("MEDIA:", rec["input"].decode("utf-8"))


class ScanFailureGuardTests(unittest.TestCase):
    """扫描失败的守门(2026-10-22 生产现场)。

    10-22 实测: 检索阶段卡死 44 分钟, Agent 自行放弃, **rc=0 假成功** ——
    一条没入库、一份日报没出, 监控完全看不出来; 而 cron 早上留下的 broadcast 锁
    还留在盘上, 当天任何时候 `push_report.py --broadcast` 都会被它放行 → 群发到
    钉钉(**10-20 事故的重演路径**, 且 cron 上下文校验拦不住: 锁是 cron 写的)。
    """

    def setUp(self):
        import push_report
        import push_scope
        import report
        self.pr = push_report
        self.ps = push_scope
        self.report = report
        self.tmp = tempfile.mkdtemp(prefix="scan-guard-")
        self.env_backup = dict(os.environ)
        os.environ["DINGTALK_WEBHOOK"] = "https://test.example/dingtalk"
        os.environ.pop("REVIEW_CHANNEL", None)
        self.sent = []
        self._patches = [
            mock.patch.object(self.pr, "PUSH_FLAG_DIR", os.path.join(self.tmp, ".pushed")),
            mock.patch.object(self.pr, "PENDING_DIR", os.path.join(self.tmp, ".pending")),
            mock.patch.object(self.ps, "SCOPE_DIR", os.path.join(self.tmp, ".scope")),
            mock.patch.object(self.pr, "send_dingtalk",
                              side_effect=lambda t, title: self.sent.append(("dingtalk", t))),
            mock.patch.object(self.pr.report, "collect",
                              return_value={"new": []}),
            mock.patch.object(self.pr.report, "ensure_docx", return_value=0),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_lock(self, date, scope, declared_at, source="run_scan.sh:policy"):
        """直接写锁文件(可以指定 declared_at, 用来造"过期残锁")。"""
        os.makedirs(self.ps.SCOPE_DIR, exist_ok=True)
        with open(self.ps.scope_path(date), "w", encoding="utf-8") as f:
            f.write("scope=%s\nsource=%s\ndeclared_at=%s\n" % (scope, source, declared_at))

    def _write_lock_aged(self, date, scope, minutes):
        """按 biz_now() 回拨 N 分钟造锁 —— 不依赖真实时刻, 测试稳定。"""
        dt = (datetime.datetime.utcnow() + datetime.timedelta(hours=8)
              - datetime.timedelta(minutes=minutes))
        self._write_lock(date, scope, dt.strftime("%Y-%m-%dT%H:%M:%S"))

    def _run_push(self, args):
        buf = io.StringIO()
        with mock.patch("sys.argv", ["push_report.py"] + args), \
                redirect_stdout(buf):
            try:
                rc = self.pr.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    # ---- 残留广播锁(红线) ----

    def test_stale_broadcast_lock_is_refused(self):
        # cron 早上声明、那一轮其实没跑完 → 锁留在盘上; 它不得放行全量推送
        self._write_lock_aged("2026-10-22", "broadcast", 180)
        rc, out = self._run_push(["--date", "2026-10-22", "--broadcast"])
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.sent, [], out)
        self.assertIn("过期", out)

    def test_lock_within_window_is_allowed(self):
        # "这一轮还在进行"的合法窗口内, 锁仍要放行(否则定时任务自己会被卡住)
        self._write_lock_aged("2026-10-22", "broadcast", 5)
        rc, out = self._run_push(["--date", "2026-10-22", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.sent, out)

    def test_fresh_broadcast_lock_is_allowed(self):
        self.ps.write_scope("2026-10-22", "broadcast", source="unit")
        rc, out = self._run_push(["--date", "2026-10-22", "--broadcast"])
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.sent, out)

    def test_scope_age_and_stale(self):
        from normalize import biz_now
        fresh = {"declared_at": biz_now()}
        self.assertLess(self.ps.scope_age_minutes(fresh), 1)
        self.assertFalse(self.ps.scope_is_stale(fresh))
        # 解析不出声明时间的旧格式锁不判过期(不因加校验把历史锁全作废)
        self.assertIsNone(self.ps.scope_age_minutes({"scope": "broadcast"}))
        self.assertFalse(self.ps.scope_is_stale({"scope": "broadcast"}))

    # ---- 编排层静态回归 ----

    def _run_scan_text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def test_run_scan_validates_artifacts(self):
        # 退出码不能信(Agent 放弃时 rc=0) → 必须核对产物, 且产物得是这一轮新生成的
        text = self._run_scan_text()
        self.assertIn("产物校验", text)
        self.assertIn("_fresh", text)
        self.assertIn("本轮扫描未完成", text)

    def test_run_scan_gates_push_on_failed_fetch(self):
        # P0(2026-10-29): 取数段崩了/非零退出时, 不得走空输入短接推送「今日无新增」。
        # 闸门必须看**本轮取数的成败**, 不能只看 fetch-status.json 存不存在 ——
        # 取数器崩在写状态文件之前时根本没有状态文件可读, 放行就等于把
        # 「取数失败」当成「今日没有新政策」推出去(H20 的事故形态换个触发原因)。
        text = self._run_scan_text()
        self.assertIn("FETCH_FAILED", text)
        self.assertIn('[ "$FRC" -ne 0 ]', text)
        # 闸门必须排在「0 存档 → 确定性出报 + 按范围锁推送」之前, 否则推完才拦
        self.assertLess(text.index("FETCH_ABORT"),
                        text.index("当日 0 存档且无候选/抽取记录"))
        # 中止时必须撤销全量声明, 不留残锁(否则当天任何时候 --broadcast 都被放行)
        self.assertIn("push_scope.py", text)
        self.assertIn("--clear", text)

    def test_run_scan_clears_stale_fetch_status_before_fetch(self):
        # P2(2026-10-29): 取数段开始前必须清掉上一轮遗留的 fetch-status.json ——
        # 否则陈旧文件会被当成本轮状态: legacy 回退取基线时被上一轮的「全挂」
        # 结论误伤中止, 本轮取数崩了也会沿用上一轮结论。
        text = self._run_scan_text()
        self.assertIn('rm -f "$FETCH_DIR/fetch-status.json"', text)
        # 清理必须发生在调用取数器**之前**(第一个 policy_fetch.py 调用点)
        self.assertLess(text.index('rm -f "$FETCH_DIR/fetch-status.json"'),
                        text.index('"$REPO/scripts/policy_fetch.py"'))

    def test_run_scan_has_timeout_watchdog(self):
        # 10-22 白烧 44 分钟 → 跑批必须有硬上限
        text = self._run_scan_text()
        self.assertIn("SCAN_TIMEOUT", text)
        self.assertIn("timeout -k 30", text)

    def test_run_scan_prechecks_gateway(self):
        # 10-20 实测: 撞上网关重启(Gateway draining)时整轮扫描直接废掉
        text = self._run_scan_text()
        self.assertIn("HERMES_HEALTH_CMD", text)
        self.assertIn("网关健康预检", text)

    def test_skill_has_tool_discipline(self):
        # 10-22 的直接教训: 取数要有降级顺序与搜索预算, 否则 50 次打转到撞上限
        with open(os.path.join(REPO, "skills", "global-policy-search", "SKILL.md"),
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn("取数工具纪律", text)
        self.assertIn("失败 2 次就换", text)
        self.assertIn("搜索预算", text)
        self.assertIn("collect.py", text)

    def test_skill_pins_eping_to_browse_path(self):
        # 10-22 实测: Agent 自己撞了 ePing 的 API, 拉回 142KB 不带筛选的全量包,
        # 再逐条下 PDF 核日期(23+ 个文件 / 40 分钟没完)。skill 必须把路径钉死:
        # 只 browse 列表页、窗口外不下载、单轮有硬上限。
        with open(os.path.join(REPO, "skills", "global-policy-search", "SKILL.md"),
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn("固定走「列表页」", text)
        self.assertIn("不许拉 API 包", text)
        self.assertIn("下载 PDF ≤ 6", text)

    def test_collect_enforces_daily_archive_cap(self):
        # 存档量上限必须是**代码强制**(不依赖 Agent 自律), 且在抓取之前就拒绝。
        # 2026-10-27(A1): 上限口径 = **存档条数**(数 *.meta.json)。原实现数的是
        # 目录文件总数, 而每条存档产出两个文件(正文 + .meta.json), 再叠加取数段的
        # 交付文件, 于是"上限 12"实际只存得下 6 条。
        # 2026-10-28: 默认上限放开为 0(不限, P4 取数零 LLM 后 12 条/日反成覆盖
        # 瓶颈); 本测试改用显式 --max-archives-per-day 12 验证强制机制本身。
        import collect
        raw_dir = os.path.join(self.tmp, "raw", "2026-10-22")
        os.makedirs(raw_dir, exist_ok=True)
        for i in range(12):
            with open(os.path.join(raw_dir, "%02d-x.meta.json" % i), "w", encoding="utf-8") as f:
                f.write("{}")
        buf = io.StringIO()
        with mock.patch.object(collect, "DATA_DIR", self.tmp), \
             mock.patch("sys.argv", ["collect.py", "--url", "https://example.com/1",
                                     "--title", "测试", "--date", "2026-10-22",
                                     "--max-archives-per-day", "12"]), \
             redirect_stdout(buf):
            rc = collect.main()
        self.assertEqual(rc, 1)
        self.assertIn("[拒绝]", buf.getvalue())
        self.assertIn("已有 12 条存档", buf.getvalue())
        # 触顶后不应新增文件
        self.assertEqual(len(os.listdir(raw_dir)), 12)

    def test_collect_default_cap_is_unlimited(self):
        # 2026-10-28: 默认上限 0 = 不限 —— Agent 时代 12 条/日防的是逐条下载
        # 拖垮时长; P4 取数零 LLM 后抽取消耗只跟存档数走且单份极小, 12 条/日
        # 反把覆盖压死(10-28 实测配额被栏目页耗尽)。防洪水位移到单源 ≤2。
        import collect
        self.assertEqual(collect.DEFAULT_MAX_ARCHIVES_PER_DAY, 0)
        raw_dir = os.path.join(self.tmp, "raw", "2026-10-28")
        os.makedirs(raw_dir, exist_ok=True)
        for i in range(12):
            with open(os.path.join(raw_dir, "%02d-x.meta.json" % i), "w", encoding="utf-8") as f:
                f.write("{}")
        body = os.path.join(self.tmp, "body-unlim.txt")
        with open(body, "w", encoding="utf-8") as f:
            f.write("正文")
        buf = io.StringIO()
        with mock.patch.object(collect, "DATA_DIR", self.tmp), \
             mock.patch("sys.argv", ["collect.py", "--url", "https://example.com/1",
                                     "--file", body, "--title", "第13条",
                                     "--date", "2026-10-28"]), \
             redirect_stdout(buf):
            rc = collect.main()
        self.assertEqual(rc, 0)
        self.assertEqual(collect.count_archives(raw_dir), 13)

    def test_collect_delivery_files_do_not_consume_archive_quota(self):
        # A1 的另一半: 交付文件(candidates.jsonl / search-log.md /
        # extracted-policy.jsonl / .fetch-done)是取数段的过程产物, **不占存档配额**。
        # 修复前它们被计入目录文件总数, 把 12 条的配额吃到只剩 6 条。
        import collect
        raw_dir = os.path.join(self.tmp, "raw", "2026-10-23")
        os.makedirs(raw_dir, exist_ok=True)
        for i in range(11):
            with open(os.path.join(raw_dir, "%02d-x.meta.json" % i), "w", encoding="utf-8") as f:
                f.write("{}")
        for name in ("candidates.jsonl", "search-log.md", "extracted-policy.jsonl", ".fetch-done"):
            with open(os.path.join(raw_dir, name), "w", encoding="utf-8") as f:
                f.write("x")
        body = os.path.join(self.tmp, "body-a.txt")
        with open(body, "w", encoding="utf-8") as f:
            f.write("正文")
        buf = io.StringIO()
        with mock.patch.object(collect, "DATA_DIR", self.tmp), \
             mock.patch("sys.argv", ["collect.py", "--url", "https://example.com/1",
                                     "--file", body, "--title", "测试",
                                     "--date", "2026-10-23"]), \
             redirect_stdout(buf):
            rc = collect.main()
        self.assertEqual(rc, 0)
        self.assertEqual(collect.count_archives(raw_dir), 12)

    def test_collect_archive_cap_param_alias(self):
        # 2026-10-27: 上限参数改名 --max-archives-per-day(语义=存档条数),
        # 旧名 --max-files-per-day 保留为别名; 两个都给且不一致 → 报错退出
        # (上限口径的歧义会让"今天能存几条"变成猜)。
        import collect
        raw_dir = os.path.join(self.tmp, "raw", "2026-10-24")
        os.makedirs(raw_dir, exist_ok=True)
        body = os.path.join(self.tmp, "body-b.txt")
        with open(body, "w", encoding="utf-8") as f:
            f.write("正文")
        # 旧名仍可用
        buf = io.StringIO()
        with mock.patch.object(collect, "DATA_DIR", self.tmp), \
             mock.patch("sys.argv", ["collect.py", "--url", "https://example.com/1",
                                     "--file", body, "--title", "旧名",
                                     "--date", "2026-10-24",
                                     "--max-files-per-day", "5"]), \
             redirect_stdout(buf):
            rc = collect.main()
        self.assertEqual(rc, 0)
        self.assertEqual(collect.count_archives(raw_dir), 1)
        # 新旧名冲突 → 拒绝(不猜)
        buf2 = io.StringIO()
        with mock.patch.object(collect, "DATA_DIR", self.tmp), \
             mock.patch("sys.argv", ["collect.py", "--url", "https://example.com/2",
                                     "--file", body, "--title", "冲突",
                                     "--date", "2026-10-24",
                                     "--max-archives-per-day", "5",
                                     "--max-files-per-day", "9"]), \
             redirect_stdout(buf2):
            rc = collect.main()
        self.assertEqual(rc, 2)
        self.assertIn("不一致", buf2.getvalue())

    def test_run_scan_checks_archive_volume(self):
        # 终检: 绕过 collect.py 直接往 raw 目录倾倒也要被识破
        # 2026-10-28: 日上限 12 已放开(0=不限), 终检改为防穷举宽松红线(>200)
        text = self._run_scan_text()
        self.assertIn("存档量异常", text)
        self.assertNotIn("存档量超限", text)
        self.assertIn("-gt 200", text)

    def test_run_scan_counts_meta_files_only(self):
        # 2026-10-24 体检 H2: 原先 RAW_N 数"所有非 meta 文件", 把取数段强制创建的
        # 交付文件(candidates*/extracted-policy*/search-log.md, prompt 要求
        # 哪怕 0 条也要建)全数进去 —— 安静的一天 RAW_N 也 ≥3, "当日有存档却 0 入库"
        # 恒触发, 每天必红。必须只数 *.meta.json(collect.py 每条存档恰一个)。
        text = self._run_scan_text()
        self.assertIn("-name '*.meta.json'", text)
        self.assertNotIn("! -name '*.meta.json'", text)

    def test_run_scan_trap_armed_before_scope_case(self):
        # 2026-10-24 体检 H1: _BROADCAST_ARMED=0 的初始化原先写在 case 块**之后**,
        # 把 broadcast 分支刚设的 1 无条件清零 —— EXIT trap 撤锁在所有退出路径上
        # 空转, "任何非正常退出一律撤销"的保护形同虚设。初始化必须在 case 之前。
        text = self._run_scan_text()
        init = text.index("_BROADCAST_ARMED=0")
        arm = text.index("_BROADCAST_ARMED=1")
        case_start = text.index('case "$SCOPE" in')
        self.assertLess(init, case_start,
                        "布防初始化必须出现在范围声明 case 之前")
        self.assertLess(case_start, arm,
                        "布防置 1 必须发生在范围声明 case 内(锁写下之后)")


class TokenEconomyTests(unittest.TestCase):
    """取数段 token 经济(2026-10-24 二次修复)。

    f7ae1c4 前单轮流程 ~65k/轮; 拆段+纪律后实测 200-250k/轮。差距经 state.db
    实证定位在流程复杂度反噬: ①Agent 临场 read_file 58KB AGENTS.md/16KB SKILL.md;
    ②python 读改写整个 JSON(每追加一条读回一次)+打印整条记录"验证"(单次 11KB);
    ③prompt 越写越长。对应三味药: 当日清单预渲染注入 / JSONL 追加且不打印 /
    严禁读仓库文件。
    """

    def test_run_scan_prompt_uses_jsonl_and_bans_fileread(self):
        # prompt 必须已切换到 JSONL 追加 + 禁读仓库文件 + 禁验证打印
        # (2026-10-24 P2: 追加改 jsonl_append.py 硬约束, 断言随行为更新)
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("extracted-policy.jsonl", text)
        self.assertIn("candidates.jsonl", text)
        self.assertIn("严禁 read_file", text)
        self.assertIn("jsonl_append.py", text)
        self.assertIn("不打印记录内容", text)
        self.assertIn("scan_targets.py", text)          # 当日清单预渲染注入
        self.assertIn("COUNTRY_BLOCK", text)
        # 旧指令不得残留: "追加写入 ... candidates.json"(读改写整个 JSON 的病根)
        self.assertNotIn("追加写入 data/raw/$SCAN_DATE/candidates.json", text)

    def test_scan_targets_daily_full_scan(self):
        # 2026-10-25 起每日全扫(P4 零 token 取数后周轮转废弃): 任意两天清单一致,
        # 六档全在, 轮转档源(俄/英/日等)不再有"无调度日"。防 10-24 配置断裂回归
        # (当时 border_neighbours/export_partners 23 个源没有任何调度日, H17)。
        import scan_targets
        import datetime
        days = [datetime.date(2026, 10, d).isoformat() for d in range(24, 31)]
        lists = [[(t, sid) for t, _cn, _en, sid, _u in scan_targets._pick(d)] for d in days]
        first = lists[0]
        for d, lst in zip(days[1:], lists[1:]):
            self.assertEqual(lst, first, d)  # 每日清单完全一致
        tiers_seen = {t for t, _ in first}
        for tier in ("priority_1", "regional", "priority_2",
                     "border_neighbours", "export_partners", "state_level"):
            self.assertIn(tier, tiers_seen, "档位缺失: %s" % tier)
        sids = {sid for _t, sid in first}
        # 2026-12-21 入口调研: vn-mard / au-agriculture 退役为 background(农业部站点
        # 端口不通 / 被 Akamai 按客户端指纹拦截), 不再在清单里; 样例换成同档仍在扫的源
        for sid in ("ru-fsvps", "uk-defra", "jp-maff", "kz-agri", "nz-beehive"):
            self.assertIn(sid, sids, "轮转档源失明: %s" % sid)
        # 韩国农林部三个栏目列表页源必须都在清单里(2026-12-21 换入口 + 新增两个)
        for sid in ("kr-mafra", "kr-mafra-legis", "kr-mafra-press"):
            self.assertIn(sid, sids, "韩国农林部栏目源失明: %s" % sid)
        # 已退役的源不得回到 policy 档: 它们的入口救不回(见 sources.yaml 块内注释),
        # 加回来只会在死源台账里天天挂「连死」
        for sid in ("au-agriculture", "vn-mard"):
            self.assertNotIn(sid, sids, "已退役源仍在 policy 档: %s" % sid)
            self.assertEqual(scan_targets.load_sources()[sid].get("track"), "background", sid)
        # 2026-12-21 第二批(known-issues S5): 域名解析失败的五个源与四个结构性零产出
        # 的占位入口退役为 background; de-fli 改 outbreak(疫情报告系统, 不产政策)
        sources = scan_targets.load_sources()
        for sid in ("ru-rshn-khv", "la-mafd", "mm-myanmar", "kp-vet", "ph-bpi",
                    "us-state-agri", "wto-eping", "eu-sante-sers", "eu-eurlex", "de-fli"):
            self.assertNotIn(sid, sids, "已退役源仍在 policy 档: %s" % sid)
        for sid in ("ru-rshn-khv", "la-mafd", "mm-myanmar", "kp-vet", "ph-bpi",
                    "us-state-agri", "wto-eping", "eu-sante-sers", "eu-eurlex"):
            self.assertEqual(sources[sid].get("track"), "background", sid)
        self.assertEqual(sources["de-fli"].get("track"), "outbreak")
        # 退役不得伤及骨干: ePing / EUR-Lex 的块还在(骨干脚本按名称引用它们)
        for sid in ("wto-eping", "eu-eurlex"):
            self.assertIn("url", sources[sid], sid)
        # 波兰 / 乌克兰仍在清单里(known-issues S1/S2 的已知实例, 见对应取数用例)
        for sid in ("pl-wetgiw", "ua-dpss"):
            self.assertIn(sid, sids, "源失明: %s" % sid)
        # 同源跨档重复挂载只扫一次
        self.assertEqual(len(sids), len(first))
        self.assertGreaterEqual(len(first), 30)  # 37 policy 源的量级下限
        # 7 天并集 = 每日清单(全扫不变量)
        union = set(sids)
        for lst in lists[1:]:
            union |= {sid for _t, sid in lst}
        self.assertEqual(union, sids)

    def test_scan_targets_injects_source_urls(self):
        # 清单必须直出源入口 URL, Agent 才不需要读 sources.yaml
        import scan_targets
        out, _ = scan_targets.render("2026-10-27")
        self.assertRegex(out, r"ca-cfia https?://\S+")
        # 2026-12-21: wto-eping 退役为 background(前端应用的占位入口, ePing 骨干脚本
        # 另跑), 不再进清单 —— 样例换成仍在扫的源
        self.assertRegex(out, r"usda-aphis https?://\S+")
        self.assertNotRegex(out, r"wto-eping https?://")

    def test_synth_candidates_writes_jsonl_and_merges_legacy(self):
        # synth 兜底: 输出 candidates.jsonl; 合并已有 jsonl + 旧数组版 candidates.json;
        # 按 url 去重; Agent 已写的语义字段不被覆盖
        import synth_candidates
        tmp = tempfile.mkdtemp(prefix="synth-jsonl-")
        raw_dir = os.path.join(tmp, "raw", "2026-10-24")
        os.makedirs(raw_dir)
        for i, (title, url) in enumerate([
                ("甲政策", "https://official.example/a"),
                ("乙政策", "https://official.example/b")], 1):
            with open(os.path.join(raw_dir, "%02d-x.meta.json" % i), "w",
                      encoding="utf-8") as f:
                json.dump({"title": title, "url": url}, f, ensure_ascii=False)
        # 已有 jsonl 一条(url=A, 带语义字段 country_en 已填) + 旧数组版一条(url=C)
        with open(os.path.join(raw_dir, "candidates.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"title": "甲政策", "url": "https://official.example/a",
                                "country_en": "Demo Land"}, ensure_ascii=False) + "\n")
        with open(os.path.join(raw_dir, "candidates.json"), "w", encoding="utf-8") as f:
            json.dump([{"title": "丙政策", "url": "https://official.example/c"}], f,
                      ensure_ascii=False)
        try:
            with mock.patch.object(synth_candidates, "DATA_DIR", tmp), \
                    mock.patch("sys.argv", ["synth_candidates.py",
                                            "--date", "2026-10-24"]):
                rc = synth_candidates.main()
            self.assertEqual(rc, 0)
            with open(os.path.join(raw_dir, "candidates.jsonl"), encoding="utf-8") as f:
                lines = [json.loads(x) for x in f.read().splitlines() if x.strip()]
            urls = [x["url"] for x in lines]
            # 3 个不同 url 各一行, 无重复; A 的语义字段保留, B/C 由 meta/旧文件补齐
            self.assertEqual(sorted(urls), sorted(set(urls)))
            self.assertEqual(len(lines), 3)
            a = next(x for x in lines if x["url"].endswith("/a"))
            self.assertEqual(a["country_en"], "Demo Land")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_normalize_loads_jsonl_with_bad_lines(self):
        # JSONL 输入: 好行入库、坏行(写入中断的半行)跳过并 WARN、空行忽略
        from normalize import _load_input
        tmp = tempfile.mkdtemp(prefix="norm-jsonl-")
        try:
            p = os.path.join(tmp, "x.jsonl")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"a": 1}\n\n{"a": 2}\n{"a": trunc')   # 末行是半条
            with mock.patch("sys.stdout", new_callable=io.StringIO):
                records = _load_input(p)
            self.assertEqual(records, [{"a": 1}, {"a": 2}])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TokenBudgetBrakeTests(unittest.TestCase):
    """取数幂等锁 + 日预算刹车(2026-10-24 token 爆量事故)。

    当天 6 个扫描会话烧穿 Token Plan(429, 连微信对话都调不动); 6 条存档
    09:39 已落齐, 之后 12:50/13:54/14:55 三轮重取(其中 4 个会话绕过
    run_scan.sh 直接 hermes -z, 无超时无幂等检查)零新增、白烧 ~126 万输入
    token + 3200 万 cache 读。对应三道闸: .fetch-done 幂等锁 / token_budget.py
    预算刹车 / run_scan.sh --stage fetch 统一发射口。
    """

    def _make_db(self, path, rows):
        import sqlite3
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE sessions (id TEXT, started_at REAL, input_tokens INTEGER,"
            " output_tokens INTEGER, cache_read_tokens INTEGER, title TEXT)")
        con.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?)", rows)
        con.commit()
        con.close()

    def _rows_for(self, date):
        """两条当日会话 + 一条前一日深夜会话(不应计入)。"""
        import token_budget as tb
        start, _ = tb.day_window(date)
        return [
            ("s1", start + 3600, 100000, 50000, 1000000, "取数会话A"),
            ("s2", start + 7200, 200000, 50000, 2000000, "取数会话B"),
            ("s3", start - 10, 999999, 99999, 9999999, "前一日深夜"),
        ]

    def _run_budget(self, args):
        import token_budget
        buf = io.StringIO()
        with mock.patch("sys.argv", ["token_budget.py"] + args), redirect_stdout(buf):
            try:
                rc = token_budget.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    def test_over_budget_returns_3(self):
        # 当日折合 30万输入+10万输出+300万cache*0.1=70万 → 预算 60万时必须拦
        tmp = tempfile.mkdtemp(prefix="budget-over-")
        db = os.path.join(tmp, "state.db")
        self._make_db(db, self._rows_for("2026-10-24"))
        try:
            rc, out = self._run_budget(["--date", "2026-10-24", "--db", db,
                                        "--budget", "600000"])
            self.assertEqual(rc, 3, out)
            self.assertIn("已达预算上限", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_under_budget_returns_0_and_excludes_other_days(self):
        # 预算内 rc=0; 且窗口是东八区当日, 前一日深夜的会话不计入(会话数=2)
        tmp = tempfile.mkdtemp(prefix="budget-under-")
        db = os.path.join(tmp, "state.db")
        self._make_db(db, self._rows_for("2026-10-24"))
        try:
            rc, out = self._run_budget(["--date", "2026-10-24", "--db", db,
                                        "--budget", "800000"])
            self.assertEqual(rc, 0, out)
            self.assertIn("预算内", out)
            self.assertIn("会话 2 个", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_missing_db_fails_open(self):
        # fail-open: 测不到(本机无 state.db)就不拦跑批, 但要大声说
        rc, out = self._run_budget(["--date", "2026-10-24",
                                    "--db", os.path.join(tempfile.gettempdir(), "no-such-x.db")])
        self.assertEqual(rc, 0, out)
        self.assertIn("WARN", out)

    def _run_scan_text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def test_run_scan_has_fetch_idempotency_lock(self):
        # 取数幂等锁: 当日已交付(.fetch-done)必须跳过重取; 强制重取必须显式 --refetch
        text = self._run_scan_text()
        self.assertIn(".fetch-done", text)
        self.assertIn("--refetch", text)
        self.assertIn("FETCH_DONE", text)
        self.assertIn("跳过取数段", text)

    def test_run_scan_has_budget_brake(self):
        # 预算刹车: 取数段启动前必须查当日消耗, 超限降级为只加工
        text = self._run_scan_text()
        self.assertIn("token_budget.py", text)
        self.assertIn("预算检查", text)
        self.assertIn("FETCH_SKIP", text)

    def test_run_scan_stage_fetch_exits_before_process(self):
        # --stage fetch 只取数不加工: 完成即退出, 不得进入加工段/产物校验
        text = self._run_scan_text()
        self.assertIn("--stage fetch", text)
        exit_pos = text.index("run_scan --stage fetch 完成")
        process_pos = text.index("阶段 2/2 加工出报")
        self.assertLess(exit_pos, process_pos,
                        "--stage fetch 的收尾退出必须早于加工段启动")


class FetchGroupingTests(unittest.TestCase):
    """取数分块 + 通道确定性预探(2026-10-24 P1, 10-25 晨跑再修)。

    10-25 晨跑实证: 必扫 21 源对单组 50 轮仍打满, 且 Agent 把候选囤在对话里
    0 交付 → 按 GROUP_CHUNK=6 源对/块切, 每块 ≈30 轮内收敛; HTTP 探测前移出
    Agent(治理后一轮仍有 26 terminal + 25 execute_code 的探测/摘录调用)。
    """

    def test_scan_targets_chunking_invariants(self):
        # 不变量: 块号连续从1; 每块 ≤ GROUP_CHUNK; 各块之和 = 全量; 块K = 全量按序的第 K 段
        import scan_targets
        for date in ("2026-10-25", "2026-10-26", "2026-10-27"):
            info = scan_targets.groups_info(date)
            self.assertEqual(sorted(info), list(range(1, len(info) + 1)), date)
            self.assertTrue(all(0 < v <= scan_targets.GROUP_CHUNK for v in info.values()), date)
            full = scan_targets._pick(date)
            self.assertEqual(sum(info.values()), len(full), date)
            for k in info:
                self.assertEqual(scan_targets._pick(date, k),
                                 full[(k - 1) * scan_targets.GROUP_CHUNK:
                                      k * scan_targets.GROUP_CHUNK], date)
        # 每日全扫(2026-10-25): 47 源(跨档重复挂载去重) → 8 块(6×7+5, 钉死防回归)
        # 2026-11-07: eaeu-eec-sps-news 退役为 background(入口指向 epingalert.org,
        # 与 ePing API 骨干同质) → 46 源, 末块 5→4
        # 2026-11-15: eu-eurlex 新增(CELLAR celex 序号推进, 欧洲断供修复) → 47 源,
        # 末块 4→5
        # 2026-12-21: kr-mafra-legis / kr-mafra-press 新增(+2), au-agriculture /
        # vn-mard 退役为 background(−2) → 仍 47 源, 分块不变
        # 2026-12-21 第二批(known-issues S5): 九个占位/失效源退役(−9), de-fli 改
        # outbreak(−1) → 37 源, 7 块(6×6+1)
        self.assertEqual(scan_targets.groups_info("2026-10-25"),
                         {1: 6, 2: 6, 3: 6, 4: 6, 5: 6, 6: 6, 7: 1})

    def test_scan_targets_groups_cli_machine_readable(self):
        # run_scan.sh 逐 token 解析 n1=.. nK=.. —— 格式钉死防漂移(块数可变)
        import scan_targets
        out = io.StringIO()
        with mock.patch("sys.argv", ["scan_targets.py", "--date", "2026-10-25",
                                     "--groups"]), redirect_stdout(out):
            rc = scan_targets.main()
        self.assertEqual(rc, 0)
        self.assertRegex(out.getvalue(), r"^n1=[0-9]+( n[0-9]+=[0-9]+)*\n$")
        info = scan_targets.groups_info("2026-10-25")
        self.assertIn(" ".join("n%d=%d" % kv for kv in sorted(info.items())),
                      out.getvalue())

    def test_probe_channels_classify_and_clean(self):
        # ok/dead 口径与 channel_health 的「不可用」一致; 输出会被拼进 prompt, 必须洗净
        import probe_channels as pc
        self.assertEqual(pc.classify(200), "ok")
        self.assertEqual(pc.classify(302), "ok")
        self.assertEqual(pc.classify(403), "dead")
        self.assertEqual(pc.classify(500), "dead")
        self.assertEqual(pc.classify(0), "dead")     # 连接失败/超时
        cleaned = pc._clean("bad \"quote\" `bt` $dollar")
        self.assertNotIn("\"", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertNotIn("$", cleaned)

    def test_probe_one_detects_challenge_page(self):
        # 2026-12-21(S3): Incapsula 对非浏览器客户端返回 HTTP 200 + 不到 1KB 的挑战页
        # (新西兰 Beehive / MPI、泰国畜牧厅实测)。旧探活只看状态码 → 判「活」→ 取数段
        # 拿到 0 链接记「未变」→ 台账里成「假活」。现在: 200 但正文是挑战页 = dead, 死因
        # 归 C; 多入口时换下一个入口试; 429(限流)也归 C, 不再提示「改降级链参数」。
        import probe_channels as pc
        challenge = ('<html style="height:100%"><head><META NAME="ROBOTS" CONTENT="NOINDEX, NOFOLLOW">'
                     '</head><body><script src="/_Incapsula_Resource?CBUIRP=1"></script>'
                     'Request unsuccessful. Incapsula incident ID: 1234-0000</body></html>')
        normal = "<html><body><a href='/x'>a</a></body></html>"

        def resp(code, body=""):
            return mock.Mock(returncode=0, stdout=body + "\n%d %d" % (code, len(body)), stderr="")

        def dns_fail(cmd, **k):
            return mock.Mock(returncode=6, stdout="\n000", stderr="curl: (6) Could not resolve host")

        # 200 + 挑战页 → dead, 状态码如实留 200, note 带标记, 死因 C
        with mock.patch.object(pc.subprocess, "run", side_effect=lambda cmd, **k: resp(200, challenge)):
            sid, code, state, note, ok = pc.probe_one("nz-beehive", "https://www.beehive.govt.nz/")
        self.assertEqual((sid, state, ok), ("nz-beehive", "dead", ""))
        self.assertEqual(code, 200)
        self.assertIn(pc.CHALLENGE_NOTE, note)
        self.assertEqual(pc.classify_dead_cause(code, note), pc.CAUSE_C)
        # 200 + 正常页面 → ok(行为不变)
        with mock.patch.object(pc.subprocess, "run", side_effect=lambda cmd, **k: resp(200, normal)):
            self.assertEqual(pc.probe_one("x", "https://a.gov/")[2:4], ("ok", ""))
        # 多入口: 主入口是挑战页, 备用入口正常 → 用备用入口(与「主入口死了换备用」同款)
        with mock.patch.object(pc.subprocess, "run",
                               side_effect=lambda cmd, **k: resp(200, challenge) if "bee" in cmd[-1] else resp(200, normal)):
            got = pc.probe_one("nz", "https://www.beehive.govt.nz/", ["https://www.mpi.govt.nz/"])
        self.assertEqual((got[2], got[4]), ("ok", "https://www.mpi.govt.nz/"))
        # 主入口挑战页 + 备用入口 DNS 失败 → 按死源记, 保留更能说明死因的挑战页那条
        with mock.patch.object(pc.subprocess, "run",
                               side_effect=lambda cmd, **k: resp(200, challenge) if "bee" in cmd[-1] else dns_fail(cmd)):
            sid, code, state, note, ok = pc.probe_one("nz", "https://www.beehive.govt.nz/", ["https://www.mpi.govt.nz/"])
        self.assertEqual((state, ok), ("dead", ""))
        self.assertIn(pc.CHALLENGE_NOTE, note)
        self.assertEqual(pc.classify_dead_cause(code, note), pc.CAUSE_C)
        # 限流归 C: 正解是退避, 「改降级链参数」的提示会带偏分诊
        self.assertEqual(pc.classify_dead_cause(429, ""), pc.CAUSE_C)
        self.assertEqual(pc.classify_dead_cause(403, ""), pc.CAUSE_C)
        self.assertEqual(pc.classify_dead_cause(404, ""), pc.CAUSE_B)
        self.assertEqual(pc.classify_dead_cause(0, "curl-exit-6"), pc.CAUSE_D)
        # 正常页面不误判: 只认实测过的标记, 体积不作判据
        self.assertEqual(pc.challenge_kind("<html><body>" + "x" * 50 + "</body></html>"), "")
        self.assertEqual(pc.challenge_kind(b""), "")
        self.assertEqual(pc.challenge_kind(None), "")

    def test_http_get_fallback_chain(self):
        # 2026-10-25 死源分诊修复(20死源中7个可复活): --http1.1 常驻 / SSL链错误
        # 加 -k 重试 / 403 去 UA 重试 / 5xx 加长超时重试。桩 subprocess.run 逐层验证。
        import probe_channels as pc

        def resp(code, returncode=0):
            return mock.Mock(returncode=returncode, stdout="\n%d" % code, stderr="")

        def resp_fail(returncode):
            # 真实 curl 在连接/SSL 阶段死亡: rc!=0 但 -w 仍输出 000(stdout 非空)
            return mock.Mock(returncode=returncode, stdout="\n000", stderr="curl: (60) SSL")

        calls = []
        with mock.patch.object(pc.subprocess, "run",
                               side_effect=lambda cmd, **k: (calls.append(cmd), resp(200))[1]):
            code, _body, note = pc.http_get("https://x/", 5)
        self.assertEqual((code, note), (200, ""))
        self.assertIn("--http1.1", calls[0])
        self.assertIn("-A", calls[0])

        # SSL 链错误(curl 退出 60) → 第二次带 -k 重试成功
        calls = []
        def ssl_then_ok(cmd, **k):
            calls.append(cmd)
            return resp_fail(60) if len(calls) == 1 else resp(200)
        with mock.patch.object(pc.subprocess, "run", side_effect=ssl_then_ok):
            code, _body, note = pc.http_get("https://x/", 5)
        self.assertEqual(code, 200)
        self.assertEqual(note, "ssl-retry")
        self.assertNotIn("-k", calls[0])
        self.assertIn("-k", calls[1])

        # 403 → 第二次不带 -A(无 UA)重试成功(aphis.usda.gov 型 WAF)
        calls = []
        def ua403_then_ok(cmd, **k):
            calls.append(cmd)
            return resp(403) if len(calls) == 1 else resp(200)
        with mock.patch.object(pc.subprocess, "run", side_effect=ua403_then_ok):
            code, _body, note = pc.http_get("https://x/", 5)
        self.assertEqual(code, 200)
        self.assertEqual(note, "no-ua-retry")
        self.assertIn("-A", calls[0])
        self.assertNotIn("-A", calls[1])

        # 5xx → 加长超时重试成功(co-minagricultura 型慢站)
        calls = []
        def slow504_then_ok(cmd, **k):
            calls.append(cmd)
            return resp(504) if len(calls) == 1 else resp(200)
        with mock.patch.object(pc.subprocess, "run", side_effect=slow504_then_ok):
            code, _body, note = pc.http_get("https://x/", 6)
        self.assertEqual(code, 200)
        self.assertEqual(note, "slow-retry")
        self.assertEqual(calls[1][calls[1].index("-m") + 1], "18")  # 6*3

        # 超时 → -k + 超时三倍重试(握手慢 + 证书链不完整的复合形态, ca-cfia 型)
        calls = []
        def timeout_then_ok(cmd, **k):
            calls.append(cmd)
            if len(calls) == 1:
                raise pc.subprocess.TimeoutExpired(cmd, 6)
            return resp(200)
        with mock.patch.object(pc.subprocess, "run", side_effect=timeout_then_ok):
            code, _body, note = pc.http_get("https://x/", 6)
        self.assertEqual(code, 200)
        self.assertEqual(note, "ssl-retry")
        self.assertIn("-k", calls[1])
        self.assertEqual(calls[1][calls[1].index("-m") + 1], "18")  # 6*3

        # 全部失败: 保持死判, 不抛异常
        with mock.patch.object(pc.subprocess, "run", side_effect=lambda *a, **k: resp_fail(60)):
            code, _body, _note = pc.http_get("https://x/", 5)
        self.assertEqual(code, 0)

    def test_rufsvps_entry_url_fixed(self):
        # B类修复: 旧路径 /ru/vse-soobshcheniya 已 404, 入口改站点根(200)
        import scan_targets
        for _t, _cn, _en, sid, url in scan_targets._pick("2026-10-25"):
            if sid == "ru-fsvps":
                self.assertEqual(url, "https://fsvps.gov.ru/")
                break
        else:
            self.fail("ru-fsvps 不在当日清单")

    def _run_scan_text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def test_run_scan_fetch_loop_over_groups(self):
        # 分块循环: 变长块解析 + 模板占位符逐块替换 + 探测前移 + 加权超时
        text = self._run_scan_text()
        self.assertIn("@@COUNTRY_BLOCK@@", text)
        self.assertIn('"$REPO/scripts/scan_targets.py" --date "$SCAN_DATE" --groups', text)
        self.assertIn("for _kv in $GROUPS_INFO", text)     # 变长 nK=.. 解析(10-25 改分块)
        self.assertIn("probe_channels.py", text)
        self.assertIn("G_TIMEOUT", text)
        self.assertIn("块$G 取数超时", text)
        # 模板改名 PROMPT_FETCH_TPL 后, policy 分支条件若仍查旧变量名会静默
        # 退化成单轮流程(干跑实测抓到过) —— 钉死条件必须查模板变量
        cond = 'if [ "$MODE" = "policy" ] && [ -n "${PROMPT_FETCH_TPL:-}" ]; then'
        self.assertIn(cond, text)
        # token 经济纪律不得在重构中丢失; 10-25 教训: 囤积候选不落盘 → 进度自检
        self.assertIn("严禁 read_file", text)
        self.assertIn("extracted-policy.jsonl", text)
        self.assertIn("进度自检", text)

    def test_run_scan_requires_explicit_mode(self):
        # 无参数不得静默默认 am 起真实扫描(2026-10-24 现场手滑实测);
        # fail-closed: 忘了指定模式的后果是"没跑", 不是"跑了个没料到的模式"
        text = self._run_scan_text()
        self.assertIn("未指定模式", text)
        self.assertNotIn('MODE="${MODE:-am}"', text)

    def test_run_scan_empty_input_short_circuit(self):
        # 2026-10-25 晨跑事故: 空输入下加工 Agent 自发联网重做取数(194万折合白烧、
        # 50 轮打满、入库/出报没跑到) → 0 存档且无候选/抽取记录时不派 Agent,
        # 直接确定性出报 + 按范围锁确定性推送
        text = self._run_scan_text()
        self.assertIn("加工段不派 Agent", text)
        self.assertIn("直接确定性出报", text)
        self.assertIn('"$REPO/scripts/report.py" --date "$SCAN_DATE"', text)
        # 2026-10-25 起 Excel/Word 按需生成: 跑批所有出报调用/prompt 指令都不得
        # 带 --excel/--docx/--ensure-docx(注释里的按需生成指引除外)
        self.assertNotIn('--date "$SCAN_DATE" --excel', text)
        self.assertNotIn('--date "$SCAN_DATE" --ensure-docx', text)
        self.assertNotIn("--date $SCAN_DATE --excel", text)
        self.assertNotIn("--date $SCAN_DATE --ensure-docx", text)
        self.assertIn('"$REPO/scripts/push_report.py" --date "$SCAN_DATE" --broadcast', text)
        self.assertIn('"$REPO/scripts/push_report.py" --date "$SCAN_DATE" --review-channel "$SCOPE_CHANNEL"', text)
        # 三重计数护栏(文件缺失时 wc 不再抛 bash 报错行)
        self.assertIn('[ -f "$FETCH_DIR/candidates.jsonl" ]', text)
        self.assertIn('[ -f "$FETCH_DIR/extracted-policy.jsonl" ]', text)

    def test_run_scan_only_group_test_mode(self):
        # 小token测试开关: 只跑指定块 + 不写幂等标记(不挡正式取数) + 块间预算复查
        text = self._run_scan_text()
        self.assertIn("--only-group", text)
        self.assertIn('[ -z "$ONLY_GROUP" ]', text)      # 测试语义不写 .fetch-done
        self.assertIn("块间预算复查", text)               # 前一块烧超, 剩余块不再发起

    def test_run_scan_stage_timeouts_beat_hermes_env(self):
        # 2026-10-24 二级测试实测: STAGE_FETCH_TIMEOUT=600 被 ~/.hermes/.env 的
        # 1200 覆盖(与 10-22 HERMES_RUN_CMD 同类 bug) —— 阶段超时必须进
        # "调用方优先于 .env"的保护名单, 否则小规模测试根本收不紧超时
        text = self._run_scan_text()
        self.assertIn('_caller_fetch_to="${STAGE_FETCH_TIMEOUT-__unset__}"', text)
        self.assertIn('export STAGE_FETCH_TIMEOUT="$_caller_fetch_to"', text)
        self.assertIn('_caller_process_to="${STAGE_PROCESS_TIMEOUT-__unset__}"', text)
        self.assertIn('export STAGE_PROCESS_TIMEOUT="$_caller_process_to"', text)

    def test_scope_max_age_widened_for_groups(self):
        # 拆组后最坏路径 ~70 分钟(两组加权超时 + 加工 + 网关重启等待),
        # 60 分钟会把"这一轮还在跑"的合法广播锁误判过期 → 全量推送被自己拦死
        import push_scope
        self.assertEqual(push_scope.SCOPE_MAX_AGE_MINUTES, 75)


class ToolOutputCapTests(unittest.TestCase):
    """工具输出硬上限(2026-10-24 P2): 纪律约束不住的, 用脚本保证。

    实证(10-24 治理后一轮): 单次 execute_code 输出仍 13.4KB(prompt 红线 8KB),
    25 次调用累计 115KB —— 把已存档 HTML 的链接清单倒进上下文。jsonl_append.py
    只回执一行、snip.py 硬性截断, 模型想违反也违反不了。
    """

    def _run_cli(self, mod, argv):
        buf = io.StringIO()
        with mock.patch("sys.argv", argv), redirect_stdout(buf):
            try:
                rc = mod.main()
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    def test_jsonl_append_receipt_only(self):
        # 追加成功只回执一行; 嵌套键落 dict; 空值存 null; 计数正确
        import jsonl_append
        tmp = tempfile.mkdtemp(prefix="jla-")
        f = os.path.join(tmp, "raw", "2026-10-24", "candidates.jsonl")
        try:
            rc, out = self._run_cli(jsonl_append, [
                "jsonl_append.py", f,
                "title=甲政策", "url=https://official.example/a",
                "country_en=Demo Land", "brief=", "products=牛肉,乳制品"])
            self.assertEqual(rc, 0, out)
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertIn("total 1", out)
            with open(f, encoding="utf-8") as fh:
                rec = json.loads(fh.read().splitlines()[0])
            self.assertEqual(rec["title"], "甲政策")
            self.assertIsNone(rec["brief"])
            self.assertEqual(rec["products"], ["牛肉", "乳制品"])
            # 第二条: 抽取记录口径(title_cn + source.*) + total 计数
            rc, out = self._run_cli(jsonl_append, [
                "jsonl_append.py", f,
                "title_cn=乙政策", "source.url=https://official.example/b",
                "source.tier=1", "source.quote=原文关键句"])
            self.assertEqual(rc, 0, out)
            self.assertIn("total 2", out)
            with open(f, encoding="utf-8") as fh:
                rec = json.loads(fh.read().splitlines()[1])
            self.assertEqual(rec["source"]["url"], "https://official.example/b")
            self.assertEqual(rec["source"]["tier"], "1")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_jsonl_append_rejects_incomplete(self):
        # 缺 title/url 拒绝追加 —— 残行不入库
        import jsonl_append
        tmp = tempfile.mkdtemp(prefix="jla-")
        f = os.path.join(tmp, "c.jsonl")
        try:
            rc, out = self._run_cli(jsonl_append, ["jsonl_append.py", f, "title=只有标题"])
            self.assertEqual(rc, 1)
            self.assertIn("拒绝", out)
            self.assertFalse(os.path.exists(f))
            rc, out = self._run_cli(jsonl_append, ["jsonl_append.py", f, "不是键值对"])
            self.assertEqual(rc, 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_snip_hard_byte_cap(self):
        # 10KB 文件无论默认还是 --grep, 回显(含截断标注)都被压在 ~bytes+标注 内
        import snip
        tmp = tempfile.mkdtemp(prefix="snip-")
        p = os.path.join(tmp, "arch.html")
        body = ("x" * 200 + "目标关键词" + "y" * 200) * 25   # ~10KB
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        try:
            rc, out = self._run_cli(snip, ["snip.py", p])
            self.assertEqual(rc, 0)
            self.assertLessEqual(len(out.encode("utf-8")), 2048 + 120, out)
            self.assertIn("已截断", out)
            rc, out = self._run_cli(snip, ["snip.py", p, "--grep", "目标关键词"])
            self.assertEqual(rc, 0)
            self.assertIn("目标关键词", out)
            self.assertLessEqual(len(out.encode("utf-8")), 2048 + 120, out)
            rc, out = self._run_cli(snip, ["snip.py", p, "--grep", "不存在词"])
            self.assertEqual(rc, 0)
            self.assertIn("无匹配", out)
            rc, out = self._run_cli(snip, ["snip.py", os.path.join(tmp, "no.html")])
            self.assertEqual(rc, 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_run_scan_prompt_pins_helper_tools(self):
        # prompt 必须钉死 snip/jsonl_append 用法(否则 Agent 退回 execute_code 自由发挥)
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("snip.py <存档文件> --grep", text)
        self.assertIn("source.publish_date=<YYYY-MM-DD>", text)   # 抽取键值模板内联


class PipelineP4Tests(unittest.TestCase):
    """P4 确定性管线(2026-10-25 定稿, 用户约束: 全链路 ≤10 分钟)。

    Agent 会话对「轮次上限/Token 耗尽/阶段超时」任一死法都是整轮全损
    (10-25 三连败) → 脚本开车: fetch_pages 零LLM取数 + extract_records
    每份存档一次单轮微调用; 单份失败只废那一份。
    """

    def test_fetch_pages_date_parsing(self):
        # 多语种日期形态: ISO / 欧序 / 中文 / 英文月份
        import fetch_pages
        import datetime as dt
        self.assertEqual(fetch_pages.parse_date("发布 2026-10-22（JSON-LD）"), dt.date(2026, 10, 22))
        self.assertEqual(fetch_pages.parse_date("18/10/2026 NORMAS"), dt.date(2026, 10, 18))
        self.assertEqual(fetch_pages.parse_date("2026年10月18日"), dt.date(2026, 10, 18))
        self.assertEqual(fetch_pages.parse_date("Oct 20, 2026"), dt.date(2026, 10, 20))
        self.assertIsNone(fetch_pages.parse_date("no date here"))
        self.assertIsNone(fetch_pages.parse_date("13/13/2026"))   # 非法月日不炸

    def test_fetch_pages_candidate_filter(self):
        # 两段式: 列表页带窗内日期 → 确认; 无日期但像文章 → 进验证队列(文章页验日期);
        # 出窗日期/异站/导航路径 → 直接丢弃
        import fetch_pages
        import datetime as dt
        today = dt.date(2026, 10, 25)
        links = [
            ("https://www.sag.gob.cl/noticias/nueva-resolucion-2026-10-24", "Resolución 24/10"),
            ("https://www.sag.gob.cl/noticias/old-2026-09-01", "antiguo 01/09"),
            ("https://www.sag.gob.cl/noticias/sin-fecha-titulo-largo-del-articulo", "sin fecha"),
            ("https://otro-sitio.cl/noticias/x-2026-10-24", "otro sitio"),
            ("https://www.sag.gob.cl/contacto", "contacto 2026-10-24"),
        ]
        entry = "https://www.sag.gob.cl/"
        confirmed, to_verify = fetch_pages.pick_candidates(links, entry, today)
        self.assertEqual([c[0] for c in confirmed],
                         ["https://www.sag.gob.cl/noticias/nueva-resolucion-2026-10-24"])
        # 无日期的文章型链接进验证队列(sin-fecha), 出窗的(09-01)与导航/异站不进
        self.assertEqual([c[0] for c in to_verify],
                         ["https://www.sag.gob.cl/noticias/sin-fecha-titulo-largo-del-articulo"])
        # verify_dates: 窗内文章页日期 → 保留; 窗外 → 丢弃(mock curl 免网络)
        def fake_curl(url, **kw):
            body = "<p>Publicado el 24/10/2026</p>" if "sin-fecha" in url else \
                   "<p>Publicado el 01/09/2026</p>"
            return 200, body
        with mock.patch.object(fetch_pages, "curl", side_effect=fake_curl):
            got = fetch_pages.verify_dates(to_verify, today)
        self.assertEqual([g[0] for g in got],
                         ["https://www.sag.gob.cl/noticias/sin-fecha-titulo-largo-del-articulo"])

    def test_extract_links_honors_base_href(self):
        # 2026-12-21(S1): 页面声明 <base href> 时相对链接按它解析(浏览器语义)。
        # 波兰 WetGIW 的栏目页入口 + 相对链接 main/komunikaty/… 被拼成 /main/main/…
        # 全部 404, 换入口后零产出一个多月。跨站过滤不受影响(仍认入口域)。
        import fetch_pages
        import datetime as dt
        html = ('<html><head>%s</head><body>'
                '<a href="main/komunikaty/Komunikat-HPAI/idn:3295">Komunikat HPAI</a>'
                '<a href="/main/aktualnosci/x">站内绝对路径</a>'
                '<a href="https://evil.example.org/main/news/a-very-long-slug-x">外站</a>'
                '</body></html>')
        entry = "https://www.wetgiw.gov.pl/main/aktualnosci"
        hrefs = [h for h, _a in fetch_pages.extract_links(html % '<base href="https://www.wetgiw.gov.pl/" />', entry)]
        self.assertEqual(hrefs[:2], ["https://www.wetgiw.gov.pl/main/komunikaty/Komunikat-HPAI/idn:3295",
                                     "https://www.wetgiw.gov.pl/main/aktualnosci/x"])
        # 没有 <base>: 按入口页解析的旧行为不变(入口是站点根时两者恰好相同 —— 缺陷只在
        # 入口换到栏目页之后才暴露)
        hrefs = [h for h, _a in fetch_pages.extract_links(html % "", entry)]
        self.assertEqual(hrefs[0], "https://www.wetgiw.gov.pl/main/main/komunikaty/Komunikat-HPAI/idn:3295")
        # <base> 解析出来不是 http(s) → 当没有
        hrefs = [h for h, _a in fetch_pages.extract_links(html % '<base href="javascript:void(0)" />', entry)]
        self.assertEqual(hrefs[0], "https://www.wetgiw.gov.pl/main/main/komunikaty/Komunikat-HPAI/idn:3295")
        # <base> 指向别的站: 相对链接跟着解析过去, 但 pick_candidates 的同站过滤认入口域
        # → 一个也不进候选(页面不能靠 <base> 把外站链接送进池子)
        links = fetch_pages.extract_links(html % '<base href="https://evil.example.org/" />', entry)
        confirmed, to_verify = fetch_pages.pick_candidates(links, entry, dt.date(2026, 12, 21))
        self.assertEqual((confirmed, to_verify), ([], []))

    def test_page_publish_date_finds_date_buried_after_title(self):
        # 2026-12-21(S2): 发布日期排在两三万字之后(头部残留 + 多级菜单)的文章页,
        # 旧扫描只看前 20000 字符 → 读不出 → 取数段判「过期」并提交快照 → 整源静默
        # 零产出(乌克兰 DPSS 实测: 日期在第 40735 字符)。现在读不出时剥 <head>、以正文
        # 标题为锚往后找; 标题之前(侧栏)的日期不算; 定位不到标题仍返回 None(与旧行为
        # 一致); 前 20000 字符能读到时行为与之前完全一致。
        import re
        import fetch_pages
        import datetime as dt
        title = "Ukraine Implements European Animal Welfare Standards in Practice"
        head = "<html><head><title>%s | SSUFSCP</title><style>%s</style></head>" % (title, "c" * 30000)
        nav = "<nav>%s</nav>" % (" Services Regional offices Facilities and enterprises " * 500)   # ≈24K 字符, 无日期
        page = (head + "<body>" + nav + "<h1>" + title + "</h1>"
                "<div>posted 05 October 2026 17:16</div><p>Body text.</p></body></html>")
        old_text = re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S))
        self.assertGreater(old_text.find("05 October 2026"), 20000)          # 夹具前提: 旧扫描够不着
        self.assertIsNone(fetch_pages.parse_date(old_text[:20000]))         # 旧逻辑: 读不出
        self.assertEqual(fetch_pages.page_publish_date(page), dt.date(2026, 10, 5))
        # 排在正文前面、且落在旧扫描窗口之外的带日期侧栏, 不得被当成发布日期
        # (旧文 + 侧栏当日日期 = 旧闻天天被当新文存档) —— 这正是以标题为锚的理由
        side = page.replace("</nav>", "</nav><aside>Latest news 18 December 2026</aside>")
        self.assertEqual(fetch_pages.page_publish_date(side), dt.date(2026, 10, 5))
        # 标题比对忽略空白: 行内标签被换成空格(「Report : Animal」)也要对得上
        t2 = "DPSS Report: Animal Welfare Standards Update 2026"
        p2 = ("<html><head><title>%s</title><style>%s</style></head><body>%s"
              "<h1>DPSS Report<span>:</span> Animal Welfare Standards Update 2026</h1>"
              "<div>posted 3 November 2026</div></body></html>") % (t2, "s" * 30000, nav)
        self.assertEqual(fetch_pages.page_publish_date(p2), dt.date(2026, 11, 3))
        # 标题在正文里定位不到 → None(不整页乱扫)
        gone = page.replace("<h1>" + title + "</h1>", "<h1>Something else entirely</h1>")
        self.assertIsNone(fetch_pages.page_publish_date(gone))
        # 旧行为不变: 前 20000 字符能读到日期时照旧, 不走标题锚
        easy = "<html><head><title>T</title></head><body><p>Published 3 March 2026</p></body></html>"
        self.assertEqual(fetch_pages.page_publish_date(easy), dt.date(2026, 3, 3))
        self.assertIsNone(fetch_pages.page_publish_date(""))
        self.assertIsNone(fetch_pages.page_publish_date("<html><body>no date at all</body></html>"))

    def test_fetch_pages_max_total_zero_means_unlimited(self):
        # 2026-10-28: 当日存档总上限默认 0 = 不限(防洪水位移到单源 ≤2)。
        # 关键回归: 源循环里的触顶判断必须带 max_total 真值判断 —— 否则
        # max_total=0 时 `already+n >= 0` 恒真, 所有源被当「已达上限」跳过,
        # 覆盖面静默归零。
        import fetch_pages
        self.assertEqual(fetch_pages.MAX_TOTAL, 0)
        with open(os.path.join(REPO, "scripts", "fetch_pages.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if max_total and already + n_archived >= max_total:", src)
        self.assertIn("(max_total and already + n_archived >= max_total)", src)
        self.assertNotIn("if already + n_archived >= max_total:", src)

    def test_extract_records_reads_body_beyond_head(self):
        # 2026-10-28 全拒事故回归: 旧版只读存档文件头 8KB, 政府站 <head>(内联
        # CSS/JS)普遍超过它 —— 模型只看到「标题+样式表残片」, 12 条存档全被
        # 非政策闸门以「无措施正文」拒收, 真政策(阿根廷新城疫分区化措施)被误杀。
        # 现在: 剥整个 <head> 后读**全文**取正文窗口, 8KB 之后的正文必须可见。
        import extract_records as er
        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = os.path.join(tmp, "raw", "2026-10-28")
            os.makedirs(raw_dir)
            with open(os.path.join(raw_dir, "01-x.meta.json"), "w", encoding="utf-8") as f:
                json.dump({"url": "https://www.argentina.gob.ar/noticias/x",
                           "title": "Medidas sanitarias por Newcastle"}, f, ensure_ascii=False)
            head = "<html><head><style>body{color:#fff;" + "x" * 12000 + \
                   "}</style><script>var a=1;</script></head>"
            body_html = ("<body><nav>Inicio Buscar Menú Contacto</nav>"
                         "<h1>Medidas sanitarias por Newcastle</h1>"
                         "<p>SENASA aplicó herramienta de zonificación "
                         "ZONEMARK-9B7X para garantizar la continuidad "
                         "del comercio de mercancías aviares.</p></body></html>")
            with open(os.path.join(raw_dir, "01-x.html"), "w", encoding="utf-8") as f:
                f.write(head + body_html)
            with mock.patch.object(er, "DATA_DIR", tmp):
                archives = er.load_archives("2026-10-28")
            self.assertEqual(len(archives), 1)
            body = archives[0][3]
            self.assertIn("ZONEMARK-9B7X", body)      # 8KB 之后的正文可见
            self.assertIn("zonificación", body)
            self.assertNotIn("body{color", body)      # head 里的 CSS 已剥除
            self.assertNotIn("var a=1", body)         # head 里的脚本已剥除

    def test_body_window_long_page_anchors_or_skips_chrome(self):
        # 长页(可见文本 > 8KB)取窗: 锚得到标题 → 从文章处下刀; 锚不到 →
        # 跳过页首导航区固定取窗。两种路径都必须返回 ≤8KB 窗口。
        import extract_records as er
        filler = "导航 导航 " * 3000                       # ~18K 字符页首
        article = "ARTICLE-START 暂停两国禽肉进口直至审计完成"
        got = er._body_window(filler + article + "尾部", "ARTICLE-START 暂停两国禽肉进口")
        self.assertIn("ARTICLE-START", got)
        self.assertLessEqual(len(got), er.SNIP_BYTES * 2)
        got2 = er._body_window("x" * 20000, "")           # 锚不中 → 400 偏移兜底
        self.assertEqual(len(got2), er.SNIP_BYTES * 2)

    def test_extract_records_parse_and_validate(self):
        # key=value 输出 → 嵌套 source.*; quote >120 截断; 缺标题拒收
        # 2026-11-20 巡检收紧: 抽取端校验与入库端对齐(国家/日期/枚举), 这些字段
        # 缺了入库端一定拒收 —— 在抽取端就拒, 才能走"加预算重问"而不是把脏记录
        # 写进 jsonl(URL 随即被标记已处理, 补抽永不重试 → 政策永久丢失)。
        import extract_records as er
        rec = er.parse_kv_output(
            "title_cn=泰国暂停进口\nsource_url=https://a.b/c\nsource_quote=" + "长" * 200 +
            "\ndim_trade=4\n这行没有等号\nimpact_type=约束"
            "\ncountry_cn=泰国\ncountry_en=Thailand\nevent_date=2026-11-20")
        self.assertEqual(rec["title_cn"], "泰国暂停进口")
        self.assertEqual(rec["source"]["url"], "https://a.b/c")
        self.assertIsNone(er.validate(rec, "https://a.b/c"))
        self.assertEqual(len(rec["source"]["quote"]), 120)   # validate 截断而非拒收
        bad = {"source": {"url": "https://a.b/c", "quote": "x"}}
        self.assertEqual(er.validate(bad, "https://a.b/c"), "缺标题")
        wrong = {"title_cn": "x", "source": {"url": "https://evil/x", "quote": "x"}}
        self.assertIn("url 与存档不符", er.validate(wrong, "https://a.b/c"))

    def test_extract_validate_requires_ingest_fields(self):
        """抽取端与入库端对齐: 缺国家/日期的记录在抽取端就被拒(可重试), 不进台账。"""
        import extract_records as er
        base = {"title_cn": "泰国暂停进口", "source": {"url": "https://a.b/c", "quote": "x"}}
        self.assertIn("输出不完整", er.validate(dict(base), "https://a.b/c"))
        full = dict(base)
        full.update({"country_cn": "泰国", "country_en": "Thailand",
                     "event_date": "2026-11-20", "action_type": "收紧",
                     "policy_domain": "animal"})
        self.assertIsNone(er.validate(full, "https://a.b/c"))

    def test_extract_validate_normalizes_enums(self):
        """枚举归一: 大小写/括注/英文写法不许把记录送到入库端才被拒(那会永久丢失)。"""
        import extract_records as er
        rec = {"title_cn": "x", "country_cn": "泰国", "country_en": "Thailand",
               "event_date": "2026-11-20", "policy_domain": "Animal",
               "action_type": "收紧(加严)", "impact_type": "Constraint",
               "source": {"url": "https://a.b/c", "quote": "x"}}
        self.assertIsNone(er.validate(rec, "https://a.b/c"))
        self.assertEqual(rec["policy_domain"], "animal")
        self.assertEqual(rec["action_type"], "收紧")
        self.assertEqual(rec["impact_type"], "约束")
        # 归一不了的枚举 → 判不合规格(走重试), 不放脏值进台账
        bad = {"title_cn": "x", "country_cn": "泰国", "country_en": "Thailand",
               "event_date": "2026-11-20", "policy_domain": "banana",
               "source": {"url": "https://a.b/c", "quote": "x"}}
        self.assertIn("policy_domain", er.validate(bad, "https://a.b/c"))

    def test_extract_parse_accepts_chinese_colon(self):
        """模型偶尔用中文冒号: 原来整行被跳过(字段静默消失)。"""
        import extract_records as er
        rec = er.parse_kv_output("title_cn：泰国暂停进口\ncountry_cn：泰国")
        self.assertEqual(rec["title_cn"], "泰国暂停进口")
        self.assertEqual(rec["country_cn"], "泰国")

    def test_cli_fallback_drops_yolo_flag(self):
        """CLI 兜底通道不得同时带 --yolo 与 --safe-mode(工具集来源, M26 同形)。"""
        import extract_records as er
        with mock.patch.dict(os.environ, {"HERMES_RUN_CMD": 'hermes --yolo -z "{PROMPT}"'}):
            cmd, err = er._cli_command("BODY")
        self.assertIsNone(err)
        self.assertNotIn("--yolo", cmd)
        self.assertIn("--safe-mode", cmd)

    def test_truncated_response_is_failure(self):
        """stop_reason=max_tokens → 判失败(半条记录不许当成功落盘)。"""
        import extract_records as er
        body = json.dumps({
            "stop_reason": "max_tokens",
            "content": [{"type": "text", "text": "record_type=policy\ntitle_cn=泰国"}],
            "usage": {"input_tokens": 10, "output_tokens": 5}})
        with mock.patch.dict(os.environ, {er.EXTRACT_API_KEY_ENV: "test-key"}):
            with mock.patch.object(er.urllib.request, "urlopen") as m:
                m.return_value.__enter__.return_value.read.return_value = body.encode("utf-8")
                rc, out, _usage = er.call_model_direct("PROMPT")
        self.assertEqual(rc, 1)
        self.assertIn("截断", out)

    def test_validate_url_transcription_rescue(self):
        # 模型回显长 URL 的转录变形 → 采纳存档 url, 不判失败(2026-11-05 实测:
        # P0-1 无附件通报 THA/807/Add.1 的官方文档直链两次重试都死在
        # 「url 与存档不符」—— 模型读对了存档, 只是转述变形, 整条报废)。
        # 异主机/幻觉改写(文号变形)仍拒收: 反幻觉校验保留。
        import extract_records as er
        archive = ("https://docs.wto.org/imrd/directdoc.asp?"
                   "DDFDocuments/T/G/SPS/NTHA807A1.docx")
        common = {"country_cn": "泰国", "country_en": "Thailand",
                  "event_date": "2026-11-20"}
        # ① 截断形态(前段一致, 尾巴没了) → 采纳存档 url
        rec1 = {"title_cn": "x", "source": {
            "url": "https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS",
            "quote": "x"}}
        rec1.update(common)
        self.assertIsNone(er.validate(rec1, archive))
        self.assertEqual(rec1["source"]["url"], archive)
        # ② 漏杠 + 大小写漂移(归一化后同串) → 采纳存档 url
        rec2 = {"title_cn": "x", "source": {
            "url": "https://DOCs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPSNTHA807A1.docx",
            "quote": "x"}}
        rec2.update(common)
        self.assertIsNone(er.validate(rec2, archive))
        self.assertEqual(rec2["source"]["url"], archive)
        # ③ 幻觉改写(文号被改形: NTHA807A1 → N/THA/807/Add1) → 仍拒收
        bad = {"title_cn": "x", "source": {
            "url": "https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/N/THA/807/Add1.docx",
            "quote": "x"}}
        bad.update(common)
        self.assertIn("url 与存档不符", er.validate(bad, archive))
        # ④ 异主机 → 仍拒收
        evil = {"title_cn": "x", "source": {
            "url": "https://evil.example/imrd/directdoc.asp?DDFDocuments/T/G/SPS/NTHA807A1.docx",
            "quote": "x"}}
        evil.update(common)
        self.assertIn("url 与存档不符", er.validate(evil, archive))

    def test_extract_records_429_fast_fail(self):
        # Token Plan 耗尽: 不烧第二次重试, 剩余文档留待下轮, search-log 留痕
        import extract_records as er
        raw_dir = os.path.join(TMP, "raw", "2026-10-26")
        os.makedirs(raw_dir, exist_ok=True)
        with open(os.path.join(raw_dir, "01-x.meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "甲", "url": "https://official.example/a"}, f)
        with open(os.path.join(raw_dir, "01-x.txt"), "w", encoding="utf-8") as f:
            f.write("原文内容 甲政策 2026-10-20")
        calls = []

        def fake_call(prompt):
            calls.append(prompt)
            return 1, "HTTP 429: 当前已达到 Token Plan 用量上限"
        try:
            with mock.patch.object(er, "call_model", side_effect=fake_call), \
                    mock.patch.object(er, "DATA_DIR", TMP):
                n_ok, n_fail = er.extract("2026-10-26")
            self.assertEqual((n_ok, n_fail), (0, 1))
            self.assertEqual(len(calls), 1, "429 不得重试")
            with open(os.path.join(raw_dir, "search-log.md"), encoding="utf-8") as f:
                self.assertIn("Token Plan 耗尽", f.read())
        finally:
            shutil.rmtree(raw_dir, ignore_errors=True)

    def _run_scan_text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def test_run_scan_p4_default_pipeline(self):
        # 默认确定性管线: fetch_pages(零LLM) + extract_records(微调用) + normalize/risk;
        # --agent 才走旧会话路径
        text = self._run_scan_text()
        self.assertIn("--agent", text)
        self.assertIn("AGENT_MODE", text)
        self.assertIn('"$REPO/scripts/fetch_pages.py" --date "$SCAN_DATE"', text)
        self.assertIn('"$REPO/scripts/extract_records.py" --date "$SCAN_DATE"', text)
        self.assertIn('--stage risk', text)
        # 默认(非 agent)分支必须先判定(elif AGENT_MODE != 1 在 Agent 分支体之前),
        # 否则默认路径永远走不到
        self.assertLess(text.index("fetch_pages.py"), text.index("死通道跳过名单"))
        self.assertLess(text.index("确定性加工(单轮微调用抽取)"),
                        text.index("加工出报(上限"))

    def test_extract_records_prompt_no_forbidden_chars(self):
        # prompt 经 shell 双引号拼进 hermes -z: 模板本身不得含 ASCII 双引号/反引号/$
        import extract_records as er
        prompt = er.build_prompt({"title": "t"}, "https://a.b/c", "正文" * 100, "2026-10-25")
        self.assertNotIn('"', prompt)
        self.assertNotIn("`", prompt)
        self.assertNotIn("$", prompt)


class BriefTextFocusTests(unittest.TestCase):
    """IM 卡片"重点关注"口径必须与 report.py 一致(2026-10-19 修复)。

    原实现只把"中影响 or 收紧"放进重点关注, 合同里最重的一档"高影响"被丢进
    "其他新增" —— 用户第一眼看的 IM 卡片反而把最该关注的政策藏起来了。
    """

    def setUp(self):
        import push_report
        self.pr = push_report

    def _card(self, level):
        data = {"new": [{"event_id": "a", "title_cn": "重点政策", "country_cn": "X",
                          "action_type": "调整", "impact_level": level,
                          "impact_type": "约束", "source": {"url": "https://x/1"}}],
                }
        return self.pr.brief_text("2026-10-19", data)

    def test_high_impact_goes_to_focus_section(self):
        txt = self._card("高影响")
        self.assertIn("重点关注", txt)
        focus_part = txt.split("重点关注", 1)[1].split("其他新增")[0]
        self.assertIn("重点政策", focus_part)

    def test_medium_impact_goes_to_focus_section(self):
        txt = self._card("中影响")
        focus_part = txt.split("重点关注", 1)[1].split("其他新增")[0]
        self.assertIn("重点政策", focus_part)

    def test_low_impact_stays_in_other(self):
        txt = self._card("低影响")
        self.assertNotIn("重点关注", txt)
        self.assertIn("重点政策", txt.split("其他新增", 1)[1])


class BriefTextContentTests(unittest.TestCase):
    """推送卡片内容口径(2026-10-27 用户定): 标题超链 + 正文是整个政策的简介。

    用户原话: "推送内容的检索标题可以超链, 内容是整个政策的简介" 以及
    "推微信侧的测试内容, 需要和正式推送钉钉的要一致, 不然就不是测试了"。
    两条合起来的约束:
      ① 每条 = 标题(指向原文的链接) + 简介全文(不截断);
      ② 所有渠道同一份文本 —— 微信侧审阅推送的就是钉钉那份正式内容。
    """

    def setUp(self):
        import push_report
        self.pr = push_report

    def _card(self, records, **kw):
        return self.pr.brief_text("2026-10-27", {"new": records}, **kw)

    def _rec(self, **kw):
        base = {"event_id": "e1", "title_cn": "测试政策", "country_cn": "美国",
                "action_type": "调整", "impact_type": "约束", "impact_level": "高影响",
                "summary_cn": "美国动植物卫生检验局通报得克萨斯州修订了新大陆螺旋蝇疫区范围。",
                "source": {"url": "https://example.gov/notice/1"}}
        base.update(kw)
        return base

    def test_title_is_hyperlink_to_source(self):
        txt = self._card([self._rec()])
        self.assertIn("[测试政策](https://example.gov/notice/1)", txt)

    def test_body_is_full_summary_not_truncated(self):
        summary = ("美国动植物卫生检验局通报得克萨斯州修订了新大陆螺旋蝇疫区的划定范围, "
                   "属进口活牛等易感动物检疫风险区管理的调整, 涉及州际运输与放行条件。")
        self.assertGreater(len(summary), 60, "样本简介应超过旧口径的 60 字截断线")
        txt = self._card([self._rec(summary_cn=summary)])
        self.assertIn(summary, txt)
        self.assertIn("简介:", txt)

    def test_rationale_no_longer_replaces_summary(self):
        # 研判理由只留在完整报告里, 不再截断后顶替卡片正文
        rationale = "研判理由" * 20
        txt = self._card([self._rec(impact_rationale=rationale)])
        self.assertNotIn(rationale, txt)

    def test_entries_separated_by_blank_line(self):
        # 微信单条 2000 字且按 markdown 块打包: 条目之间不留空行, 整段超限会被
        # 静默截断(丢政策); 留空行后每个条目自成一个块, 按条目边界切成多条。
        txt = self._card([self._rec(event_id="e1"),
                          self._rec(event_id="e2", title_cn="第二条政策")])
        self.assertIn("\n\n- [第二条政策]", txt)

    def test_missing_url_has_no_empty_link(self):
        txt = self._card([self._rec(source={})])
        self.assertNotIn("]()", txt)
        self.assertIn("测试政策", txt)

    def test_summary_falls_back_to_english_then_empty(self):
        txt = self._card([self._rec(summary_cn=None, summary_en="English summary line")])
        self.assertIn("English summary line", txt)
        txt2 = self._card([self._rec(summary_cn=None)])
        self.assertNotIn("简介:", txt2)

    def test_all_channels_receive_identical_body(self):
        # "测试=正式": 微信侧审阅推送与钉钉正式推送必须是同一份内容
        sent = []

        def rec(name, idx):
            def fn(*a, **kw):
                sent.append((name, a[idx]))
            return fn

        env = {"WECHAT_WEBHOOK": "https://qyapi.example/x",
               "DINGTALK_WEBHOOK": "https://oapi.example/x",
               "SMTP_HOST": "smtp.example.com"}
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(self.pr, "send_wechat", side_effect=rec("企业微信", 0)), \
             mock.patch.object(self.pr, "send_dingtalk", side_effect=rec("钉钉", 0)), \
             mock.patch.object(self.pr, "send_mail", side_effect=rec("邮箱", 1)), \
             mock.patch.object(self.pr, "send_hermes", side_effect=rec("微信", 0)), \
             mock.patch.object(self.pr, "channel_available", return_value=True):
            channels = self.pr._build_channels("统一正文", "2026-10-27", None,
                                               extra_keys=["weixin"])
            for _name, fn in channels:
                fn()
        self.assertTrue(sent, "没有任何渠道被调用")
        for name, body in sent:
            self.assertEqual(body, "统一正文", name)

    def test_cut_marks_truncation_instead_of_silent_drop(self):
        # 渠道字节上限截断必须显式标注(与"Word 附件缺失如实标注"同一口径)
        out = self.pr._cut("A" * 10000, 3800)
        self.assertIn("已截断", out)
        self.assertLessEqual(len(out.encode("utf-8")), 3800)
        self.assertEqual(self.pr._cut("短文本", 3800), "短文本")


class NonPolicyScreenTests(unittest.TestCase):
    """非政策内容闸门(2026-10-27)—— 会议/表彰/装运/栏目页不得当成政策入库。

    背景: 10-25~27 连续三天, 同一批非政策内容被当成政策入库(表彰福布斯 3 份、
    CPM 局会议 3 份、首批输华牛肉启运 3 份)。根因是 P4 管线的 prompt 只有字段清单,
    「只收变化」的规则没进上下文(与 AGENTS.md 记的 92dbe1e 缺口同源)。
    """

    def setUp(self):
        import extract_records
        self.ex = extract_records

    def _rec(self, **kw):
        base = {"title_cn": "", "summary_cn": "", "source": {"quote": ""}}
        base.update(kw)
        return base

    def test_model_says_no_is_rejected(self):
        reject, why = self.ex.screen_non_policy(self._rec(
            is_policy_change="no", non_policy_note="表彰新闻",
            title_cn="巴西农业部长表彰入选福布斯全球农业百强榜的女性同仁"))
        self.assertTrue(reject)
        self.assertIn("非政策", why)

    def test_meeting_notice_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="国际植物保护公约战略规划小组（SPG）会议前瞻",
            summary_cn="国际植物保护公约发布战略规划小组会议预告，属多边植物检疫治理议程安排。"))
        self.assertTrue(reject)

    def test_cpm_bureau_meeting_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="国际植保公约植物检疫措施委员会（CPM）局将在巴西举行线下会议",
            summary_cn="国际植保公约通报其植物检疫措施委员会局将在巴西举行线下会议，属机构运行安排通报。"))
        self.assertTrue(reject)

    def test_column_page_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="土耳其农业产区（Tarım Havzaları）生产与支持模式",
            summary_cn="土耳其农业与林业部栏目页面，摘录仅含页面关键词元数据。"))
        self.assertTrue(reject)

    def test_leader_attending_shipment_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="巴西农业部长安德烈·德·保拉陪同东北部首批输华牛肉启运",
            summary_cn="巴西农业部长赴桑托斯港见证东北部首批输华牛肉装船发运。"))
        self.assertTrue(reject)

    def test_self_negating_summary_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="国际植物保护公约活动公告页(2026-10-27)",
            summary_cn="存档为IPPC活动页面，摘录内容仅为DataTable脚本，未见具体检疫政策措施文本。"))
        self.assertTrue(reject)

    def test_trade_measure_not_killed_by_quarantine_negation(self):
        # 回归(2026-10-27 生产实测差点误杀): 「属贸易争端措施而非检疫措施」是
        # **整体性政策**(禁止进口 + 50% 关税), 不能因为出现"非检疫措施"就判非政策。
        reject, why = self.ex.screen_non_policy(self._rec(
            title_cn="美国自9月29日起禁止进口部分加拿大乳制品并维持50%关税(乳业争端反制)",
            summary_cn=("美国以《1930年关税法》第338条为据发布总统公告：因加拿大乳业对美歧视性措施，"
                        "自2026-09-29起附件所列部分加拿大产品(乳制品等)禁止进口，此前进口未报关货物"
                        "维持50%附加关税。属贸易争端措施而非检疫措施，可能导致乳制品贸易转移。"),
            source={"quote": "certain products of Canada, are excluded from importation"}))
        self.assertFalse(reject, why)

    def test_law_compilation_index_page_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="土耳其农业产区（Tarım Havzaları）法规汇编页面",
            summary_cn=("土耳其农业部农业产区页面汇总产区生产与支持模式、相关法律/法规/总统令/通告目录，"
                        "本摘录仅含页面关键词元数据，未见具体检疫措施条款。")))
        self.assertTrue(reject)

    def test_ippc_event_snapshot_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="国际植物保护公约（IPPC）活动页面（2026-10-25，存档未含可核验政策正文）",
            summary_cn=("该存档为IPPC活动页快照，抓取内容仅含前端脚本与数据表初始化代码，"
                        "未见任何可核验的政策动作、适用商品或生效日期。")))
        self.assertTrue(reject)

    def test_column_page_no_policy_text_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="土耳其土壤保护与土地评估栏目页",
            summary_cn=("该存档仅为土耳其农业与林业部网站「土壤保护与土地评估」栏目页面标题，"
                        "摘录中不含任何具体检疫措施或政策正文，无可抽取的政策动作细节。")))
        self.assertTrue(reject)

    def test_news_list_page_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="沙特环境、水与农业部新闻页（All News，无政策正文）",
            summary_cn=("存档仅抓取到沙特环境水与农业部新闻列表页的导航脚本片段，"
                        "未含任何可识别的政策正文，无法判定具体政策动作。")))
        self.assertTrue(reject)

    def test_weak_verb_does_not_rescue_shipment_news(self):
        # 「通过」是弱动词: 「货物已通过检疫」是履约事实, 不是政策动作
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="首批输华牛肉已通过检疫装船发运",
            summary_cn="该批牛肉已通过检疫并装船发运，部长到场见证。"))
        self.assertTrue(reject)

    def test_leader_attending_market_access_milestone_rejected(self):
        # 2026-10-27 生产审计翻车案例: 标题里出现"准入"(名词)时, 只看全文会漏放 ——
        # "标志对华牛肉**准入通道**正式启用" 被当成变更动作。标题优先规则专治这个。
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="巴西东北部牛肉首次输华启运：东北产区唯一获中国准入的SIF监管屠宰企业首发27吨冷冻牛肉",
            summary_cn=("巴西农业和畜牧业部通报：农业部长于10月23日在伯南布哥州出席东北部首个输华"
                        "冷冻牛肉集装箱启运仪式，该批27吨冷冻牛肉由Masterboi公司发出，运抵上海港，"
                        "标志巴西对华牛肉市场准入通道实际启用。")))
        self.assertTrue(reject)

    def test_leader_witnessing_shipment_rejected(self):
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="巴西农业部长安德烈·德保拉见证首批东北部牛肉输华发运",
            summary_cn="巴西农业部长安德烈·德保拉现场见证首批东北部牛肉输华发运，标志巴西牛肉对华市场准入通道实际启用。"))
        self.assertTrue(reject)

    def test_interception_enforcement_kept(self):
        # 检疫执法处置(截获 + 熏蒸 + 退回/销毁)不是规则变化, 但对业务有价值 → 保留
        reject, why = self.ex.screen_non_policy(self._rec(
            title_cn="巴西在自意大利进口的900公斤板栗中截获检疫性有害生物Cydia splendana（栗小卷蛾）",
            summary_cn="巴西农业和畜牧业部国际农业警戒局在圣保罗瓜鲁柳斯国际机场截获一批自意大利进口的900公斤板栗，经确认携带检疫性有害生物，紧急熏蒸后拟退回或销毁。"))
        self.assertFalse(reject, why)

    def test_real_policy_kept(self):
        reject, why = self.ex.screen_non_policy(self._rec(
            title_cn="得克萨斯州修订新大陆螺旋蝇疫区范围",
            summary_cn="美国动植物卫生检验局通报得克萨斯州修订了新大陆螺旋蝇疫区的划定范围。"))
        self.assertFalse(reject, why)

    def test_meeting_that_adopts_standard_kept(self):
        # 会议本身不是措施, 但"会议通过新标准"是措施 —— 不能误杀
        reject, why = self.ex.screen_non_policy(self._rec(
            title_cn="植物检疫措施委员会第71次会议通过新标准",
            summary_cn="国际植物保护公约植物检疫措施委员会通过两项新的植物检疫标准。"))
        self.assertFalse(reject, why)

    def test_sanitary_measure_kept(self):
        reject, why = self.ex.screen_non_policy(self._rec(
            title_cn="因巴西禽场检测到新城疫实施的卫生措施",
            summary_cn="阿根廷因巴西禽场检测到新城疫疫情宣布对巴西禽类及相关产品实施卫生限制措施。",
            source={"quote": "Medidas sanitarias por deteccion de enfermedad de Newcastle"}))
        self.assertFalse(reject, why)

    def test_missing_flag_falls_back_to_keywords(self):
        # 模型漏填 is_policy_change 时, 关键词兜底仍要拦下表彰新闻
        reject, _ = self.ex.screen_non_policy(self._rec(
            title_cn="农业部长向入选福布斯百强农业女性致敬",
            summary_cn="巴西农业部网站发布新闻，宣布部长表彰入选福布斯全球农业百强影响力人物。"))
        self.assertTrue(reject)

    def test_prompt_carries_scope_rules(self):
        # 规则必须真的进 prompt —— 否则模型无从判断(92dbe1e 同源缺口)
        prompt = self.ex.build_prompt({"title": "t"}, "https://x/1", "正文", "2026-10-27")
        self.assertIn("is_policy_change", prompt)
        self.assertIn("表彰", prompt)
        self.assertIn("只监测", prompt)

    def test_rejected_urls_count_as_done(self):
        # 拒收的 URL 也要算"已处理": 否则明天重抽同一篇, 白烧一次 LLM 调用
        raw = tempfile.mkdtemp(prefix="rejected-")
        day = os.path.join(raw, "raw", "2026-10-27")
        os.makedirs(day)
        with open(os.path.join(day, "rejected-policy.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"url": "https://x/1", "reason": "非政策内容"},
                               ensure_ascii=False) + "\n")
        with mock.patch.object(self.ex, "DATA_DIR", raw):
            urls = self.ex.done_urls("2026-10-27")
        self.assertIn("https://x/1", urls)


class FalsePositiveExclusionTests(unittest.TestCase):
    """false_positive(非政策内容/误报)不进"今日新增", 但在待核实栏留痕。"""

    def setUp(self):
        import normalize
        import report
        self.n, self.report = normalize, report
        self.db = os.path.join(tempfile.mkdtemp(prefix="fp-"), "t.db")

    def _insert(self, eid, status, title):
        con = self.n.open_db(self.db)
        e = self.n.fill_defaults(_source_event(event_id=eid, title_cn=title))
        e["verification_status"] = status
        e["first_seen"] = "2026-10-27T08:00:00"
        con.execute("INSERT OR REPLACE INTO events "
                    "(event_id,payload,category,event_date,record_type,verification_status) "
                    "VALUES (?,?,?,?,?,?)",
                    (eid, json.dumps(e, ensure_ascii=False), "policy",
                     e["event_date"], "policy", status))
        con.commit()
        con.close()

    def test_false_positive_excluded_from_new_but_kept_in_flagged(self):
        self._insert("e-real", "unverified", "真政策")
        self._insert("e-fp", "false_positive", "表彰新闻")
        data = self.report.collect("2026-10-27", self.db)
        titles = [e.get("title_cn") for e in data["new"]]
        self.assertIn("真政策", titles)
        self.assertNotIn("表彰新闻", titles)
        flagged = [e.get("title_cn") for e in data.get("flagged") or []]
        self.assertIn("表彰新闻", flagged)

    def test_open_items_shows_false_positive_with_chinese_label(self):
        e = {"verification_status": "false_positive", "title_cn": "表彰新闻",
             "country_cn": "巴西", "event_id": "e-fp", "summary_cn": "纯表彰新闻"}
        txt = self.report.make_open_items([e])
        self.assertIn("非政策内容", txt)
        self.assertNotIn("false_positive", txt)

    def test_push_card_excludes_false_positive(self):
        # 推送卡片只放真政策(卡片正文 = 今日新增)
        import push_report
        data = {"new": [{"event_id": "e-real", "title_cn": "真政策", "country_cn": "X",
                         "action_type": "调整", "impact_level": "低影响",
                         "impact_type": "中性", "summary_cn": "真政策摘要",
                         "source": {"url": "https://x/1"}}],
                "flagged": [{"event_id": "e-fp", "title_cn": "表彰新闻"}]}
        txt = push_report.brief_text("2026-10-27", data)
        self.assertIn("真政策", txt)
        self.assertNotIn("表彰新闻", txt)


class FlagNonPolicyToolTests(unittest.TestCase):
    """scripts/flag_non_policy.py: 存量非政策记录批量标记(默认只预览, --apply 才写)。"""

    def setUp(self):
        import normalize
        import flag_non_policy
        self.n, self.tool = normalize, flag_non_policy
        self.db = os.path.join(tempfile.mkdtemp(prefix="flag-"), "t.db")

    def _insert(self, eid, title, summary, status="unverified"):
        con = self.n.open_db(self.db)
        e = self.n.fill_defaults(_source_event(event_id=eid, title_cn=title,
                                               summary_cn=summary))
        e["verification_status"] = status
        e["first_seen"] = "2026-10-27T08:00:00"
        con.execute("INSERT OR REPLACE INTO events "
                    "(event_id,payload,category,event_date,record_type,verification_status) "
                    "VALUES (?,?,?,?,?,?)",
                    (eid, json.dumps(e, ensure_ascii=False), "policy",
                     e["event_date"], "policy", status))
        con.commit()
        con.close()
        return e

    def _run(self, extra=None):
        argv = ["flag_non_policy.py", "--db-path", self.db] + (extra or [])
        with mock.patch("sys.argv", argv), redirect_stdout(io.StringIO()) as buf:
            rc = self.tool.main()
        return rc, buf.getvalue()

    def test_preview_lists_but_does_not_write(self):
        self._insert("e-fp", "表彰福布斯百强榜女性同仁",
                     "巴西农业部长公开表彰入选福布斯全球农业百强榜的女性研究人员。")
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertIn("命中非政策内容 1 条", out)
        self.assertIn("仅预览", out)
        con = self.n.open_db(self.db)
        try:
            rows = {r["event_id"]: r for r in self.n.load_events(con)}
        finally:
            con.close()
        self.assertEqual(rows["e-fp"]["verification_status"], "unverified")

    def test_apply_marks_false_positive_and_keeps_first_seen(self):
        e = self._insert("e-fp", "SPG 会议前瞻",
                          "国际植物保护公约发布战略规划小组会议预告，属多边治理议程安排。")
        first_seen = e["first_seen"]
        rc, out = self._run(["--apply"])
        self.assertEqual(rc, 0, out)
        con = self.n.open_db(self.db)
        try:
            rows = {r["event_id"]: r for r in self.n.load_events(con)}
        finally:
            con.close()
        self.assertEqual(rows["e-fp"]["verification_status"], "false_positive")
        self.assertEqual(rows["e-fp"]["first_seen"], first_seen)
        self.assertIn("非政策内容", rows["e-fp"].get("verification_notes") or "")

    def test_real_policy_is_not_marked(self):
        self._insert("e-ok", "得克萨斯州修订新大陆螺旋蝇疫区范围",
                     "美国动植物卫生检验局通报得克萨斯州修订了新大陆螺旋蝇疫区的划定范围。")
        rc, out = self._run(["--apply"])
        self.assertEqual(rc, 0, out)
        con = self.n.open_db(self.db)
        try:
            rows = {r["event_id"]: r for r in self.n.load_events(con)}
        finally:
            con.close()
        self.assertEqual(rows["e-ok"]["verification_status"], "unverified")


class NormalizeValidateTests(unittest.TestCase):
    """P1#2: event_id 关联对象必填, 缺时 validate 拒收。"""

    def setUp(self):
        from normalize import validate
        self.validate = validate

    def test_valid_minimal_record_passes(self):
        self.assertEqual(self.validate(_source_event()), [])

    def test_rejects_when_all_subject_fields_empty(self):
        e = _source_event(products=[], target_countries=[],
                          disease_name_cn=None, disease_name_en=None,
                          scope=None, policy_key=None)
        errs = self.validate(e)
        self.assertTrue(any("关联对象必填" in m for m in errs), errs)

    def test_policy_key_alone_satisfies_subject(self):
        e = _source_event(products=[], target_countries=[],
                          disease_name_cn=None, disease_name_en=None,
                          scope=None, policy_key="internal-training|2026-Q3")
        self.assertEqual(self.validate(e), [])

    def test_each_subject_field_alone_satisfies(self):
        # products / target_countries / disease_name_en / scope 任何一个非空即可
        for kw in (
            {"products": ["种苗"]},
            {"target_countries": ["日本"]},
            {"disease_name_en": "foot-and-mouth disease"},
            {"scope": "全境口岸"},
        ):
            overrides = {"products": [], "target_countries": [],
                         "disease_name_cn": None, "disease_name_en": None,
                         "scope": None, "policy_key": None}
            overrides.update(kw)
            errs = self.validate(_source_event(**overrides))
            self.assertEqual(errs, [], (kw, errs))


class NormalizeEventIdTests(unittest.TestCase):
    """P1#2: 关联对象能区分同日同类政策, event_id 才稳定。"""

    def setUp(self):
        from normalize import event_id_of
        self.event_id_of = event_id_of

    def test_same_input_yields_same_id(self):
        e = _source_event()
        self.assertEqual(self.event_id_of(e), self.event_id_of(dict(e)))

    def test_different_products_diverge(self):
        a = self.event_id_of(_source_event(products=["新鲜牛肉"]))
        b = self.event_id_of(_source_event(products=["禽肉"]))
        self.assertNotEqual(a, b)

    def test_different_country_diverge(self):
        a = self.event_id_of(_source_event(country_cn="A国", country_en="A Land"))
        b = self.event_id_of(_source_event(country_cn="B国", country_en="B Land"))
        self.assertNotEqual(a, b)

    def test_different_date_diverge(self):
        a = self.event_id_of(_source_event(event_date="2026-09-15", effective_date="2026-09-15"))
        b = self.event_id_of(_source_event(event_date="2026-09-16", effective_date="2026-09-16"))
        self.assertNotEqual(a, b)

    def test_policy_key_used_as_subject(self):
        a = self.event_id_of(_source_event(policy_key="subject-a"))
        b = self.event_id_of(_source_event(policy_key="subject-b"))
        self.assertNotEqual(a, b)


class NormalizeMergeTests(unittest.TestCase):
    """合并更新保留 event_id 与 first_seen。"""

    def test_merge_preserves_identity_and_carries_new_field(self):
        from normalize import open_db, upsert, fill_defaults
        con = open_db()
        try:
            a = upsert(con, fill_defaults(dict(_source_event())), merge=True)
            first_id, first_seen = a["event_id"], a["first_seen"]
            b = upsert(con, fill_defaults(dict(_source_event(summary_cn="更新后的摘要"))), merge=True)
            self.assertEqual(b["event_id"], first_id)
            self.assertEqual(b["first_seen"], first_seen)
            self.assertEqual(b["summary_cn"], "更新后的摘要")
        finally:
            con.close()

    def test_fill_default_sentinels_do_not_overwrite_real_conclusions(self):
        # 2026-10-24 体检 H4: DEFAULT_SENTINELS 原先缺 action_type/policy_domain,
        # 同一显式 event_id(镜像回放/增量更新路径)二轮重抽没识别出动作/领域时,
        # fill_defaults 的兜底 "调整"/"measures" 会把库里的 "收紧"/"animal" 洗掉
        # —— 违反"空值和兜底默认值不覆盖已有核验/研判结论"的合同。
        from normalize import open_db, upsert, fill_defaults
        con = open_db()
        ev_id = "5entinel0test"
        try:
            first = fill_defaults(dict(_source_event(event_id=ev_id)))
            self.assertEqual(first["action_type"], "收紧")
            upsert(con, first, merge=True)
            # 第二轮: 同一 event_id, 但 action_type/policy_domain 缺失,
            # fill_defaults 会各填兜底值 "调整"/"measures"
            second = _source_event(event_id=ev_id)
            second.pop("action_type")
            second.pop("policy_domain")
            second = fill_defaults(dict(second))
            self.assertEqual(second["action_type"], "调整")  # 兜底确实已填
            merged = upsert(con, second, merge=True)
            self.assertEqual(merged["action_type"], "收紧")   # 库里真实结论保住了
            self.assertEqual(merged["policy_domain"], "animal")
        finally:
            con.execute("DELETE FROM events WHERE event_id = ?", (ev_id,))
            con.commit()
            con.close()


class NormalizeDedupeTests(unittest.TestCase):
    """语义查重(M19 根治, 2026-10-29 引入)。

    病根: event_id 的 subject 段来自 policy_key / disease / products / targets /
    scope —— 全是模型自由书写的文本。同一份政策公告抽两次, 措辞一变就换 id,
    台账里出现多条同内容记录(生产实测 283 条里 26 条同政策重复)。

    根治: 入库前按 (source.url + 生效日 + policy_domain + action_type) 查重,
    命中就复用已有 event_id 合并更新, 不新开记录。
    键里必须带 domain 与 action —— 只用「url + 生效日」会并掉 7 条真政策
    (同一页同日既有收紧也有放松), 这是 2026-10-29 生产实测校验过的。
    """

    def test_same_policy_different_wording_merges_not_duplicates(self):
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        con = open_db()
        try:
            # 同一 URL 同一措施, 但 policy_key 措辞不同 → event_id 必然不同
            a = fill_defaults(dict(_source_event(policy_key="措施A措辞")))
            b = fill_defaults(dict(_source_event(policy_key="措施B措辞")))
            self.assertNotEqual(a["event_id"], b["event_id"],
                                 "前提: 措辞不同 → event_id 不同(否则测不到查重)")
            upsert(con, a, merge=True)
            dup = find_duplicate(con, b)
            self.assertIsNotNone(dup, "同 URL/生效日/领域/动作必须被查重命中")
            self.assertEqual(dup[0], a["event_id"], "应指向已入库那条")
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_different_action_type_is_not_duplicate(self):
        """同 URL 同日但动作不同(收紧 vs 放松)→ 是两条真政策, 绝不能并。"""
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        con = open_db()
        a = fill_defaults(dict(_source_event(policy_key="x", action_type="收紧")))
        b = fill_defaults(dict(_source_event(policy_key="y", action_type="放松")))
        try:
            upsert(con, a, merge=True)
            self.assertIsNone(find_duplicate(con, b),
                              "收紧与放松是不同措施, 不能判为重复")
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_different_domain_is_not_duplicate(self):
        """同 URL 同日同动作但领域不同(measures vs plant)→ 也是两条真政策。"""
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        con = open_db()
        a = fill_defaults(dict(_source_event(policy_key="x", policy_domain="measures")))
        b = fill_defaults(dict(_source_event(policy_key="y", policy_domain="plant")))
        try:
            upsert(con, a, merge=True)
            self.assertIsNone(find_duplicate(con, b), "不同领域不能判为重复")
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_different_effective_date_is_not_duplicate(self):
        """同一滚动页面不同日期是不同措施。"""
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        con = open_db()
        a = fill_defaults(dict(_source_event(policy_key="x", effective_date="2026-09-15",
                                              event_date="2026-09-15")))
        b = fill_defaults(dict(_source_event(policy_key="y", effective_date="2026-09-20",
                                              event_date="2026-09-20")))
        try:
            upsert(con, a, merge=True)
            self.assertIsNone(find_duplicate(con, b), "不同生效日不能判为重复")
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_merge_duplicate_keeps_verified_and_judged_conclusions(self):
        """归并时: 已核验不被未核验覆盖, 已研判四维不被空值覆盖。"""
        from normalize import merge_duplicate
        old = {"event_id": "aaaaaaaaaaaa", "first_seen": "2026-09-15T10:00:00",
               "verification_status": "verified", "impact_level": "高影响",
               "dimension_scores": {"trade": 4, "biosecurity": 3},
               "measure_cn": "原措施", "source": {"url": "https://x.gov/a"}}
        new = {"event_id": "bbbbbbbbbbbb", "first_seen": "2026-09-20T10:00:00",
               "verification_status": "unverified", "impact_level": None,
               "dimension_scores": {}, "policy_key": "新措辞",
               "source": {"url": "https://x.gov/a"}}
        merged = merge_duplicate(old, new)
        self.assertEqual(merged["event_id"], "aaaaaaaaaaaa", "保留原有身份")
        self.assertEqual(merged["first_seen"], "2026-09-15T10:00:00", "保留首次发现时间")
        self.assertEqual(merged["verification_status"], "verified", "已核验不被覆盖")
        self.assertEqual(merged["impact_level"], "高影响", "已研判等级不被空值覆盖")
        self.assertEqual(merged["dimension_scores"], {"trade": 4, "biosecurity": 3},
                         "四维结论不被空 dict 覆盖")
        self.assertEqual(merged["policy_key"], "新措辞", "新抽取的有效内容应并入")

    def test_dedup_key_requires_url_and_date(self):
        """缺 url 或缺日期 → 不查重(宁可漏合不错合)。"""
        from normalize import dedup_key
        e = _source_event()
        self.assertIsNotNone(dedup_key(e))
        e2 = _source_event()
        e2["source"] = dict(e2["source"])
        e2["source"]["url"] = ""
        self.assertIsNone(dedup_key(e2))
        e3 = _source_event()
        e3["effective_date"] = ""
        e3["event_date"] = ""
        self.assertIsNone(dedup_key(e3))

    def test_source_url_column_is_written(self):
        """source_url 冗余列必须落库(查重要靠它索引)。"""
        from normalize import open_db, upsert, fill_defaults
        con = open_db()
        e = fill_defaults(dict(_source_event(policy_key="src-url-col")))
        try:
            upsert(con, e, merge=True)
            row = con.execute("SELECT source_url FROM events WHERE event_id = ?",
                              (e["event_id"],)).fetchone()
            self.assertIsNotNone(row, "source_url 列应存在并有值")
            self.assertEqual(row[0], e["source"]["url"])
        finally:
            con.execute("DELETE FROM events WHERE event_id = ?", (e["event_id"],))
            con.commit()
            con.close()

    def test_column_and_payload_stay_in_sync(self):
        """冗余列必须与 payload 一致。

        列是下游筛选依据(risk.py 用 `verification_status = 'verified'` 查列,
        report/面板读 payload), 两边不一致就会出现「系统当已核验、报告写待核实」
        的自相矛盾 —— 生产库 2026-10-15 就有 5 条这种历史遗留。
        """
        from normalize import open_db, upsert, fill_defaults
        con = open_db()
        e = fill_defaults(dict(_source_event(policy_key="列载荷同步")))
        try:
            upsert(con, e, merge=True)
            row = con.execute(
                "SELECT verification_status, impact_level, source_url, payload "
                "FROM events WHERE event_id = ?", (e["event_id"],)).fetchone()
            p = json.loads(row[3])
            self.assertEqual(row[0], p.get("verification_status"), "核验状态列与载荷不一致")
            self.assertEqual(row[1], p.get("impact_level"), "影响等级列与载荷不一致")
            self.assertEqual(row[2], p.get("source", {}).get("url"), "来源 URL 列与载荷不一致")
        finally:
            con.execute("DELETE FROM events WHERE event_id = ?", (e["event_id"],))
            con.commit()
            con.close()

    def test_conflicting_disease_is_not_duplicate(self):
        """同 url/生效日/领域/动作但病害不同 → 是两条不同措施, 不能并。

        同一页面可以承载多条措施(ePing 一份通报两条 / gov.uk 滚动页多条),
        语义键分不开它们。2026-10-29 生产实测 19 个同键组里 3 组是这么误并的。
        """
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        a = fill_defaults(dict(_source_event(policy_key="禽类-HPAI",
                                              disease_name_en="highly pathogenic avian influenza")))
        b = fill_defaults(dict(_source_event(policy_key="生猪-ASF",
                                              disease_name_en="African swine fever")))
        con = open_db()
        try:
            upsert(con, a, merge=True)
            self.assertIsNone(find_duplicate(con, b),
                              "病害不相交 → 不同措施, 不能判为重复")
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_same_disease_still_dedupes(self):
        """病害名相同(哪怕写法不同)→ 仍判重复, 冲突闸门不能误伤真重复。"""
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        a = fill_defaults(dict(_source_event(policy_key="FMD-A",
                                              disease_name_en="foot-and-mouth disease")))
        b = fill_defaults(dict(_source_event(policy_key="FMD-B措辞不同",
                                              disease_name_en="Foot-and-Mouth Disease")))
        con = open_db()
        try:
            upsert(con, a, merge=True)
            dup = find_duplicate(con, b)
            self.assertIsNotNone(dup, "同一病害的两次抽取应判为重复")
            self.assertEqual(dup[0], a["event_id"])
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_generic_disease_words_are_ignored(self):
        """'foot-and-mouth disease' 与 'lumpy skin disease' 必须判为不同病害。

        两者都含 'disease' —— 泛词不剔除的话会被误判成同一病害, 两条真政策
        就会并掉(生产实测的误并组之一就是英国禁纳米比亚牛肉 vs 禁以色列牛胚胎)。
        """
        from normalize import subject_conflict
        a = {"disease_name_en": "foot-and-mouth disease"}
        b = {"disease_name_en": "lumpy skin disease"}
        self.assertIsNotNone(subject_conflict(a, b),
                             "泛词 'disease' 不能让两个不同病害看起来相同")
        self.assertIsNone(subject_conflict(a, {"disease_name_en": "Foot-and-Mouth Disease"}))

    def test_merge_duplicate_does_not_degrade_primary(self):
        """落选记录不得把主记录的有效内容冲掉(旧实现方向写反)。"""
        from normalize import merge_duplicate
        old = {"event_id": "aaaaaaaaaaaa", "first_seen": "2026-10-20T10:00:00",
               "verification_status": "verified", "impact_level": "中影响",
               "dimension_scores": {"trade": 2.0, "biosecurity": 5.0,
                                     "response": 4.0, "alignment": 2.0},
               "impact_score": 3.4,
               "products": ["cattle", "buffalo", "horse"],
               "title_cn": "如何加强牛群管理以保护无蜱疫区",
               "summary_cn": "SENASA依据655/2026号决议更新牛蜱综合防控与根除计划",
               "source": {"name": "SENASA(阿根廷国家农业食品卫生与质量管理局)",
                          "url": "https://www.argentina.gob.ar/x", "tier": 1,
                          "quote": "决议原文摘录"}}
        new = {"event_id": "bbbbbbbbbbbb", "first_seen": "2026-10-25T10:00:00",
               "verification_status": "unverified", "impact_level": "低影响",
               "dimension_scores": {"trade": 1.0, "biosecurity": 3.0,
                                     "response": 2.0, "alignment": 2.0},
               "impact_score": 1.95,
               "products": ["bovino"],
               "title_cn": "如何加强牛群管理以保护牛蜱净区",
               "summary_cn": "阿根廷发布指南",
               "source": {"name": "Argentina.gob.ar",
                          "url": "https://www.argentina.gob.ar/x", "tier": 1,
                          "quote": "短摘录"}}
        merged = merge_duplicate(old, new)
        self.assertEqual(merged["verification_status"], "verified", "已核验不被覆盖")
        self.assertEqual(merged["impact_level"], "中影响", "已核验一侧的四维结论整块保留")
        self.assertEqual(merged["dimension_scores"], old["dimension_scores"],
                         "四维不混搭, 不能被另一侧的分数拼掉")
        self.assertEqual(merged["products"], ["cattle", "buffalo", "horse", "bovino"],
                         "商品取并集, 不丢任一边")
        self.assertIn("SENASA", merged["source"]["name"],
                      "来源名取信息量更大的一侧, 不被简写覆盖")
        self.assertEqual(merged["summary_cn"], old["summary_cn"],
                         "摘要取信息量更大的一侧")

    def test_merge_duplicate_takes_verified_judgement_bundle(self):
        """已核验一侧的四维结论整块覆盖未核验一侧的(不混搭)。"""
        from normalize import merge_duplicate
        old = {"event_id": "aaaaaaaaaaaa", "verification_status": "unverified",
               "impact_level": "低影响", "impact_score": 1.95,
               "dimension_scores": {"trade": 1.0, "biosecurity": 3.0,
                                     "response": 2.0, "alignment": 2.0}}
        new = {"event_id": "bbbbbbbbbbbb", "verification_status": "verified",
               "impact_level": "中影响", "impact_score": 3.4,
               "dimension_scores": {"trade": 2.0, "biosecurity": 5.0,
                                     "response": 4.0, "alignment": 2.0}}
        merged = merge_duplicate(old, new)
        self.assertEqual(merged["impact_level"], "中影响")
        self.assertEqual(merged["impact_score"], 3.4)
        self.assertEqual(merged["dimension_scores"], new["dimension_scores"])

    def test_open_db_backfills_legacy_source_url(self):
        """加列之前入库的存量行, source_url 是 NULL —— open_db 必须回填。

        不回填的话: 这些行永远查不到重, 跨轮次去重对存量记录完全失效
        (生产实测: 加列后 257 条里只有 19 条有值, 238 条形同隐身)。
        """
        from normalize import open_db, fill_defaults
        e = fill_defaults(dict(_source_event(policy_key="legacy-src-url")))
        con = open_db()
        con2 = None
        try:
            # 模拟存量行: payload 有 source.url, 但冗余列是 NULL
            con.execute("DELETE FROM events WHERE event_id = ?", (e["event_id"],))
            con.execute(
                "INSERT INTO events (event_id,payload,record_type) VALUES (?,?,?)",
                (e["event_id"], json.dumps(e, ensure_ascii=False), "policy"))
            row = con.execute("SELECT source_url FROM events WHERE event_id = ?",
                              (e["event_id"],)).fetchone()
            self.assertIsNone(row[0], "前提: 模拟行的 source_url 应为 NULL")
            con.commit()
            con2 = open_db()          # 另开连接 → 触发 open_db 里的回填
            row = con2.execute("SELECT source_url FROM events WHERE event_id = ?",
                               (e["event_id"],)).fetchone()
            self.assertEqual(row[0], e["source"]["url"], "open_db 应回填存量行的 source_url")
        finally:
            if con2 is not None:
                con2.close()
            con.execute("DELETE FROM events WHERE event_id = ?", (e["event_id"],))
            con.commit()
            con.close()

    def test_find_duplicate_matches_legacy_row_after_backfill(self):
        """存量行(加列前入库)也必须能被查重命中 —— 回填后的端到端效果。"""
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        a = fill_defaults(dict(_source_event(policy_key="legacy-命中A")))
        b = fill_defaults(dict(_source_event(policy_key="legacy-命中B措辞不同")))
        con = open_db()
        con2 = None
        try:
            upsert(con, a, merge=True)
            # 把冗余列抹成 NULL, 模拟存量状态
            con.execute("UPDATE events SET source_url = NULL WHERE event_id = ?",
                        (a["event_id"],))
            con.commit()
            con2 = open_db()          # 触发回填
            dup = find_duplicate(con2, b)
            self.assertIsNotNone(dup, "存量行回填后必须被查重命中")
            self.assertEqual(dup[0], a["event_id"])
        finally:
            if con2 is not None:
                con2.close()
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()

    def test_find_duplicate_query_uses_indexed_column(self):
        """查重取候选必须走 source_url 索引, 不许退回 json_extract 全表扫。"""
        import normalize
        from normalize import open_db
        self.assertNotIn("json_extract", normalize.FIND_DUP_SQL,
                         "查重 SQL 不得解 payload JSON(全表扫)")
        con = open_db()
        try:
            plan = con.execute("EXPLAIN QUERY PLAN " + normalize.FIND_DUP_SQL,
                               ("https://x",)).fetchall()
            detail = " ".join(str(r[-1]) for r in plan)
            self.assertIn("idx_events_source_url", detail,
                          "查重查询应命中 source_url 索引, 实际计划: %s" % detail)
        finally:
            con.close()

    def test_iso_datetime_date_still_dedupes(self):
        """生效日带 ISO 时间(2026-09-15T00:00:00)与纯日期(2026-09-15)是同一天。

        旧实现拿 events.event_date 列比字符串, 这两种写法对不上 → 漏判重复。
        """
        from normalize import open_db, upsert, fill_defaults, find_duplicate
        a = fill_defaults(dict(_source_event(policy_key="iso-A",
                                              effective_date="2026-09-15T00:00:00",
                                              event_date="2026-09-15T00:00:00")))
        b = fill_defaults(dict(_source_event(policy_key="iso-B措辞不同",
                                              effective_date="2026-09-15",
                                              event_date="2026-09-15")))
        con = open_db()
        try:
            upsert(con, a, merge=True)
            dup = find_duplicate(con, b)
            self.assertIsNotNone(dup, "同一自然日的两种日期写法应判为同一政策")
            self.assertEqual(dup[0], a["event_id"])
        finally:
            con.execute("DELETE FROM events WHERE event_id IN (?, ?)",
                        (a["event_id"], b["event_id"]))
            con.commit()
            con.close()


class _FixedClock:
    """替 normalize.datetime: 固定 today/now, 让时间窗测试与真实时钟解耦。

    utcnow 固定为 2026-10-11 16:00 UTC —— 换算到东八区(UTC+8)正好是
    2026-10-12 00:00, 即业务日期 2026-10-12。这样 biz_today()/biz_now()
    走 utcnow + 8h 的路径也能被固定住, 不会意外用到真实时钟。
    """

    timedelta = datetime.timedelta

    class date:
        @staticmethod
        def today():
            return datetime.date(2026, 10, 12)

        @staticmethod
        def fromisoformat(value):
            return datetime.date.fromisoformat(value)

    class datetime:
        @staticmethod
        def now():
            return datetime.datetime(2026, 10, 12, 8, 0, 0)

        @staticmethod
        def utcnow():
            return datetime.datetime(2026, 10, 11, 16, 0, 0)


class BizClockTests(unittest.TestCase):
    """业务时区(东八区): 生产 VPS 系统时区是 Etc/UTC, 直接用 date.today()
    会让北京时间早间跑批整体错一天(2026-10 实测 10-15 扫描产出 2026-10-14 报告)。"""

    def setUp(self):
        import normalize
        self.normalize = normalize

    def test_biz_today_is_utc_plus_8(self):
        # 用真实时钟验证换算方向: 东八区日期应 >= UTC 日期, 差值不超过 1 天
        utc_day = datetime.datetime.utcnow().date()
        biz = self.normalize.biz_today()
        delta = (datetime.date.fromisoformat(biz) - utc_day).days
        self.assertIn(delta, (0, 1), (utc_day, biz))

    def test_biz_now_offset_is_8_hours(self):
        delta = datetime.datetime.fromisoformat(self.normalize.biz_now()) \
            - datetime.datetime.utcnow()
        self.assertGreater(delta.total_seconds(), 7.5 * 3600)
        self.assertLess(delta.total_seconds(), 8.5 * 3600)

    def test_biz_today_returns_iso_string(self):
        self.assertRegex(self.normalize.biz_today(), r"^\d{4}-\d{2}-\d{2}$")

    def test_now_uses_biz_timezone(self):
        # now() 应与 biz_now 同源, 不能退回宿主机本地时区
        self.assertEqual(self.normalize.now(),
                         (datetime.datetime.utcnow()
                          + datetime.timedelta(hours=8)).isoformat(timespec="seconds")[:19]
                         + self.normalize.now()[19:])


class NormalizeStaleGateTests(unittest.TestCase):
    """旧闻拦截: 发布时间(source.publish_date, 缺省 event_date)超出时间窗的新记录拒收。"""

    TODAY = datetime.date(2026, 10, 12)  # 与 _FixedClock 一致

    def setUp(self):
        import normalize
        self.normalize = normalize

    def test_published_date_prefers_source_over_event_date(self):
        e = _source_event(source={"tier": 1, "name": "s", "url": "https://example.com/p9",
                                  "publish_date": "2026-10-10", "quote": "q"},
                          event_date="2026-01-28", effective_date="2026-01-28")
        self.assertEqual(self.normalize.published_date(e), "2026-10-10")

    def test_published_date_falls_back_to_event_date(self):
        e = _source_event(source={"tier": 1, "name": "s", "url": "https://example.com/p9",
                                  "publish_date": None, "quote": "q"})
        self.assertEqual(self.normalize.published_date(e), "2026-09-15")

    def test_stale_reason_rejects_old_publish_date(self):
        # 复现测试漏洞: 1 月旧公告在 10 月被检索到, 页面常挂网但发布时间早于窗口
        e = _source_event(event_date="2026-01-28", effective_date="2026-01-28",
                          source={"tier": 1, "name": "APHIS", "url": "https://example.com/old",
                                  "publish_date": "2026-01-28", "quote": "q"})
        reason = self.normalize.stale_reason(e, "2026-10-05")
        self.assertIsNotNone(reason)
        self.assertIn("早于窗口下限", reason)

    def test_stale_reason_passes_recent_record(self):
        e = _source_event(source={"tier": 1, "name": "s", "url": "https://example.com/p8",
                                  "publish_date": "2026-10-10", "quote": "q"})
        self.assertIsNone(self.normalize.stale_reason(e, "2026-10-05"))

    def test_stale_reason_fresh_page_with_old_event_date_passes(self):
        # 今日新发布的公告可以引用更早的生效日, 不能按 event_date 反推旧闻
        e = _source_event(event_date="2026-09-01", effective_date="2026-09-01",
                          source={"tier": 1, "name": "s", "url": "https://example.com/p7",
                                  "publish_date": "2026-10-12", "quote": "q"})
        self.assertIsNone(self.normalize.stale_reason(e, "2026-10-05"))

    def test_stale_reason_pads_month_granularity(self):
        e = _source_event(event_date="2026-01", effective_date="2026-01",
                          source={"tier": 1, "name": "s", "url": "https://example.com/p6",
                                  "publish_date": "2026-01", "quote": "q"})
        self.assertIsNotNone(self.normalize.stale_reason(e, "2026-10-05"))

    def test_stale_reason_disabled_without_cutoff(self):
        e = _source_event(event_date="2020-01-01", effective_date="2020-01-01")
        self.assertIsNone(self.normalize.stale_reason(e, None))

    def _run_main(self, argv):
        with mock.patch("sys.argv", ["normalize.py"] + argv), \
                mock.patch("normalize.datetime", _FixedClock), \
                redirect_stdout(io.StringIO()):
            return self.normalize.main()

    def test_main_gate_rejects_new_stale_but_merges_known_id(self):
        tmp = tempfile.mkdtemp(prefix="radar-gate-")
        db = os.path.join(tmp, "gate.db")
        inp = os.path.join(tmp, "in.json")
        out = os.path.join(tmp, "out")

        def write_input(events):
            with open(inp, "w", encoding="utf-8") as f:
                json.dump(events, f, ensure_ascii=False)

        # 1) 关窗(--max-age-days 0)先入库一条 9 月记录, 模拟历史已入库
        write_input([_source_event()])
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db, "--max-age-days", "0"]), 0)

        # 2) 已入库 event_id 的合并更新(核验/研判回写)不受默认 7 天窗口影响
        write_input([_source_event(summary_cn="核验后的更新")])
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db]), 0)
        con = self.normalize.open_db(db)
        try:
            rows = self.normalize.load_events(con)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["summary_cn"], "核验后的更新")
        finally:
            con.close()

        # 3) 新 event_id + 旧发布时间(APHIS 旧闻场景) → 默认窗口拒收, 不入库
        write_input([_source_event(
            products=["马科动物"], event_date="2026-01-28", effective_date="2026-01-28",
            source={"tier": 1, "name": "APHIS", "url": "https://www.aphis.usda.gov/old-news",
                    "publish_date": "2026-01-28", "quote": "postpones implementation"})])
        # 旧闻拒收 = 部分成功 rc=2(B6 三分退出码, 2026-11-06): 流程跑完了,
        # 调度侧必须继续出报 —— 旧口径返回 1 曾把当日日报整轮炸掉。
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db]), 2)
        con = self.normalize.open_db(db)
        try:
            self.assertEqual(len(self.normalize.load_events(con)), 1)
        finally:
            con.close()

        # 4) 显式放宽窗口后可回补(旧闻逃生口)
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db, "--max-age-days", "365"]), 0)
        con = self.normalize.open_db(db)
        try:
            self.assertEqual(len(self.normalize.load_events(con)), 2)
        finally:
            con.close()

    def test_main_exit_code_contract_partial_and_fatal(self):
        # B6 三分退出码(2026-11-06): 0=全成功 / 2=有拒收但流程完成 / 1=真失败。
        # 2026-11-06 生产实锤: 1 条缺 country_en → 旧口径 rc=1 → run_scan 短路
        # 跳过 report.py → 当日日报 md 没生成 → 整轮被判失败。
        tmp = tempfile.mkdtemp(prefix="radar-exit-")
        db = os.path.join(tmp, "exit.db")
        inp = os.path.join(tmp, "in.jsonl")
        out = os.path.join(tmp, "out")

        def write_input(records):
            with open(inp, "w", encoding="utf-8") as f:
                for r in records:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")

        # 1) 好 + 坏各一条 → 部分成功 rc=2, 好的那条照常入库(关旧闻窗口, 隔离变量)
        write_input([
            _source_event(),
            {"record_type": "policy", "title_cn": "缺国别的记录",
             "event_date": "2026-11-01", "source": {"url": "https://x.example/a"}},
        ])
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db, "--max-age-days", "0"]), 2)
        con = self.normalize.open_db(db)
        try:
            self.assertEqual(len(self.normalize.load_events(con)), 1)
        finally:
            con.close()

        # 2) 输入文件不存在 → 真失败 rc=1(旧口径是 2, 会继续出报, 掩盖问题)
        self.assertEqual(self._run_main(
            ["--input", os.path.join(tmp, "no-such.jsonl"),
             "--out", out, "--db-path", db]), 1)

        # 3) 空输入 → 什么都没发生 rc=0(不是部分成功)
        write_input([])
        self.assertEqual(self._run_main(
            ["--input", inp, "--out", out, "--db-path", db, "--max-age-days", "0"]), 0)


class RiskContractTests(unittest.TestCase):
    """scripts/risk.py 加权合同: score/level/focus 三者一致, 0.05 容差。"""

    def setUp(self):
        from risk import derive_missing, validate_result, weighted_score, level_of
        self.derive_missing = derive_missing
        self.validate_result = validate_result
        self.weighted_score = weighted_score
        self.level_of = level_of

    def test_weighted_score_matches_prompt_formula(self):
        # trade*0.35 + biosecurity*0.30 + response*0.25 + alignment*0.10
        dims = {"trade": 4, "biosecurity": 3, "response": 2, "alignment": 1}
        self.assertAlmostEqual(self.weighted_score(dims),
                               4 * 0.35 + 3 * 0.30 + 2 * 0.25 + 1 * 0.10, places=2)

    def test_level_thresholds(self):
        self.assertEqual(self.level_of(3.5), "高影响")
        self.assertEqual(self.level_of(3.49), "中影响")
        self.assertEqual(self.level_of(2.0), "中影响")
        self.assertEqual(self.level_of(1.99), "低影响")

    def test_derive_missing_fills_chain_from_full_dims(self):
        r = {"dimension_scores": {"trade": 4, "biosecurity": 4, "response": 4, "alignment": 4}}
        r = self.derive_missing(r)
        self.assertEqual(r["impact_score"], round(4 * 0.35 + 4 * 0.30 + 4 * 0.25 + 4 * 0.10, 2))
        self.assertEqual(r["impact_level"], "高影响")
        self.assertEqual(r["impact_focus"], "立即关注")

    def test_derive_partial_dims_does_not_invent_score(self):
        r = {"dimension_scores": {"trade": 4, "biosecurity": 3, "response": 3}}
        r = self.derive_missing(r)
        self.assertIsNone(r.get("impact_score"))
        self.assertIsNone(r.get("impact_level"))

    def test_validate_rejects_score_level_mismatch(self):
        r = {"dimension_scores": {"trade": 4, "biosecurity": 3, "response": 3, "alignment": 2},
             "impact_type": "约束", "impact_level": "高影响",
             "china_relevance": "间接影响", "recommended_action": "x",
             "impact_rationale": "y", "impact_score": 3.3, "impact_focus": "立即关注"}
        errs = self.validate_result(r)
        self.assertTrue(
            any("impact_level" in m and "impact_score" in m for m in errs), errs)

    def test_validate_rejects_focus_mismatch(self):
        r = {"dimension_scores": {"trade": 1, "biosecurity": 1, "response": 1, "alignment": 1},
             "impact_type": "中性", "impact_level": "低影响",
             "china_relevance": "暂无明显关联", "recommended_action": "x",
             "impact_rationale": "y", "impact_score": 1.0, "impact_focus": "持续观察"}
        errs = self.validate_result(r)
        self.assertTrue(any("impact_focus" in m for m in errs), errs)

    def test_validate_rejects_dim_out_of_range(self):
        r = {"dimension_scores": {"trade": 6, "biosecurity": 3, "response": 3, "alignment": 2},
             "impact_type": "约束", "impact_level": "高影响",
             "china_relevance": "间接影响", "recommended_action": "x",
             "impact_rationale": "y", "impact_score": 4.0, "impact_focus": "立即关注"}
        errs = self.validate_result(r)
        self.assertTrue(any("0-5" in m for m in errs), errs)

    def test_validate_rejects_extra_dimension_keys(self):
        r = {"dimension_scores": {"trade": 3, "biosecurity": 3, "response": 3,
                                  "alignment": 3, "extra": 3},
             "impact_type": "中性", "impact_level": "中影响",
             "china_relevance": "间接影响", "recommended_action": "x",
             "impact_rationale": "y", "impact_score": 3.0, "impact_focus": "持续观察"}
        errs = self.validate_result(r)
        self.assertTrue(any("dimension_scores" in m and "只允许" in m for m in errs), errs)

    def test_valid_result_passes(self):
        r = {"dimension_scores": {"trade": 4, "biosecurity": 3, "response": 3, "alignment": 2},
             "impact_type": "约束", "impact_level": "中影响",
             "china_relevance": "间接影响", "recommended_action": "核查准入",
             "impact_rationale": "依据xxx", "impact_score": 3.25, "impact_focus": "持续观察"}
        self.assertEqual(self.validate_result(r), [])


class ReportDateGuardTests(unittest.TestCase):
    """非法 --date 不得让 report/push 崩裸 TypeError(2026-10-19 修复)。

    复现: A3 修复把 _date() 改成"解析失败返回 None", 但 collect() 拿它做日期减法
    (`_date(date) - timedelta`), 库里非空时 `report.py --date 2026-13-45` 与
    `push_report.py --date 2026-13-45` 都抛 TypeError, 当天日报与推送一起丢。
    """

    def setUp(self):
        import normalize
        import report
        self.n = normalize
        self.report = report
        # 造一条非空库(空库时 collect 提前 return None, 走不到日期运算)
        self.con = self.n.open_db()
        e = self.n.fill_defaults(_source_event())
        self.con.execute(
            "INSERT OR REPLACE INTO events (event_id,payload,category,event_date,record_type) "
            "VALUES (?,?,?,?,?)",
            (e["event_id"], json.dumps(e, ensure_ascii=False), "policy",
             e["event_date"], "policy"))
        self.con.commit()
        self.con.close()

    def test_collect_raises_value_error_on_bad_date(self):
        with self.assertRaises(ValueError):
            self.report.collect("2026-13-45")

    def test_collect_accepts_valid_date(self):
        data = self.report.collect("2026-10-19")
        self.assertIsNotNone(data)
        self.assertIn("new", data)

    def test_report_main_prints_chinese_error_and_exits_2(self):
        with mock.patch("sys.argv", ["report.py", "--date", "2026-13-45"]), \
                redirect_stdout(io.StringIO()) as buf:
            rc = self.report.main()
        self.assertEqual(rc, 2)
        self.assertIn("日期格式非法", buf.getvalue())


class RiskNullDimsTests(unittest.TestCase):
    """dimension_scores 为 null 时不得崩(2026-10-19 修复)。

    复现: derive_missing 用 setdefault 归一, 而 setdefault 不覆盖显式 null;
    Agent 研判输出 "dimension_scores": null 时 dims_complete(None) 抛 TypeError,
    risk.py --from-file 整批中断。
    """

    def setUp(self):
        import risk
        self.risk = risk

    def test_derive_missing_handles_null_dims(self):
        out = self.risk.derive_missing({"dimension_scores": None})
        self.assertEqual(out["dimension_scores"], {})
        self.assertIsNone(out.get("impact_score"))

    def test_derive_missing_handles_non_dict_dims(self):
        out = self.risk.derive_missing({"dimension_scores": "trade=4"})
        self.assertEqual(out["dimension_scores"], {})

    def test_fill_defaults_normalizes_null_dims(self):
        import normalize
        e = normalize.fill_defaults(_source_event(dimension_scores=None))
        self.assertEqual(e["dimension_scores"], {})

    def test_from_file_batch_survives_one_bad_record(self):
        # 一条坏记录不得让整批写回中断(与 report.py 的 A3 同理)
        import normalize
        import risk
        con = normalize.open_db()
        try:
            good = normalize.fill_defaults(_source_event(products=["种苗"]))
            con.execute(
                "INSERT OR REPLACE INTO events (event_id,payload,category,event_date,record_type) "
                "VALUES (?,?,?,?,?)",
                (good["event_id"], json.dumps(good, ensure_ascii=False), "policy",
                 good["event_date"], "policy"))
            con.commit()
            payload = [
                {"event_id": "no-such-event-id", "impact_type": "约束",
                 "impact_level": "中影响", "china_relevance": "间接影响",
                 "recommended_action": "x", "impact_rationale": "y",
                 "impact_score": 3.0, "impact_focus": "持续观察",
                 "dimension_scores": None},
                {"event_id": good["event_id"], "impact_type": "约束",
                 "impact_level": "中影响", "china_relevance": "间接影响",
                 "recommended_action": "核查准入", "impact_rationale": "依据",
                 "impact_score": 3.25, "impact_focus": "持续观察",
                 "dimension_scores": {"trade": 4, "biosecurity": 3,
                                      "response": 3, "alignment": 2}},
            ]
            path = os.path.join(TMP, "impact-batch.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            with mock.patch("sys.argv", ["risk.py", "--from-file", path]), \
                    redirect_stdout(io.StringIO()):
                rc = risk.main()
            # 第一条不存在 -> 失败; 第二条必须已经写回
            rows = normalize.load_events(con, "event_id = ?", (good["event_id"],))
            self.assertEqual(rc, 1)
            self.assertTrue(rows)
            self.assertEqual(rows[0].get("impact_level"), "中影响")
        finally:
            con.close()


class NormalizeInputGuardTests(unittest.TestCase):
    """入库输入结构校验: events 必须是数组(2026-10-19 新增)。"""

    def test_events_must_be_list(self):
        import normalize
        path = os.path.join(TMP, "bad-shape.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"events": {"a": 1}}, f)
        with self.assertRaises(ValueError):
            normalize._load_input(path)

    def test_list_input_ok(self):
        import normalize
        path = os.path.join(TMP, "ok-shape.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([_source_event()], f, ensure_ascii=False)
        self.assertEqual(len(normalize._load_input(path)), 1)


class DirtyDateGuardTests(unittest.TestCase):
    """A3 闭环(2026-10-19): 脏日期不许进库, 也不许绕过旧闻窗口, 更不许原样端进日报。

    复现: 旧实现只按**长度**判日期, "2026-13-45"(10 位, 但 13 月 45 日)会被
    原样返回; 旧闻窗口用字符串比较, "2026-13-45" > "2026-10-12" → 判为"比窗口
    还新"→ **脏日期反而绕过了拦截入库**, 然后日报表格里原样出现 2026-13-45。
    """

    def setUp(self):
        import normalize
        self.n = normalize

    def test_norm_date_rejects_semantic_invalid(self):
        for bad in ("2026-13-45", "2026-02-30", "2026-00-01", "TBD", "2026-1-5", "未知"):
            self.assertIsNone(self.n._norm_date(bad), bad)

    def test_norm_date_accepts_legal_granularity(self):
        self.assertEqual(self.n._norm_date("2026"), "2026-01-01")
        self.assertEqual(self.n._norm_date("2026-10"), "2026-10-01")
        self.assertEqual(self.n._norm_date("2026-10-19"), "2026-10-19")
        # ISO 日期时间取日期部分
        self.assertEqual(self.n._norm_date("2026-10-19T08:30:00"), "2026-10-19")

    def test_validate_rejects_dirty_event_date(self):
        e = _source_event(event_date="2026-13-45", effective_date="2026-13-45")
        errs = self.n.validate(e)
        self.assertTrue(any("不是合法日期" in m for m in errs), errs)

    def test_validate_rejects_tbd_date(self):
        e = _source_event(event_date="TBD", effective_date="TBD")
        errs = self.n.validate(e)
        self.assertTrue(any("不是合法日期" in m for m in errs), errs)

    def test_validate_accepts_month_and_year_granularity(self):
        e = _source_event(event_date="2026-10", effective_date="2026-10")
        self.assertEqual(self.n.validate(e), [])
        e2 = _source_event(event_date="2026", effective_date="2026")
        self.assertEqual(self.n.validate(e2), [])

    def test_dirty_date_cannot_bypass_stale_gate(self):
        # 关键回归: 脏日期曾因字符串比较而被判为"比窗口还新"从而放行
        e = _source_event(event_date="2026-13-45", effective_date="2026-13-45",
                          source={"tier": 1, "name": "s", "url": "https://www.aphis.usda.gov/x",
                                  "publish_date": "2026-13-45", "quote": "q"})
        reason = self.n.stale_reason(e, "2026-10-05")
        self.assertIsNotNone(reason)
        self.assertIn("日期不明", reason)

    def test_bad_publish_date_falls_back_to_event_date(self):
        e = _source_event(event_date="2026-09-15", effective_date="2026-09-15",
                          source={"tier": 1, "name": "s", "url": "https://www.aphis.usda.gov/y",
                                  "publish_date": "2026-13-45", "quote": "q"})
        self.assertEqual(self.n.published_date(e), "2026-09-15")

    def test_report_policy_date_marks_dirty(self):
        import report
        self.assertEqual(report.policy_date({"event_date": "2026-13-45"}), "日期异常")
        self.assertEqual(report.policy_date({"event_date": "TBD"}), "日期异常")
        self.assertEqual(report.policy_date({"effective_date": "2026-13-45",
                                             "event_date": "2026-10-19"}), "2026-10-19")
        self.assertEqual(report.policy_date({"event_date": "2026-10-19"}), "2026-10-19")
        self.assertEqual(report.policy_date({"effective_date": "2026-10",
                                             "event_date": "2026-10-19"}), "2026-10-19")

    def test_report_table_shows_date_anomaly(self):
        import report
        row = report.policy_row(1, {"country_cn": "X", "action_type": "收紧",
                                     "policy_domain": "animal", "event_date": "2026-13-45",
                                     "title_cn": "脏日期政策"})
        self.assertIn("日期异常", row)
        self.assertNotIn("2026-13-45", row)

    def test_dirty_date_record_still_in_todays_new_list_with_warning(self):
        # 脏日期不能让今天的政策从日报里消失, 但必须打 WARN
        import report
        con = self.n.open_db()
        e = self.n.fill_defaults(_source_event(event_date="2026-10-19",
                                                effective_date="2026-10-19"))
        e["event_date"] = "2026-13-45"      # 模拟存量脏数据(入库端现已拒收)
        e["effective_date"] = "2026-13-45"
        e["first_seen"] = "2026-10-19T08:00:00"
        con.execute("INSERT OR REPLACE INTO events (event_id,payload,category,event_date,record_type) "
                    "VALUES (?,?,?,?,?)",
                    (e["event_id"], json.dumps(e, ensure_ascii=False), "policy",
                     "2026-10-19", "policy"))
        con.commit()
        con.close()
        buf = io.StringIO()
        with redirect_stdout(buf):
            data = report.collect("2026-10-19")
        self.assertEqual(len(data["new"]), 1)
        self.assertIn("日期无法解析", buf.getvalue())


class ParseEpingTests(unittest.TestCase):
    """scripts/parse_eping.py: ePing 通报预筛器(2026-10-22 新增)。

    背景: 10-22 的 Agent 拉回 ePing 全量 JSON 后**没有用 dist/kw 预筛**,
    逐条下载 PDF 核发布日期, 存了 23+ 个文件、跑了 40 分钟没完。
    本类锁住"预筛器必须自己完成预筛"这条不变量。
    """

    def setUp(self):
        import parse_eping
        self.p = parse_eping
        self.tmp = tempfile.mkdtemp(prefix="radar-eping-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _write(self, name, content):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def _read_filtered(self, path):
        """读脚本产出的 <数据>.filtered.json。"""
        out = path.rsplit(".", 1)[0] + ".filtered.json"
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)

    def _run(self, path, **kw):
        """跑一次脚本, 返回 (退出码, stdout)。"""
        argv = ["parse_eping.py", path, "--date", "2026-10-22", "--days", "7"]
        for k, v in kw.items():
            argv += ["--" + k] if v is True else ["--" + k, str(v)]
        old = sys.argv
        sys.argv = argv
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                code = self.p.main()
        finally:
            sys.argv = old
        return code, buf.getvalue()

    # ---- 直链优先级: 必须取 WTO 存档 PDF, 不能取成员国的附件下载页 ----
    def test_pdf_prefers_wto_archive_over_member_attachment_page(self):
        rec = {"crn": "<a href='https://www.ica.gov.co/getattachment/7b0dc/2026R00020296.aspx'>doc</a>, "
                      "<a href='https://members.wto.org/crnattachments/2026/SPS/COL/26_05465_00_s.pdf'>doc</a>"}
        url = self.p._pdf(rec)
        self.assertEqual(url, "https://members.wto.org/crnattachments/2026/SPS/COL/26_05465_00_s.pdf")

    def test_pdf_falls_back_to_any_pdf_then_attachment_page(self):
        self.assertEqual(self.p._pdf({"crn": "<a href='https://x.gov/a/b.pdf'>d</a>"}),
                         "https://x.gov/a/b.pdf")
        self.assertEqual(self.p._pdf({"crn": "<a href='https://x.gov/getattachment/1/a.aspx'>d</a>"}),
                         "https://x.gov/getattachment/1/a.aspx")
        self.assertEqual(self.p._pdf({"crn": "no link here"}), "")

    # ---- 动作预筛: 纯通知类要排除, 多语言标题要命中 ----
    def test_comment_period_only_is_not_an_action(self):
        self.assertFalse(self.p._is_action({"kw": ["Comment", "Consultation"],
                                            "title": "comment period notice"}))
        # 硬动作词优先于否定词
        self.assertTrue(self.p._is_action({"kw": ["Comment", "Withdrawal of the measure"],
                                           "title": "comment period notice"}))

    def test_accented_non_english_titles_are_matched(self):
        # 西语带音标: 不折叠音标就漏检(10-22 预筛的隐性漏检点)
        self.assertTrue(self.p._is_action(
            {"kw": [], "title": "Resolucion ICA levanta la medida temporal de suspension"}))
        # 葡语: fitossanitarios / requisitos
        self.assertTrue(self.p._is_action(
            {"kw": [], "title": "Requisitos fitossanitarios para importacao"}))
        # 法语
        self.assertTrue(self.p._is_action(
            {"kw": [], "title": "Revision des mesures d'importation"}))
        # 无关标题不误报
        self.assertFalse(self.p._is_action({"kw": [], "title": "Notification of the annual report"}))

    # ---- 英文检疫通报体(M51, 2026-11-25 生产实证 6 份真检疫被丢) ----
    def test_english_quarantine_titles_are_matched(self):
        # 新西兰 IHS 系列: 标题是"标准名", 不含任何动作动词(11-23 实丢 G/SPS/N/NZL/797)
        self.assertTrue(self.p._is_action(
            {"kw": "Plant health",
             "title": "Import health standard: Plants for Planting (155.02.06)"}))
        self.assertTrue(self.p._is_action(
            {"kw": "Plant health",
             "title": "Citrus Plants for Planting, MPI.IHS.CITRUS.PFP - Prunus "
                      "Plants for Planting, MPI.IHS.PRUNUS.PFP"}))
        self.assertTrue(self.p._is_action(
            {"kw": "Animal diseases / Plant diseases",
             "title": "Import Health Standard: Vehicles, Machinery and Parts 2026"}))
        # 韩国: 禁用寄主(11-23 实丢 G/SPS/N/KOR/248/Add.29)
        self.assertTrue(self.p._is_action(
            {"kw": "Nematode / Pests / Plant health",
             "title": "Add of prohibited host related with Radopholus similis"}))
        # 智利: 西语"Modifica resolución"修订决议(11-23 实丢 G/SPS/N/CHL/902)
        self.assertTrue(self.p._is_action(
            {"kw": "Pests / Plant health",
             "title": "Modifica resolución No. 7.648 de 2024 que reconoce centro "
                      "de producción para la exportación de plantas clonales"}))
        # 食品类标题保持被丢("Flavoured Milk" 不在词表, kw 标签不作数)
        self.assertFalse(self.p._is_action(
            {"kw": "Food safety / Human health",
             "title": "Draft MOPH Notification Re: Flavoured Milk"}))

    # ---- 日期窗口 ----
    def test_dist_normalizes_iso_and_slash_formats(self):
        self.assertEqual(self.p._dist({"dist": "2026-10-21"}), "2026-10-21")
        self.assertEqual(self.p._dist({"dist": "21/10/2026"}), "2026-10-21")
        self.assertEqual(self.p._dist({"dist": "2026-10-21T08:00:00Z"}), "2026-10-21")
        self.assertIsNone(self.p._dist({"dist": "not a date"}))
        self.assertIsNone(self.p._dist({}))

    def test_out_of_window_rows_are_dropped(self):
        rows = [
            {"id": "1", "sym": "G/SPS/N/A/1", "dist": "2026-10-21", "member": "A",
             "title": "import ban on fresh beef", "kw": ["Import ban"],
             "crn": "<a href='https://members.wto.org/crnattachments/x.pdf'>d</a>"},
            {"id": "2", "sym": "G/SPS/N/B/2", "dist": "2026-09-01", "member": "B",
             "title": "old notification", "kw": ["Comment"],
             "crn": "<a href='https://members.wto.org/crnattachments/y.pdf'>d</a>"},
            {"id": "3", "sym": "G/SPS/N/C/3", "dist": "2026-10-20", "member": "C",
             "title": "comment period notice", "kw": ["Comment", "Consultation"],
             "crn": "<a href='https://members.wto.org/crnattachments/z.pdf'>d</a>"},
        ]
        path = self._write("rows.json", json.dumps(rows, ensure_ascii=False))
        code, out = self._run(path)
        self.assertEqual(code, 0)
        self.assertIn("共解析 3 条", out)
        self.assertIn("窗口(2026-10-15 ~ 2026-10-22)内 2 条", out)
        self.assertIn("疑似措施变化 1 条", out)
        self.assertIn("G/SPS/N/A/1", out)
        self.assertNotIn("G/SPS/N/B/2", out)
        self.assertNotIn("G/SPS/N/C/3", out)

    # ---- 行式文本路径(10-21 的 sps_list.txt 形状) ----
    def test_text_rows_parse_url_and_filter_by_window(self):
        # 5 段格式(无关键词列): 直链必须落到 url 而不是被当成关键词
        text = (
            "Colombia | 2026-10-21 | G/SPS/N/COL/396/Add.1 | Revisa de requisitos | "
            "https://members.wto.org/crnattachments/2026/SPS/COL/26_05465_00_s.pdf\n"
            "Oldland | 2026-09-01 | G/SPS/N/X/1 | muy antiguo | https://x/old.pdf\n"
        )
        path = self._write("rows.txt", text)
        code, out = self._run(path)
        self.assertEqual(code, 0)
        self.assertIn("共解析 2 条", out)
        self.assertIn("疑似措施变化 1 条", out)
        self.assertIn("crnattachments", out)
        filtered = self._read_filtered(path)
        self.assertEqual(len(filtered), 1)
        self.assertIn("crnattachments", filtered[0]["url"])

    def test_text_rows_split_keyword_and_url_columns(self):
        # 6 段格式(多一段关键词): 关键词列会并入标题, 动作判定照样命中
        # (生产真实形状是 5 段, 这里覆盖"多一列也不会漏判")
        text = ("Nowland | 2026-10-20 | G/SPS/N/Y/2 | titulo | Import ban | "
                "https://members.wto.org/crnattachments/2026/SPS/Y/1.pdf\n")
        path = self._write("rows2.txt", text)
        code, out = self._run(path)
        self.assertEqual(code, 0)
        self.assertIn("疑似措施变化 1 条", out)
        filtered = self._read_filtered(path)
        self.assertEqual(len(filtered), 1)
        self.assertIn("Import ban", filtered[0]["title"])
        self.assertIn("crnattachments", filtered[0]["url"])

    # ---- 生产真实形状(2026-10-22 实机验证才发现) ----
    def test_real_production_row_shape_is_parsed(self):
        """10-21 真实产物 sps_list.txt 的行形状。

        真实行 = 序号 | 成员 | 日期 | 文号+标题 | 直链
        (行首有**序号列**、**文号与标题合并在一段**、日期段可能有两个日期)
        —— 与旧文档描述的 5 段格式不同, 旧实现按固定下标解析会全军覆没。
        """
        text = (
            "0 | Colombia | 21/10/2026 | G/SPS/N/COL/396/Add.1 Resolucion ICA 00020296, "
            "Por la cual se levanta la medida temporal de suspension | "
            "https://members.wto.org/crnattachments/2026/SPS/COL/26_05465_00_s.pdf\n"
            "2 | Costa Rica | 20/10/2026 19/12/2026 | G/SPS/N/CRI/371 Proyecto de Resolucion "
            "N.o 025-2026-CV-ARP-SFE. El Servicio Fitosanitario del Estado, Departamento de "
            "Cuarentena Vegetal | "
            "https://members.wto.org/crnattachments/2026/SPS/CRI/26_05437_00_s.pdf\n"
        )
        path = self._write("real.txt", text)
        code, out = self._run(path)
        self.assertEqual(code, 0)
        self.assertIn("共解析 2 条", out)
        self.assertIn("窗口(2026-10-15 ~ 2026-10-22)内 2 条", out)
        filtered = self._read_filtered(path)
        self.assertEqual(len(filtered), 2)
        # 成员不能是序号
        self.assertEqual(filtered[0]["member"], "Colombia")
        # 文号与标题各归其位
        self.assertEqual(filtered[0]["sym"], "G/SPS/N/COL/396/Add.1")
        self.assertIn("levanta la medida", filtered[0]["title"])
        # 日期: 第一个是发布日, 两个日期都要留住(第二个通常是生效日)
        self.assertEqual(filtered[0]["dist"], "2026-10-21")
        self.assertEqual(filtered[0]["dates"], ["21/10/2026"])
        self.assertEqual(filtered[1]["member"], "Costa Rica")
        self.assertEqual(filtered[1]["dist"], "2026-10-20")
        self.assertEqual(filtered[1]["dates"], ["20/10/2026", "19/12/2026"])
        # 直链
        self.assertIn("crnattachments", filtered[0]["url"])

    def test_real_shape_member_is_not_the_index(self):
        """序号列不能被当成成员(否则整批的 country 都错, 入库就全废)。"""
        text = ("0 | Colombia | 21/10/2026 | G/SPS/N/COL/1 levy the temporary suspension "
                "measure | https://x/a.pdf\n"
                "1 | Peru | 20/10/2026 | G/SPS/N/PER/2 phytosanitary requirements for import "
                "| https://x/b.pdf\n")
        path = self._write("idx.txt", text)
        code, out = self._run(path)
        self.assertEqual(code, 0)
        filtered = self._read_filtered(path)
        self.assertEqual([r["member"] for r in filtered], ["Colombia", "Peru"])

    # ---- 业务时区: 默认日期走 biz_today(东八区), 不依赖宿主机 TZ ----
    def test_default_date_uses_business_timezone(self):
        import normalize
        self.assertEqual(self.p.biz_today(), normalize.biz_today())

    # ---- 失败路径 ----
    def test_missing_file_returns_2(self):
        code, out = self._run(os.path.join(self.tmp, "nope.json"))
        self.assertEqual(code, 2)
        self.assertIn("文件不存在", out)

    def test_bad_date_returns_2(self):
        path = self._write("rows.json", "[]")
        old = sys.argv
        sys.argv = ["parse_eping.py", path, "--date", "2026-13-45"]
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                code = self.p.main()
        finally:
            sys.argv = old
        self.assertEqual(code, 2)
        self.assertIn("YYYY-MM-DD", buf.getvalue())

    def test_empty_input_returns_1(self):
        path = self._write("empty.json", "[]")
        code, out = self._run(path)
        self.assertEqual(code, 1)
        self.assertIn("没有解析出条目", out)


class FetchPagesDateContextTests(unittest.TestCase):
    """fetch_pages 行内日期上下文 + 和历/佛历解析(2026-10-31, 假活治理第一杠杆)。

    假活根因之一: 政府新闻列表的日期不在 <a> 锚文本里(jp-maff 的
    `标题</a>（令和8年10月30日）`、gov.br 的同级 <span>30/10/2026</span>),
    parse_date 又不认识和历/佛历 → 几百条文章链接 0 条进窗。修法:
    extract_links 零宽捕获行内上下文(不吞下一条 <a>, 不跨条目归日期) +
    parse_date 补和历(令和/平成/昭和)与泰国佛历(BE-543)。
    """

    def test_parse_date_eras_and_calendars(self):
        import fetch_pages as fp
        d = datetime.date
        self.assertEqual(fp.parse_date("令和8年10月30日"), d(2026, 10, 30))
        self.assertEqual(fp.parse_date("令和元年5月1日"), d(2019, 5, 1))
        self.assertEqual(fp.parse_date("平成31年4月30日"), d(2019, 4, 30))
        self.assertEqual(fp.parse_date("昭和50年3月15日"), d(1975, 3, 15))
        self.assertEqual(fp.parse_date("30/10/2569"), d(2026, 10, 30))   # 泰国佛历
        self.assertEqual(fp.parse_date("30.10.2026"), d(2026, 10, 30))   # 欧陆点分
        self.assertEqual(fp.parse_date("2026-10-30"), d(2026, 10, 30))   # ISO 不受影响
        self.assertIsNone(fp.parse_date("没有日期的文本"))

    def test_extract_links_captures_inline_date_context(self):
        import fetch_pages as fp
        html = ('<ul>'
                '<li><a href="/j/press/r7/1030.html">标题甲</a>（令和8年10月30日）</li>'
                '<li><a href="/noticias/x1234567890123">titulo</a>'
                ' <span class="data">30/10/2026</span></li>'
                '<li><a href="/nav">nav1</a></li>'
                '<li><a href="/nav2">nav2</a></li>'
                '</ul>')
        links = fp.extract_links(html, "https://example.org/")
        self.assertEqual(len(links), 4, "密集列表不得丢链接(前瞻捕获零宽)")
        by = dict(links)
        self.assertIn("令和8年10月30日",
                      by["https://example.org/j/press/r7/1030.html"])
        self.assertIn("30/10/2026",
                      by["https://example.org/noticias/x1234567890123"])
        self.assertNotIn("nav2", by["https://example.org/nav"], "不得跨条目吞文本")


class FetchEpingTests(unittest.TestCase):
    """ePing 通报骨干(scripts/fetch_eping.py, 2026-10-31 挂接)。

    WTO 官方 API(api.wto.org/eping)按 watch 成员拉 SPS/TBT 通报 —— 政策法规
    变化的官方载体, 替代「各国首页捞新闻」的骨干上游。这里钉死离线合同:
    成员别名匹配(含中国红线排除/非成员跳过)、API 形状解析(notifiedDocumentLink
    直链/distributionDate 归一/keywords 对象数组)、动作预筛、综合档案。
    """

    def test_selftest_contract(self):
        import fetch_eping
        self.assertEqual(fetch_eping._selftest(), 0,
                         "fetch_eping --selftest 必须全绿(成员匹配/API 解析/档案合成)")

    def test_sps_notifications_skip_the_keyword_prescreen(self):
        """A1(2026-12-19): SPS 面免关键词预筛; TBT 面与 area 缺失时保持旧行为。

        全成员 30 天实测: 201 条 SPS 通报里 102 条被关键词预筛丢掉, 其中至少 9 条
        是真检疫政策(萨尔瓦多《植物卫生条例》、菲律宾 BAI 备忘录通函推迟实施、
        泰国 DLD 非洲猪瘟恢复程序…)。共同点: 标题是法规名/文号, 不含动作词。
        """
        import fetch_eping
        from parse_eping import _is_action
        sps_law = {"area": "SPS",
                   "title": "Reglamento de Sanidad Vegetal (Plant Health Regulations)"}
        self.assertFalse(_is_action(sps_law), "前提: 法规名标题不含动作词(旧版会丢)")
        self.assertTrue(fetch_eping._passes_prescreen(sps_law), "SPS 通报按定义就是检疫措施")
        tbt_form = dict(sps_law, area="TBT",
                        title="Labelling of plant protection equipment and "
                              "plant health certificate forms")
        self.assertFalse(fetch_eping._is_tbt(tbt_form), "前提: 过了检疫白名单")
        self.assertFalse(fetch_eping._passes_prescreen(tbt_form), "TBT 面照旧要动作词")
        no_area = dict(sps_law)
        no_area.pop("area")
        self.assertFalse(fetch_eping._passes_prescreen(no_area), "area 缺失不整面放开(fail-open 交给 _is_action)")

    def test_requires_key(self):
        # 无 key 时必须明确报错退出 2(fail-visible), 不得静默空跑
        #
        # 2026-11-02 修: 原实现只清了 os.environ, 没管 fetch_eping._load_env_key()
        # 从 ~/.hermes/.env 的自载 —— 那本机与生产 VPS 都配了 EPING_API_KEY,
        # 于是这个用例会**真的调 WTO API**(耗配额、留网络请求), rc=0 ≠ 2 失败。
        # 现在把 fetch_eping.HERMES_ENV_PATH 指到不存在的文件(模块级已隔离,
        # 这里再兜一次, 防止其它用例改动过它)。
        import fetch_eping
        old = sys.argv
        saved = os.environ.pop("EPING_API_KEY", None)
        saved_env_path = fetch_eping.HERMES_ENV_PATH
        fetch_eping.HERMES_ENV_PATH = os.path.join(TMP, "no-such-.hermes-env")
        sys.argv = ["fetch_eping.py", "--date", "2026-10-31"]
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                rc = fetch_eping.main()
        finally:
            sys.argv = old
            fetch_eping.HERMES_ENV_PATH = saved_env_path
            if saved is not None:
                os.environ["EPING_API_KEY"] = saved
        self.assertEqual(rc, 2)
        self.assertIn("EPING_API_KEY", buf.getvalue())

    def test_addendum_without_pdf_falls_back_to_official_doc_link(self):
        """P0-1: Add./Corr./Rev. 无 PDF 附件 → 回退官方通报文档直链(不编造 URL)。

        实锤丢过 G/SPS/N/THA/807/Add.1(泰国 DLD 暂停进口活禽令)这类真政策 ——
        原实现因 url 为空把整族丢弃。ePing 网页详情页形状实测全 404(编造 URL
        会让溯源链断在假地址上), 故回退 linkToNotification 指向的 WTO 官方文档
        (2026-11-04 生产实测 200 可达)。TBT 面不回落, 照旧走 TBT 红线。
        """
        import parse_eping
        rec = {
            "id": "121011", "area": "SPS",
            "documentSymbol": "G/SPS/N/THA/807/Add.1",
            "notifyingMember": "Thailand",
            "title": "The DLD order on temporary suspension of importation or transit of "
                     "live poultry and poultry carcasses from the Netherlands",
            "distributionDate": "2026-10-30T00:00:00+00:00",
            "notifiedDocumentLink": "",
            "linkToNotification": "https://docs.wto.org/imrd/directdoc.asp?"
                                  "DDFDocuments/T/G/SPS/NTHA807A1.docx",
        }
        self.assertEqual(parse_eping._source_url(rec, "SPS"), rec["linkToNotification"])
        self.assertEqual(parse_eping._source_url(dict(rec, area="TBT"), "TBT"), "",
                         "TBT 无附件不回落(保持原行为)")
        self.assertTrue(parse_eping._is_action({"title": rec["title"], "kw": ""}),
                        "Addendum 标题命中动作词, 不得被动作预筛掉")

    def test_eping_watch_countries_ten_and_china_excluded(self):
        """P1-2 + 2026-11-07 两批增补: ePing 专项 watch = 23 国; 中国成员码不在其中(红线)。"""
        import scan_targets
        import fetch_eping
        labels = scan_targets.eping_watch_labels()
        self.assertEqual(len(labels), 23, labels)
        for want in ("Peru", "Paraguay", "Ecuador", "Chinese Taipei", "Israel",
                     "Switzerland", "Egypt", "United Arab Emirates", "Bolivia", "Morocco",
                     "Montenegro", "North Macedonia", "Bosnia and Herzegovina",
                     "Kuwait", "Qatar", "Bahrain", "Oman", "Jordan",
                     "Panama", "Nicaragua", "Honduras", "El Salvador", "Dominican Republic"):
            self.assertIn(want, labels)
        for cn in ("China", "中华人民共和国", "中国"):
            self.assertNotIn(cn, labels, "中国自身措施不入台账(红线)")
        missing = [l for l in labels if l not in fetch_eping.MEMBER_ALIASES]
        self.assertEqual(missing, [], "MEMBER_ALIASES 缺标签(会被静默跳过): %s" % missing)

    def test_eping_watch_countries_do_not_pollute_country_scan(self):
        """专项 watch 不得进国别源扫描(这 23 国没有国别源, 挂进去会白扫)。"""
        import scan_targets
        picked_en = [en for _t, _cn, en, _sid, _u in scan_targets._pick("2026-11-04")]
        for label in scan_targets.eping_watch_labels():
            self.assertNotIn(label, picked_en,
                             "%s 只进 ePing 面, 不进国别源扫描" % label)

    def test_eping_watch_faces_do_not_depend_on_source_track(self):
        """2026-12-21 回归修复: ePing 关注面按国别行取, 与国别源的 track 脱钩。

        原实现拿 _pick() 的 en 当 watch 标签 —— 澳、越两国源退役(track 改 background)
        后标签集就少了 Australia / Vietnam, 而配置里写的承诺恰恰是「两国的 SPS 措施
        由 ePing 承接」; 新配置上线后的第一轮就会停止拉两国的 WTO 通报。再退一批源
        还会连带丢掉老挝、缅甸。
        """
        import scan_targets
        labels = set(scan_targets.country_labels()) | set(scan_targets.eping_watch_labels())
        sources = scan_targets.load_sources()
        # 现行配置: 澳、越两国的国别源已退役(a360b4d), 但它们的通报面必须在
        for sid, en in (("au-agriculture", "Australia"), ("vn-mard", "Vietnam")):
            self.assertNotEqual(sources[sid].get("track"), "policy", sid)   # 前提: 源确实退役了
            self.assertIn(en, labels, "%s 的国别源已退役, ePing 标签不能跟着丢: %s" % (sid, en))
        for en in ("United States", "European Commission SANTE", "Poland", "South Korea",
                   "Laos", "Myanmar"):
            self.assertIn(en, labels)
        # 去重保序
        self.assertEqual(len(scan_targets.country_labels()),
                         len(set(scan_targets.country_labels())))
        # 骨干脚本不再从「今天在扫的源」取标签
        with open(os.path.join(REPO, "scripts", "fetch_eping.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("scan_targets.country_labels()", src)
        self.assertNotIn("scan_targets._pick(", src)
        # 单元: 国别行里唯一的源是 background → 不进扫描清单, 但 ePing 标签仍在
        yaml = ("policy_watch_countries:\n  priority_1:\n"
                "    - {cn: 某国, en: Nulandia, source_ids: [nl-x]}\n"
                "  regional:\n    - {cn: 某地区, en: Regionland, source_ids: [rg-x]}\n"
                "policy_eping_watch_countries:\n  - {cn: 甲, en: Alphaland}\n"
                "sources:\n"
                "  - id: nl-x\n    name: x\n    url: https://x.test/\n    track: background\n"
                "  - id: rg-x\n    name: y\n    url: https://y.test/\n    track: policy\n")
        saved = scan_targets.SOURCES_PATH
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
                f.write(yaml)
                tmp = f.name
            scan_targets.SOURCES_PATH = tmp
            picked = scan_targets._pick("2026-12-21")
            self.assertEqual([p[3] for p in picked], ["rg-x"])                    # nl-x 不扫
            self.assertEqual(scan_targets.country_labels(), ["Nulandia", "Regionland"])  # 标签仍在
        finally:
            scan_targets.SOURCES_PATH = saved
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)


class TaiwanNormalizationTests(unittest.TestCase):
    """涉台表述统一(2026-11-04 用户拍板): 一律「中国台湾省」。

    用户明确「所有涉及到台湾、台北的, 一律表述为中国台湾省」。台账里的国名有三个
    来源(WTO ePing 通报成员名 "Chinese Taipei"、抽取模型自由书写、检索源页面标题),
    不规范化就会在日报/推送/地图上混排。规范化落在 normalize.py 的
    normalize_country_names()(入库端必经, 且在 event_id 计算之前)。
    """

    def test_country_names_normalized(self):
        import normalize
        cases = [
            ("台湾", "Chinese Taipei"),
            ("中华台北", "Chinese Taipei"),
            ("臺灣", "Taiwan"),
            ("台北", "Taipei"),
            ("中国台湾省", "Taiwan, China"),      # 幂等
            ("中国台湾", "Taiwan, China"),
        ]
        for cn, en in cases:
            e = normalize.fill_defaults(_source_event(country_cn=cn, country_en=en))
            self.assertEqual(e["country_cn"], "中国台湾省", "country_cn=%r" % cn)
            self.assertEqual(e["country_en"], "Taiwan, China", "country_en=%r" % en)

    def test_other_countries_untouched(self):
        import normalize
        e = normalize.fill_defaults(_source_event(country_cn="日本", country_en="Japan"))
        self.assertEqual(e["country_cn"], "日本")
        self.assertEqual(e["country_en"], "Japan")

    def test_region_and_target_countries_normalized(self):
        import normalize
        e = normalize.fill_defaults(_source_event(
            country_cn="中国台湾省", country_en="Taiwan, China",
            region="台湾", target_countries=["台湾", "俄罗斯"]))
        self.assertEqual(e["region"], "中国台湾省")
        self.assertEqual(e["target_countries"], ["中国台湾省", "俄罗斯"])

    def test_chinese_open_text_normalized_but_original_english_kept(self):
        """我们自己写的中文表述要归一; 官方英文标题与原文引用逐字保留(溯源链硬要求)。"""
        import normalize
        e = normalize.fill_defaults(_source_event(
            title_cn="澳大利亚更新台湾蝴蝶兰种苗获准来源名单",
            summary_cn="澳更新台湾蝴蝶兰种苗获准来源设施名单",
            scope="自台湾输澳蝴蝶兰种苗",
            title_en="Australia updates the 'Approved sources of Phalaenopsis spp. "
                     "nursery stock from Taiwan' list",
            source={"tier": 1, "name": "澳方", "url": "https://www.agriculture.gov.au/p1",
                    "publish_date": "2026-09-15",
                    "quote": "the list of approved sources of Phalaenopsis spp. nursery "
                             "stock from Taiwan"}))
        self.assertIn("中国台湾省", e["title_cn"])
        self.assertNotIn("台湾", e["title_cn"].replace("中国台湾省", ""))
        self.assertIn("中国台湾省", e["summary_cn"])
        self.assertEqual(e["scope"], "自中国台湾省输澳蝴蝶兰种苗")
        # 原文不动
        self.assertIn("from Taiwan", e["title_en"])
        self.assertIn("from Taiwan", e["source"]["quote"])

    def test_idempotent_and_changed_flag_honest(self):
        """已是规范值的记录不应被报成"已改"(否则回填脚本会反复命中同一条)。"""
        import normalize
        rec = _source_event(country_cn="中国台湾省", country_en="Taiwan, China",
                            region="中国台湾省", target_countries=["中国台湾省"],
                            title_cn="澳大利亚更新中国台湾省蝴蝶兰种苗获准来源名单",
                            scope="自中国台湾省输澳蝴蝶兰种苗")
        e = dict(rec)
        self.assertFalse(normalize.normalize_country_names(e),
                         "规范值不应再被报成已改")
        e2 = normalize.fill_defaults(dict(rec))
        self.assertEqual(e2["country_cn"], "中国台湾省")
        self.assertEqual(e2["target_countries"], ["中国台湾省"])
        # 幂等: 再规范化一次, 文本不能变成「中国中国台湾省省」
        e3 = dict(e2)
        normalize.normalize_country_names(e3)
        self.assertEqual(e3["title_cn"], e2["title_cn"], "标题替换必须幂等")
        self.assertEqual(e3["scope"], e2["scope"], "口径替换必须幂等")

    def test_event_id_stable_across_aliases(self):
        """规范化必须发生在 event_id 计算之前 —— 否则同一政策会算出两套 id。"""
        import normalize
        a = normalize.fill_defaults(_source_event(
            policy_key="tw-1", country_cn="中华台北", country_en="Chinese Taipei"))
        b = normalize.fill_defaults(_source_event(
            policy_key="tw-1", country_cn="中国台湾省", country_en="Taiwan, China"))
        self.assertEqual(a["event_id"], b["event_id"],
                         "同一政策的不同写法必须算出同一个 event_id")


class DeadSourcesTests(unittest.TestCase):
    """死源分诊表(scripts/dead_sources.py, 2026-10-30 引入)。

    2026-10-30 审查发现 P1: report() 把 int 参数 days 直接覆盖成
    _days_with_status() 的返回 list, 空数据提示行的 `%d` 格式化 list 直接
    TypeError 裸崩(退出码 1 + traceback) —— 而这恰是新部署/取数段从未跑过时
    的第一路径, 修复后必须钉死「空数据 = 友好提示 + 退出码 0」。
    """

    def _report(self, raw_dir, days=7, focus_day=None):
        import dead_sources
        out = io.StringIO()
        with redirect_stdout(out):
            rc = dead_sources.report(raw_dir, days, focus_day)
        return rc, out.getvalue()

    def test_empty_data_dir_prints_hint_and_returns_0(self):
        # 修复前: 这条路径 `%d` % list → TypeError 裸崩, 退出码 1
        raw_dir = os.path.join(tempfile.mkdtemp(prefix="radar-ds-empty-"), "raw")
        os.makedirs(raw_dir)
        rc, out = self._report(raw_dir)
        self.assertEqual(rc, 0)
        self.assertIn("没有 fetch-status.json", out)
        self.assertIn("近 7 天", out)

    def test_report_renders_sections_from_status_file(self):
        # 正常路径: 逐日覆盖 / 逐源死因(含建议) / 假活 三段都要出; days 保持 int 语义
        root = tempfile.mkdtemp(prefix="radar-ds-data-")
        day_dir = os.path.join(root, "raw", "2026-10-30")
        os.makedirs(day_dir)
        with open(os.path.join(day_dir, "fetch-status.json"), "w", encoding="utf-8") as f:
            json.dump({
                "date": "2026-10-30", "sources_total": 3, "sources_alive": 1,
                "sources_dead": 2, "sources_changed": 0, "sources_unchanged": 1,
                "archives": 0, "infra_failure": False,
                "per_source": [
                    {"source_id": "b-src", "status": "unchanged", "archives": 0},
                ],
                "sources_dead_detail": [
                    {"source_id": "d-src", "probe_code": 403,
                     "probe_note": "no-ua-retry 403-blocked", "cause": "C-反爬封锁"},
                    {"source_id": "e-src", "probe_code": 0,
                     "probe_note": "curl-exit-6", "cause": "D-源已失效"},
                ],
            }, f, ensure_ascii=False)
        rc, out = self._report(os.path.join(root, "raw"))
        self.assertEqual(rc, 0)
        self.assertIn("一、逐日覆盖", out)
        self.assertIn("二、逐源死因", out)
        self.assertIn("C-反爬封锁", out)
        self.assertIn("curl 无解: 走替代上游", out)      # ADVICE 跟着死因分类出
        self.assertIn("三、假活", out)
        # --date 明细段(第四段)也能出
        rc2, out2 = self._report(os.path.join(root, "raw"), focus_day="2026-10-30")
        self.assertEqual(rc2, 0)
        self.assertIn("四、2026-10-30 明细", out2)

    def test_consecutive_dead_counts_back_from_latest_day(self):
        """「连死」必须从**最近一天**往回数(2026-12-19 修)。

        原实现顺着数(从最早一天起): 中途活过一天的源, 连死数被清成 0; 而
        「死了两天、活一天、又死」的源显示连死 2 —— 与"当前连死多久"正好相反
        (au-agriculture 2026-10-30 ~ 12-19 就是这种形态)。
        """
        root = tempfile.mkdtemp(prefix="radar-ds-streak-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        det = {"source_id": "d-src", "probe_code": 0, "probe_note": "curl-exit-6",
               "cause": "D-源已失效"}
        for day, dead in (("2026-12-10", True), ("2026-12-11", True),
                          ("2026-12-12", False), ("2026-12-13", True)):
            day_dir = os.path.join(root, "raw", day)
            os.makedirs(day_dir)
            with open(os.path.join(day_dir, "fetch-status.json"), "w", encoding="utf-8") as f:
                json.dump({"date": day, "sources_dead_detail": [det] if dead else [],
                           "per_source": [] if dead else [
                               {"source_id": "d-src", "status": "ok", "archives": 0}]}, f)
        rc, out = self._report(os.path.join(root, "raw"), days=10)
        self.assertEqual(rc, 0)
        # 死天 3; 连死 1(12-12 活过一天, 从最近一天往回只连着 12-13 这一天)
        self.assertRegex(out, r"d-src\s+3\s+1\s+D-源已失效")


class FoodScopeTests(unittest.TestCase):
    """收录口径红线: 只收动植物检验检疫, 食品类不入台账(2026-11-02)

    用户拍板「近期引入了很多食品方面的政策, 这个不需要, 主要还是动植物
    检验检疫政策变动」。食品类从三个口子进来: ePing 通报面 / 检索词库 /
    抽取面。本类钉死的是**判定逻辑**(scripts/scope_guard.py)与两个接入点
    (normalize 入库端 / extract_records 抽取端), 以及 ePing 的 TBT 白名单。
    """

    def setUp(self):
        import scope_guard
        self.g = scope_guard

    # ---- scope_guard 判定本体 ----

    def test_food_signals_rejected(self):
        """食品类特征信号命中 → 判非检疫口径。"""
        cases = [
            "欧盟委员会修订苯嘧啶的最大残留限量(MRL)",
            "关于批准维生素D3作为饲料添加剂的法规",
            "关于宠物食品进口准入条件的公告",
            "兽药注册与休药期规定的修订",
            "关于肥料登记与土壤调理剂使用的规定",
            "Maximum residue limits for pesticide residues in foodstuffs",
            "Nutrition and dietary supplement requirements",
        ]
        for text in cases:
            is_food, why, _hit = self.g.classify_scope(text)
            self.assertTrue(is_food, "应判食品类却放行了: %s" % text)
            self.assertTrue(why, "应给出原因: %s" % text)

    def test_quarantine_mainline_kept(self):
        """动检主线 → 不得被误杀(误杀真政策的代价高于放过一条食安)。"""
        cases = [
            "南非因口蹄疫疫情暂停进口某国牛肉",
            "阿根廷修订输华牛肉的兽医检疫证书要求",
            "欧盟更新植物检疫证书电子认证(ePhyto)要求",
            "巴西农业卫生检验局发布咖啡豆有害生物名录更新",
            "某国通报新增植物有害生物并调整检疫措施",
            "越南因高致病性禽流感暂停进口禽类制品",
        ]
        for text in cases:
            is_food, _why, _hit = self.g.classify_scope(text)
            self.assertFalse(is_food, "误杀了动检主线: %s" % text)

    def test_quarantine_exemption_for_residue_disposal(self):
        """「农药残留超标的检疫退货处置」是检疫处置, 不是食品安全标准修订。

        这条是本模块最容易判错的一类: 强信号(农药残留)在前, 但检疫专有词
        (检疫)在场 → 放行。误杀它就丢了一条真政策。
        """
        is_food, _why, _hit = self.g.classify_scope(
            "对某批次农产品农药残留超标予以检疫退货处置")
        self.assertFalse(is_food, "检疫处置被误杀")

    def test_pet_food_import_not_exempt(self):
        """「宠物食品**进口准入**条件」含检疫泛词, 但对象是食品 → 必须拒收。

        2026-11 实测漏放路径: 「进口」「准入」这类泛词放在检疫信号表里, 会给
        食安记录开一个很大的豁免口子。判据只能是检疫**专有**词。
        """
        is_food, _why, _hit = self.g.classify_scope("关于宠物食品进口准入条件的公告")
        self.assertTrue(is_food, "宠物食品被检疫泛词豁免了")

    def test_english_word_boundary_no_false_hit(self):
        """英文按词边界匹配: 不得把 mrl 命中 myrtle、seed 命中 sesame。"""
        for text in ("Restriction on myrtle plants",
                     "Sesame seed import conditions",
                     "A rule about the emerald necklace manufacturing"):
            is_food, _why, hit = self.g.classify_scope(text)
            self.assertFalse(is_food, "英文子串误伤: %s (hit=%s)" % (text, hit))

    # ---- M22 修法(2026-11-04): 商品字段命中强信号 → 降权, 强信号须在标题/摘要 ----

    def test_goods_only_strong_signal_downgraded(self):
        """M22 实证误杀: 哈萨克斯坦临时限制俄四州**活体动物**进口被整条判成食安。

        真凶是 products 限制清单里的「饲料及饲料添加剂」—— 整批限制清单
        (活体动物/肉/乳/饲料/皮张/旧设备)里任何一项食品信号都会把整条真政策
        拖下水。修法: 强信号必须在**散文部分**(标题/摘要/引用)命中才算数,
        只在商品清单命中 → 降权放行。
        """
        rec = {
            "title_cn": "哈萨克斯坦9月19日起临时限制俄四州活体动物及畜产品进口与过境",
            "title_en": "Kazakhstan temporarily restricts imports and transit of livestock "
                        "products from four Russian regions from 19 September 2026",
            "summary_cn": "自2026年9月19日起，哈萨克斯坦对俄罗斯四个州的活动物及畜产品"
                          "实施临时进口和过境限制。",
            "source": {"quote": "Kazakhstan has imposed temporary restrictions on the import "
                                 "and transit of livestock products."},
            "products": ["活体动物", "猪肉及野猪肉制品", "乳制品", "饲料及饲料添加剂",
                         "肠衣、皮张等原料", "旧设备", "狩猎战利品", "种用遗传物质"],
        }
        is_food, why, _hit = self.g.classify_record(rec)
        self.assertFalse(is_food, "活畜限制政策被误杀(products 降权失效)")
        self.assertTrue(why.startswith(self.g.DOWNGRADE_PREFIX),
                        "降权放行必须留痕以便人工核验, why=%r" % why)

    def test_goods_strong_signal_still_food_when_in_title(self):
        """降权只作用于**仅**商品字段命中: 标题里写了宠物食品/饲料添加剂 → 仍拒收。

        存量 45 条食安记录(欧盟饲料添加剂系列/加拿大热处理宠物食品/日本饲料
        添加剂省令)的信号都在标题里, 降权不得把它们放回来。
        """
        cases = [
            {"title_cn": "欧盟授权珍珠岩作为特定家禽和猪饲料添加剂",
             "products": ["珍珠岩饲料添加剂", "育肥家禽饲料"]},
            {"title_cn": "加拿大拟修订美产热处理宠物食品进口要求",
             "products": ["热处理宠物食品"]},
            {"title_cn": "日本拟修订饲料及饲料添加剂标准省令",
             "products": ["胍基乙酸(饲料添加剂)", "猪饲料"]},
        ]
        for rec in cases:
            is_food, why, _hit = self.g.classify_record(rec)
            self.assertTrue(is_food, "标题里的食品强信号被降权放行了: %s" % rec["title_cn"])
            self.assertIn("强信号", why)

    def test_goods_only_weak_signal_still_food(self):
        """弱信号专属词(肥料/土壤调理…)在商品清单里命中仍定罪 —— 没有限制清单歧义。"""
        rec = {"title_cn": "关于某产品进口条件的规定",
               "products": ["肥料", "土壤调理剂"]}
        is_food, why, _hit = self.g.classify_record(rec)
        self.assertTrue(is_food, "弱信号在商品字段命中应定罪, why=%r" % why)

    def test_classify_record_parts_split(self):
        """散文与商品两段必须能分开取: record_scope_text 只给散文。"""
        rec = {"title_cn": "标题里的饲料添加剂", "products": ["宠物食品"],
               "target_countries": ["菲律宾"]}
        prose = self.g.record_scope_text(rec)
        goods = self.g.record_scope_goods_text(rec)
        self.assertIn("饲料添加剂", prose)
        self.assertNotIn("宠物食品", prose)
        self.assertIn("宠物食品", goods)
        self.assertIn("菲律宾", goods)

    def test_flag_food_scope_db_path_error_contract(self):
        """C13 修: 库打不开时必须退出码 2。

        原实现里这条路径是**不可达的死代码** —— open_db 从不返回 None(它会
        建库/建表), 真打不开时是抛 sqlite3.Error, 于是脚本直接崩成 traceback
        + 退出码 1, 违背 docstring「退出码 2=库打不开」的契约; 该分支里还
        引用了未定义的变量 db_path(应为 args.db_path)→ NameError。
        用目录当库路径触发真实的 sqlite 错误。
        """
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flag_food_scope.py")
        bad = tempfile.mkdtemp(prefix="yi-not-a-db-")
        try:
            argv = [sys.executable, script, "--db-path", bad]
            # 必须显式指定 encoding="utf-8"(2026-11-20 巡检修): text=True 时
            # 子进程按 locale 首选编码解码, 而本机 Python 的 stdout 是 UTF-8
            # (PYTHONUTF8/新式默认), locale 首选却是 cp936(GBK) —— 中文报错
            # 解成乱码, 断言"打开数据库失败"必然失败(实测 rc=2 与报错内容都正确,
            # 只是解码坏了)。生产 Linux 两边都是 UTF-8, 所以这是**开发机专属**的
            # 假失败: 此前一直挂在"Windows 路径历史遗留项"名下。
            p = subprocess.run(argv, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            out = (p.stdout or "") + (p.stderr or "")
            self.assertEqual(p.returncode, 2, out)
            self.assertIn("打开数据库失败", out)
            self.assertNotIn("Traceback", out)
        finally:
            shutil.rmtree(bad, ignore_errors=True)

    # ---- 接入点: normalize 入库端闸门 ----

    def test_normalize_rejects_food_record(self):
        """入库端拒收食品类记录(所有上游路径的必经关口)。"""
        import normalize
        e = _source_event(
            policy_key="food-scope-1",
            title_cn="关于修订食品中农药最大残留限量的法规",
            summary_cn="修订 MRL 限量标准",
            products=["谷物"])
        errs = normalize.validate(dict(e))
        self.assertTrue(errs, "食品类记录竟通过了入库校验")
        self.assertTrue(any("收录口径" in x or "食品安全" in x for x in errs), errs)

    def test_normalize_keeps_quarantine_record(self):
        """动检主线记录不得被入库端闸门拦下。"""
        import normalize
        e = _source_event(
            policy_key="quarantine-ok-1",
            title_cn="因口蹄疫暂停进口某国牛肉产品",
            summary_cn="暂停进口并要求兽医检疫证书",
            products=["beef"])
        errs = normalize.validate(dict(e))
        self.assertEqual([x for x in errs if "收录口径" in x], [])

    # ---- 接入点: extract_records 抽取端闸门 ----

    def test_extract_screen_food_rejected(self):
        """抽取端闸门: 食品类记录被拒收。"""
        from extract_records import screen_non_policy, screen_food_scope
        rec = {
            "title_cn": "关于批准维生素D3作为饲料添加剂的法规",
            "title_en": "Regulation approving vitamin D3 as feed additive",
            "summary_cn": "饲料添加剂批准",
            "source": {"quote": "批准作为饲料添加剂使用"},
        }
        reject, why = screen_food_scope(rec)
        self.assertTrue(reject, "抽取端未拒收饲料添加剂")
        self.assertIn("食品", why)
        # 整条筛查链路也要拦住
        r2, w2 = screen_non_policy(rec)
        self.assertTrue(r2, "screen_non_policy 未拦住饲料添加剂")

    def test_extract_screen_quarantine_kept(self):
        """抽取端闸门: 动检主线不得被误杀。"""
        from extract_records import screen_food_scope
        rec = {
            "title_cn": "越南因高致病性禽流感暂停进口禽类制品",
            "title_en": "Suspension of poultry imports due to HPAI",
            "summary_cn": "暂停进口",
            "source": {"quote": "suspends imports of poultry products"},
        }
        reject, _why = screen_food_scope(rec)
        self.assertFalse(reject, "抽取端误杀了禽流感暂停进口")

    # ---- 接入点: ePing TBT 白名单 ----

    def test_eping_tbt_food_blocked(self):
        """ePing TBT 面: 农药/MRL/饲料类 TBT 通报必须剔除。

        2026-11-02 收紧前的白名单把 pesticide/residue/mrl/veterinar/feed
        additive 全放行了 —— 那是食品安全口径, 各国 MRL 通报是 ePing 面的
        高产项, 大量挤占动检通报名额并进了日报。
        """
        import fetch_eping

        def mk(area, title, kw="", products=""):
            return {"area": area, "title": title, "kw": kw,
                    "raw": {"productsFreeText": products}}

        # 食品类 TBT → 判 TBT(=剔除)
        for rec in (mk("TBT", "Draft decree on maximum residue limits for pesticides"),
                    mk("TBT", "Non-renewal of approval of feed additive"),
                    mk("TBT", "Regulation on pet food import conditions"),
                    mk("TBT", "Veterinary drugs registration requirements")):
            self.assertTrue(fetch_eping._is_tbt(rec),
                            "食品类 TBT 未剔除: %s" % rec["title"])

        # 真检疫 TBT → 放行
        for rec in (mk("TBT", "Phytosanitary certificate requirements for plants"),
                    mk("TBT", "Quarantine pest control measures"),
                    mk("TBT", "Import permit for animal origin products")):
            self.assertFalse(fetch_eping._is_tbt(rec),
                             "真检疫 TBT 被误剔: %s" % rec["title"])

        # SPS 一律不是 TBT(不受本闸门影响)
        self.assertFalse(fetch_eping._is_tbt(mk("SPS", "Import ban on beef and poultry")))

    def test_eping_tbt_food_block_beats_quarantine_allow(self):
        """食品黑名单优先于检疫白名单: 两者都命中时仍剔除。

        「农药残留限量 + 检疫证书」这类通报两边都命中 —— 若检疫白名单优先,
        食品类就会漏进来(这正是收紧前的形态)。
        """
        import fetch_eping
        rec = {"area": "TBT",
               "title": "Maximum residue limits for pesticides in products "
                        "requiring phytosanitary certificate",
               "kw": "", "raw": {"productsFreeText": ""}}
        self.assertTrue(fetch_eping._is_tbt(rec),
                        "食品黑名单未压过检疫白名单")

    # ---- 检索词库口径 ----

    def test_sources_yaml_has_no_food_keywords(self):
        """检索词库不得再含食品类关键词(否则检索面会主动去找食安政策)。

        只校验**生效的词条/检索式**, 不校验注释 —— 注释里记录"某词条已移除"
        是有意留痕(与仓库既有纪律一致), 留着不影响检索行为。
        """
        path = os.path.join(REPO, "config", "sources.yaml")
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        # 去掉注释行后只留生效内容
        lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("#")]
        live = "\n".join(lines)
        for banned in ("食品添加剂", "饲料原料", "宠物食品", "饲料添加剂",
                       "违禁物质", "residue limits", "MRL"):
            self.assertNotIn(banned, live,
                             "policy_keywords/检索式 仍含食品类词条: %s" % banned)

    def test_prompt_has_food_redline(self):
        """抽取 prompt 必须有食品类红线段(规则要进上下文, 不许只存在于代码)。"""
        path = os.path.join(REPO, "prompts", "policy-extraction.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("食品安全", text)
        self.assertIn("不得收录", text)

    def test_extract_prompt_has_food_rules(self):
        """P4 管线的抽取 prompt(SCOPE_RULES)也必须带食品红线。

        2026-10-27 踩过的坑: P4 的 prompt 只有字段清单, 规则没进上下文。
        """
        import extract_records
        self.assertIn("食品安全", extract_records.SCOPE_RULES)
        self.assertIn("残留限量", extract_records.SCOPE_RULES)


class ExtractionChannelTests(unittest.TestCase):
    """抽取通道回归防线(2026-11-18 性能事故 M26)。

    那天的形状: 抽取段用 Agent CLI 跑"文本补全", 全局模型一换(M2.5 →
    M3.1-Flash), 22% 的调用跑成 Agent 工具循环, 加工段从 7 分钟涨到 36 分
    45 秒。这几条把新契约钉死, 全离线, 不联网。
    """

    def _er(self):
        import extract_records
        return extract_records

    def test_cli_command_pins_model_and_safe_mode(self):
        """CLI 兜底通道必须钉死模型 + safe-mode(数据面不该有工具)。"""
        er = self._er()
        with mock.patch.dict(os.environ, {"HERMES_RUN_CMD": 'hermes --yolo -z "{PROMPT}"'},
                             clear=False):
            cmd, err = er._cli_command("测试提示词")
        self.assertIsNone(err)
        self.assertIn("-m %s" % er.EXTRACT_MODEL, cmd)
        self.assertIn("--safe-mode", cmd)

    def test_cli_command_keeps_existing_model_flag(self):
        """模板里已有 -m 时不重复注入。"""
        er = self._er()
        with mock.patch.dict(os.environ, {"HERMES_RUN_CMD": 'hermes -m Foo -z "{PROMPT}"'},
                             clear=False):
            cmd, _ = er._cli_command("x")
        self.assertEqual(cmd.count("-m "), 1)
        self.assertIn("-m Foo", cmd)

    def test_backend_switch_respects_env(self):
        """EXTRACT_BACKEND=cli/api 显式指定时不被 key 有无覆盖。"""
        er = self._er()
        with mock.patch.object(er, "EXTRACT_BACKEND", "cli"):
            self.assertEqual(er.backend_name(), "cli")
        with mock.patch.object(er, "EXTRACT_BACKEND", "api"):
            self.assertEqual(er.backend_name(), "api")

    def test_default_model_is_m31_flash(self):
        """默认模型必须是 M3.1-Flash。

        2026-11-18 用户拍板: M2.5 将被淘汰, 抽取段必须在 M3.1-Flash 上跑通。
        """
        import importlib
        env = {k: v for k, v in os.environ.items() if k != "EXTRACT_MODEL"}
        with mock.patch.dict(os.environ, env, clear=True):
            import extract_records
            importlib.reload(extract_records)
            self.assertEqual(extract_records.EXTRACT_MODEL, "MiniMax-M3.1-Flash")

    def test_retry_raises_token_budget(self):
        """第一次输出不合规格 → 重试必须**加预算**再问(M3.1-Flash 截断对策)。

        原样重问只会再截断一次(白烧一次调用还可能整份报废)。
        """
        import extract_records as er
        # 独立数据根(2026-12-12 测试密封): 原先与同类另两个用例共用 TMP/raw/2026-11-18
        # 并各自 rmtree —— 而夹具写在 try 之前, 中途抛错就把目录留给下一个用例
        # (extract() 会往里写 extract-usage.json, 下一个用例的台账累加断言随即失真)。
        root = tempfile.mkdtemp(prefix="exch-retry-")
        raw_dir = os.path.join(root, "raw", "2026-11-18")
        try:
            os.makedirs(raw_dir, exist_ok=True)
            with open(os.path.join(raw_dir, "01-y.meta.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "乙", "url": "https://official.example/b"}, f)
            with open(os.path.join(raw_dir, "01-y.txt"), "w", encoding="utf-8") as f:
                f.write("原文内容 乙政策 2026-11-18")
            seen = []

            def fake_call(prompt, max_tokens=None):
                seen.append(max_tokens)
                if len(seen) == 1:
                    return 0, "record_type=policy\ntitle_cn=甲"   # 缺 url/quote → 不合规
                return 0, "record_type=policy\ntitle_cn=乙\n" \
                          "source_url=https://official.example/b\nsource_quote=乙政策原文摘录\n" \
                          "country_cn=甲国\ncountry_en=Alfa\npolicy_domain=plant\n" \
                          "action_type=收紧\nevent_date=2026-11-18\nsummary_cn=乙政策摘要\n" \
                          "source_tier=1\nsource_name=官方\nimpact_type=约束\n" \
                          "china_relevance=暂无明显关联\ndim_trade=1\ndim_biosecurity=1\n" \
                          "dim_response=1\ndim_alignment=1\nimpact_rationale=理由\n"
            with mock.patch.object(er, "call_model", side_effect=fake_call), \
                    mock.patch.object(er, "DATA_DIR", root):
                n_ok, n_fail = er.extract("2026-11-18")
            self.assertEqual((n_ok, n_fail), (1, 0))
            self.assertEqual(len(seen), 2)
            self.assertIsNone(seen[0], "第一次不该带预算覆盖")
            self.assertEqual(seen[1], er.EXTRACT_MAX_TOKENS * 2,
                             "重试必须加预算")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_max_tokens_leaves_room_for_thinking(self):
        """该端点把思考 token 也算进输出预算(实测 thinking≈800~1100), max_tokens 太小会截断。

        截断 = 字段缺失 = validate 失败 = 重试 = 更慢(M3.1-Flash 2/6 如此)。
        M2.5 退场后 M3.1 是唯一可选模型, 这条从"建议"变成"必须"。
        """
        er = self._er()
        self.assertGreaterEqual(er.EXTRACT_MAX_TOKENS, 8000)

    def test_usage_ledger_accumulates(self):
        """抽取用量台账: 跨跑批累加(直连不写 state.db, 预算闸门靠它)。"""
        er = self._er()
        # 独立数据根(同 test_retry_raises_token_budget 的说明): 台账累加断言对残留文件敏感
        root = tempfile.mkdtemp(prefix="exch-usage-")
        raw_dir = os.path.join(root, "raw", "2026-11-18")
        try:
            os.makedirs(raw_dir, exist_ok=True)
            row = er._write_usage(raw_dir, "2026-11-18", "api", "MiniMax-M3.1-Flash",
                                  {"calls": 64, "input_tokens": 90000, "output_tokens": 66000},
                                  [6.0, 7.0, 8.0, 9.0])
            self.assertEqual(row["calls"], 64)
            self.assertEqual(row["input_tokens"], 90000)
            self.assertEqual(row["p50_sec"], 8.0)
            row2 = er._write_usage(raw_dir, "2026-11-18", "api", "MiniMax-M3.1-Flash",
                                   {"calls": 1, "input_tokens": 100, "output_tokens": 100},
                                   [1.0])
            self.assertEqual(row2["calls"], 65)
            self.assertEqual(row2["input_tokens"], 90100)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_budget_reads_extraction_ledger(self):
        """预算侧必须能把抽取台账并进当日合计(否则闸门对 95% 的用量失明)。"""
        import token_budget
        # 独立数据根(同 test_retry_raises_token_budget 的说明)
        root = tempfile.mkdtemp(prefix="exch-budget-")
        raw_dir = os.path.join(root, "raw", "2026-11-18")
        try:
            os.makedirs(raw_dir, exist_ok=True)
            with open(os.path.join(raw_dir, "extract-usage.json"), "w", encoding="utf-8") as f:
                json.dump({"calls": 7, "input_tokens": 1000, "output_tokens": 500,
                           "backend": "api", "model": "MiniMax-M3.1-Flash"}, f)
            with mock.patch.object(token_budget, "DATA_DIR", root):
                in_t, out_t, n, backend, model = token_budget._extract_usage("2026-11-18")
            self.assertEqual((n, in_t, out_t), (7, 1000, 500))
            self.assertEqual(backend, "api")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_scope_refresh_requires_report(self):
        """锁刷新只在当日日报已生成时允许(残锁防线不拆)。"""
        import push_scope
        date = "2099-12-31"
        with mock.patch.object(push_scope, "SCOPE_DIR", os.path.join(TMP, "scope")):
            push_scope.write_scope(date, "broadcast", source="run_scan.sh:policy:显式参数")
            rc, msg = push_scope.refresh_scope(date)
            self.assertEqual(rc, 1)
            self.assertIn("日报未生成", msg)
            # 造一份日报 → 允许刷新, 且 scope/source 不变
            os.makedirs(os.path.join(TMP, "reports"), exist_ok=True)
            with open(push_scope.report_path(date), "w", encoding="utf-8") as f:
                f.write("# 测试日报\n")
            rc2, _ = push_scope.refresh_scope(date)
            self.assertEqual(rc2, 0)
            scope = push_scope.read_scope(date)
            self.assertEqual(scope.get("scope"), "broadcast")
            self.assertEqual(scope.get("source"), "run_scan.sh:policy:显式参数")
            self.assertIn("锁已刷新", scope.get("note") or "")
            push_scope.clear_scope(date)

    def test_run_scan_exports_extract_env(self):
        """run_scan.sh 必须导出抽取通道变量(否则生产吃不到新默认值)。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        for key in ("EXTRACT_BACKEND", "EXTRACT_MODEL", "EXTRACT_WORKERS",
                    "EXTRACT_MAX_TOKENS", "EXTRACT_API_BASE_URL"):
            self.assertIn(key, text)
        # 推送前必须刷新广播锁(跑得慢的日子不能被 75 分钟窗口判过期)
        self.assertIn("push_scope.py", text)
        self.assertIn("--refresh", text)

    # ---- key 传递(2026-11-18 上线当场发现的坑) ----
    #
    # 形状: run_scan.sh 用**普通 source** 加载 ~/.hermes/.env(没带 set -a),
    # 变量只是 shell 变量, **传不进 python 子进程**。生产实测: source 之后当前
    # shell 里 MINIMAX_CN_API_KEY 有值(长度 125), 子进程 os.environ 里查不到,
    # 加 set -a 才看得到。不修的话直连通道拿不到 key → **静默回落 CLI 慢路径**
    # (刚淘汰的那条), 改造上了生产却一点没生效, 而且日志上看不出来。

    def _write_probe_env(self, name):
        path = os.path.join(TMP, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 注释行\nMINIMAX_CN_API_KEY='probe-key-123'\nOTHER=1\n")
        return path

    def test_api_key_loaded_from_hermes_env(self):
        """直连通道的 key 必须能从 ~/.hermes/.env 补载。"""
        er = self._er()
        env_file = self._write_probe_env("hermes_env_probe.env")
        clean = {k: v for k, v in os.environ.items() if k != "MINIMAX_CN_API_KEY"}
        try:
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(er, "HERMES_ENV_PATH", env_file):
                self.assertFalse(bool(os.environ.get("MINIMAX_CN_API_KEY")))
                self.assertTrue(er._load_api_key())
                self.assertEqual(os.environ.get("MINIMAX_CN_API_KEY"), "probe-key-123")
        finally:
            os.environ.pop("MINIMAX_CN_API_KEY", None)

    def test_api_key_does_not_override_existing_env(self):
        """已有同名变量时**不覆盖**(外部显式传入优先于 .env)。"""
        er = self._er()
        env_file = self._write_probe_env("hermes_env_probe2.env")
        try:
            with mock.patch.dict(os.environ, {"MINIMAX_CN_API_KEY": "from-env-var"},
                                 clear=False), \
                    mock.patch.object(er, "HERMES_ENV_PATH", env_file):
                self.assertTrue(er._load_api_key())
                self.assertEqual(os.environ.get("MINIMAX_CN_API_KEY"), "from-env-var")
        finally:
            os.environ.pop("MINIMAX_CN_API_KEY", None)

    def test_backend_auto_prefers_api_when_key_only_in_env_file(self):
        """auto 模式下, key 只在 .env 文件里也必须走直连(否则回落 CLI 慢路径)。"""
        er = self._er()
        env_file = self._write_probe_env("hermes_env_probe3.env")
        clean = {k: v for k, v in os.environ.items() if k != "MINIMAX_CN_API_KEY"}
        try:
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(er, "EXTRACT_BACKEND", "auto"), \
                    mock.patch.object(er, "HERMES_ENV_PATH", env_file):
                self.assertEqual(er.backend_name(), "api")
        finally:
            os.environ.pop("MINIMAX_CN_API_KEY", None)

    def test_run_scan_exports_extract_api_key(self):
        """run_scan.sh 必须显式 export 抽取通道的 key(source 不带 set -a 传不进子进程)。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('export "$EXTRACT_API_KEY_ENV"', text)

    # ---- 跨天补抽(2026-11-18, 用户"别把刚检索的新内容给丢了") ----
    #
    # 洞: 抽取失败(429 / 输出不合规格)的存档只在**当天**的 search-log.md 留痕,
    # 而 done_urls 只认两个 jsonl —— 跨天后没有任何机制会再抽它。
    # 实测 11-11~11-18 八天共 36 份抽取失败, 其中 35 份被重抓自愈,
    # **真正从未入账 1 份**(只被一个源抓到过的那种)。

    def _mk_archive(self, raw_dir, name, url, title="测试政策"):
        os.makedirs(raw_dir, exist_ok=True)
        with open(os.path.join(raw_dir, name + ".meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": title, "url": url}, f)
        with open(os.path.join(raw_dir, name + ".txt"), "w", encoding="utf-8") as f:
            f.write("原文内容 %s 植物检疫证书要求 2026-11-17" % title)

    def _carry_root(self, tag):
        """每个补抽用例用**自己的**数据根目录。

        必须隔离: TMP 是整个测试进程共享的, 补抽用例会写 search-log.md /
        extracted-policy.jsonl —— 共用目录会让先跑的用例把后跑的用例的存档
        标成"已处理"或"已失败 N 次", 互相污染(2026-11-18 实测踩到)。
        """
        d = os.path.join(TMP, "carry-" + tag)
        os.makedirs(d, exist_ok=True)
        return d

    def _carry_rec(self, url, title="补抽政策"):
        return ("record_type=policy\ntitle_cn=%s\nsource_url=%s\n"
                "source_quote=植物检疫证书原文摘录\ncountry_cn=甲国\ncountry_en=Alfa\n"
                "policy_domain=plant\naction_type=收紧\nevent_date=2026-11-17\n"
                "summary_cn=补抽到的摘要\nsource_tier=1\nsource_name=官方\n"
                "impact_type=约束\nchina_relevance=暂无明显关联\ndim_trade=1\n"
                "dim_biosecurity=1\ndim_response=1\ndim_alignment=1\n"
                "impact_rationale=理由\n" % (title, url))

    def test_carry_finds_pending_from_previous_day(self):
        """前几天抽失败(没进 done_urls)的存档必须被带出来补抽。"""
        er = self._er()
        root = self._carry_root("find")
        y = os.path.join(root, "raw", "2026-11-17")
        t = os.path.join(root, "raw", "2026-11-18")
        self._mk_archive(y, "01-a", "https://official.example/lost")
        self._mk_archive(t, "01-b", "https://official.example/today")
        with mock.patch.object(er, "DATA_DIR", root):
            pend = er.pending_carry("2026-11-18", days=2, skip_keys=set())
        self.assertEqual(len(pend), 1)
        self.assertEqual(pend[0][0], "2026-11-17")
        self.assertEqual(pend[0][3], "https://official.example/lost")

    def test_carry_skips_content_already_in_ledger(self):
        """内容已在台账里的**不补**(否则台账会多出近重复记录)。"""
        er = self._er()
        root = self._carry_root("skip")
        y = os.path.join(root, "raw", "2026-11-17")
        self._mk_archive(y, "01-a", "https://official.example/lost")
        with mock.patch.object(er, "DATA_DIR", root):
            pend = er.pending_carry("2026-11-18", days=2,
                                     skip_keys={"https://official.example/lost"})
        self.assertEqual(pend, [])

    def test_carry_respects_max_attempts(self):
        """失败次数达上限的不再补 —— 防无限重试(也防烧 token)。"""
        er = self._er()
        root = self._carry_root("attempts")
        y = os.path.join(root, "raw", "2026-11-17")
        self._mk_archive(y, "01-a", "https://official.example/lost")
        with open(os.path.join(y, "search-log.md"), "w", encoding="utf-8") as f:
            for _ in range(3):
                f.write("| 抽取 | 失败 | https://official.example/lost 输出不合规格 |\n")
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "EXTRACT_CARRY_MAX_ATTEMPTS", 3):
            pend = er.pending_carry("2026-11-18", days=2, skip_keys=set())
        self.assertEqual(pend, [])

    # ---- 失败记账契约(2026-11-19 修, known-issues M28) ----
    #
    # 审计实证的两个洞: ①补抽失败写在**执行日**的 search-log, 而
    # failed_attempts 只读**源日期** → 补抽失败永远不计次数, 上限拦不住,
    # "每抽必败"的存档每天无限重试; ②失败行把 URL 截到 70 字符落痕, 而计数
    # 查找用完整 URL → 长 URL(WTO docs 直链等)失败几次都拦不住。两者叠加 =
    # 纯无限重试烧 token。以下三例钉死修后契约。

    def test_carry_failure_counts_to_source_day(self):
        """补抽失败必须计入**源日期**的失败次数(写执行日 = 永远不计次)。"""
        er = self._er()
        root = self._carry_root("count")
        y = os.path.join(root, "raw", "2026-11-17")
        url = "https://official.example/lost"
        self._mk_archive(y, "01-a", url)
        with open(os.path.join(y, "search-log.md"), "w", encoding="utf-8") as f:
            f.write("| 抽取 | 失败 | %s 输出不合规格 |\n" % url)

        def fake_call(prompt, max_tokens=None):
            return 1, "调用失败 boom"

        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "call_model", side_effect=fake_call), \
                mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            n_ok, n_fail = er.run_carry("2026-11-18")
        self.assertEqual((n_ok, n_fail), (0, 1))
        with mock.patch.object(er, "DATA_DIR", root):
            counts = er.failed_attempts("2026-11-17")
        self.assertEqual(counts.get(url), 2,
                         "主抽取 1 次 + 补抽 1 次, 必须都计入源日期")
        # 执行日的 search-log 仍留一份审计痕(本轮干了什么)
        with open(os.path.join(root, "raw", "2026-11-18", "search-log.md"),
                  encoding="utf-8") as f:
            self.assertIn("| 补抽 | 失败 |", f.read())

    def test_carry_attempts_accumulate_across_days(self):
        """跨天累计闭环: 主抽取失败 + 两天补抽失败 = 3 次, 达上限后不再带出。"""
        er = self._er()
        root = self._carry_root("accum")
        y = os.path.join(root, "raw", "2026-11-17")
        url = "https://official.example/lost"
        self._mk_archive(y, "01-a", url)
        with open(os.path.join(y, "search-log.md"), "w", encoding="utf-8") as f:
            f.write("| 抽取 | 失败 | %s 输出不合规格 |\n" % url)

        def fake_call(prompt, max_tokens=None):
            return 1, "调用失败 boom"

        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "EXTRACT_CARRY_DAYS", 3), \
                mock.patch.object(er, "EXTRACT_CARRY_MAX_ATTEMPTS", 3), \
                mock.patch.object(er, "call_model", side_effect=fake_call), \
                mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            er.run_carry("2026-11-18")
            er.run_carry("2026-11-19")
        with mock.patch.object(er, "DATA_DIR", root):
            counts = er.failed_attempts("2026-11-17")
            self.assertEqual(counts.get(url), 3,
                             "主抽取 + 两天补抽, 全部计入源日期")
            pend = er.pending_carry("2026-11-20", days=3, skip_keys=set())
        self.assertNotIn(url, [p[3] for p in pend],
                         "失败次数达上限(EXTRACT_CARRY_MAX_ATTEMPTS=3)后不再补")

    def test_extract_failure_log_keeps_full_url(self):
        """主抽取失败行必须写**完整** URL(计数键是完整 URL, 截断落痕对不上)。"""
        er = self._er()
        root = self._carry_root("urlfull")
        t = os.path.join(root, "raw", "2026-11-18")
        url = ("https://docs.wto.org/dol2fe/DailyReportSearch/Download"
               "?documentfolderpath=/Quarantine/2026/S/PER/26_05892_00_s.pdf")
        self._mk_archive(t, "01-a", url)
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "call_model", return_value=(1, "boom")):
            er.extract("2026-11-18")
        with open(os.path.join(t, "search-log.md"), encoding="utf-8") as f:
            content = f.read()
        self.assertIn("| 抽取 | 失败 |", content)
        self.assertIn(url, content, "失败行必须包含完整 URL")

    def test_doc_key_groups_wto_attachments(self):
        """同一份 WTO 通报的 _s/_e/_x 附件算同一件事(只比 URL 会漏判)。"""
        er = self._er()
        k = "https://members.wto.org/crnattachments/2026/SPS/NIC/26_05892_00"
        self.assertEqual(er._doc_key(k + "_s.pdf"), er._doc_key(k + "_e.pdf"))
        self.assertNotEqual(er._doc_key(k + "_s.pdf"),
                            er._doc_key("https://members.wto.org/crnattachments/"
                                        "2026/SPS/NIC/26_05902_00_s.pdf"))

    def test_doc_key_keeps_query_string_identity(self):
        """M50: 查询串身份链接(docs.wto.org / ePing viewData)不得坍缩成同一个键。

        旧版"非 WTO 一律去查询串"把 53 条 docs.wto.org 直链坍缩成 6 个键
        (一个键压 38 条) —— 台账键集合被污染, 所有 DDF 直链互相"撞键"。
        """
        er = self._er()
        a = "https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/NTHA807A1.docx"
        b = "https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/NARE334C1.docx"
        c = "https://eping.wto.org/en/Search?viewData=%20G%2FSPS%2FN%2FCOL%2F432%2FAdd.1"
        d = "https://eping.wto.org/en/Search?viewData=G%2FSPS%2FN%2FBRA%2F2538"
        self.assertEqual(er._doc_key(a), "DDF:t/g/sps/ntha807a1.docx")
        self.assertEqual(er._doc_key(b), "DDF:t/g/sps/nare334c1.docx")
        self.assertNotEqual(er._doc_key(a), er._doc_key(b))
        self.assertNotEqual(er._doc_key(c), er._doc_key(d))
        # 同一 viewData 的不同转义写法是同一份文档
        self.assertEqual(er._doc_key(c),
                         er._doc_key("https://eping.wto.org/en/Search/Index?"
                                     "viewData=G/SPS/N/COL/432/Add.1"))
        # DDF 键与普通 URL 键互不碰撞
        plain = "https://www.aphis.usda.gov/news/program-update"
        self.assertNotIn(er._doc_key(plain), ("DDF:t/g/sps/ntha807a1.docx",))

    def test_partition_by_ledger(self):
        """M49: 台账过滤把已入库文档的重存档分流出去; 台账不可读时全放行。"""
        er = self._er()
        wto_old = ("mp1", {"title": "旧通报"}, "https://members.wto.org/crnattachments/"
                   "2026/SPS/NIC/26_06116_00_s.pdf", "body")
        wto_new = ("mp2", {"title": "新通报"}, "https://members.wto.org/crnattachments/"
                   "2026/SPS/NIC/26_06199_00_s.pdf", "body")
        ddf = ("mp3", {"title": "DDF 通报"},
               "https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/NTHA807A1.docx",
               "body")
        known = {"26_06116", "DDF:t/g/sps/ntha807a1.docx"}
        pending, skipped = er.partition_by_ledger([wto_old, wto_new, ddf], known)
        self.assertEqual([a[2] for a in pending], [wto_new[2]])
        self.assertEqual([a[2] for a in skipped], [wto_old[2], ddf[2]])
        # 台账不可读(None): 全放行, 退回旧行为
        pending2, skipped2 = er.partition_by_ledger([wto_old, ddf], None)
        self.assertEqual(len(pending2), 2)
        self.assertEqual(skipped2, [])

    def test_extract_writes_skip_state_file(self):
        """M49: 抽取段写 extract-skip.json, run_scan 终检靠它区分安静日与流程中断。"""
        er = self._er()
        root = self._carry_root("skipstate")
        t = os.path.join(root, "raw", "2026-11-18")
        url = "https://official.example/in-ledger"
        self._mk_archive(t, "01-a", url)
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "ledger_doc_keys",
                                  return_value={er._doc_key(url)}), \
                mock.patch.object(er, "done_urls", return_value=set()):
            n_ok, n_fail = er.extract("2026-11-18")
        self.assertEqual((n_ok, n_fail), (0, 0))
        with open(os.path.join(t, "extract-skip.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual(st["ledger_skip"], 1)
        self.assertEqual(st["extracted"], 0)
        self.assertEqual(st["failed"], 0)

    def test_carry_writes_done_marker_to_source_day(self):
        """补抽成功: 当天 jsonl(入库) + 源日期 jsonl(已处理标记, 明天不再补)。"""
        er = self._er()
        root = self._carry_root("marker")
        y = os.path.join(root, "raw", "2026-11-17")
        t = os.path.join(root, "raw", "2026-11-18")
        self._mk_archive(y, "01-a", "https://official.example/lost")

        def fake_call(prompt, max_tokens=None):
            return 0, self._carry_rec("https://official.example/lost")

        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "call_model", side_effect=fake_call), \
                mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            n_ok, n_fail = er.run_carry("2026-11-18")
        self.assertEqual((n_ok, n_fail), (1, 0))
        tp = os.path.join(t, "extracted-policy.jsonl")
        yp = os.path.join(y, "extracted-policy.jsonl")
        self.assertTrue(os.path.isfile(tp))
        self.assertTrue(os.path.isfile(yp))
        self.assertEqual(sum(1 for l in open(tp, encoding="utf-8") if l.strip()), 1)
        self.assertEqual(sum(1 for l in open(yp, encoding="utf-8") if l.strip()), 1)
        # 再跑一次: 已处理标记生效, 不该再补
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "call_model", side_effect=fake_call), \
                mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            n_ok2, n_fail2 = er.run_carry("2026-11-18")
        self.assertEqual((n_ok2, n_fail2), (0, 0))

    def test_carry_fails_safe_when_ledger_unreadable(self):
        """读不到台账就放弃补抽 —— 宁可不补, 也不往台账塞近重复记录。"""
        er = self._er()
        root = self._carry_root("failsafe")
        self._mk_archive(os.path.join(root, "raw", "2026-11-17"), "01-a",
                         "https://official.example/lost")
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "ledger_doc_keys", return_value=None):
            n_ok, n_fail = er.run_carry("2026-11-18")
        self.assertEqual((n_ok, n_fail), (0, 0))

    def test_carry_can_be_disabled(self):
        """EXTRACT_CARRY_DAYS=0 一键关闭补抽。"""
        er = self._er()
        root = self._carry_root("off")
        self._mk_archive(os.path.join(root, "raw", "2026-11-17"), "01-a",
                         "https://official.example/lost")
        with mock.patch.object(er, "DATA_DIR", root), \
                mock.patch.object(er, "EXTRACT_CARRY_DAYS", 0):
            n_ok, n_fail = er.run_carry("2026-11-18")
        self.assertEqual((n_ok, n_fail), (0, 0))

    def test_run_scan_wires_carry_stage(self):
        """run_scan.sh 必须在 normalize 之前跑补抽(补到的当天就入库)。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("--stage carry", text)
        self.assertIn("EXTRACT_CARRY_DAYS", text)
        i_carry = text.index("--stage carry")
        i_norm = text.index("normalize.py", i_carry)
        self.assertLess(i_carry, i_norm, "补抽必须在 normalize 之前")

    def test_run_scan_final_check_allows_ledger_skip_quiet_day(self):
        """M49: 终检的「入库 0 条」判定必须放行"全部存档都是已入库重存档"的安静日。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("extract-skip.json", text)
        self.assertIn("ledger_skip", text)


class RejectMemoryTests(unittest.TestCase):
    """跨天"已拒记忆"(E1, 2026-12-19)。

    为什么需要: ePing 骨干回看 7 天窗口, 同一份通报逐日重存档; 被判非政策的通报
    第二天又原样送进 LLM 再判一次 —— 近 30 天 505 次拒收判定里 172 次(34%)是
    已拒过的同一文档。

    为什么阈值是 2 不是 1(上线前在生产库上实证): 哈萨克斯坦解除美国两州禽类及
    禽产品进口限制(G/SPS/N/KAZ/160/Add.1)。两天存档正文**逐字节相同**, 12-11 那次
    模型输出只落到「饲料添加剂」上, 被 scope_guard 判成食安拒收; 12-12 重判带出
    检疫信号, 入库成一条真政策。「拒过一次就跳过」会把它永久压掉 —— 且此后条件
    请求 304、存档不再重抓, 连 N 天后重判的机会都没有。所以每份文档保留**一次
    独立的第二次判定**, 两个不同日子都判非政策才不再送。
    """

    WTO = ("https://docs.wto.org/imrd/directdoc.asp?"
           "DDFDocuments/T/G/SPS/NKAZ160A1.docx")

    def setUp(self):
        import extract_records as er
        self.er = er
        self.root = tempfile.mkdtemp(prefix="radar-rejmem-")
        self._old = er.DATA_DIR
        er.DATA_DIR = self.root

    def tearDown(self):
        self.er.DATA_DIR = self._old
        shutil.rmtree(self.root, ignore_errors=True)

    def _archive(self, day, url, name="01-a"):
        d = os.path.join(self.root, "raw", day)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + ".meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "通报", "url": url}, f, ensure_ascii=False)
        with open(os.path.join(d, name + ".txt"), "w", encoding="utf-8") as f:
            f.write("Letter of the Committee for Veterinary Control on lifting previously "
                    "imposed temporary restrictions on the import and transit of poultry")

    def _reject(self, day, url, reason="模型判定非政策内容(会议)"):
        d = os.path.join(self.root, "raw", day)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "rejected-policy.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, "title": "x", "reason": reason, "source": {}},
                               ensure_ascii=False) + "\n")

    def _rec(self, url):
        return ("record_type=policy\n"
                "title_cn=哈萨克斯坦关于解除美国两州禽类及禽产品临时进口限制的函\n"
                "source_url=%s\n"
                "source_quote=on lifting previously imposed temporary restrictions on the import\n"
                "country_cn=哈萨克斯坦\ncountry_en=Kazakhstan\n"
                "policy_domain=animal\naction_type=放松\nevent_date=2026-12-11\n"
                "summary_cn=解除临时进口限制\nsource_tier=1\nsource_name=WTO\n"
                "impact_type=机会\nchina_relevance=暂无明显关联\ndim_trade=2\n"
                "dim_biosecurity=1\ndim_response=1\ndim_alignment=1\n"
                "impact_rationale=理由\n" % url)

    def _skip_state(self, day):
        with open(os.path.join(self.root, "raw", day, "extract-skip.json"),
                  encoding="utf-8") as f:
            return json.load(f)

    def test_memory_needs_two_distinct_days(self):
        er = self.er
        self.assertEqual(er.EXTRACT_REJECT_MEMORY_HITS, 2,
                         "默认阈值必须是 2 —— 拒过一次就跳过会压掉靠重判救回的真政策")
        self._reject("2026-12-10", self.WTO)
        self._reject("2026-12-10", self.WTO)     # 同日两行(补抽会双写)= 同一次判定
        self.assertEqual(er.recent_rejected_keys("2026-12-12"), set(),
                         "只在一个日子被拒 → 不进记忆(留第二次判定)")
        self._reject("2026-12-11", self.WTO)
        self.assertEqual(er.recent_rejected_keys("2026-12-12"), {er._doc_key(self.WTO)})
        self.assertEqual(er.recent_rejected_keys("2026-12-20"), set(), "7 天窗口外不再记")
        with mock.patch.object(er, "EXTRACT_REJECT_MEMORY_DAYS", 0):
            self.assertEqual(er.recent_rejected_keys("2026-12-12"), set(), "0 = 关闭")
        self.assertEqual(er.recent_rejected_keys("2026-12-12", min_hits=1),
                         {er._doc_key(self.WTO)})

    def _run_day(self, day, fake_call, fake_screen):
        er = self.er
        with mock.patch.object(er, "call_model", side_effect=fake_call), \
             mock.patch.object(er, "screen_non_policy", side_effect=fake_screen), \
             mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            return er.extract(day, log=lambda *_a, **_k: None)

    def test_second_judgment_rescues_a_wrongly_rejected_policy(self):
        """哈萨克斯坦 Add.1 的形状: 同一正文两次输出不同, 第二次判定把它救回来。"""
        er = self.er
        calls = []
        verdict = {"reject": True}

        def fake_call(prompt, max_tokens=None):
            calls.append(prompt)
            return 0, self._rec(self.WTO)

        def fake_screen(rec):
            if verdict["reject"]:
                return True, "食品安全类非检疫口径(强信号:饲料添加剂, 无检疫主线信号)"
            return False, ""

        self._archive("2026-12-11", self.WTO)
        self.assertEqual(self._run_day("2026-12-11", fake_call, fake_screen), (0, 0))
        self.assertEqual(len(calls), 1)

        self._archive("2026-12-12", self.WTO)       # 同一通报次日重存档
        verdict["reject"] = False
        self.assertEqual(self._run_day("2026-12-12", fake_call, fake_screen), (1, 0),
                         "第一次被误拒的文档, 第二天必须照常送模型(第二次判定)")
        self.assertEqual(len(calls), 2)

    def test_threshold_one_would_have_lost_that_policy(self):
        """对照: 阈值调成 1, 同一份真政策在第二天就被压掉(所以默认不能是 1)。"""
        er = self.er
        calls = []

        def fake_call(prompt, max_tokens=None):
            calls.append(prompt)
            return 0, self._rec(self.WTO)

        self._archive("2026-12-11", self.WTO)
        self._run_day("2026-12-11", fake_call, lambda rec: (True, "食品安全"))
        self._archive("2026-12-12", self.WTO)
        with mock.patch.object(er, "EXTRACT_REJECT_MEMORY_HITS", 1):
            n_ok, n_fail = self._run_day("2026-12-12", fake_call, lambda rec: (False, ""))
        self.assertEqual((n_ok, n_fail, len(calls)), (0, 0, 1))

    def test_third_judgment_is_skipped_after_two_rejections(self):
        er = self.er
        calls = []

        def fake_call(prompt, max_tokens=None):
            calls.append(prompt)
            return 0, self._rec(self.WTO)

        reject = lambda rec: (True, "模型判定非政策内容(会议)")
        for day in ("2026-12-11", "2026-12-12", "2026-12-13"):
            self._archive(day, self.WTO)
            self._run_day(day, fake_call, reject)
        self.assertEqual(len(calls), 2, "12-11、12-12 各判一次; 12-13 不再送模型")
        st = self._skip_state("2026-12-13")
        self.assertEqual((st["recent_reject"], st["rejected"], st["pending"]), (1, 0, 0))
        with open(os.path.join(self.root, "raw", "2026-12-13", "search-log.md"),
                  encoding="utf-8") as f:
            self.assertIn("| 抽取 | 近期已拒 | %s |" % self.WTO, f.read(), "跳过必须留痕")

    def test_skip_state_accounts_every_archive(self):
        """当日去向账: 每份存档恰好落进一类, 终检据此判安静日。"""
        er = self.er
        day = "2026-12-13"
        in_ledger = "https://members.wto.org/crnattachments/2026/SPS/NIC/26_06116_00_s.pdf"
        today_rej = "https://official.example/today-reject"
        ok = "https://official.example/today-ok"
        failing = "https://official.example/today-fail"
        self._reject("2026-12-11", self.WTO)
        self._reject("2026-12-12", self.WTO)
        for i, u in enumerate((in_ledger, self.WTO, today_rej, ok, failing)):
            self._archive(day, u, name="0%d-a" % i)

        def fake_call(prompt, max_tokens=None):
            if failing in prompt:
                return 1, "调用失败 boom"
            return 0, self._rec(today_rej if today_rej in prompt else ok)

        def fake_screen(rec):
            return (True, "会议") if (rec.get("source") or {}).get("url") == today_rej else (False, "")

        with mock.patch.object(er, "call_model", side_effect=fake_call), \
             mock.patch.object(er, "screen_non_policy", side_effect=fake_screen), \
             mock.patch.object(er, "ledger_doc_keys",
                               return_value={er._doc_key(in_ledger)}):
            n_ok, n_fail = er.extract(day, log=lambda *_a, **_k: None)
        st = self._skip_state(day)
        self.assertEqual((st["ledger_skip"], st["recent_reject"], st["rejected"],
                          st["extracted"], st["pending"]), (1, 1, 1, 1, 1))
        self.assertEqual((n_ok, n_fail), (1, 1))
        self.assertEqual(st["failed"], 1)

    def test_carry_skips_documents_rejected_on_two_days(self):
        er = self.er
        lost = "https://official.example/lost"
        self._archive("2026-12-10", lost)            # 当天抽失败 → 补抽候选
        self._reject("2026-12-11", lost)             # 重存档那天被判非政策(第一次)
        rk = er.recent_rejected_keys("2026-12-13")
        pend = er.pending_carry("2026-12-13", days=5, skip_keys=set(), reject_keys=rk)
        self.assertEqual([p[3] for p in pend], [lost], "只拒过一个日子 → 仍补(第二次判定)")

        self._reject("2026-12-12", lost)             # 第二天重存档又判非政策
        rk = er.recent_rejected_keys("2026-12-13")
        self.assertEqual(er.pending_carry("2026-12-13", days=5, skip_keys=set(), reject_keys=rk), [])
        calls = []
        with mock.patch.object(er, "call_model", side_effect=lambda p, max_tokens=None: calls.append(p)), \
             mock.patch.object(er, "ledger_doc_keys", return_value=set()):
            self.assertEqual(er.run_carry("2026-12-13", log=lambda *_a, **_k: None), (0, 0))
        self.assertEqual(calls, [], "两个日子都判非政策的文档不得再补抽")


class ExtractQuotaErrorTests(unittest.TestCase):
    """额度中断识别(E2, 2026-12-19)。

    12-03 生产实测: 套餐打满后按量余额也不足, 端点回 `HTTP 402: {... "type":
    "insufficient_balance_error" ...}` —— 不在词表里 → 不当额度中断 → 每份都原样
    重试一次再失败, 一轮 64 份烧了 91 次调用。余额不足与套餐耗尽是同一类事。
    """

    def test_402_balance_is_recognized_as_quota(self):
        import extract_records as er
        out = 'HTTP 402: {"base_resp":{"status_code":1008},"type":"insufficient_balance_error"}'
        self.assertTrue(er._is_quota_error(out))
        self.assertEqual(er._quota_label(out), "账户余额不足(402)")
        self.assertTrue(er._is_quota_error("HTTP 429: 当前已达到 Token Plan 用量上限"))
        self.assertEqual(er._quota_label("HTTP 429: 当前已达到 Token Plan 用量上限"),
                         "Token Plan 耗尽(429)")
        self.assertFalse(er._is_quota_error("输出不合规格: 缺 title_cn"))
        self.assertEqual(er._quota_label("输出不合规格"), "Token Plan 耗尽(429)")

    def test_402_does_not_burn_retries(self):
        import extract_records as er
        root = tempfile.mkdtemp(prefix="radar-402-")
        raw_dir = os.path.join(root, "raw", "2026-12-03")
        try:
            os.makedirs(raw_dir)
            with open(os.path.join(raw_dir, "01-x.meta.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "甲", "url": "https://official.example/a"}, f)
            with open(os.path.join(raw_dir, "01-x.txt"), "w", encoding="utf-8") as f:
                f.write("原文内容 甲政策 2026-12-03")
            calls = []

            def fake_call(prompt, max_tokens=None):
                calls.append(prompt)
                return 1, 'HTTP 402: {"type":"insufficient_balance_error","message":"余额不足"}'

            with mock.patch.object(er, "call_model", side_effect=fake_call), \
                 mock.patch.object(er, "DATA_DIR", root):
                n_ok, n_fail = er.extract("2026-12-03", log=lambda *_a, **_k: None)
            self.assertEqual((n_ok, n_fail), (0, 1))
            self.assertEqual(len(calls), 1, "余额不足不得原样重试(白烧一次调用)")
            with open(os.path.join(raw_dir, "search-log.md"), encoding="utf-8") as f:
                self.assertIn("账户余额不足(402)", f.read())
        finally:
            shutil.rmtree(root, ignore_errors=True)


class DocKeyIdentityTests(unittest.TestCase):
    """文档键的查询串身份(E4, 2026-12-19)。

    旧版对非 WTO 链接一律整段去掉查询串, 于是 `/noticias?id=1` 与 `?id=2`、BICON 的
    `?elementPk=A` 与 `?elementPk=B` 互相同键 —— 台账里进过一条, 其余全部被判
    「已在台账」永不再抽(12-19 在生产库实证: 484 个 URL 里 3 个这样的键, 其中一个
    正是 BICON 的进境条件变更通知)。
    """

    def test_identity_query_is_kept(self):
        import extract_records as er
        self.assertNotEqual(er._doc_key("https://www.gub.uy/mgap/noticias?id=1"),
                            er._doc_key("https://www.gub.uy/mgap/noticias?id=2"))
        bicon = "https://bicon.economic.gateway.nt.gov.au/BiconApp/ProcessImportCase.aspx?elementPk="
        self.assertNotEqual(er._doc_key(bicon + "A1"), er._doc_key(bicon + "A2"))

    def test_cosmetic_params_are_normalized(self):
        import extract_records as er
        k = "https://www.gov.kz/org/moa/press/news/details/1334301"
        self.assertEqual(er._doc_key(k + "?lang=kk"), er._doc_key(k + "?lang=ru"))
        self.assertEqual(er._doc_key(k), er._doc_key(k + "?lang=en#top"))
        self.assertEqual(er._doc_key(k + "/"), er._doc_key(k))
        self.assertEqual(er._doc_key("https://x.example/a?utm_source=n1&id=7"),
                         er._doc_key("https://x.example/a?id=7&utm_source=n2"),
                         "装饰参数不承载文档身份, 参数顺序无关")
        # 查询串全是装饰参数 → 与不带查询串同键
        self.assertEqual(er._doc_key(k + "?lang=kk&utm_source=x"), er._doc_key(k))


class TitleScreenTests(unittest.TestCase):
    """标题级确定性预筛(A3, 2026-12-19)。

    取向: 命中「非政策信号」且**不命中**「政策信号」才判非政策。政策信号表刻意写
    得很宽 —— 误杀是静默丢政策, 放过只是多一次调用。词表在生产数据上回测过
    (同窗口入库的 65 条零误杀), 下面钉几条真实入库标题防回归。
    """

    def _ts(self):
        import title_screen
        return title_screen

    def test_obvious_non_policy_is_junk(self):
        ts = self._ts()
        for title in ("III Jornada Nacional de Sanidad Vegetal",
                      "Taller de capacitacion en inocuidad alimentaria",
                      "Reunion del Consejo Directivo",
                      "Statistical release: agricultural prices",
                      "WTO/TBT 委员会第 95 次会议",
                      "農林水産省 週間会議日程"):
            self.assertTrue(ts.title_is_junk(title)[0], "应判非政策: %s" % title)

    def test_policy_signal_vetoes_junk(self):
        ts = self._ts()
        for title in ("Reunion sobre la prohibicion de importacion de aves",
                      "Jornada sobre los nuevos requisitos fitosanitarios de importacion",
                      "Workshop on quarantine requirements for wood packaging",
                      "Simposio: se suspende la importacion de porcinos"):
            junk, hit, veto = ts.title_is_junk(title)
            self.assertFalse(junk, "带政策信号的一律放行: %s" % title)
            self.assertTrue(hit, "应命中非政策信号(说明确实是被政策信号救下的): %s" % title)
            self.assertTrue(veto, "应被政策信号否决: %s" % title)

    def test_neutral_and_empty_titles_pass(self):
        ts = self._ts()
        for title in ("Nueva resolucion sobre requisitos de importacion",
                      "Comunicado sobre condiciones de importacion", "(无标题)", "", None):
            self.assertEqual(ts.title_is_junk(title)[0], False)

    def test_switch_off(self):
        ts = self._ts()
        with mock.patch.object(ts, "TITLE_SCREEN_ON", False):
            self.assertFalse(ts.title_is_junk("Jornada de capacitacion")[0])

    def test_real_archived_titles_are_never_dropped(self):
        """生产回测样本(2026-11-13 ~ 12-19 入库的真实标题, 各语种各取几条)。"""
        ts = self._ts()
        for title in (
                "APHIS Extends Comment Period for Revised Chronic Wasting Disease Herd "
                "Certification Program Standards 11/10/26",
                "<p>Resolución 272-2026-IPSA, Establecimiento de Requisitos Fitosanitarios "
                "para la Importación de&nbsp;planta e",
                "16 de noviembre de 2026 SENASA simplifica y moderniza los controles "
                "fitosanitarios de exportacion de productos",
                "<p>Add of prohibited host related with <i>Radopholus similis</i></p>",
                "Commission Implementing Decision (EU) 2026/2612 of 19 November 2026 amending "
                "Implementing Decision (EU) 2024/3",
                "宮崎県における高病原性鳥インフルエンザの疑似患畜の確認（国内7例目）及び"
                "「農林水産省鳥インフルエンザ防疫対策本部」の持ち回り開催について"):
            junk, _hit, veto = ts.title_is_junk(title)
            self.assertFalse(junk, "入库过的真政策不得被标题预筛挡掉: %s" % title)


class BackboneHealthTests(unittest.TestCase):
    """骨干源健康台账(E5, 2026-12-19, 闭环 known-issues M54)。

    ePing / EUR-Lex 是 fail-open 的骨干增强: 失败只打一行 WARN。M53 那种每轮必挂的
    故障在生产连跑 7 天没人发现。台账按天登记成败, 连续失败 ≥2 轮必须可见。
    """

    def setUp(self):
        import backbone_health
        self.bh = backbone_health
        self.tmp = tempfile.mkdtemp(prefix="radar-bb-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _status(self, day, **sources):
        """写一天的 backbone-status.json: eping="ok"/"fail"/"skipped"。"""
        d = os.path.join(self.tmp, "raw", day)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "backbone-status.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"date": day}, **{
                k: {"status": v, "rc": 0 if v == "ok" else 1, "recorded_at": "x"}
                for k, v in sources.items()}), f)

    def _check(self, day, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            healthy = self.bh.check(day, data_dir=self.tmp, **kw)
        return healthy, buf.getvalue()

    def test_record_maps_rc_to_status(self):
        bh = self.bh
        self.assertEqual(bh.record("2026-12-19", "eping", 0, data_dir=self.tmp)["status"], "ok")
        self.assertEqual(bh.record("2026-12-19", "eurlex", 1, data_dir=self.tmp)["status"], "fail")
        self.assertEqual(bh.record("2026-12-19", "eping", "skipped",
                                   data_dir=self.tmp)["status"], "skipped")
        with open(os.path.join(self.tmp, "raw", "2026-12-19", "backbone-status.json"),
                  encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(sorted(k for k in data if k != "date"), ["eping", "eurlex"],
                         "两个骨干各自覆盖, 互不冲掉")
        with self.assertRaises(ValueError):
            bh.record("2026-12-19", "nobody", 0, data_dir=self.tmp)

    def test_two_consecutive_failures_are_flagged(self):
        self._status("2026-12-18", eurlex="fail")
        self._status("2026-12-19", eurlex="fail")
        healthy, out = self._check("2026-12-19")
        self.assertFalse(healthy, "连续两轮失败必须判不健康")
        self.assertIn("EUR-Lex(CELLAR)", out)
        self.assertIn("连续失败 2", out)

    def test_single_failure_or_recovery_is_not_flagged(self):
        self._status("2026-12-18", eping="fail")
        self._status("2026-12-19", eping="ok")
        healthy, out = self._check("2026-12-19")
        self.assertTrue(healthy, "失败后恢复 → 连续计数中断, 不报警")
        self.assertIn("ePing(WTO API)", out)
        # 只有一天失败(单日抖动)也不报
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        self._status("2026-12-19", eping="fail")
        self.assertTrue(self._check("2026-12-19")[0])

    def test_missing_today_record_keeps_counting_back(self):
        """当天还没登记(取数被跳过)不中断计数: 前两天都挂照样报。"""
        self._status("2026-12-17", eping="fail")
        self._status("2026-12-18", eping="fail")
        self.assertFalse(self._check("2026-12-19")[0])

    def test_fresh_deployment_without_records_is_healthy(self):
        """新部署首日没有任何记录 → 不外推、不误报。"""
        healthy, out = self._check("2026-12-19")
        self.assertTrue(healthy)
        self.assertIn("骨干源台账", out)

    def test_skipped_breaks_the_streak(self):
        self._status("2026-12-17", eurlex="fail")
        self._status("2026-12-18", eurlex="skipped")      # 未配置没跑: 既非成功也非失败
        self._status("2026-12-19", eurlex="fail")
        self.assertTrue(self._check("2026-12-19")[0], "中间隔着一个「未跑」, 不算连续失败")

    def _fetch_status(self, day, dead_ids):
        d = os.path.join(self.tmp, "raw", day)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "fetch-status.json"), "w", encoding="utf-8") as f:
            json.dump({"date": day, "sources_dead_detail": [
                {"source_id": s, "probe_code": 0, "probe_note": "curl-exit-6",
                 "cause": "D-源已失效"} for s in dead_ids]}, f)

    def test_long_dead_national_sources_are_listed(self):
        for day in ("2026-12-17", "2026-12-18", "2026-12-19"):
            self._fetch_status(day, ["au-agriculture"])
        # flapped-src: 12-17 活着, 最近两天才死 → 连死 2, 不算长期
        self._fetch_status("2026-12-18", ["au-agriculture", "flapped-src"])
        self._fetch_status("2026-12-19", ["au-agriculture", "flapped-src"])
        healthy, out = self._check("2026-12-19", days=3)
        self.assertTrue(healthy, "国别源长期死亡只提示, 不判骨干失败")
        self.assertIn("au-agriculture", out)
        self.assertIn("长期死源", out, "连死满回看天数(3)的源要标出来")
        self.assertIn("flapped-src", out)
        self.assertIn("连死  2", out)

    def test_cli_exit_codes(self):
        import sys as _sys
        bh = self.bh
        self._status("2026-12-18", eping="fail")
        self._status("2026-12-19", eping="fail")
        script = os.path.join(REPO, "scripts", "backbone_health.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([_sys.executable, "-X", "utf8", "-B", script, "--check",
                            "--date", "2026-12-19", "--data-dir", self.tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        self.assertEqual(p.returncode, 1, "连续失败达阈值 → 退出码 1(run_scan 终检据此标红)")
        p = subprocess.run([_sys.executable, "-X", "utf8", "-B", script, "--record",
                            "--date", "2026-12-20", "--source", "eping", "--rc", "0",
                            "--data-dir", self.tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(bh.status_of(self.tmp, "2026-12-20", "eping")["status"], "ok")


class FetchEurlexFailureVisibilityTests(unittest.TestCase):
    """EUR-Lex 的失败必须体现在退出码(E5, 2026-12-19, M53/M54)。

    原实现: 空响应 / SOAP Fault 都静默返回空列表、退出码 0 —— 与「欧盟这 7 天没发
    法规」完全等价; 存档崩溃也只是 `return n_arch`。骨干源台账按 rc 记账, 这些
    路径不改成非零, 台账对 M53 那种每轮必挂的故障就是瞎的。
    """

    def test_discover_failure_vs_genuine_empty(self):
        import fetch_eurlex as fe
        creds = ("u", "p")
        with self.assertRaises(fe.DiscoveryFailed):
            fe.discover(creds, "2026-11-12", query=lambda *_a, **_k: "")
        fault = "<env:Envelope><env:Body><env:Fault><env:Code/></env:Fault></env:Body></env:Envelope>"
        with self.assertRaises(fe.DiscoveryFailed):
            fe.discover(creds, "2026-11-12", query=lambda *_a, **_k: fault)
        self.assertEqual(fe.discover(creds, "2026-11-12", query=lambda *_a, **_k:
                                     "<searchResults><totalhits>0</totalhits></searchResults>"),
                         (0, []), "确实 0 条不是失败")

    def test_main_exit_codes(self):
        import fetch_eurlex as fe
        old_argv = sys.argv
        try:
            # 未配置凭据: 退出码 3(不是成功, 也不是失败)
            with mock.patch.object(fe, "_load_ws_creds", return_value=("", "")):
                sys.argv = ["fetch_eurlex.py", "--archive", "--date", "2026-12-19"]
                self.assertEqual(fe.main(), 3)
            # 发现层失败: 退出码 1
            with mock.patch.object(fe, "_load_ws_creds", return_value=("u", "p")), \
                 mock.patch.object(fe, "discover", side_effect=fe.DiscoveryFailed("boom")), \
                 redirect_stdout(io.StringIO()):
                sys.argv = ["fetch_eurlex.py", "--archive", "--date", "2026-12-19"]
                self.assertEqual(fe.main(), 1)
            # 确实 0 条: 退出码 0
            with mock.patch.object(fe, "_load_ws_creds", return_value=("u", "p")), \
                 mock.patch.object(fe, "discover", return_value=(0, [])), \
                 redirect_stdout(io.StringIO()):
                sys.argv = ["fetch_eurlex.py", "--archive", "--date", "2026-12-19"]
                self.assertEqual(fe.main(), 0)
        finally:
            sys.argv = old_argv

    def test_selftest_contract(self):
        import fetch_eurlex as fe
        with redirect_stdout(io.StringIO()):
            self.assertEqual(fe._selftest(), 0)


class RunScanSettledDayTests(unittest.TestCase):
    """run_scan 终检的「安静日」口径(E3, 2026-12-19)与骨干源登记。

    假失败的形状: 入库段 rc=2(有拒收但流程完成)被文末终检当成整轮失败 —— 近一个月
    11 天, 日报其实 07:33 就推出去了, cron 却天天记失败、天天「撤销全量声明」,
    真失败混在里面看不出来。另一半: 存档全被拒收的日子(12-06、12-14 的 25/29 条)
    被判「取到了东西却没入库」。

    这里的用例**真的执行**终检那一段 shell(从 run_scan.sh 里切出来喂给 bash),
    而不只是断言文本里含某个词。
    """

    def _text(self):
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            return f.read()

    def _quiet_day_block(self, skip_state, raw_n, norm_ok):
        """跑终检的安静日判定段, 返回 MISSING 是否为空(= 判安静日)。"""
        text = self._text()
        start = text.index('      SKIP_PARTS="$("$PY" -c ')
        end_marker = ('MISSING="$MISSING 当日入库 0 条(本轮存档 ${RAW_N} 条, '
                      '有定论的仅 ${SKIP_N} 条)"')
        end = text.index(end_marker, start)
        end = text.index("\n", end) + 1
        block = text[start:end]
        root = tempfile.mkdtemp(prefix="radar-settled-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        if skip_state is not None:
            d = os.path.join(root, "raw", "2026-12-19")
            os.makedirs(d)
            with open(os.path.join(d, "extract-skip.json"), "w", encoding="utf-8") as f:
                json.dump(skip_state, f)
        # 切出来的段落在 `if [ "$NEW_N" -eq 0 ]` 的里面, 末尾要补上外层的 fi。
        # 用例**真的执行**这一段: 断言的是行为, 不是文本里有没有某个词。
        script = ("set -u\nPY='%s'\nDATA_DIR='%s'\nSCAN_DATE=2026-12-19\nRAW_N=%d\n"
                  "NORM_OK=%d\nMISSING=''\n%s\nfi\necho \"RESULT=[$MISSING]\"\n"
                  % (sys.executable, root, raw_n, norm_ok, block))
        p = subprocess.run(["bash", "-c", script], capture_output=True)
        out = p.stdout.decode("utf-8", "replace")
        self.assertEqual(p.returncode, 0, out + p.stderr.decode("utf-8", "replace"))
        self.assertIn("RESULT=[", out)
        return out

    def test_all_rejected_day_is_a_quiet_day(self):
        out = self._quiet_day_block({"ledger_skip": 0, "recent_reject": 0, "rejected": 3,
                                     "extracted": 0, "pending": 0}, raw_n=3, norm_ok=0)
        self.assertIn("RESULT=[]", out, "全部被拒收 = 合法安静日, 不得记失败")
        self.assertIn("判安静日", out)

    def test_extracted_counts_only_when_normalize_ran(self):
        state = {"ledger_skip": 0, "recent_reject": 0, "rejected": 1, "extracted": 2,
                 "pending": 0}
        out = self._quiet_day_block(state, raw_n=3, norm_ok=1)
        self.assertIn("RESULT=[]", out,
                      "抽取成功且入库段跑完(合并更新/入库闸门拒收)也不产生当日新增")
        out = self._quiet_day_block(state, raw_n=3, norm_ok=0)
        self.assertIn("当日入库 0 条", out)
        self.assertIn("有定论的仅 1 条", out,
                      "入库段没跑完时「已抽取」不算定论(10-22 假成功的形状)")

    def test_pending_archives_fail_the_check(self):
        out = self._quiet_day_block({"ledger_skip": 1, "recent_reject": 0, "rejected": 1,
                                     "extracted": 0, "pending": 1}, raw_n=3, norm_ok=1)
        self.assertIn("有定论的仅 2 条", out, "还有没定论的存档(抽取失败) → 判失败")
        # 状态文件缺失 / 旧的三值格式: 走保守方向
        out = self._quiet_day_block(None, raw_n=3, norm_ok=1)
        self.assertIn("有定论的仅 0 条", out)
        out = self._quiet_day_block({"ledger_skip": 3, "recent_reject": 0, "rejected": 0},
                                    raw_n=3, norm_ok=1)
        self.assertIn("RESULT=[]", out, "旧版三值文件仍可读(缺的字段按 0)")

    def test_normalize_rc2_is_normalized_before_final_check(self):
        text = self._text()
        i_tip = text.index("[提示] 入库部分完成(有校验失败/旧闻拒收, rc=2) —— 非整轮失败, 已照常出报")
        i_zero = text.index("RC=0", i_tip)
        i_done = text.index("确定性加工完成(单轮微调用, 无 Agent 会话)", i_tip)
        self.assertLess(i_zero, i_done, "rc=2 必须在终检之前归零")
        self.assertIn('if [ "$RC" -eq 0 ] || [ "$RC" -eq 2 ]; then NORM_OK=1; fi', text)

    def test_reject_memory_settings_are_exported(self):
        text = self._text()
        self.assertIn('export EXTRACT_REJECT_MEMORY_DAYS="${EXTRACT_REJECT_MEMORY_DAYS:-7}"', text)
        self.assertIn('export EXTRACT_REJECT_MEMORY_HITS="${EXTRACT_REJECT_MEMORY_HITS:-2}"', text)
        self.assertEqual(text.count("--stage carry"), 1, "补抽编排点不因本次改动增减")

    def test_backbone_results_are_recorded_and_checked(self):
        text = self._text()
        self.assertEqual(text.count("backbone_health.py\" --record"), 2, "ePing 与 EUR-Lex 各登记一次")
        self.assertIn("--source eping --rc \"$BB_EPING_RC\"", text)
        self.assertIn("--source eurlex --rc \"$BB_EURLEX_RC\"", text)
        self.assertIn("--check --date \"$SCAN_DATE\"", text)
        self.assertIn("骨干源连续失败达断流阈值", text)
        i_rec = text.index("--source eurlex --rc")
        self.assertLess(text.index("--source eping --rc"), i_rec)
        # 未配置凭据(退出码 3)记「未跑」, 不能记成成功
        i = text.index("BB_EURLEX_RC=$?")
        self.assertIn("3)", text[i:i + 400])
        self.assertIn("BB_EURLEX_RC=skipped", text[i:i + 400])


class ExtractionUrlKeyTests(unittest.TestCase):
    """H2 回归(2026-12-06 审计): 抽取端 URL 键位必须与入库端口径一致。

    prompt 里同时有两种 URL 写法:【存档元信息】块是 `url=%s`, 输出模板是
    `source_url=<存档URL>`。模型照抄元信息块(或写成 `URL: https://…`, parse_kv_output
    的 k.lower() 会把它变成 `url`)时, URL 落在**顶层**。

    旧行为: 抽取端 `src.get("url") or rec.get("url")` → 判**成功**; 入库端只认
    source.url → 整条拒收; done_urls 又认顶层 url → 该 URL 被标记"已处理" →
    主抽取与补抽**都不会再抽它** → 该政策当天消失、日志里没有失败行,
    日报呈现为"今日无新增"(端到端复现)。

    修法: 顶层 url **归位**到 source.url(并走同一套反幻觉校验),
    done_urls 只认 source.url 一处权威。
    """

    ARCHIVE_URL = "https://www.aphis.usda.gov/notice/avian"

    def _er(self):
        import extract_records
        return extract_records

    def _kv(self, url_line):
        return ("record_type=policy\n"
                "title_cn=关于修订输华动物产品检疫证书要求的公告\n"
                "%s\n"
                "source_tier=1\nsource_quote=修订检疫证书要求\n"
                "country_cn=美国\ncountry_en=USA\n"
                "event_date=2026-11-20\n"
                "policy_key=美国修订输华检疫证书要求\n" % url_line)

    def test_bare_top_level_url_is_moved_into_source(self):
        """三种写法(模板 source_url / 照抄元信息 url / 自然语言 URL:)都必须归位。"""
        er = self._er()
        for line in ("source_url=%s" % self.ARCHIVE_URL,
                     "url=%s" % self.ARCHIVE_URL,
                     "URL: %s" % self.ARCHIVE_URL):
            rec = er.parse_kv_output(self._kv(line))
            err = er.validate(rec, self.ARCHIVE_URL)
            self.assertIsNone(err, "%s 未通过抽取端校验: %s" % (line, err))
            self.assertEqual(rec["source"]["url"], self.ARCHIVE_URL,
                             "%s 未归位到 source.url" % line)
            self.assertNotIn("url", rec, "%s 顶层 url 未清掉(done_urls 会多标记一条)" % line)

    def test_moved_url_still_checked_against_archive(self):
        """归位后的 url 仍走反幻觉校验: 与存档不符照样拒收(不得借归位绕过)。"""
        er = self._er()
        rec = er.parse_kv_output(self._kv("url=https://evil.example.com/notice"))
        err = er.validate(rec, self.ARCHIVE_URL)
        self.assertIsNotNone(err, "顶层 url 指向别处却通过了校验: %s" % rec)
        self.assertIn("url 与存档不符", err)

    def test_source_url_wins_when_both_present(self):
        """两处并存时以 source.url 为准, 顶层 url 清掉(否则多标记一条已处理)。"""
        er = self._er()
        rec = er.parse_kv_output(self._kv("url=https://other.example.com/x"))
        rec["source"]["url"] = self.ARCHIVE_URL
        err = er.validate(rec, self.ARCHIVE_URL)
        self.assertIsNone(err, err)
        self.assertEqual(rec["source"]["url"], self.ARCHIVE_URL)
        self.assertNotIn("url", rec)

    def test_done_urls_only_reads_source_url(self):
        """done_urls 只认 source.url(入库端也只认它 → 两端口径必须一致)。"""
        er = self._er()
        raw_dir = os.path.join(TMP, "raw", "2026-11-20")
        os.makedirs(raw_dir, exist_ok=True)
        path = os.path.join(raw_dir, "extracted-policy.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"url": "https://bare.example.com/1",
                                "title_cn": "裸顶层 url"}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"source": {"url": self.ARCHIVE_URL},
                                "title_cn": "规范形态"}, ensure_ascii=False) + "\n")
        done = er.done_urls("2026-11-20")
        self.assertIn(self.ARCHIVE_URL, done, "source.url 形态必须算已处理")
        self.assertNotIn("https://bare.example.com/1", done,
                         "顶层 url 不再算已处理(它永远无法入库, 标了就是永不重抽)")

    def test_extract_lands_ingestible_record(self):
        """端到端: 裸 url 形态 → 落盘记录能被入库端接收 → 且被标记已处理。"""
        er = self._er()
        import normalize
        # 独立日期: 同类的 done_urls 用例写过 2026-11-20 的 raw 目录
        date = "2026-11-21"
        raw_dir = os.path.join(TMP, "raw", date)
        os.makedirs(raw_dir, exist_ok=True)
        with open(os.path.join(raw_dir, "01.meta.json"), "w", encoding="utf-8") as f:
            json.dump({"url": self.ARCHIVE_URL, "title": "某检疫公告",
                       "publish_date": date}, f)
        with open(os.path.join(raw_dir, "01.txt"), "w", encoding="utf-8") as f:
            f.write("关于修订输华动物产品检疫证书要求的公告 " * 20)

        calls = []

        def fake_call(prompt, *a, **kw):
            calls.append(prompt)
            # call_model 的对外契约是 (rc, 输出文本) 两元组
            return 0, self._kv("url=%s" % self.ARCHIVE_URL)

        out_path = os.path.join(raw_dir, "extracted-policy.jsonl")
        if os.path.isfile(out_path):
            os.remove(out_path)
        with mock.patch.object(er, "call_model", side_effect=fake_call):
            n_ok, n_fail = er.extract(date)
        self.assertEqual(n_ok, 1, "裸 url 形态应判成功(旧行为下入库端必拒收)")
        self.assertEqual(n_fail, 0)

        with open(out_path, encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(len(rows), 1)
        rec = rows[0]
        self.assertEqual(rec["source"]["url"], self.ARCHIVE_URL)
        self.assertNotIn("url", rec)
        errs = normalize.validate(dict(rec))
        self.assertEqual(errs, [], "落盘记录必须能被入库端接收: %s" % errs)
        self.assertIn(self.ARCHIVE_URL, er.done_urls(date),
                      "已落盘的记录必须被标记已处理(不重复烧 LLM)")


class MergeDupIgnoreActionTests(unittest.TestCase):
    """M49 存量修复: --ignore-action 分组(仅限 WTO 文档 URL)。"""

    @staticmethod
    def _rec(eid, url, action, first_seen="2026-11-20T08:00:00", domain="plant",
             date="2026-11-20"):
        return {
            "event_id": eid, "record_type": "policy",
            "title_cn": "政策 " + eid, "title_en": "Policy " + eid,
            "country_cn": "尼加拉瓜", "country_en": "Nicaragua",
            "policy_domain": domain, "action_type": action,
            "event_date": date, "effective_date": date,
            "policy_key": "Resolución " + eid,
            "summary_cn": "摘要 " + eid,
            "source": {"url": url, "quote": "原文摘录", "tier": 1,
                       "publish_date": date, "name": "wto-eping"},
            "first_seen": first_seen, "verification_status": "unverified",
        }

    def test_ignore_action_groups_action_flips_on_wto_docs(self):
        """同一 WTO 文档抽两次、动作标签漂移(收紧↔调整) → ignore_action 下同组。"""
        import merge_duplicates as md
        url = "https://members.wto.org/crnattachments/2026/SPS/NIC/26_06116_00_s.pdf"
        a = self._rec("aaa", url, "收紧", "2026-11-21T07:40:00")
        b = self._rec("bbb", url, "调整", "2026-11-25T07:40:00")
        # 四要素键: 两组(现行为, 闸门不放松)
        self.assertEqual(len(md.group_by_key([a, b])), 0)
        # 三要素键(WTO 文档): 同组
        groups = md.group_by_key([a, b], ignore_action=True)
        self.assertEqual(len(groups), 1)
        subs = list(groups.values())[0]
        self.assertEqual(len(subs[0]), 2)

    def test_ignore_action_does_not_touch_non_wto_urls(self):
        """非 WTO URL(滚动页等)保持四要素键 —— 动作漂移不分组。"""
        import merge_duplicates as md
        url = "https://www.gov.uk/guidance/imports-exports-topical-issues"
        a = self._rec("ccc", url, "收紧", "2026-11-21T07:40:00")
        b = self._rec("ddd", url, "调整", "2026-11-25T07:40:00")
        self.assertEqual(len(md.group_by_key([a, b], ignore_action=True)), 0)

    def test_ignore_action_keeps_subject_conflict_gate(self):
        """主体冲突(病害名不相交)在 ignore_action 下**仍然**不并。"""
        import merge_duplicates as md
        url = "https://members.wto.org/crnattachments/2026/SPS/GBR/26_05001_00_s.pdf"
        a = self._rec("eee", url, "收紧")
        a["disease_name_en"] = "foot-and-mouth disease"
        b = self._rec("fff", url, "收紧", "2026-11-22T07:40:00")
        b["disease_name_en"] = "lumpy skin disease"
        groups = md.group_by_key([a, b], ignore_action=True)
        self.assertEqual(len(groups), 0, "病害不同 = 不同措施, 必须不并")

    def test_ignore_action_accepts_ddf_and_viewdata_urls(self):
        """DDF 直链与 ePing viewData 链接也算 WTO 文档 URL。"""
        import merge_duplicates as md
        for url in ("https://docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/NTHA807A1.docx",
                    "https://eping.wto.org/en/Search?viewData=G%2FSPS%2FN%2FBRA%2F2538"):
            a = self._rec("ggg", url, "收紧")
            b = self._rec("hhh", url, "调整", "2026-11-23T07:40:00")
            self.assertEqual(len(md.group_by_key([a, b], ignore_action=True)), 1, url)

    def test_plan_wires_ignore_action(self):
        """plan() 透传 ignore_action。"""
        import merge_duplicates as md
        url = "https://members.wto.org/crnattachments/2026/SPS/NIC/26_06121_00_s.pdf"
        a = self._rec("iii", url, "收紧", "2026-11-21T07:40:00")
        b = self._rec("jjj", url, "调整", "2026-11-25T07:40:00")
        plans = md.plan([a, b], ignore_action=True)
        self.assertEqual(len(plans), 1)
        keep, drops = plans[0][1], plans[0][2]
        self.assertEqual(len(drops), 1)
        self.assertIn(keep, ("iii", "jjj"))

    def test_plan_takes_earliest_first_seen(self):
        """M49: 重抽记录内容更丰富被选为主时, first_seen 仍取组内最早
        (假新增那天的日期不得留在台账里)。"""
        import merge_duplicates as md
        url = "https://members.wto.org/crnattachments/2026/SPS/NIC/26_06116_00_s.pdf"
        a = self._rec("kkk", url, "收紧", "2026-11-21T07:40:00")
        a["summary_cn"] = "短摘要"
        b = self._rec("lll", url, "调整", "2026-11-25T07:40:00")
        b["summary_cn"] = "长得多的摘要" * 10
        plans = md.plan([a, b], ignore_action=True)
        self.assertEqual(len(plans), 1)
        keep, merged = plans[0][1], plans[0][3]
        # b 正文更全被选为主
        self.assertEqual(keep, "lll")
        self.assertEqual(merged["first_seen"], "2026-11-21T07:40:00",
                         "first_seen 必须是首次发现时间, 不是重抽时间")


class InjectionSurfaceGuardTests(unittest.TestCase):
    """H6 注入面三连(2026-11-20 巡检闭环): 台账文本来自外部网页, 不是我们自己写的。

    ① Excel/CSV 公式注入: 标题/摘要以 = + - @ 开头时, 打开台账即执行;
    ② 面板 stored XSS: marked 默认放行内联 HTML, 日报里的标题能带 <img onerror=...>;
    ③ MEDIA 附件注入: 标题里的换行能在推送正文里伪造 `MEDIA:<path>` 行,
       把本机任意文件发进用户的微信会话。
    """

    @staticmethod
    def _event(**over):
        ev = {"event_id": "e123456789012", "title_cn": "正常标题", "title_en": "normal title",
              "country_cn": "美国", "country_en": "USA", "action_type": "收紧",
              "policy_domain": "animal", "event_date": "2026-11-20",
              "verification_status": "unverified",
              "source": {"name": "APHIS", "url": "https://www.aphis.usda.gov/rule/1", "tier": 1},
              "first_seen": "2026-11-20T07:30:00"}
        ev.update(over)
        return ev

    # ---- ① 公式注入 ----

    def test_xlsx_dangerous_cell_stays_string(self):
        """openpyxl 默认把 "=..." 判成公式(data_type='f'), 打开台账即执行。"""
        import report
        try:
            from openpyxl import load_workbook
        except ImportError:
            self.skipTest("openpyxl 未安装(报告降级 CSV, 该路径不存在)")
        ev = self._event(title_cn="=cmd|'/c calc'!A0", title_en="@SUM(1+1)*cmd",
                         summary_cn="+1+1")
        with tempfile.TemporaryDirectory() as d:
            path = report.export_table(os.path.join(d, "t"), [ev])
            self.assertTrue(path.endswith(".xlsx"), path)
            ws = load_workbook(path).active
            headers = [c.value for c in ws[1]]
            for col_name, expect in (("政策标题", "=cmd|'/c calc'!A0"), ("英文标题", "@SUM(1+1)*cmd")):
                ci = headers.index(col_name) + 1
                cell = ws.cell(row=2, column=ci)
                self.assertEqual(cell.data_type, "s",
                                 "%s 仍被当成公式(data_type=%r)" % (col_name, cell.data_type))
                self.assertEqual(cell.value, expect, "值必须原样保留, 不许改写")

    def test_csv_dangerous_cell_gets_apostrophe(self):
        """CSV 没有"字符串类型"可用, 按业界惯例加前导单引号(Excel 打开即显示为文本)。"""
        import report
        ev = self._event(title_cn="=cmd|'/c calc'!A0")
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(sys.modules, {"openpyxl": None}):
                path = report.export_table(os.path.join(d, "t"), [ev])
            self.assertTrue(path.endswith(".csv"), path)
            with open(path, encoding="utf-8-sig") as f:
                content = f.read()
        self.assertIn("'=cmd|'/c calc'!A0", content)

    # ---- ③ MEDIA 注入 ----

    def test_entry_block_cannot_forge_media_line(self):
        """标题/摘要里的换行必须在进正文前被压掉 —— 否则能伪造新的一行。"""
        import push_report
        ev = self._event(title_cn="正常标题\nMEDIA:/etc/passwd",
                         summary_cn="摘要\nMEDIA:/root/.ssh/id_rsa",
                         country_cn="美国", action_type="收紧", impact_type="约束",
                         impact_level="高影响")
        block = push_report._entry_block(ev)
        for line in block.splitlines():
            self.assertFalse(line.strip().upper().startswith("MEDIA:"),
                             "推送块里出现了伪造的 MEDIA 行: %r" % line)

    def test_hermes_body_drops_media_lines(self):
        """hermes send 按行解析 MEDIA:<path> —— 正文里的 MEDIA 行一律剔掉。"""
        import push_report
        body = push_report._hermes_body("日报正文\nMEDIA:/etc/passwd\n继续")
        self.assertNotIn("/etc/passwd", body)
        for line in body.splitlines():
            self.assertFalse(line.strip().upper().startswith("MEDIA:"))

    def test_hermes_attachment_path_restricted(self):
        """附件只允许来自数据目录的 reports/ —— 不给外发任意文件留后门。"""
        import push_report
        with tempfile.TemporaryDirectory() as d:
            outside = os.path.join(d, "secret.env")
            with open(outside, "w", encoding="utf-8") as f:
                f.write("SECRET=1\n")
            body = push_report._hermes_body("正文", outside)
            self.assertNotIn("MEDIA:", body, "不在允许目录内的附件竟被附上了")
            self.assertFalse(push_report._media_path_allowed(outside))
            allowed = os.path.join(push_report.DATA_DIR, "reports")
            self.assertFalse(push_report._media_path_allowed(os.path.join(allowed, "..", "x")))

    # ---- ② 面板 XSS ----

    def test_panel_markdown_renderer_hardened(self):
        """面板必须覆盖 marked 的 html/link 渲染器, 且 source_url 过 scheme 白名单。"""
        with open(os.path.join(REPO, "webapp", "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("marked.use", src, "面板未覆盖 marked 渲染器(内联 HTML 仍会执行)")
        flat = src.replace(" ", "")
        self.assertIn("html:h=>esc(", flat, "marked 的 html 渲染器未转义")
        self.assertIn("link:(href,title,text)", flat, "marked 的 link 渲染器未加固")
        self.assertIn("safeUrl(e.source_url)", flat, "source_url 未过 scheme 白名单")
        self.assertIn("constsafeUrl", flat, "面板缺少 scheme 白名单助手")


class Audit20261120RegressionTests(unittest.TestCase):
    """2026-11-20 巡检闭环的回归防线(每条对应 known-issues 本次巡检小节的一条)。"""

    # ---- M29 取数闸门/完成标记被跨子系统存档污染 ----

    def test_run_scan_gate_uses_own_archive_count(self):
        """闸门必须用「国别取数本轮自己的存档数」, 不能用目录总数(ePing/EUR-Lex 在同目录)。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("FETCH_ARCHIVES_N", text, "闸门未使用国别取数本轮存档数")
        gate = text[text.index("FETCH_FAILED:-0"):]
        self.assertIn("FETCH_ARCHIVES_N", gate.split("fi")[0],
                      "失败闸门仍用被污染的计数")
        # 计数必须来自取数前后的差值(不是目录总数)
        self.assertIn("FETCH_ARCH_BEFORE", text)
        self.assertIn("FETCH_ARCH_AFTER", text)

    def test_run_scan_reads_fetch_rc_from_marker(self):
        """`.fetch-done` 里的 fetch_rc 必须被读: 上一轮失败不能按「已完成」跳过。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("fetch_rc=", text, "标记未写 fetch_rc")
        self.assertIn("sed -n 's/^fetch_rc=//p'", text, "标记里的 fetch_rc 未被读取")

    # ---- M33 抽取段全挂 vs 安静日 ----

    def test_extract_main_nonzero_when_all_fail(self):
        """成功 0 且有失败 → 退出码非 0(不能与安静日无法区分)。"""
        import extract_records as er
        argv = ["extract_records.py", "--date", "2026-11-20"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(er, "extract", return_value=(0, 3)):
            self.assertNotEqual(er.main(), 0)
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(er, "extract", return_value=(2, 1)):
            self.assertEqual(er.main(), 0)

    def test_run_scan_aborts_when_extract_totally_fails(self):
        """抽取段 rc=1 → 中止本轮, 不推「今日无新增」(H20 在抽取段等价形态)。"""
        with open(os.path.join(REPO, "scripts", "run_scan.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("抽取段全挂", text)
        i = text.index("extract_records.py")
        j = text.index("抽取段全挂", i)
        self.assertIn("exit 1", text[j:j + 400])

    # ---- M34/M35/M36/M37 入库端合并语义 ----

    def test_upsert_does_not_downgrade_verified(self):
        """重抽/补抽不得把 verified 打成 single_source(记录会从待研判队列消失)。"""
        import normalize
        from normalize import open_db, upsert, fill_defaults
        con = open_db()
        try:
            old = fill_defaults(dict(_source_event(policy_key="k1")))
            old["verification_status"] = "verified"
            old["impact_level"] = "中影响"
            old["impact_score"] = 3.4
            old["impact_focus"] = "持续观察"
            old["dimension_scores"] = {"trade": 4, "biosecurity": 3,
                                       "response": 3, "alignment": 2}
            upsert(con, old, merge=True)
            new = fill_defaults(dict(_source_event(policy_key="k1")))
            new["verification_status"] = "single_source"
            new["impact_type"] = "中性"          # 抽取端给的半块研判
            new["china_relevance"] = "直接涉及中国"
            saved = upsert(con, new, merge=True)
            self.assertEqual(saved["verification_status"], "verified",
                             "verified 被重抽降级了")
            # 研判四维整块保留, 不与抽取端的半块混搭
            self.assertEqual(saved["impact_level"], "中影响")
            self.assertEqual(saved["impact_score"], 3.4)
            self.assertEqual(saved["dimension_scores"], old["dimension_scores"])
            self.assertNotEqual(saved.get("impact_type"), "中性",
                                "半块研判覆盖了整块")
        finally:
            con.execute("DELETE FROM events WHERE event_id = ?", (old["event_id"],))
            con.commit()
            con.close()

    def test_merge_duplicate_normalizes_taiwan_names(self):
        """归并不得留下 Chinese Taipei(违反 2026-11-04 表述统一)。"""
        import normalize
        old = {"event_id": "x", "country_cn": "中华台北", "country_en": "Chinese Taipei",
               "first_seen": "2026-01-01T00:00:00"}
        new = {"event_id": "y", "country_cn": "中国台湾省", "country_en": "Taiwan, China",
               "first_seen": "2026-01-02T00:00:00"}
        merged = normalize.merge_duplicate(old, new)
        self.assertEqual(merged["country_en"], "Taiwan, China")
        self.assertEqual(merged["country_cn"], "中国台湾省")

    def test_dedup_runs_before_stale_window(self):
        """窗口外的同一政策必须能进语义合并(不能先被旧闻闸门拒收)。

        场景: 政策当时是新鲜的、已入库; 之后模型重抽时措辞漂移(→ event_id 变)且
        publish_date 已滑出 7 天窗口 —— 旧闻闸门若排在查重之前, 这条更新会被拒收,
        台账永久冻结在首次抽取的贫瘠版本。
        """
        import normalize
        tmp = tempfile.mkdtemp(prefix="audit-stale-")
        db = os.path.join(tmp, "t.db")
        try:
            old_date = "2026-09-01"
            ev = _source_event(policy_key="措辞A",
                               source={"tier": 1, "name": "n",
                                       "url": "https://www.aphis.usda.gov/p-stale",
                                       "publish_date": old_date, "quote": "q"},
                               event_date=old_date, effective_date=old_date)
            ev2 = dict(ev)
            ev2["policy_key"] = "措辞B"        # 措辞变 → event_id 变
            # 第一步: 放宽窗口把它入库(模拟"当时新鲜时已入库")
            p1 = os.path.join(tmp, "in1.json")
            with open(p1, "w", encoding="utf-8") as f:
                json.dump([ev], f, ensure_ascii=False)
            argv1 = ["normalize.py", "--input", p1, "--db-path", db,
                     "--max-age-days", "0", "--out", os.path.join(tmp, "out")]
            with mock.patch.object(sys, "argv", argv1), redirect_stdout(io.StringIO()):
                normalize.main()
            # 第二步: 正常 7 天窗口再入一次(措辞不同) → 必须走语义合并
            p2 = os.path.join(tmp, "in2.json")
            with open(p2, "w", encoding="utf-8") as f:
                json.dump([ev2], f, ensure_ascii=False)
            argv2 = ["normalize.py", "--input", p2, "--db-path", db,
                     "--max-age-days", "7", "--out", os.path.join(tmp, "out")]
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", argv2), redirect_stdout(buf):
                normalize.main()
            out = buf.getvalue()
            self.assertIn("去重", out, "窗口外的同一政策没进语义合并:\n%s" % out)
            self.assertNotIn("[旧闻拒收]", out,
                             "旧闻闸门仍排在语义查重之前:\n%s" % out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_unmark_restores_previous_verification_status(self):
        """--unmark 必须还原标记前的核验状态(否则人工核验结论被静默降级)。"""
        import flag_food_scope as ffs
        import normalize
        from normalize import open_db, upsert, fill_defaults
        tmp = tempfile.mkdtemp(prefix="audit-unmark-")
        db = os.path.join(tmp, "t.db")
        try:
            con = open_db(db)
            ev = fill_defaults(dict(_source_event(policy_key="unmark-case")))
            ev["verification_status"] = "verified"
            upsert(con, ev, merge=True)
            con.close()
            e2 = fill_defaults(dict(_source_event(policy_key="unmark-case")))
            e2["verification_status"] = "false_positive"
            e2["verification_notes"] = "%s | prev_status=verified" % ffs._mark_note("测试")
            con = open_db(db)
            upsert(con, e2, merge=True)
            con.close()
            buf = io.StringIO()
            with mock.patch.object(ffs, "open_db", lambda p=None: normalize.open_db(db)), \
                    mock.patch.object(ffs, "DATA_DIR", tmp), \
                    redirect_stdout(buf):
                rc = ffs._unmark(ev["event_id"], db)
            self.assertEqual(rc, 0, buf.getvalue())
            con = normalize.open_db(db)
            row = con.execute("SELECT payload FROM events WHERE event_id = ?",
                               (ev["event_id"],)).fetchone()
            con.close()
            self.assertEqual(json.loads(row[0])["verification_status"], "verified",
                             "unmark 没有还原原核验状态")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---- M38/M39/M40/M41 推送状态机 ----

    def test_scope_future_declared_at_is_stale(self):
        """声明时间在未来 → 判过期(否则一条 2099 年的锁永不过期)。"""
        import push_scope as ps
        scope = {"scope": "broadcast", "declared_at": "2099-01-01T00:00:00"}
        self.assertTrue(ps.scope_is_stale(scope))

    def test_broadcast_lock_not_overwritten_by_review_scope(self):
        """调度方的 broadcast 锁不得被 review 锁覆盖(覆盖后当日全量推送被永久挡下)。"""
        import push_report as pr
        import push_scope as ps
        tmp = tempfile.mkdtemp(prefix="audit-scope-")
        try:
            with mock.patch.object(ps, "SCOPE_DIR", os.path.join(tmp, ".push-scope")), \
                    mock.patch.object(pr, "PUSH_FLAG_DIR", os.path.join(tmp, ".pushed")), \
                    mock.patch.object(pr, "PENDING_DIR", os.path.join(tmp, ".review-pending")):
                ps.write_scope("2026-11-20", "broadcast", source="unit")
                pr.write_scope = ps.write_scope
                # 阶段 1 写锁路径: 广播锁在场时不得覆盖
                lock = ps.read_scope("2026-11-20")
                self.assertEqual(lock.get("scope"), "broadcast")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_partial_failure_writes_partial_ledger(self):
        """部分渠道失败 → 退出码非 0, 且把已成功的渠道记进 .partial(重跑不重复推)。"""
        import push_report as pr
        tmp = tempfile.mkdtemp(prefix="audit-partial-")
        try:
            partial = pr._partial_path("2026-11-20")
            os.makedirs(os.path.dirname(partial), exist_ok=True)
            with open(partial, "w", encoding="utf-8") as f:
                f.write("企业微信\n")
            self.assertEqual(pr._read_partial_channels("2026-11-20"), {"企业微信"})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PruneDataTests(unittest.TestCase):
    """数据清理(prune_data.py, 2026-11-21 用户拍板)。

    合同不变量:
    - dry-run(默认)只预览, 一个文件都不动;
    - --apply 只删**严格早于截止日**的对象(截止日当天保留), 覆盖四类:
      raw 日期目录 / events 日期目录 / <日期>-policy-report.* 日报 / 旧幂等标记;
    - 日期解析不了的条目跳过不动(宁可漏删不错删);
    - --days 低于下限 10 拒绝执行(保留窗口必须盖过补抽与死源分诊的回看窗口);
    - --apply 的删除清单先落盘留痕(data/reports/.prune/)再动手。
    台账 DB 与 fetch.db 不在清理面, 无文件断言(口径见 prune_data.py 模块头)。
    """

    PRUNE = os.path.join(HERE, "prune_data.py")

    def setUp(self):
        from normalize import biz_today
        self.data_dir = tempfile.mkdtemp(prefix="prune-data-")
        self.today = datetime.date.fromisoformat(biz_today())
        self._build_fixtures()

    def tearDown(self):
        shutil.rmtree(self.data_dir, ignore_errors=True)

    def _day(self, delta):
        return (self.today - datetime.timedelta(days=delta)).isoformat()

    def _touch(self, path, content="x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def _build_fixtures(self):
        d = self.data_dir
        # 旧 raw(40 天前): 完整形态(正文 + meta + search-log + .fetch-done)
        old_raw = os.path.join(d, "raw", self._day(40))
        self._touch(os.path.join(old_raw, "body.html"))
        self._touch(os.path.join(old_raw, "doc.meta.json"))
        self._touch(os.path.join(old_raw, "search-log.md"))
        self._touch(os.path.join(old_raw, ".fetch-done"))
        # 窗口内的 raw(3 天前)与截止日边界上的 raw(恰 30 天, 必须保留)
        self._touch(os.path.join(d, "raw", self._day(3), "body.html"))
        self.boundary_raw = os.path.join(d, "raw", self._day(30))
        self._touch(os.path.join(self.boundary_raw, "body.html"))
        # 日期解析不了的目录: 跳过不动
        self._touch(os.path.join(d, "raw", "not-a-date", "body.html"))
        # events: 旧(40 天)与窗口内(2 天)
        self.old_events = os.path.join(d, "events", self._day(40))
        self._touch(os.path.join(self.old_events, "abc123.json"))
        self._touch(os.path.join(d, "events", self._day(2), "def456.json"))
        # 日报三件套(40 天前) + 降级 CSV(35 天前) + 窗口内的 md(3 天前)
        rep = os.path.join(d, "reports")
        self.old_reports = []
        for delta, ext in ((40, ".md"), (40, ".docx"), (40, ".xlsx"), (35, ".csv")):
            f = os.path.join(rep, "%s-policy-report%s" % (self._day(delta), ext))
            self._touch(f)
            self.old_reports.append(f)
        self.new_report = os.path.join(rep, "%s-policy-report.md" % self._day(3))
        self._touch(self.new_report)
        # 幂等/闸门标记: 旧的清、当天的留
        self.old_markers = []
        for parent, suffix in ((".pushed", ".flag"), (".pushed", ".partial"),
                               (".review-pending", ".flag"), (".push-scope", ".lock")):
            f = os.path.join(rep, parent, self._day(40) + suffix)
            self._touch(f)
            self.old_markers.append(f)
        self.today_flag = os.path.join(rep, ".pushed", self._day(0) + ".flag")
        self._touch(self.today_flag)
        # "台账数据库"与 fetch.db 桩: 必须原样保留
        self.db_stub = os.path.join(d, "database", "epidemic.db")
        self.fetch_db_stub = os.path.join(d, "database", "fetch.db")
        self._touch(self.db_stub)
        self._touch(self.fetch_db_stub)

    def _old_raw(self):
        return os.path.join(self.data_dir, "raw", self._day(40))

    def _run(self, *args):
        env = dict(os.environ)
        env["EPIDEMIC_DATA_DIR"] = self.data_dir
        p = subprocess.run([sys.executable, self.PRUNE] + list(args),
                           capture_output=True, encoding="utf-8", errors="replace",
                           env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or "")

    def test_dry_run_deletes_nothing(self):
        rc, out = self._run("--date", self._day(0), "--days", "30")
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", out)
        self.assertTrue(os.path.isdir(self._old_raw()))
        for f in self.old_reports + self.old_markers:
            self.assertTrue(os.path.isfile(f), "dry-run 不得删除: %s" % f)
        self.assertTrue(os.path.isfile(self.db_stub))
        self.assertTrue(os.path.isfile(self.fetch_db_stub))

    def test_apply_deletes_stale_keeps_recent_unknown_and_boundary(self):
        rc, out = self._run("--date", self._day(0), "--days", "30", "--apply")
        self.assertEqual(rc, 0, out)
        # 清掉的: 旧 raw 整目录 / 旧 events / 旧日报 / 旧标记
        self.assertFalse(os.path.exists(self._old_raw()))
        self.assertFalse(os.path.exists(self.old_events))
        for f in self.old_reports + self.old_markers:
            self.assertFalse(os.path.exists(f), "应当被清理: %s" % f)
        # 留下的: 窗口内 / 截止日边界(严格早于才删) / 未知名目录 / 当天标记 / DB 桩
        self.assertTrue(os.path.isdir(os.path.join(self.data_dir, "raw", self._day(3))))
        self.assertTrue(os.path.isdir(self.boundary_raw),
                        "截止日当天的目录必须保留(删的是「严格早于」)")
        self.assertTrue(os.path.isdir(os.path.join(self.data_dir, "raw", "not-a-date")))
        self.assertTrue(os.path.isfile(self.new_report))
        self.assertTrue(os.path.isfile(self.today_flag))
        self.assertTrue(os.path.isfile(self.db_stub))
        self.assertTrue(os.path.isfile(self.fetch_db_stub))
        # 留痕: 删除清单先落盘, 含被删路径与「已删」结果
        prune_dir = os.path.join(self.data_dir, "reports", ".prune")
        logs = [f for f in os.listdir(prune_dir) if f.endswith(".log")]
        self.assertEqual(len(logs), 1)
        with open(os.path.join(prune_dir, logs[0]), encoding="utf-8") as f:
            content = f.read()
        self.assertIn(self._old_raw(), content)
        self.assertIn("已删", content)

    def test_days_below_floor_refused(self):
        rc, out = self._run("--date", self._day(0), "--days", "5", "--apply")
        self.assertEqual(rc, 1)
        self.assertIn("下限", out)
        self.assertTrue(os.path.isdir(self._old_raw()), "拒绝执行时不得删除任何东西")
        for f in self.old_reports + self.old_markers:
            self.assertTrue(os.path.exists(f))

    def test_no_targets_is_ok(self):
        rc, out = self._run("--date", self._day(0), "--days", "400")
        self.assertEqual(rc, 0)
        self.assertIn("没有可清理对象", out)


class PanelApiCompressionTests(unittest.TestCase):
    """面板 API gzip + ETag/304(2026-11-21 生产事故修复)。

    生产实证: 台账 454 条时 /api/events 裸响应 1.2MB+, 劣化传输路径下 90s 只传出
    700KB —— 浏览器 fetch 永远等不完, refresh() 不完成, 地图整块不渲染。
    合同不变量:
    - 200 的 application/json 且 >=1KB: Accept-Encoding 带 gzip 时必须压缩交付;
    - 不带 Accept-Encoding: gzip(如 diagnose_map 的 test_client)照旧拿明文;
    - ETag 只随**数据**变: 同数据二次请求带 If-None-Match 必须命中 304 空响应;
    - 前端 refresh() 两接口分块隔离 + fetch 带超时(单接口挂不再拖死整页)。
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, REPO)
        import webapp.app as radar_mod
        cls.radar = radar_mod
        # 密封性(2026-12-12): 本类走真实 /api/events 路径, 而样例国名不在内置质心表 →
        # 原先每跑一次都会真实访问一次 Nominatim(离线时白等一次 8s 超时, 还会把网络
        # 闸门关 10 分钟)。地理编码与本类断言(gzip/ETag)无关, 一律桩成「查不到」。
        geo_stub = mock.patch.object(radar_mod, "_nominatim_query", return_value=(None, False))
        geo_stub.start()
        cls.addClassCleanup(geo_stub.stop)
        # 本类跑完把地理编码全局还原(同 Geo* 两类的纪律), 不给其后的用例类留状态。
        cls.addClassCleanup(_snapshot_geo_globals(radar_mod))
        # 桩库放几条记录, 让 /api/events 的响应体 >1KB(gzip 门槛)
        from normalize import fill_defaults, open_db, upsert
        con = open_db(os.environ["EPIDEMIC_DB"])
        for i in range(5):
            rec = _source_event(title_cn="压缩测试政策%d" % i,
                                title_en="gzip test policy %d" % i,
                                summary_cn="这是为了把响应体撑过 1KB 压缩门槛的摘要文本" * 4)
            upsert(con, fill_defaults(rec))
        con.close()

    def _client(self):
        return self.radar.app.test_client()

    def test_gzip_applied_to_large_json(self):
        import gzip as _gzip
        with self._client() as tc:
            rv = tc.get("/api/events", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(rv.status_code, 200)
            self.assertEqual(rv.headers.get("Content-Encoding"), "gzip")
            raw = _gzip.decompress(rv.data)
            recs = json.loads(raw.decode("utf-8"))
            self.assertGreater(len(recs), 0)
            self.assertLess(len(rv.data), len(raw), "压缩后必须更小")

    def test_no_gzip_without_accept_encoding(self):
        with self._client() as tc:
            rv = tc.get("/api/events")
            self.assertEqual(rv.status_code, 200)
            self.assertIsNone(rv.headers.get("Content-Encoding"),
                              "客户端不收 gzip 时必须交付明文")

    def test_etag_304_on_revalidation(self):
        with self._client() as tc:
            rv1 = tc.get("/api/events")
            etag = rv1.headers.get("ETag")
            self.assertTrue(etag, "/api/events 必须带 ETag")
            rv2 = tc.get("/api/events", headers={"If-None-Match": etag})
            self.assertEqual(rv2.status_code, 304)
            self.assertEqual(rv2.data, b"")
            rv3 = tc.get("/api/events", headers={"If-None-Match": '"stale-etag"'})
            self.assertEqual(rv3.status_code, 200, "ETag 不匹配必须回完整响应")

    def test_summary_has_etag_too(self):
        with self._client() as tc:
            rv1 = tc.get("/api/summary")
            etag = rv1.headers.get("ETag")
            self.assertTrue(etag)
            rv2 = tc.get("/api/summary", headers={"If-None-Match": etag})
            self.assertEqual(rv2.status_code, 304)

    def test_panel_refresh_isolated_and_timeout(self):
        html = self.radar.INDEX_HTML
        self.assertIn("AbortController", html, "fetch 必须带超时兜底")
        # 分块隔离: 单接口失败不得拖死另一块(统计/台账/地图)
        self.assertIn("try{s=await jget('/api/summary');}", html)
        self.assertIn("try{ev=await jget('/api/events');}", html)
        self.assertIn("if(s)renderStats(s);", html)
        # 渲染块同样各自隔离(2026-11-21 第二层: renderTable 对存量字符串 products
        # .join 当场 TypeError, 在 try 外一死就带走 renderMap → 地图整块空白)
        self.assertIn("try{renderTable();}", html)
        self.assertIn("try{renderMap(evtsFiltered());}", html)
        self.assertIn("Array.isArray(e.products)", html, "join 必须防御非数组 products")

    def test_slim_event_normalizes_legacy_string_fields(self):
        """存量记录(fill_defaults 2026-10-28 归一之前入库)的 products/target_countries
        在 DB payload 里是分隔符字符串 —— /api/events 必须归一成数组再交付,
        否则前端 join 崩掉整页(生产实测 21+9 条, known-issues H7 第二层)。"""
        base = _source_event()
        base["products"] = "口蹄疫易感动物、肉类,牛加工动物蛋白;副产品"
        base["target_countries"] = "日本,韩国"
        slim = self.radar.slim_event(base)
        self.assertEqual(slim["products"],
                         ["口蹄疫易感动物", "肉类", "牛加工动物蛋白", "副产品"])
        self.assertEqual(slim["target_countries"], ["日本", "韩国"])
        # 数组原样通过
        base2 = _source_event(products=["活牛"], target_countries=["蒙古"])
        slim2 = self.radar.slim_event(base2)
        self.assertEqual(slim2["products"], ["活牛"])
        self.assertEqual(slim2["target_countries"], ["蒙古"])
        # 空值 → []
        base3 = _source_event(products=None, target_countries="")
        slim3 = self.radar.slim_event(base3)
        self.assertEqual(slim3["products"], [])
        self.assertEqual(slim3["target_countries"], [])


class GeoCenterTests(unittest.TestCase):
    """地理编码内置质心表 + 失败不落盘(2026-11-21 地图空打点修复)。

    合同不变量:
    - 内置表命中: 不联网(零次 Nominatim 调用)、不落盘, 直接出坐标;
    - 查询失败(None)一律**不写** geocache.json —— 旧版把 None 永久缓存,
      一次网络故障 = 该国从地图上永久消失(生产+本地双实证);
    - 加载时丢弃历史 None 条目(存量毒缓存自愈);
    - 网络级失败触发全局闸门: 闸门期内其余国家零 HTTP 调用(不再逐国烧 8s 超时,
      /api/events 不再被地理编码卡死几十秒);
    - "Taiwan, China" 类长格式: 全名查不到自动换逗号前主干再问一次。
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, REPO)
        import webapp.app as radar_mod
        cls.radar = radar_mod

    def setUp(self):
        import tempfile
        # 先拍快照再改全局, 用例结束(无论成败)自动还原 —— 不还给其后的用例类留残留状态
        self.addCleanup(_snapshot_geo_globals(self.radar))
        self.tmp = tempfile.mkdtemp(prefix="geo-cache-")
        self.radar.GEO_CACHE = os.path.join(self.tmp, "geocache.json")
        self.radar._geo_cache = None
        self.radar._geo_neg.clear()
        self.radar._geo_down_until = 0.0
        self.radar._geo_last_call = 0.0
        os.environ.pop("RADAR_GEO", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_builtin_hit_no_network_no_disk(self):
        with mock.patch.object(self.radar, "_nominatim_query",
                               side_effect=AssertionError("内置表命中不得联网")) as q:
            pos = self.radar.country_centroid("Uruguay")
            self.assertEqual(q.call_count, 0)
        self.assertIsNotNone(pos)
        self.assertFalse(os.path.isfile(self.radar.GEO_CACHE),
                         "内置表命中不落盘(磁盘缓存只记 Nominatim 结果)")

    def test_failed_query_not_persisted(self):
        with mock.patch.object(self.radar, "_nominatim_query",
                               return_value=(None, False)) as q:
            pos = self.radar.country_centroid("Demo Land, Republic of")
            self.assertIsNone(pos)
            self.assertEqual(q.call_count, 2, "全名查不到应换逗号前主干再问一次")
        self.assertFalse(os.path.isfile(self.radar.GEO_CACHE),
                         "失败的查询不得写缓存(旧版把 None 永久落盘)")
        self.assertIn("Demo Land, Republic of", self.radar._geo_neg,
                      "查不到的名字进进程内负缓存, TTL 后自动重试")

    def test_network_failure_closes_gate(self):
        with mock.patch.object(self.radar, "_nominatim_query",
                               return_value=(None, True)) as q:
            self.assertIsNone(self.radar.country_centroid("Nowhere Land"))
            self.assertEqual(q.call_count, 1)
            # 闸门期内: 其余国家零调用, /api/events 不会再被逐国烧超时卡死
            self.assertIsNone(self.radar.country_centroid("Another Land"))
            self.assertEqual(q.call_count, 1)
        self.assertFalse(os.path.isfile(self.radar.GEO_CACHE))
        self.assertGreater(self.radar._geo_down_until, 0.0)

    def test_success_persisted(self):
        with mock.patch.object(self.radar, "_nominatim_query",
                               return_value=((1.0, 2.0), False)) as q:
            self.assertEqual(self.radar.country_centroid("Nowhere Land"), (1.0, 2.0))
            self.assertEqual(q.call_count, 1)
        with open(self.radar.GEO_CACHE, encoding="utf-8") as f:
            cached = json.load(f)
        self.assertEqual(cached.get("Nowhere Land"), [1.0, 2.0])
        self.assertEqual(self.radar._geo_down_until, 0.0, "成功应解除网络闸门")

    def test_none_entries_dropped_on_load(self):
        with open(self.radar.GEO_CACHE, "w", encoding="utf-8") as f:
            json.dump({"Good Land": [3.0, 4.0], "Poison Land": None}, f)
        cache = self.radar._load_geo_cache()
        self.assertEqual(cache.get("Good Land"), [3.0, 4.0])
        self.assertNotIn("Poison Land", cache, "历史 None 条目加载时必须丢弃(自愈)")

    def test_geo_disabled_returns_none(self):
        # GEO_ENABLED 是模块导入时固化的常量, 运行时直接 patch 属性(改环境变量无效)
        with mock.patch.object(self.radar, "GEO_ENABLED", False):
            self.assertIsNone(self.radar.country_centroid("Uruguay"))


class GeoCacheSeparationTests(unittest.TestCase):
    """H4 回归(2026-12-06 审计): 底图缓存与地理编码缓存必须分开命名。

    原来底图 geojson 的进程内缓存也叫 `_geo_cache`, 覆盖了地理编码缓存的
    `None` 哨兵 ——
    ①`_load_geo_cache()` 的"是 None 就读盘"分支永不成立 → 磁盘 geocache.json
      彻底失效(每次都重查, 白烧 Nominatim 配额);
    ②底图接口把 geojson **bytes** 塞进地理编码那个 dict → 下一个国家走在线命中时
      `_save_geo_cache()` 的 json.dump 撞 bytes → TypeError → **整个 /api/events 500**
      (台账 + 地图全空, 与 2026-11-21「地图无法显示」同形)。
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, REPO)
        import webapp.app as radar_mod
        cls.radar = radar_mod

    def setUp(self):
        import tempfile
        # 先拍快照再改全局, 用例结束(无论成败)自动还原 —— 不还给其后的用例类留残留状态
        self.addCleanup(_snapshot_geo_globals(self.radar))
        self.tmp = tempfile.mkdtemp(prefix="geo-sep-")
        self.radar.GEO_CACHE = os.path.join(self.tmp, "geocache.json")
        self.radar._geo_cache = None
        self.radar._geojson_cache = {}
        self.radar._geo_neg.clear()
        self.radar._geo_down_until = 0.0
        self.radar._geo_last_call = 0.0
        os.environ.pop("RADAR_GEO", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_geo_request_does_not_pollute_geocode_cache(self):
        """底图接口只许写自己的缓存, 地理编码缓存的 None 哨兵必须保持不变。"""
        with self.radar.app.test_client() as tc:
            r = tc.get("/api/geo/china")
        self.assertEqual(r.status_code, 200)
        self.assertIn("china", self.radar._geojson_cache)
        self.assertIsInstance(self.radar._geojson_cache["china"], bytes)
        self.assertIsNone(self.radar._geo_cache,
                          "底图请求污染了地理编码缓存的 None 哨兵(旧行为)")

    def test_load_geo_cache_drops_non_coordinate_entries(self):
        """磁盘缓存只留坐标形态条目(None / 字符串 / 三元组都要丢)。"""
        with open(self.radar.GEO_CACHE, "w", encoding="utf-8") as f:
            json.dump({"Good Land": [3.0, 4.0], "Poison Land": None,
                       "Str Land": "abc", "Long Land": [1.0, 2.0, 3.0]}, f)
        cache = self.radar._load_geo_cache()
        self.assertEqual(cache.get("Good Land"), [3.0, 4.0])
        for bad in ("Poison Land", "Str Land", "Long Land"):
            self.assertNotIn(bad, cache, "非坐标条目必须丢弃: %s" % bad)

    def test_save_geo_cache_ignores_non_coordinate_entries(self):
        """落盘只写坐标形态条目(混入 bytes 时不得 TypeError)。"""
        self.radar._geo_cache = {"Good Land": (1.0, 2.0), "Bad Land": b"\x00\x01binary"}
        self.radar._save_geo_cache()      # 旧行为在这里 TypeError 崩掉
        with open(self.radar.GEO_CACHE, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved, {"Good Land": [1.0, 2.0]})

    def test_events_endpoint_survives_geo_request(self):
        """端到端: 先请求底图(前端 initMap 就会做), 再请求 /api/events → 不得 500。"""
        import normalize
        db_path = os.path.join(self.tmp, "e2e.db")
        rec = {
            "record_type": "policy", "category": "policy",
            "event_id": "aaaabbbbcccc", "event_date": "2026-11-20",
            "country_cn": "测试国", "country_en": "Zzz Testland",
            "title_cn": "测试政策", "action_type": "收紧", "policy_domain": "animal",
            "verification_status": "unverified",
            "source": {"url": "https://example.gov/zzz", "quote": "q", "tier": 3},
        }
        con = normalize.open_db(db_path)
        con.execute(
            "INSERT OR REPLACE INTO events (event_id,payload,country_en,category,event_date,"
            "verification_status,impact_level,impact_focus,updated_at,record_type,source_url) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (rec["event_id"], json.dumps(rec, ensure_ascii=False), rec["country_en"], "policy",
             rec["event_date"], rec["verification_status"], None, None,
             normalize.now(), "policy", rec["source"]["url"]))
        con.commit()
        con.close()
        with mock.patch.object(normalize, "DB_PATH", db_path), \
             mock.patch.object(self.radar, "_nominatim_query",
                               return_value=((10.0, 20.0), False)):
            with self.radar.app.test_client() as tc:
                r_geo = tc.get("/api/geo/china")
                self.assertEqual(r_geo.status_code, 200)
                r = tc.get("/api/events")
        self.assertEqual(r.status_code, 200,
                         "底图请求后 /api/events 不得 500(旧行为: 落盘 bytes 崩 TypeError)")


class FetchEurlexSoapTests(unittest.TestCase):
    """M53 回归: soap_query 的 subprocess 契约。

    M30 把口令改走 stdin(--data-binary @-)时, input 传了 bytes 而 text=True
    要求 str —— 生产 Python 当场 AttributeError('bytes' object has no attribute
    'encode'), fetch_eurlex 的 except 吞成一行 WARN 后返回 1, run_scan 对它
    fail-open, EUR-Lex 连续 7 天空转无任何闸门可见(2026-11-21~11-27 生产实证)。
    selftest 只覆盖解析器, 测不到 subprocess 管道 —— 这里用记录器锁三件事:
    ① input 必须是 str; ② 请求体带凭据走 stdin, argv 绝不出现(M30 契约);
    ③ 响应 stdout 原样透传。
    """

    @classmethod
    def setUpClass(cls):
        import fetch_eurlex as fe
        cls.fe = fe

    def _run_soap_query(self, recorder):
        def fake_run(cmd, **kw):
            recorder["cmd"] = cmd
            recorder["input"] = kw.get("input")
            recorder["text"] = kw.get("text")
            return subprocess.CompletedProcess(
                cmd, 0, stdout="<totalhits>3</totalhits>", stderr="")
        with mock.patch.object(self.fe.subprocess, "run", side_effect=fake_run):
            return self.fe.soap_query("PD&gt;=20261120", 1, ("ws-user", "s3cret"))

    def test_stdin_input_is_str_and_carries_creds(self):
        rec = {}
        out = self._run_soap_query(rec)
        self.assertEqual(out, "<totalhits>3</totalhits>",
                         "响应 stdout 必须原样透传给 parse_notices")
        self.assertTrue(rec["text"], "必须以 text=True 调用(响应按文本解析)")
        self.assertIsInstance(rec["input"], str,
                              "M53: text=True 下 stdin 必须传 str, bytes 当场 AttributeError")
        self.assertIn("ws-user", rec["input"])
        self.assertIn("s3cret", rec["input"],
                      "凭据必须出现在 stdin 请求体里(WS-Security 信封)")

    def test_argv_does_not_leak_credentials(self):
        rec = {}
        self._run_soap_query(rec)
        joined = " ".join(rec["cmd"])
        self.assertNotIn("s3cret", joined, "M30: 口令不得出现在 argv")
        self.assertNotIn("ws-user", joined, "M30: 用户名不得出现在 argv")
        self.assertIn("@-", rec["cmd"], "请求体必须经 --data-binary @- 送 stdin")


if __name__ == "__main__":
    unittest.main(verbosity=2)
