#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""疫见全球 · 标题级确定性预筛(2026-12-19 引入) —— 存档前挡掉"一眼就不是政策"的条目。

为什么要有一道标题预筛(生产实测 2026-11-13 ~ 12-19, 604 份去重候选):
  国别源 422 份候选里只有 60 份入库(14%)。其余是农业部综合新闻 —— 会议/培训班/
  表彰/统计发布/补贴计划/执法个案。它们既要占**单源存档配额**(最好的源因此天天
  触顶: uk-defra 15 天里 12 天、uy-mgap 10 天、ar-senasa 7 天), 又要各烧一次
  LLM 调用。其中 ru-fsvps(56 份 → 0 入库)、kz-agri(57 份 → 0)整月零产出。

取向上与 extract_records 的"非政策筛查"一致, 但这边**在存档之前**、只看标题:
  · 命中「非政策信号」且**不命中**「政策信号」→ 判非政策, 不存档(留痕 search-log);
  · 两个信号都命中 → **放行**(宁可多烧一次调用, 不误杀真政策 —— 误杀是静默丢政策,
    放过只是多一次调用);
  · 政策信号表刻意写得很宽(import/export/vacuna/campaña/会议里带"措施"…): 只要标题
    沾到检疫或措施的字眼, 一律交给下游。非政策信号只收**强事件词**(会议/表彰/
    统计/执法个案…), 不收模棱两可的词(deadline、campaign、agreement 这类两边都有的
    一律不收 —— 与 scope_guard「检疫信号只能是检疫专有词」同一条纪律)。

