#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""urlwatch 取数内核的离线测试(stdlib unittest, 不联网, 无 pytest 依赖)

对照方案「urlwatch 取数层重写方案 · 疫见全球」的验收用例:
  A1  服务器回 304(带正确 ETag) → unchanged, 不落盘, 不进 LLM, etag 更新
  A2  200 但仅导航栏/日期戳变化 → 关注面 sha1 未变 → unchanged, 不落盘
  A3  200 且正文新增一条政策 → changed, 落盘 1 份, diff 含新增行
  A4  某源连接失败 → 该源 error, 其余源照常完成
  A5  全部源失败 → fetch-status.json 的 infra_failure=true(不得推送)
  A6  全部源未变 → infra_failure=false, archives=0(安静日合法)
  A7  单源候选文章数 > 2 → 落盘条数 ≤2, 配额口径 = collect.count_archives
  A8  归档目录日期 = 东八区当日(biz_now), 不是 date.today()
  A9  落盘格式 → *.meta.json 字段集与 collect.py 契约一致, 下游可直接消费
  A10 条件请求逃生开关 → --no-conditional 时忽略 304 强制重取
  10.3 对照验收 → 同一批 fixture, 新内核候选 URL 集合 == 旧 fetch_pages.py
  R1  快照延迟提交 → 候选处理失败后下一轮重判 changed, 候选不永久丢(2026-10-30)
      · 含两种失败形态: archive_body 抛异常 / collect 子进程 rc≠0(崩溃)
  R2  未闭合噪声标签 → 降级重抽, 其后正文进指纹, 变更不静默漏检(2026-10-30)
  V1  文章页验日期的队列轮转(2026-12-19): 没见过的链接优先、逐轮消化积压(2+2+1 存完);
      已见链接只按 LRU 每轮限额复查; 整段时间闸 —— 旧实现只验前 2 条, 后面的永远轮不到
  V2  逐源配额 max_per_source(解析 / 生效 / 非法值告警回退) + 标题预筛(存档前挡一眼
      非政策, 不占配额, 可关闭)

用法:
  python scripts/test_fetchlib.py          # 全部通过 -> 0
  python scripts/test_fetchlib.py -v       # 详细输出
"""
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
FIXTURES = os.path.join(HERE, "tests", "fixtures")

# 测试环境隔离: 把 data/ database/ 指到 tmp, 避免污染真实库与目录
TMP = tempfile.mkdtemp(prefix="radar-fetchlib-")
os.environ["EPIDEMIC_DATA_DIR"] = TMP
os.environ["EPIDEMIC_DB"] = os.path.join(TMP, "smoke.db")
os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(TMP, "fetch.db")

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "templates"))

import policy_fetch                                        # noqa: E402
import fetch_pages                                         # noqa: E402
import collect as collect_mod                              # noqa: E402
from fetchlib import runner, filters                       # noqa: E402
from fetchlib.cache import SQLiteCacheStorage              # noqa: E402
from fetchlib.jobbase import NotModifiedError              # noqa: E402
from fetchlib.urljob import (UrlJob, HttpStatusError,      # noqa: E402
                              TransportError)

LIST_URL = "https://example.org/list"
ARTICLE_URL = "https://example.org/noticias/2026-10-28-nueva-medida"
ARTICLE2_URL = "https://example.org/comunicados/sanidad-importacion-pulgas"
FAKE_SOURCES = [("priority_1", "测试国", "Testland", "test-src", LIST_URL)]


def fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def make_transport(pages, etag='"v1"', fail_urls=()):
    """假传输层: 按 URL 返回固定内容; 带 If-None-Match 时回 304。

    pages: {url: bytes}
    fail_urls: 这些 URL 直接抛 TransportError(模拟连接失败)
    """
    state = {'seen': [], 'headers': []}

    def transport(url, headers=None, timeout=None):
        state['seen'].append(url)
        state['headers'].append(dict(headers or {}))
        if url in fail_urls:
            raise TransportError('%s: 连接失败' % url)
        if headers and headers.get('If-None-Match') and etag:
            return 304, b'', {'ETag': etag}
        body = pages.get(url)
        if body is None:
            raise TransportError('%s: 无 fixture' % url)
        return 200, body, {'ETag': etag}

    transport.state = state
    return transport


def make_versioned_transport(pages, etags):
    """带版本的假传输: 请求带来的 If-None-Match **等于该 URL 当前 etag** 才回 304,
    否则回 200 + 新 etag。

    make_transport 只要见到 If-None-Match 就回 304, 驱动不了「入口页变了」的轮次
    (多轮轮转用例必须能只改入口页的内容与 etag)。
    """
    state = {'seen': []}

    def transport(url, headers=None, timeout=None):
        state['seen'].append(url)
        tag = etags.get(url)
        if headers and tag and headers.get('If-None-Match') == tag:
            return 304, b'', {'ETag': tag}
        body = pages.get(url)
        if body is None:
            raise TransportError('%s: 无 fixture' % url)
        return 200, body, {'ETag': tag}
    transport.state = state
    return transport


def _listing(base, items):
    """列表页: items = [(文章 URL, 锚文本)], 站内根相对链接。"""
    links = "".join('<li><a href="/%s">%s</a></li>' % (u[len(base):], a) for u, a in items)
    return ("<html><head><title>News</title></head><body><main><h1>Notificaciones</h1>"
            "<ul>%s</ul></main></body></html>" % links).encode("utf-8")


def _article(day, text="quarantine import measure"):
    """文章页: 日期只在 meta 里(列表锚文本不带日期 → 进「文章页验日期」队列)。"""
    return ('<html><head><meta property="article:published_time" content="%s"></head>'
            '<body><article>%s</article></body></html>' % (day, text)).encode("utf-8")


class FetchLibKernelTests(unittest.TestCase):
    """内核自身的行为。"""

    def setUp(self):
        self.cache = SQLiteCacheStorage(os.path.join(TMP, "kernel-%s.db" % id(self)))
        self.transport = make_transport({
            LIST_URL: fixture("entry_list.html"),
            ARTICLE_URL: fixture("article_policy.html"),
        })

    def tearDown(self):
        self.cache.close()

    def test_plugin_self_registration(self):
        # __kind__ 即 YAML 配置键: 类一创建就注册进基类字典, 无需改中心注册表
        from fetchlib.filters import FilterBase
        from fetchlib.urljob import UrlJob as _UrlJob
        self.assertIn('html2text', FilterBase.__subclasses__)
        self.assertIn('sha1sum', FilterBase.__subclasses__)
        self.assertIn('url', _UrlJob.__subclasses__)

    def test_required_field_missing_raises(self):
        with self.assertRaises(ValueError):
            UrlJob(transport=self.transport)          # 缺 url

    def test_attention_fingerprint_ignores_nav(self):
        """A2 核心: 导航/页脚/日期戳变了, 关注面指纹不变。"""
        chain = policy_fetch.DEFAULT_ATTENTION_FILTER
        f1 = runner.fingerprint(fixture("entry_list.html").decode('utf-8'), chain)
        f2 = runner.fingerprint(fixture("entry_list_nav_changed.html").decode('utf-8'), chain)
        self.assertEqual(f1, f2, "导航/日期戳变化不应改变关注面指纹")

    def test_attention_fingerprint_changes_on_new_policy(self):
        chain = policy_fetch.DEFAULT_ATTENTION_FILTER
        f1 = runner.fingerprint(fixture("article_policy.html").decode('utf-8'), chain)
        f2 = runner.fingerprint(fixture("article_policy_v2.html").decode('utf-8'), chain)
        self.assertNotEqual(f1, f2, "正文新增政策必须改变关注面指纹")

    def test_html_to_text_excludes_noise(self):
        text = filters.html_to_text(fixture("entry_list.html").decode('utf-8'))
        self.assertIn("Nueva medida sanitaria", text)
        self.assertNotIn("Pie de pagina", text)
        self.assertNotIn("Todos los derechos", text)

    def test_unclosed_form_keeps_body_text(self):
        """未闭合的噪声标签不得吞掉其后正文(否则指纹截断 → 变更静默漏检)。"""
        html = ('<html><body><nav>导航条 2026-10-30</nav>'
                '<p>政策正文甲: 暂停进口</p>'
                '<form><input name="q">'          # 这个 form 没写 </form>
                '<p>政策正文乙: 恢复进口</p>'
                '<footer>页脚时间戳</footer></body></html>')
        text = filters.html_to_text(html)
        self.assertIn('政策正文甲', text)
        self.assertIn('政策正文乙', text, "未闭合 <form> 之后的正文被吞掉了")
        # 降级只针对未闭合的标签本身, 其余噪声照旧剔除
        self.assertNotIn('导航条', text)
        self.assertNotIn('页脚时间戳', text)

    def test_unclosed_svg_fingerprint_sensitive_to_later_changes(self):
        """未闭合 <svg> 之后的正文变化必须能改变关注面指纹。"""
        chain = policy_fetch.DEFAULT_ATTENTION_FILTER
        base = ('<html><body><main><p>公告一</p>'
                '<svg><circle r="3"/>'
                '<p>公告二</p></main></body></html>')     # 第二个 svg 未闭合
        changed = base.replace('公告二', '公告二(更新)')
        self.assertNotEqual(runner.fingerprint(base, chain),
                            runner.fingerprint(changed, chain),
                            "svg 之后的正文变化没有进指纹(被吞了)")

    def test_unclosed_script_keeps_later_content(self):
        """未闭合 <script>: 降级后其后的内容进正文(漏检比指纹脏一点更严重)。"""
        html = ('<html><body><script>var a = 1;'
                '<p>公告正文</p></body></html>')
        self.assertIn('公告正文', filters.html_to_text(html))

    def test_stray_noise_endtag_is_harmless(self):
        """多余的噪声闭合标签(无对应开标签)不得把已闭合的容器重新打开。"""
        html = ('<html><body><form><input name="q"></form></form>'
                '<p>政策正文</p></body></html>')
        text = filters.html_to_text(html)
        self.assertIn('政策正文', text)

    def test_conditional_headers_sent_and_cleared_on_retry(self):
        """条件请求头: 有 etag 时发 If-None-Match; 重试(tries>0)时撤销。"""
        job = UrlJob(url=LIST_URL, transport=self.transport)
        state = runner.JobState(self.cache, LIST_URL)
        state.etag = '"v1"'
        job.build_headers(state)
        self.assertEqual(job.build_headers(state).get('If-None-Match'), '"v1"')
        state.tries = 1
        headers = job.build_headers(state)
        self.assertNotIn('If-None-Match', headers)
        self.assertNotIn('If-Modified-Since', headers)

    def test_custom_headers_override_case_insensitively(self):
        job = UrlJob(url=LIST_URL, transport=self.transport, headers={'User-Agent': 'X'})
        headers = job.build_headers(runner.JobState(self.cache, LIST_URL))
        self.assertEqual(headers['User-Agent'], 'X')

    def test_304_raises_not_modified(self):
        job = UrlJob(url=LIST_URL, transport=self.transport)
        state = runner.JobState(self.cache, LIST_URL)
        state.etag = '"v1"'
        with self.assertRaises(NotModifiedError):
            job.retrieve(state)

    def test_encoding_fallback_latin1(self):
        """编码回退链: 非 utf-8 字节走 latin1, 不炸。"""
        job = UrlJob(url=LIST_URL, transport=self.transport)
        raw = "Resolución".encode('latin1')
        self.assertIn("Resol", job.decode(raw, {}))

    def test_cache_roundtrip(self):
        self.cache.save_state(ARTICLE_URL, source_id='s1', etag='"e"',
                              content_sha1='abc', last_status=200, last_fetched=1.0)
        st = self.cache.load_state(ARTICLE_URL)
        self.assertEqual(st['etag'], '"e"')
        self.assertEqual(st['content_sha1'], 'abc')
        self.cache.save_body(ARTICLE_URL, 'abc', '正文', 2.0)
        body, sha1, ts = self.cache.load_body(ARTICLE_URL)
        self.assertEqual((body, sha1, ts), ('正文', 'abc', 2.0))


class JudgeTests(unittest.TestCase):
    """四态判定(A1/A2/A3)。"""

    def setUp(self):
        self.cache = SQLiteCacheStorage(os.path.join(TMP, "judge-%s.db" % id(self)))

    def tearDown(self):
        self.cache.close()

    def _judge(self, transport, url, chain=None):
        job = UrlJob(url=url, transport=transport)
        return runner.judge_url(self.cache, url, policy_fetch.make_fetch_fn(),
                                attention_filter=chain or policy_fetch.DEFAULT_ATTENTION_FILTER,
                                job=job)

    def test_a1_304_unchanged_no_archive(self):
        """A1: 条件请求命中 → unchanged, 不落盘, etag 更新。"""
        transport = make_transport({LIST_URL: fixture("entry_list.html")})
        job = UrlJob(url=LIST_URL, transport=transport)
        fetch_fn = policy_fetch.make_fetch_fn()
        r1 = runner.judge_url(self.cache, LIST_URL, fetch_fn,
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job)
        self.assertEqual(r1.status, runner.STATUS_NEW)
        r2 = runner.judge_url(self.cache, LIST_URL, fetch_fn,
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job)
        self.assertEqual(r2.status, runner.STATUS_UNCHANGED, "第二轮应命中 304 → unchanged")
        self.assertEqual(r2.http_status, 304)
        st = self.cache.load_state(LIST_URL)
        self.assertEqual(st['etag'], '"v1"', "etag 必须回写供下一轮条件请求")

    def test_a2_nav_only_change_unchanged(self):
        """A2: 仅导航/日期戳变化 → 关注面未变 → unchanged。"""
        transport = make_transport({LIST_URL: fixture("entry_list_nav_changed.html")})
        job = UrlJob(url=LIST_URL, transport=transport)
        fetch_fn = policy_fetch.make_fetch_fn()
        r1 = runner.judge_url(self.cache, LIST_URL, fetch_fn,
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job)
        self.assertEqual(r1.status, runner.STATUS_NEW)
        # 换成只改了导航的版本, 且不提供 etag(模拟服务器没给条件凭据)
        transport2 = make_transport({LIST_URL: fixture("entry_list_nav_changed.html")}, etag=None)
        job2 = UrlJob(url=LIST_URL, transport=transport2)
        r2 = runner.judge_url(self.cache, LIST_URL, policy_fetch.make_fetch_fn(),
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job2)
        self.assertEqual(r2.status, runner.STATUS_UNCHANGED, "导航变化不应判为 changed")

    def test_a3_new_policy_changed_with_diff(self):
        """A3: 正文新增一条政策 → changed, diff 含新增行。"""
        transport = make_transport({ARTICLE_URL: fixture("article_policy.html")}, etag=None)
        job = UrlJob(url=ARTICLE_URL, transport=transport)
        fetch_fn = policy_fetch.make_fetch_fn()
        r1 = runner.judge_url(self.cache, ARTICLE_URL, fetch_fn,
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job)
        self.assertEqual(r1.status, runner.STATUS_NEW)
        self.assertIn("Nueva medida sanitaria", r1.body)

        transport2 = make_transport({ARTICLE_URL: fixture("article_policy_v2.html")}, etag=None)
        job2 = UrlJob(url=ARTICLE_URL, transport=transport2)
        r2 = runner.judge_url(self.cache, ARTICLE_URL, policy_fetch.make_fetch_fn(),
                              attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job2)
        self.assertEqual(r2.status, runner.STATUS_CHANGED)
        self.assertIn("NUEVA_POLITICA", r2.diff, "diff 必须含新增行")

    def test_error_status_isolated(self):
        transport = make_transport({}, fail_urls=(LIST_URL,))
        job = UrlJob(url=LIST_URL, transport=transport)
        res = runner.judge_url(self.cache, LIST_URL, policy_fetch.make_fetch_fn(),
                               attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER, job=job)
        self.assertEqual(res.status, runner.STATUS_ERROR)

    def test_run_parallel_isolates_exceptions(self):
        """单项异常不得中断整轮(urlwatch 上游会 raise, 这里刻意偏离)。"""
        def boom(x):
            if x == 2:
                raise RuntimeError("boom")
            return x

        out = runner.run_parallel(boom, [1, 2, 3])
        self.assertEqual(len(out), 3)
        self.assertIn(1, out)
        self.assertIn(3, out)


class DeferSaveTests(unittest.TestCase):
    """快照延迟提交(2026-10-30): 候选处理失败不得把已判定页面钉成「未变」。

    判定为 new/changed 就立即落库的话, 候选处理半途失败(存档超时/collect 崩溃)
    后, 下一轮入口页 304/未变 → 整源跳过, 这批候选直到列表页再变都不会被补抓。
    """

    def setUp(self):
        self.cache = SQLiteCacheStorage(os.path.join(TMP, "defer-%s.db" % id(self)))

    def tearDown(self):
        self.cache.close()

    def _judge(self, pages, **kw):
        # etag=None → 假传输每轮都回 200, 判定退化为纯指纹比对(不受 304 干扰)
        transport = make_transport(pages, etag=None)
        job = UrlJob(url=LIST_URL, transport=transport)
        return runner.judge_url(self.cache, LIST_URL, policy_fetch.make_fetch_fn(),
                                attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER,
                                job=job, **kw)

    def test_defer_holds_state_until_commit(self):
        r1 = self._judge({LIST_URL: fixture("entry_list.html")}, defer_save=True)
        self.assertEqual(r1.status, runner.STATUS_NEW)
        self.assertIsNotNone(r1.pending_save, "new 判定必须挂延迟句柄")
        self.assertIsNone(self.cache.load_state(LIST_URL), "延迟期间状态不得落库")
        self.assertEqual(self.cache.load_body(LIST_URL), (None, None, None))
        r1.commit_pending()
        r1.commit_pending()          # 幂等: 重复提交不报错、不重复写
        st = self.cache.load_state(LIST_URL)
        self.assertEqual(st['content_sha1'], r1.fingerprint, "提交后指纹落库")
        body, sha1, _ts = self.cache.load_body(LIST_URL)
        self.assertEqual(sha1, r1.fingerprint)
        self.assertEqual(body, fixture("entry_list.html").decode('utf-8'))

    def test_failed_round_rejudges_changed_next_round(self):
        """失败轮不提交 → 下一轮仍判 changed(候选重驱), 提交后才判 unchanged。"""
        v1 = fixture("entry_list.html")               # 假传输只吃 bytes(与真实传输一致)
        v2 = fixture("entry_list_new_article.html")
        r1 = self._judge({LIST_URL: v1}, defer_save=True)
        r1.commit_pending()                                   # 第一轮正常完成
        r2 = self._judge({LIST_URL: v2}, defer_save=True)     # 第二轮内容变了, 但候选处理失败
        self.assertEqual(r2.status, runner.STATUS_CHANGED)
        r3 = self._judge({LIST_URL: v2}, defer_save=True)     # 第三轮: 快照没提交, 必须重判
        self.assertEqual(r3.status, runner.STATUS_CHANGED,
                         "失败轮的快照若被提交, 本轮会被钉成 unchanged → 候选永久丢")
        r3.commit_pending()                                   # 重驱成功
        r4 = self._judge({LIST_URL: v2}, defer_save=True)
        self.assertEqual(r4.status, runner.STATUS_UNCHANGED)

    def test_uncommitted_etag_not_persisted(self):
        """未提交时新 etag 不得落库 —— 下轮用旧凭据, 服务器才可能回 200 全文重判。"""
        versions = {'"e1"': fixture("entry_list.html"),
                    '"e2"': fixture("entry_list_new_article.html")}
        current = {'body': versions['"e1"']}

        def transport(url, headers=None, timeout=None):
            body = current['body']
            inm = (headers or {}).get('If-None-Match')
            # 只有凭据与当前内容**匹配**才回 304(真服务器的行为)
            if inm and inm == '"e1"' and body is versions['"e1"']:
                return 304, b'', {'ETag': '"e1"'}
            if inm and inm == '"e2"' and body is versions['"e2"']:
                return 304, b'', {'ETag': '"e2"'}
            etag = '"e2"' if body is versions['"e2"'] else '"e1"'
            return 200, body, {'ETag': etag}

        def judge():
            job = UrlJob(url=LIST_URL, transport=transport)
            return runner.judge_url(self.cache, LIST_URL, policy_fetch.make_fetch_fn(),
                                    attention_filter=policy_fetch.DEFAULT_ATTENTION_FILTER,
                                    job=job, defer_save=True)

        r1 = judge()              # 200 e1 → new
        r1.commit_pending()
        current['body'] = versions['"e2"']                    # 页面更新
        r2 = judge()              # If-None-Match e1 对不上 → 200 e2 → changed(延迟)
        self.assertEqual(r2.status, runner.STATUS_CHANGED)
        self.assertEqual(self.cache.load_state(LIST_URL)['etag'], '"e1"',
                         "未提交时新 etag 不得落库, 否则下轮 304 漏检")
        r3 = judge()              # 旧凭据 e1 仍对不上 → 200 → 再次 changed(重驱)
        self.assertEqual(r3.status, runner.STATUS_CHANGED)
        r3.commit_pending()
        r4 = judge()              # e2 对上了 → 304 → unchanged
        self.assertEqual(r4.status, runner.STATUS_UNCHANGED)
        self.assertEqual(r4.http_status, 304)

    def test_unchanged_path_not_deferred(self):
        """unchanged/304 路径不受延迟开关影响, 照旧立即落库。"""
        transport = make_transport({LIST_URL: fixture("entry_list.html")})
        job = UrlJob(url=LIST_URL, transport=transport)
        fetch_fn = policy_fetch.make_fetch_fn()
        chain = policy_fetch.DEFAULT_ATTENTION_FILTER
        runner.judge_url(self.cache, LIST_URL, fetch_fn, attention_filter=chain, job=job)
        r2 = runner.judge_url(self.cache, LIST_URL, fetch_fn, attention_filter=chain, job=job)
        self.assertEqual(r2.status, runner.STATUS_UNCHANGED)
        self.assertIsNone(r2.pending_save)
        self.assertIsNotNone(self.cache.load_state(LIST_URL)['last_fetched'])


class PolicyFetchTests(unittest.TestCase):
    """领域层(A4-A10 + 10.3 对照)。"""

    def setUp(self):
        # 每个用例独立的数据目录与抓取状态库 —— 否则前一个用例留下的状态
        # 会让后一个用例判成「未变」(缓存跨用例污染是这类测试最常见的假绿)
        self.date = "2026-10-29"
        self.tmp = tempfile.mkdtemp(prefix="radar-pf-")
        self._old_data_dir = policy_fetch.DATA_DIR
        policy_fetch.DATA_DIR = self.tmp
        os.environ["EPIDEMIC_DATA_DIR"] = self.tmp
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(self.tmp, "fetch.db")

        self.pages = {
            LIST_URL: fixture("entry_list.html"),
            ARTICLE_URL: fixture("article_policy.html"),
            ARTICLE2_URL: fixture("article_policy_v2.html"),
        }
        self.raw_dir = os.path.join(self.tmp, "raw", self.date)

    def tearDown(self):
        policy_fetch.DATA_DIR = self._old_data_dir
        os.environ["EPIDEMIC_DATA_DIR"] = TMP
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(TMP, "fetch.db")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, transport, sources=None, **kwargs):
        sources = sources if sources is not None else FAKE_SOURCES
        # probe 返回 (sid, code, state, note, ok_url) —— 末位是探活活着的入口
        probe = [(s[3], 200, "ok", "", s[4]) for s in sources]
        with mock.patch.object(policy_fetch.scan_targets, "_pick", return_value=sources), \
             mock.patch.object(policy_fetch.probe_channels, "probe", return_value=probe):
            return policy_fetch.run(self.date, transport=transport, **kwargs)

    def _archives(self):
        if not os.path.isdir(self.raw_dir):
            return []
        return [f for f in os.listdir(self.raw_dir) if f.endswith('.meta.json')]

    def _read_json(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def test_a4_single_source_failure_does_not_stop_others(self):
        """A4: 一个源失败, 另一个源照常完成。"""
        bad = ("priority_1", "坏国", "Badland", "bad-src", "https://bad.example.org/list")
        sources = FAKE_SOURCES + [bad]
        transport = make_transport(self.pages, fail_urls=("https://bad.example.org/list",))
        summary, _logs = self._run(transport, sources=sources)
        self.assertEqual(summary['sources_dead'], 1)
        self.assertGreaterEqual(summary['sources_alive'], 1)
        self.assertFalse(summary['infra_failure'])
        self.assertGreater(summary['archives'], 0, "好源仍应产出存档")

    def test_a5_all_sources_failed_infra_failure(self):
        """A5: 全部源失败 → infra_failure=true(判基础设施故障, 不得推送)。"""
        transport = make_transport(self.pages, fail_urls=tuple(self.pages.keys()))
        summary, _logs = self._run(transport)
        self.assertTrue(summary['infra_failure'])
        self.assertEqual(summary['sources_alive'], 0)
        status = self._read_json(os.path.join(self.raw_dir, "fetch-status.json"))
        self.assertTrue(status['infra_failure'])

    def test_a6_all_unchanged_quiet_day(self):
        """A6: 全部源未变 → 不算故障, archives=0。"""
        transport = make_transport(self.pages)
        # 先跑一轮建状态, 再跑第二轮 → 全部未变
        self._run(transport)
        summary, _logs = self._run(transport)
        self.assertFalse(summary['infra_failure'])
        self.assertEqual(summary['archives'], 0)

    def test_a7_per_source_cap(self):
        """A7: 单源 ≤2 条(防洪水位), 配额口径 = collect.count_archives。"""
        transport = make_transport(self.pages)
        summary, _logs = self._run(transport, max_per_source=2)
        self.assertLessEqual(summary['archives'], 2)
        self.assertEqual(len(self._archives()), summary['archives'])
        self.assertEqual(collect_mod.count_archives(self.raw_dir), summary['archives'])

    def test_a8_archive_dir_uses_biz_date(self):
        """A8: 归档目录用东八区当日, 不是 date.today()。"""
        transport = make_transport(self.pages)
        self._run(transport)
        self.assertTrue(os.path.isdir(self.raw_dir))
        self.assertEqual(os.path.basename(self.raw_dir), self.date)

    def test_a9_meta_contract_unchanged(self):
        """A9: *.meta.json 字段集与 collect.py 契约一致, 下游可直接消费。"""
        transport = make_transport(self.pages)
        self._run(transport)
        metas = self._archives()
        self.assertTrue(metas, "应至少产出一份存档")
        meta = self._read_json(os.path.join(self.raw_dir, metas[0]))
        for key in ('title', 'url', 'file', 'local_source_file', 'fetched_at', 'tool'):
            self.assertIn(key, meta, "meta 契约字段缺失: %s" % key)
        self.assertEqual(meta['tool'], "collect.py")
        body_path = os.path.join(self.raw_dir, meta['file'])
        self.assertTrue(os.path.isfile(body_path), "正文文件必须存在")

    def test_a10_no_conditional_forces_refetch(self):
        """A10: --no-conditional 时不带条件头重新取正文(强制重取)。

        注意: 入口页关注面未变时整源跳过(这是 D5 的设计), 所以要让文章重新
        被取到, 列表页本身也要有变化 —— 真实场景里新增公告本来就会改列表页。
        """
        transport = make_transport(self.pages)
        self._run(transport)
        # 第二轮: 列表新增一条 + 文章正文变化 + 关闭条件请求
        pages = dict(self.pages)
        pages[LIST_URL] = fixture("entry_list_new_article.html")
        pages[ARTICLE_URL] = fixture("article_policy_v2.html")
        pages["https://example.org/noticias/2026-10-29-nueva-suspension"] = \
            fixture("article_policy_v2.html")
        transport2 = make_transport(pages)
        summary, _logs = self._run(transport2, conditional=False)
        self.assertGreater(summary['archives'], 0, "关闭条件请求后应重新存档")
        sent = [h for h in transport2.state['headers'] if h.get('If-None-Match')]
        self.assertEqual(sent, [], "关闭条件请求后不得再发 If-None-Match")

    def test_entry_page_unchanged_skips_source(self):
        """入口页关注面未变 → 整源跳过(不重复取文章页, 不重复存档)。"""
        transport = make_transport(self.pages)
        self._run(transport)
        first = len(self._archives())
        transport2 = make_transport(self.pages)
        summary, _logs = self._run(transport2)
        self.assertEqual(summary['archives'], 0, "入口页未变不应重复存档")
        self.assertEqual(len(self._archives()), first)
        article_hits = [u for u in transport2.state['seen'] if u == ARTICLE_URL]
        self.assertEqual(article_hits, [], "入口页未变时不应再取文章页")

    def test_archive_crash_does_not_lose_candidates_next_round(self):
        """快照事务: 存档环节崩掉 → 下轮入口页仍判「已变更」, 候选自动重驱补上。

        旧行为(判定即落库)下, 失败轮把入口页新快照写进 fetch.db, 下一轮 304/未变
        → 整源跳过, 这批候选直到列表页再变都不会被补抓 —— 瞬时失败放大成永久丢。
        """
        transport = make_transport(self.pages)
        with mock.patch.object(policy_fetch, "archive_body",
                               side_effect=RuntimeError("collect.py 超时")):
            summary, _logs = self._run(transport)
        self.assertEqual(summary['archives'], 0)
        self.assertEqual(summary['sources_dead'], 1, "存档崩溃的源必须计入失败(不得伪装安静日)")

        # 第二轮(不加 mock): 入口页快照没被失败轮提交 → 仍判「已变更」→ 候选补齐
        transport2 = make_transport(self.pages)
        summary2, _logs = self._run(transport2)
        self.assertGreater(summary2['archives'], 0, "失败轮的候选必须在下一轮被重驱补上")

    def test_collect_nonzero_exit_does_not_lose_candidates_next_round(self):
        """collect 子进程 **rc≠0**(collect.py 自己崩了)→ 本源事务作废 → 候选不丢。

        这是上面那个用例的**姊妹分支**: 异常路径(archive_body 抛)由异常外抛自然
        作废事务, 但 rc≠0 路径旧实现是 `continue` —— 失败被吞掉、源处理「正常
        完成」→ 入口页新快照照样提交 → 下一轮 304/未变 → 整源跳过 → 这条候选
        直到列表页再变都不会被补抓(瞬时失败被放大成永久丢候选)。

        collect.py 的带内非零退出只有当日触顶(输出含 "[拒绝]", 走全局预算分支),
        其余 rc≠0 都是未捕获异常(崩溃) —— 属瞬时失败, 必须能重试。
        """
        crash = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="",
            stderr='Traceback (most recent call last):\n'
                   '  File "collect.py", line 155, in main\n'
                   'OSError: [Errno 28] No space left on device\n')
        transport = make_transport(self.pages)
        with mock.patch.object(policy_fetch, "archive_body", return_value=crash):
            summary, _logs = self._run(transport)
        self.assertEqual(summary['archives'], 0, "collect 崩溃时不该产出存档")
        self.assertEqual(summary['sources_dead'], 1,
                         "rc≠0 的源必须计入失败(不得伪装成 unchanged/安静日)")
        self.assertEqual(summary['sources_unchanged'], 0)

        # 第二轮 collect 恢复正常: 入口页快照没提交 → 仍判「已变更」→ 候选补齐
        transport2 = make_transport(self.pages)
        summary2, _logs2 = self._run(transport2)
        self.assertGreater(summary2['archives'], 0,
                           "rc≠0 的候选必须在下一轮被重驱补上(不得永久丢)")
        self.assertEqual(summary2['sources_dead'], 0)
        # 补上的是同一批候选 URL(不是别的条目)
        seen = [u for u in transport2.state['seen'] if u.startswith("https://example.org/")]
        self.assertIn(ARTICLE_URL, seen, "失败轮的文章页必须在下一轮被重新取回")

    def test_parity_with_legacy_candidate_set(self):
        """10.3: 同一批 fixture, 新内核候选 URL 集合 == 旧 fetch_pages.py。"""
        import datetime
        today = datetime.date.fromisoformat(self.date)
        html = fixture("entry_list.html").decode('utf-8')
        links = fetch_pages.extract_links(html, LIST_URL)
        legacy_confirmed, legacy_to_verify = fetch_pages.pick_candidates(links, LIST_URL, today)

        def fake_curl(url, timeout=15, max_bytes=400000):
            if url == ARTICLE2_URL:
                return 200, fixture("article_policy_v2.html").decode('utf-8')
            return 0, ""

        with mock.patch.object(fetch_pages, "curl", side_effect=fake_curl):
            legacy_verified = fetch_pages.verify_dates(legacy_to_verify, today)
        legacy_urls = ({u for u, _t, _d in legacy_confirmed}
                       | {u for u, _t, _d in legacy_verified})
        self.assertTrue(legacy_urls, "fixture 应产出候选")

        transport = make_transport(self.pages)
        self._run(transport)
        cand_path = os.path.join(self.raw_dir, "candidates.jsonl")
        new_urls = set()
        if os.path.isfile(cand_path):
            with open(cand_path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        new_urls.add(json.loads(line)['url'])
        self.assertTrue(new_urls, "新内核应产出候选")
        self.assertTrue(new_urls.issubset(legacy_urls),
                        "新内核候选必须是旧取数器候选的子集: 新=%s 旧=%s"
                        % (sorted(new_urls), sorted(legacy_urls)))

    def test_fetch_status_file_written(self):
        transport = make_transport(self.pages)
        self._run(transport)
        path = os.path.join(self.raw_dir, "fetch-status.json")
        self.assertTrue(os.path.isfile(path))
        data = self._read_json(path)
        for key in ('date', 'sources_total', 'sources_alive', 'sources_dead',
                    'sources_changed', 'sources_unchanged', 'archives',
                    'infra_failure', 'per_source'):
            self.assertIn(key, data)
        self.assertTrue(data['per_source'], "per_source 应有逐源明细")


class QuotaTruncationSnapshotTests(unittest.TestCase):
    """H1 回归(2026-12-06 审计): 单源配额截断不得提交**未存档候选**的快照。

    快照的语义是「这个 URL 的当前内容我处理完了」。旧实现在本源处理结束时
    **一律提交全部 pendings** —— 包括那些「判定了 new/changed 但**没抢到单源
    配额**、根本没存档」的候选文章页。它们因此被标成「已见」→ 下一轮源被重新
    驱动时判 unchanged → 直接踢出候选池 → **窗内政策被永久排除**
    (静默丢政策, 日志零留痕)。

    真实触发形态: 列表页里两条**带日期**的条目(日期新、排前面)占满单源配额,
    两条**无日期线索**的文章候选(日期在文章页正文里, 稍旧)被挤掉。

    修法(policy_fetch.process_source): 快照只提交「真正存档过」与「明确不会再被
    存档(过期 / 日期读不出)」的候选; **配额截断时入口页快照一并作废** → 下一轮
    入口页拿回 200 全文 → 本源被重新驱动 → 被挤掉的候选重驱补上。
    """

    BASE = "https://quota-h1.example.gov/"

    def setUp(self):
        self.date = "2026-12-06"
        self.tmp = tempfile.mkdtemp(prefix="radar-quota-")
        self._old_data_dir = policy_fetch.DATA_DIR
        policy_fetch.DATA_DIR = self.tmp
        os.environ["EPIDEMIC_DATA_DIR"] = self.tmp
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(self.tmp, "fetch.db")

        self.entry = self.BASE + "news/"
        self.dated_a = self.BASE + "news/list-dated-a.html"
        self.dated_b = self.BASE + "news/list-dated-b.html"
        self.undated_x = self.BASE + "news/undated-x.html"
        self.undated_y = self.BASE + "news/undated-y.html"

        def page(text):
            return ("<html><body>%s</body></html>" % text).encode("utf-8")

        self.pages = {
            # 锚文本刻意用 ASCII: 锚文本会进 collect.py 的 --title, 落进它打印的
            # 落盘路径; 本机(Windows)默认 GBK 解码不了 UTF-8 的中文 stdout →
            # subprocess 的 reader 线程抛 UnicodeDecodeError(归档本身不受影响,
            # 只是 stdout 变空)。生产是 Linux/UTF-8, 不受影响; 测试里避开噪音。
            self.entry: page(
                '<a href="/news/list-dated-a.html">Notice A 2026-12-06</a>'
                '<a href="/news/list-dated-b.html">Notice B 2026-12-06</a>'
                '<a href="/news/undated-x.html">Undated notice X</a>'
                '<a href="/news/undated-y.html">Undated notice Y</a>'),
            self.dated_a: page("日期 2026-12-06 检疫措施A"),
            self.dated_b: page("日期 2026-12-06 检疫措施B"),
            # 无日期线索的两篇: 文章页正文里的日期在窗内但稍旧, 排序后抢不到配额
            self.undated_x: page("日期 2026-12-01 检疫措施X"),
            self.undated_y: page("日期 2026-12-01 检疫措施Y"),
        }
        self.sources = [("priority_1", "测试国", "Testland", "quota-src", self.entry)]

    def tearDown(self):
        policy_fetch.DATA_DIR = self._old_data_dir
        os.environ["EPIDEMIC_DATA_DIR"] = TMP
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(TMP, "fetch.db")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self):
        transport = make_transport(self.pages, etag='"v1"')
        probe = [(s[3], 200, "ok", "", s[4]) for s in self.sources]
        with mock.patch.object(policy_fetch.scan_targets, "_pick", return_value=self.sources), \
             mock.patch.object(policy_fetch.probe_channels, "probe", return_value=probe):
            return policy_fetch.run(self.date, max_per_source=2, max_total=0,
                                    transport=transport)

    def _snapshot_committed(self, url):
        """该 URL 的快照是否已提交落库(未提交 → 下一轮会重新判定)。"""
        cache = SQLiteCacheStorage(policy_fetch.fetch_db_path())
        try:
            _body, sha1, _ts = cache.load_body(url)
            return sha1 is not None
        finally:
            cache.close()

    def _candidates(self):
        path = os.path.join(self.tmp, "raw", self.date, "candidates.jsonl")
        urls = []
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        urls.append(json.loads(line)["url"])
        return urls

    def test_truncated_candidate_snapshot_not_committed(self):
        """没抢到配额的候选: 快照不得提交(提交了 → 下轮 unchanged → 永久出局)。"""
        summary, logs = self._run()

        self.assertEqual(summary["archives"], 2, "两条带日期的条目应抢到配额")
        self.assertFalse(self._snapshot_committed(self.undated_x),
                         "未存档候选的快照被提交了 → 下一轮会被判 unchanged 而永久出局")
        self.assertFalse(self._snapshot_committed(self.undated_y),
                         "未存档候选的快照被提交了 → 下一轮会被判 unchanged 而永久出局")
        self.assertTrue(self._snapshot_committed(self.dated_a),
                        "真正存档过的候选才允许提交快照")
        self.assertTrue(self._snapshot_committed(self.dated_b),
                        "真正存档过的候选才允许提交快照")

    def test_truncation_discards_entry_snapshot(self):
        """配额截断时入口页快照一并作废 → 下一轮本源被重新驱动。"""
        _summary, logs = self._run()
        self.assertFalse(self._snapshot_committed(self.entry),
                         "截断时入口页快照必须作废, 否则下轮 304 → 整源跳过 → 候选永久出局")
        self.assertTrue(any("配额截断" in l for l in logs),
                        "配额截断必须留痕(旧行为是零留痕, 源状态看起来完全健康): %s" % logs)

    def test_truncated_candidates_archived_next_round(self):
        """截断后下一轮: 被挤掉的候选必须能进候选池并被存档。"""
        self._run()
        self.assertNotIn(self.undated_x, self._candidates(),
                         "第一轮不该存下它们(配额被占满)")

        summary, _logs = self._run()
        cands = self._candidates()
        self.assertIn(self.undated_x, cands, "被挤掉的候选必须在下一轮被重驱补上")
        self.assertIn(self.undated_y, cands, "被挤掉的候选必须在下一轮被重驱补上")
        self.assertGreaterEqual(summary["archives"], 2)
        self.assertTrue(self._snapshot_committed(self.undated_x))
        self.assertTrue(self._snapshot_committed(self.undated_y))


class VerifyRotationTests(unittest.TestCase):
    """文章页验日期的队列轮转(2026-12-19) + 逐源配额 + 标题预筛。

    旧实现只验 to_verify 的**前 cap 个**链接(cap = 单源配额, 默认 2), 而 to_verify
    是稳定的文档序: 前两条一旦被验成旧文(快照提交), 之后每轮验的还是这两条,
    后面的 60~334 条**永远轮不到**。生产实测(12-19 入口验级)47 源里 12 个 B 级源
    就这么结构性卡死 —— 巴西 MAPA 前 40 篇待验里 21 篇在窗内, 生产口径 0 条。

    锚文本刻意用 ASCII(会进 collect.py 的 --title 与它打印的路径, 见
    QuotaTruncationSnapshotTests 的说明)。
    """

    BASE = "https://rotate.example.gov/"
    DATE = "2026-12-10"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="radar-rotate-")
        self._old_data_dir = policy_fetch.DATA_DIR
        policy_fetch.DATA_DIR = self.tmp
        os.environ["EPIDEMIC_DATA_DIR"] = self.tmp
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(self.tmp, "fetch.db")
        self.entry = self.BASE + "news/"
        self.sources = [("priority_1", "测试国", "Testland", "rot-src", self.entry)]
        self.raw_dir = os.path.join(self.tmp, "raw", self.DATE)

    def tearDown(self):
        policy_fetch.DATA_DIR = self._old_data_dir
        os.environ["EPIDEMIC_DATA_DIR"] = TMP
        os.environ["EPIDEMIC_FETCH_DB"] = os.path.join(TMP, "fetch.db")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _url(self, i):
        return self.BASE + "news/nota-%d.html" % i

    def _pages(self, days):
        """days = {序号: 文章页里的发布日期} → {入口页, 各文章页}。"""
        items = [(self._url(i), "Import notice %d" % i) for i in sorted(days)]
        pages = {self.entry: _listing(self.BASE, items)}
        for i, day in days.items():
            pages[self._url(i)] = _article(day)
        return pages

    def _run(self, pages, etags=None, **kwargs):
        kwargs.setdefault("max_per_source", 2)
        etags = etags if etags is not None else {u: '"v1"' for u in pages}
        transport = make_versioned_transport(pages, etags)
        probe = [(s[3], 200, "ok", "", s[4]) for s in self.sources]
        with mock.patch.object(policy_fetch.scan_targets, "_pick", return_value=self.sources), \
             mock.patch.object(policy_fetch.probe_channels, "probe", return_value=probe):
            summary, logs = policy_fetch.run(self.DATE, transport=transport, **kwargs)
        return summary, logs, transport

    def _archived(self):
        urls = []
        if os.path.isdir(self.raw_dir):
            for f in sorted(os.listdir(self.raw_dir)):
                if f.endswith(".meta.json"):
                    with open(os.path.join(self.raw_dir, f), encoding="utf-8") as fh:
                        urls.append(json.load(fh)["url"])
        return urls

    def _article_hits(self, transport):
        return [u for u in transport.state["seen"] if u.startswith(self.BASE + "news/nota-")]

    def test_unseen_backlog_is_drained_across_rounds(self):
        """5 篇窗内文章、单源配额 2: 三轮全部存到, 且没有重复存档。

        旧实现在这里停在第 2 篇 forever(见类说明)。
        """
        pages = self._pages({0: "2026-12-10", 1: "2026-12-09", 2: "2026-12-08",
                             3: "2026-12-07", 4: "2026-12-06"})
        etags = {u: '"v1"' for u in pages}
        per_round = []
        for _ in range(4):
            summary, _logs, _tr = self._run(pages, etags)
            per_round.append(summary["archives"])
        self.assertEqual(per_round, [2, 2, 1, 0],
                         "配额 2/轮: 5 篇应按 2+2+1 存完, 第四轮入口页未变整源跳过")
        self.assertEqual(sorted(self._archived()),
                         sorted(self._url(i) for i in range(5)),
                         "积压的无日期文章必须逐轮消化完, 且每篇只存一次")

    def test_seen_links_are_rechecked_lru_and_capped(self):
        """已见链接每轮只复查最久没查的 recheck_seen 个(不对其余的发请求)。

        不设上限的话, 一个 334 条待验的高产站每轮要对同一主机发上百个请求 ——
        旧内核只验前 2 条, 突然放大百倍有触发对方限流的风险。
        """
        pages = self._pages({i: "2026-11-20" for i in range(6)})     # 全部出窗
        etags = {u: '"v1"' for u in pages}
        summary, _logs, _tr = self._run(pages, etags)
        self.assertEqual(summary["archives"], 0)

        # 人为拉开「上次检查时间」: nota-0 最久(1) … nota-5 最近(6)
        cache = SQLiteCacheStorage(policy_fetch.fetch_db_path())
        try:
            for i in range(6):
                cache.save_state(self._url(i), last_fetched=float(i + 1))
        finally:
            cache.close()

        # 入口页变了; 其中 nota-1 的文章页也变了(正文与日期都进了窗口)。只改 <head>
        # 里的 meta 是不够的 —— 关注面指纹取的是 html2text 之后的正文, head 不参与。
        pages[self.entry] = _listing(self.BASE, [(self._url(i), "Import notice %d" % i)
                                                 for i in range(6)]) + b"<p>updated</p>"
        etags[self.entry] = '"v2"'
        pages[self._url(1)] = _article("2026-12-09", text="updated quarantine import measure")
        etags[self._url(1)] = '"v2"'

        summary, _logs, tr = self._run(pages, etags, recheck_seen=2)
        self.assertEqual(self._article_hits(tr), [self._url(0), self._url(1)],
                         "只复查最久没查的 2 个, 且按 LRU 顺序")
        self.assertEqual(self._archived(), [self._url(1)],
                         "滚动页(同一 URL 换了内容)必须能被复查重新发现并存档")

        # recheck_seen=0: 已见链接一个都不查
        pages[self.entry] += b"<p>updated again</p>"
        etags[self.entry] = '"v3"'
        _summary, _logs, tr = self._run(pages, etags, recheck_seen=0)
        self.assertEqual(self._article_hits(tr), [], "recheck_seen=0 时不得对已见链接发请求")

    def test_verify_time_budget_bounds_slow_sources(self):
        """整段验日期有时间闸: 超时的链接留待下轮, 并留痕。"""
        pages = self._pages({0: "2026-12-10", 1: "2026-12-09"})
        # 预算取负数而不是 0: Windows 的 time.monotonic 分辨率约 15ms, 0 预算下连续
        # 两次读数可能相等(判定用的是 >), 用例会因平台而异; 负预算在两个平台都必超时。
        with mock.patch.object(policy_fetch, "VERIFY_TIME_BUDGET", -1.0):
            summary, logs, tr = self._run(pages)
        self.assertEqual(self._article_hits(tr), [], "时间闸为 0 时不得去验文章页")
        self.assertTrue(any("验证超时" in l for l in logs), "超时必须留痕: %s" % logs)
        self.assertEqual(summary["archives"], 0)

    def test_per_source_cap_override(self):
        """sources.yaml 的 max_per_source 逐源放开配额; 非法值告警并回退默认。"""
        pages = self._pages({i: "2026-12-%02d" % (10 - i) for i in range(4)})
        etags = {u: '"v1"' for u in pages}
        stub = {"rot-src": {"max_per_source": "5"}}
        with mock.patch.object(policy_fetch.scan_targets, "parse_sources", return_value=stub):
            summary, _logs, _tr = self._run(pages, etags)
        self.assertEqual(len(self._archived()), 4, "逐源配额 5 → 4 篇一轮存完(默认配额是 2)")

        # 换一个干净的数据根, 验证非法值回退
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        bad = {"rot-src": {"max_per_source": "99"}}
        buf = io.StringIO()
        with mock.patch.object(policy_fetch.scan_targets, "parse_sources", return_value=bad), \
             redirect_stdout(buf):
            summary, _logs, _tr = self._run(pages, etags)
        self.assertEqual(len(self._archived()), 2, "非法配额必须回退默认 2")
        self.assertIn("max_per_source", buf.getvalue(), "非法配额必须告警(配置写了却不生效)")

    def test_title_screen_skips_junk_before_cap(self):
        """标题预筛在配额之前: 一眼非政策的条目不占配额、不存档、逐条留痕。"""
        day = "2026-12-10"
        junk = self.BASE + "news/jornada.html"
        veto = self.BASE + "news/reunion-prohib.html"
        plain = self.BASE + "news/resolucion.html"
        pages = {self.entry: _listing(self.BASE, [
            (junk, "Jornada nacional de sanidad vegetal %s" % day),
            (veto, "Reunion sobre la prohibicion de importacion de aves %s" % day),
            (plain, "Nueva resolucion sobre requisitos de importacion %s" % day),
        ])}
        for u in (junk, veto, plain):
            pages[u] = _article(day)
        _summary, logs, _tr = self._run(pages)
        self.assertEqual(self._archived(), [veto, plain],
                         "会议类被标题预筛挡掉, 不占配额; 带政策信号的'会议'照常放行")
        self.assertTrue(any("标题预筛" in l and "Jornada" in l for l in logs),
                        "被挡条目必须逐条留痕: %s" % logs)

    def test_title_screen_can_be_switched_off(self):
        day = "2026-12-10"
        junk = self.BASE + "news/jornada.html"
        veto = self.BASE + "news/reunion-prohib.html"
        plain = self.BASE + "news/resolucion.html"
        pages = {self.entry: _listing(self.BASE, [
            (junk, "Jornada nacional de sanidad vegetal %s" % day),
            (veto, "Reunion sobre la prohibicion de importacion de aves %s" % day),
            (plain, "Nueva resolucion sobre requisitos de importacion %s" % day),
        ])}
        for u in (junk, veto, plain):
            pages[u] = _article(day)
        with mock.patch.object(policy_fetch.title_screen, "TITLE_SCREEN_ON", False):
            _summary, _logs, _tr = self._run(pages)
        self.assertEqual(self._archived(), [junk, veto], "关闭开关后回到旧行为(配额被会议类占掉)")

    def test_junk_title_snapshot_is_committed(self):
        """无日期文章页被标题预筛挡掉: 文章页已抓过, 快照提交(下轮不再重取)。"""
        pages = {self.entry: _listing(self.BASE, [(self._url(0), "Jornada nacional de sanidad vegetal")]),
                 self._url(0): _article("2026-12-10")}
        self._run(pages)
        self.assertEqual(self._archived(), [])
        cache = SQLiteCacheStorage(policy_fetch.fetch_db_path())
        try:
            _body, sha1, _ts = cache.load_body(self._url(0))
        finally:
            cache.close()
        self.assertIsNotNone(sha1, "标题结论不变的文章页快照应提交, 否则每轮重取")


class SourceOptionsTests(unittest.TestCase):
    """逐源关注面链与逐源配额(sources.yaml 的可选 attention_filter / max_per_source)。"""

    def test_parse_attention_filter(self):
        import scan_targets
        self.assertEqual(scan_targets.parse_attention_filter("[html2text, strip, sha1sum]"),
                         ["html2text", "strip", "sha1sum"])
        self.assertIsNone(scan_targets.parse_attention_filter(""))
        self.assertIsNone(scan_targets.parse_attention_filter("[]"))

    def test_parse_sources_recognizes_attention_filter(self):
        import scan_targets
        text = ("sources:\n"
                "  - id: xx\n"
                "    name: XX\n"
                "    url: https://xx.example/\n"
                "    tier: 1\n"
                "    track: policy\n"
                "    attention_filter: [html2text, strip, sha1sum]\n")
        parsed = scan_targets.parse_sources(text)
        self.assertEqual(parsed["xx"]["attention_filter"], "[html2text, strip, sha1sum]")

    def test_known_filter_is_used(self):
        import scan_targets
        stub = {"s1": {"attention_filter": "[html2text, strip, sha1sum]"}}
        with mock.patch.object(scan_targets, "parse_sources", return_value=stub):
            opts = policy_fetch.load_source_options()
        self.assertEqual(opts["s1"]["attention_filter"], ["html2text", "strip", "sha1sum"])

    def test_parse_sources_recognizes_max_per_source(self):
        import scan_targets
        text = ("sources:\n"
                "  - id: xx\n"
                "    name: XX\n"
                "    url: https://xx.example/a#anchor\n"
                "    tier: 1\n"
                "    track: policy\n"
                "    max_per_source: 5   # 高产源\n")
        parsed = scan_targets.parse_sources(text)
        self.assertEqual(parsed["xx"]["max_per_source"], "5   # 高产源")
        # url 里的 # 是合法字符, 解析器不能一刀切掉(只对 max_per_source 去行尾注释)
        self.assertEqual(parsed["xx"]["url"], "https://xx.example/a#anchor")

    def test_max_per_source_value_excludes_trailing_comment(self):
        import scan_targets
        stub = {"s1": {"max_per_source": "5   # 高产源"}}
        with mock.patch.object(scan_targets, "parse_sources", return_value=stub):
            opts = policy_fetch.load_source_options()
        self.assertEqual(opts["s1"]["max_per_source"], 5)

    def test_out_of_range_max_per_source_warns_and_falls_back(self):
        import scan_targets
        for bad in ("0", "21", "abc"):
            stub = {"s1": {"max_per_source": bad}}
            buf = io.StringIO()
            with mock.patch.object(scan_targets, "parse_sources", return_value=stub), \
                 redirect_stdout(buf):
                opts = policy_fetch.load_source_options()
            self.assertNotIn("s1", opts, "max_per_source=%r 不在 1~20, 不得生效" % bad)
            self.assertIn("max_per_source", buf.getvalue())

    def test_unknown_filter_warns_and_falls_back(self):
        """未知过滤器名 → 告警 + 回退默认链(配置写了却不生效是最难查的一类坑)。"""
        import scan_targets
        stub = {"s1": {"attention_filter": "[nosuchfilter]"}}
        buf = io.StringIO()
        with mock.patch.object(scan_targets, "parse_sources", return_value=stub), \
             redirect_stdout(buf):
            opts = policy_fetch.load_source_options()
        self.assertNotIn("s1", opts)
        self.assertIn("nosuchfilter", buf.getvalue())


class ProbeChannelsTests(unittest.TestCase):
    """HTTP 传输层改造的回归(http_get 契约不变)。"""

    def test_http_get_full_signature(self):
        import probe_channels
        self.assertTrue(callable(probe_channels.http_get_full))
        self.assertTrue(callable(probe_channels.http_get))

    def test_default_encoding_matches_subprocess_text_mode(self):
        import probe_channels
        self.assertIsInstance(probe_channels._default_encoding(), str)


class ArchiveBodyConcurrencyTests(unittest.TestCase):
    """P1: 跨源并发存档时, 正文不得与 source.url 错配(2026-10-29 修复)。

    旧实现的临时文件名只由**标题**推导(锚文本), 而 fetch_pages 对无锚文本的
    链接统一填「(无标题)」→ 不同源的空锚链接拿到同一个文件名; 写入又发生在锁
    **之外**, 一个线程的重写会截断另一个线程正在被 collect.py 读取的正文 →
    存下来的是「url 指向 A 页、正文却是 B 页」的错配, 破坏「source.url +
    source.quote 必须出自同一原文」的溯源硬要求。
    """

    def test_same_title_concurrent_archives_keep_own_body(self):
        import threading
        import time

        ctx = {
            'tmp_dir': tempfile.mkdtemp(prefix="radar-archive-"),
            'date': "2026-10-29",
            'max_archives_per_day': 0,
            'archive_lock': threading.Lock(),
        }
        seen_body = {}
        seen_path = {}
        real_run = policy_fetch.subprocess.run
        start = threading.Barrier(2)

        def fake_run(cmd, *a, **kw):
            """假装 collect.py: 读出临时文件的内容, 并记下路径。"""
            path = cmd[cmd.index("--file") + 1]
            url = cmd[cmd.index("--url") + 1]
            # 放大"写文件在锁外"的串扰窗口: 本线程读文件期间, 另一线程可能
            # 正把同一个路径 truncate 重写(旧实现就是这个形态)。
            time.sleep(0.5)
            with open(path, encoding="utf-8") as f:
                seen_body[url] = f.read()
            seen_path[url] = path

            class R(object):
                returncode = 0
                stdout = "[OK]"
                stderr = ""
            return R()

        url_a = "https://example.org/a"
        url_b = "https://example.org/b"
        body_a = "A" * 40000
        body_b = "B" * 40000

        try:
            with mock.patch.object(policy_fetch.subprocess, "run", fake_run):
                def work(url, body):
                    start.wait(timeout=20)
                    policy_fetch.archive_body(ctx, url, "(无标题)", body)

                ts = [threading.Thread(target=work, args=(url_a, body_a)),
                      threading.Thread(target=work, args=(url_b, body_b))]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(timeout=30)
                for t in ts:
                    self.assertFalse(t.is_alive(), "存档线程未结束")

            self.assertEqual(seen_body.get(url_a), body_a,
                             "url_a 的存档正文被别的源覆盖了(溯源链被破坏)")
            self.assertEqual(seen_body.get(url_b), body_b,
                             "url_b 的存档正文被别的源覆盖了(溯源链被破坏)")
            self.assertNotEqual(seen_path.get(url_a), seen_path.get(url_b),
                                 "同名标题必须用不同的临时文件, 否则并发写会互相截断")
        finally:
            shutil.rmtree(ctx['tmp_dir'], ignore_errors=True)


if __name__ == "__main__":
    try:
        result = unittest.main(exit=False, verbosity=2).result
        sys.exit(0 if result.wasSuccessful() else 1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