词表在生产数据上回测过(同窗口 604 份去重候选): 入库的 65 条**零误杀**; 被模型拒收的
356 条挡掉 116 条(33%)。新增语种的源时, 先看它被拒的标题长什么样再补词; 拿不准的词
**不要加**。关闭开关: POLICY_TITLE_SCREEN=0。
"""
import os
import re

TITLE_SCREEN_ON = os.environ.get("POLICY_TITLE_SCREEN", "1") not in ("0", "false", "no")

# ---- 非政策信号(强事件词): 命中其一且无政策信号 → 不存档 ----
_EN = (
    r"\bstatistical\b", r"\bstatistics\b", r"\bcensus\b", r"price index",
    r"gender pay gap", r"awards? day\b", r"\bawarded\b", r"student of the year",
    r"recognition award", r"\bconference\b", r"speech at\b", r"ministers? visit",
    r"study tour", r"innovation visit", r"industry visits?", r"reflects on",
    r"call for experts", r"call for (discussion papers|contributions)",
    r"virtual meeting", r"\bmeetings?\b", r"\bwebinar\b", r"\bworkshops?\b",
    r"\bseminars?\b", r"training course", r"\bpodcast\b", r"\bcontest\b",
    r"photo(graphic)? competition", r"letters? of offer", r"scheme offers",
    r"grant scheme",
)
# 西班牙语 / 葡萄牙语(拉美部委新闻的高频事件词)
_ES = (
    r"\breuni[oó]n", r"\bjornadas?\b", r"\btalleres\b", r"\btaller\b", r"\bcursos\b",
    r"\bcurso\b", r"\bconcurso", r"entrega de reconocimientos?", r"celebraci[oó]n",
    r"\bcenso\b", r"\bencuestas?\b", r"\bsimposio\b", r"\bseminario\b", r"\bdiplomado\b",
    r"\bfiesta\b", r"\bferia\b", r"\bforo\b", r"\bexpo\b", r"simulacro",
    r"divulgaci[oó]n", r"serie educativa", r"convenio", r"memor[aá]ndum de entendimiento",
    r"\ballianzas?\b", r"mesa de trabajo", r"misi[oó]n oficial",
    r"cooperaci[oó]n (internacional|agropecuaria|t[eé]cnica)", r"inversi[oó]n de",
    r"\bcr[eé]ditos?\b", r"\bjornada\b",
)
# 日文(农水省记者发布)
_JA = (
    "表彰", "受賞", "コンテスト", "シンポジウム", "公募", "キャンペーン", "結果を公表",
    "報告書", "開催します", "プロジェクト", "発足", "ビデオメッセージ", "コンソーシアム",
    "遺伝子解析", "会議", "フォーラム", "勉強会", "講習",
)
# 俄文(俄兽医局: 执法个案与日常业务统计为主)
_RU = (
    r"выявлен", r"нарушени", r"предостережени", r"предписани", r"оформлен", r"декларац",
    r"недостоверн", r"ответственност", r"\bрейд", r"проконтролирован", r"досмотр",
    r"отгружен", r"заявок", r"приняла участие", r"\bанонс\b", r"\bсуд\b",
    r"аннулирован", r"конференц", r"форум",
)
# 哈萨克文(农业部新闻)
_KZ = (
    r"кездест", r"танысты", r"ұсынды", r"[іи]ске қосыл", r"артты", r"өндірілді", r"бөлді",
    r"награда", r"марапат", r"жәрмеңке", r"Еңбек адамы", r"санағы", r"инвестиция",
    r"қаржыландыр", r"субсидия", r"лизинг", r"форум", r"конференц", r"шараға қатыс",
    r"сайланд", r"жұмыс тобын құрады",
)
# 中文(省级 TBT 聚合站的会讯/栏目页; 数字两侧留不留空格都认)
_ZH = (r"委员会第\s*\d+\s*次会议", r"知识产权动态", r"技术壁垒与海外")

JUNK_PATTERNS = _EN + _ES + _JA + _RU + _KZ + _ZH

# ---- 政策信号(宽): 命中其一 → 永不判非政策 ----
_POLICY = (
    # 英文
    r"\bbans?\b", r"\bbanned\b", r"suspend", r"restrict", r"prohibit", r"\bimport",
    r"\bexport", r"quarantin", r"phytosanitar", r"sanitar", r"certificat", r"\bpermit",
    r"requirement", r"mandatory", r"obligator", r"\bdecree", r"resolution", r"regulat",
    r"regulatori", r"\border\b", r"\bzone", r"\bdisease", r"\bpests?\b", r"outbreak",
    r"\bborder", r"\binspect", r"\bstandard", r"protocol", r"emergency", r"declaration",
    r"vaccinat", r"confirmed", r"\bmeasure", r"\brules?\b", r"\bentry\b", r"trazabilidad",
    r"traceab", r"surveilla", r"comment period", r"consultation", r"designated",
    # 西班牙语 / 葡萄牙语
    r"prohib", r"suspend", r"restric", r"cuarentena", r"fitosanitari", r"sanitari[ao]\b",
    r"certificad", r"requisit", r"obligator", r"decreto", r"resoluci[oó]n", r"\bnorma",
    r"reglament", r"\bzona", r"enfermedad", r"\bplaga", r"alerta", r"vacuna", r"importa",
    r"exporta", r"\bmercado\b", r"\bentrada\b", r"frontera", r"inspecci", r"protocolo",
    r"emergencia", r"campa[ñn]a", r"erradicaci", r"control", r"moviliza", r"\bregla",
    r"disposici", r"obligatorio",
    # 日文
    "検疫", "禁止", "停止", "解除", "輸入", "輸出", "制限", "措置", "要請", "基準",
    "省令", "告示", "改正", "施行", "防疫", "患畜", "インフルエンザ", "合意", "緊急",
    "発生", "証明書", "ワクチン", "移動",
    # 俄文
    r"ограничен", r"запрет", r"запрещ", r"приостанов", r"временн", r"ввоз", r"вывоз",
    r"импорт", r"экспорт", r"карантин", r"фитосанитар", r"ветеринарн", r"сертикат",
    r"требован", r"постановлен", r"приказ", r"правил", r"указ", r"разреш", r"обязательн",
    r"введен", r"вступа", r"режим", r"зона", r"болезн", r"вспыш", r"вакцин", r"декрет",
    # 哈萨克文
    r"карантин", r"импорт", r"экспорт", r"ввоз", r"тыйым", r"шекте", r"тәртіп", r"ереже",
    r"қаулы", r"заң", r"реттел", r"ветеринария", r"сертификат", r"міндетті", r"белгілен",
    r"\baуру", r"зарарлы",
    # 中文
    "检疫", "禁", "暂停", "限制", "准入", "证书", "进口", "出口", "疫", "有害生物",
    "标准", "决议", "公告", "规程", "口岸", "规定", "要求", "生效", "恢复",
)

JUNK_SIGNALS = tuple(re.compile(p, re.I) for p in JUNK_PATTERNS)
POLICY_SIGNALS = tuple(re.compile(p, re.I) for p in _POLICY)


def title_is_junk(title):
    """标题是否"一眼非政策"。返回 (是否非政策, 命中的非政策信号, 命中的政策信号)。

    政策信号优先: 两个都命中 → 不是非政策(放行给下游)。开关关闭时恒不判非政策。
    """
    text = str(title or "")
    if not TITLE_SCREEN_ON or not text.strip():
        return False, "", ""
    hit = next((rx.pattern for rx in JUNK_SIGNALS if rx.search(text)), "")
    if not hit:
        return False, "", ""
    veto = next((rx.pattern for rx in POLICY_SIGNALS if rx.search(text)), "")
    if veto:
        return False, hit, veto
    return True, hit, ""
