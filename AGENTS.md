# AGENTS.md · 疫见全球（policy 分支）

外国政府/国际组织动植物检疫**政策变化**监测系统。数据合同只允许 `record_type=policy`（疫情事件管线已在本分支移除，勿重新引入）。中国海关总署公告**不作为政策采集源**，仅在影响研判时作背景。Agent 全流程（检索→抽取→核验→研判）由 Hermes 执行；`scripts/` 是确定性工具层。

## 收录口径红线（2026-11-02 用户拍板）：只收动植物检疫，食品类不入台账

用户明确：「近期引入了很多食品方面的政策，这个不需要，主要还是动植物检验检疫政策变动。」

**判定标准**：这条政策的主管对象是不是**动植物检疫**（检疫证、准入条件、有害生物与疫病、口岸查验、证书与标识）？主语是"食品/饲料/残留/添加剂"的，即使同时涉及进口准入，也**不入台账**——那是海关总署食品监管或农业农村部农资监管口线的政策。
**例外**：进口动物/植物产品的**检疫要求本身**仍收录（如修订输华动物产品检疫证书要求、暂停某疫区农产品输华）——判据是"检疫要求"而非"食品标准"。

食品类从**三个口子**进来，三处都已修（判定逻辑的单一来源是 `scripts/scope_guard.py`）：

| 口子 | 位置 | 处置 |
|---|---|---|
| 通报面 | `scripts/fetch_eping.py` 的 `FOOD_TBT_BLOCK` | TBT 通报默认剔除；**食品黑名单优先于检疫白名单**（「农药残留+检疫证书」也要挡住） |
| 检索面 | `config/sources.yaml` 的 `policy_keywords` / `policy_queries` | 已移除食品添加剂/饲料原料/宠物食品/MRL 等词条与检索式 |
| 抽取面 | `prompts/policy-extraction.md` 红线段 + `extract_records.py` 的 `SCOPE_RULES` | prompt 带红线；抽取端有确定性闸门（第五道） |
| 入库端 | `scripts/normalize.py` 的 `validate()` | **最后一道保险**，所有上游路径必经；命中即拒收 |

**三处踩过的坑（别再踩）**：
- **标签 ≠ 内容**：WTO SPS 通报的 `keywords` 字段里 "Food safety" 是 WTO 自己的**主题分类标签**（与 "Pesticides" 同级），几乎每条动检通报都挂着它 —— 拿它当食品信号会把真检疫通报整片误剔。判定只看**标题与产品字段**。
- **检疫信号只能是"检疫专有词"**（检疫/疫区/有害生物/证书/口岸查验…）：「进口」「准入」「措施」这类两边都有的泛词，会给食安记录开一个很大的豁免口子（实测「宠物食品进口准入条件」就是这样被漏放的）。
- **商品字段命中不能定罪**（2026-11-04 M22 修法）：`products` 是**限制清单**，动检通报常整批列出（活体动物/肉/乳/饲料/皮张/旧设备/种用材料），其中任何一项食品信号都会把整条真政策拖下水。**强信号（宠物食品/饲料添加剂/MRL/兽药残留…）必须在标题/摘要/原文引用里命中才算数**；只在商品字段命中 → **降权放行**（`scope_guard` 返回 `DOWNGRADE_PREFIX` 原因留痕，待人工核验）。实证误杀：哈萨克斯坦临时限制俄四州活体动物及畜产品进口（`321bcf4df94f`）曾被整条判成食安。判定文本分两段：`record_scope_text()` 取散文、`record_scope_goods_text()` 取商品，三处接入点统一走 `scope_guard.classify_record()`。

**存量清理**：`python scripts/flag_food_scope.py`（默认只预览）→ 确认后 `--apply`。处置口径与 `flag_non_policy.py` 一致：标成 `verification_status=false_positive`，**不删数据**，判错了用 `--unmark <event_id>` 撤回。预览会分两段输出：**命中**（定罪待标记）与**降权放行**（仅商品字段命中，留待人工核验）。

**涉台表述统一（2026-11-04 用户拍板）**：凡涉及台湾、台北的，**一律表述为「中国台湾省」**（英文 `Taiwan, China`）。台账里的国名有三个来源（WTO ePing 通报成员名 `Chinese Taipei`／抽取模型自由书写／检索源页面标题），不规范化就会在日报、推送、地图上混排「台湾」「中华台北」「Chinese Taipei」。规范化在 `normalize.py` 的 `normalize_country_names()`：入库端必经（`fill_defaults` 里调用），且**必须在 event_id 计算之前**——`country_en` 进 event_id 公式与语义查重键，晚一步会算出两套 id；覆盖 `country_cn`／`country_en`／`region`／`target_countries`，原文存档不动。`config/sources.yaml` 里的 `en: Chinese Taipei` 是 WTO 成员**匹配键**，不能改（改了 10 国 watch 就匹配不上）。

## 生产链路（2026-10-25 P4 起：脚本开车，LLM 只当顾问；全链路目标 ≤10 分钟）

```
run_scan.sh policy (定时入口, 默认确定性管线)
  → scripts/policy_fetch.py       (零LLM取数 · urlwatch 内核: probe_channels 预探
                                    + 条件请求(ETag/304) + 关注面指纹判定 + collect.py 存档
                                    (单源 ≤2, 当日默认不限); 旧取数器 fetch_pages.py
                                    保留为 POLICY_FETCH_ENGINE=legacy 对照开关)
  → scripts/extract_records.py    (每份存档一次**直连 API** 单轮补全: 抽取+研判字段,
                                    key=value 输出, 429/坏输出只废单份; 6 路并发)
  → scripts/normalize.py          (入库) → extract_records --stage risk (研判写回)
  → scripts/report.py (Markdown 日报)  → scripts/push_report.py (推送)
                                    [Excel/Word 不在跑批产出, 按需人工生成:
                                     report.py --excel/--docx 或面板一键生成;
                                     推送有 Word 才带附件, 无则正文如实标注]
```

`--agent` 参数回退旧 Agent 会话路径（分块取数 + 会话加工，仅排障/对照用）。
global-policy-search skill 仍为交互式检索入口（会话补数走 `run_scan.sh policy --stage fetch`）。

- 检索词库/源清单/国家优先级全部在 `config/sources.yaml`。
- 政策影响写回用 `scripts/risk.py`(支持 `--list-pending` 列出待研判记录)。

## 抽取通道（2026-11-18 起：直连 API + 6 路并发 + 模型钉死）

抽取段只需要"一次确定性文本补全"，**不再用 Agent CLI 跑**。事故形状与实测数据见
`docs/known-issues.md` M26（45 分钟那轮的真因：11-16 全局模型 M2.5→M3.1-Flash
后，22% 的调用跑成 Agent 工具循环，加工段 7 分钟→36 分 45 秒）。

- **通道**：`extract_records.py` 默认直连 Anthropic 兼容端点
  (`https://api.minimaxi.com/anthropic`，key 读 `MINIMAX_CN_API_KEY`，在 `~/.hermes/.env`，永不入库)。
  直连 = 无工具（结构上不可能跑偏）+ 无仓库上下文注入 + 无 CLI 启动开销。
- **key 必须真的传进子进程（双保险，2026-11-18 上线当场发现）**：`run_scan.sh` 用**普通
  `source`** 加载 `~/.hermes/.env`（没带 `set -a`），变量只是 shell 变量，**传不进
  `python3` 子进程** —— 生产实测：source 之后当前 shell 里 `MINIMAX_CN_API_KEY` 有值
  （长度 125），子进程 `os.environ` 里查不到（加 `set -a` 才看得到）。不修的话直连通道
  拿不到 key → **静默回落 CLI 兜底**（刚淘汰的慢路径），改造上了生产却一点没生效，
  而且日志上看不出来（回落是设计内行为）。故两处都做：`run_scan.sh` 显式
  `export "$EXTRACT_API_KEY_ENV"`；`extract_records._load_api_key()` 再从 `~/.hermes/.env`
  补载一次（与 `fetch_eping._load_env_key` 同一套纪律）。
  **旁证**：`~/.hermes/.env` 当天还有一处 `EURLEX_WS_PASSWORD` 值末尾多了一个反引号，
  未闭合的命令替换把后面几行一起吞掉 → bash source 后 `EURLEX_WS_USER/PASSWORD` 实际
  缺失（`fetch_eurlex.py` 自己逐行读 .env，不受影响）。已修（备份见
  `~/.hermes/.env.bak-fix-backtick-*`）。**改 `~/.hermes/.env` 后一律用
  `bash -c '. ~/.hermes/.env; echo $?'` 验一遍有没有语法错误**。
- **模型必须钉死**：`EXTRACT_MODEL`（默认 `MiniMax-M3.1-Flash`，**2026-11-18 用户拍板：
  M2.5 将被淘汰，抽取段必须在 M3.1 上跑通**）。**不吃 `~/.hermes/config.yaml` 的
  全局默认** —— 11-16 那次事故就是全局模型一换、仓库毫无记录、抽取段慢 5 倍。
- **M3.1-Flash 的三个特性必须一起对付**（它比 M2.5 冗长）：
  ① **输出冗长**：同一份 prompt，M2.5 的 out≈1026、M3.1 的 out≈2856；
  ② **思考 token 也吃输出预算**（实测 `thinking_tokens≈800~1100`）→ 正文可用预算 =
     `max_tokens − 思考 token`，故 `EXTRACT_MAX_TOKENS` 默认 **8000**（上限不是目标，
     用不到不额外耗额度）；实测该端点**不支持** Anthropic 风格的 `thinking` 参数
     （400 invalid_request），"关思考"这条路走不通；
  ③ **截断后果重**：模型若在写正文前把预算烧光 → 一个 key=value 都没吐出来
     （实测 kv=0）→ validate 判"缺标题" → 重试 → 再截断。三道防线：
     prompt 末尾的**输出格式硬约束**（第一行必须就是 `record_type=policy`）、
     `max_tokens` 给足、**失败重试时加预算重问**（`max_tokens × 2`，原样重问只会再截断）。
- **并发**：`EXTRACT_WORKERS` 默认 6。worker 只做"调用+解析+校验"，主线程按完成
  顺序做闸门与落盘（崩了不丢已完成的部分）。429 → 该份记失败、剩余留待下轮。
- **额度上限是 MiniMax 的 Token Plan**（与 CLI 通道同一个 key、同一份额度）：
  直连不新增额度风险，但**跑批当天若套餐打满，抽取段会拿到 429**（已按"快速失败、
  剩余留待下轮"处理）。
- **CLI 兜底**：`EXTRACT_BACKEND=cli` 时走 `HERMES_RUN_CMD`，但强制 `--safe-mode` +
  显式 `-m`（**去掉 `--yolo` 并不能阻止模型调工具**，实测 1/4 仍跑偏）。
- **回滚**：`EXTRACT_BACKEND=cli` + `EXTRACT_WORKERS=1`，只改环境变量、秒级退回。
- **账目**：直连调用不写 hermes 的 `state.db`，抽取自记
  `data/raw/<日期>/extract-usage.json`，`token_budget.py` 合并进当日合计 ——
  **不做这一步预算闸门就瞎了**（抽取占当日用量 95%）。
- **跨天补抽（2026-11-18，用户"别把刚检索的新内容给丢了"）**：抽取失败（429／输出不合
  规格）的存档只在**当天**的 `search-log.md` 留痕，而 `done_urls` 只认两个 jsonl ——
  跨天后**没有任何机制会再抽它**（实测八天共 36 份抽取失败，35 份被重抓自愈，
  剩下 1 份补抽后判为会议拒收 —— **实测窗口内真正丢失的政策 0 条**，但洞在结构上
  真实存在，该补）。修法是 `extract_records.py --stage carry`（独立一步，
  **不改主抽取路径**）：扫最近 `EXTRACT_CARRY_DAYS` 天（默认 3），只补**内容确实不在
  台账里**的（判据用**文档键** —— 同一份 WTO 通报的 `_s/_e/_x.pdf` 附件共用编号），
  失败次数达 `EXTRACT_CARRY_MAX_ATTEMPTS`（默认 3）不再补，份数上限
  `EXTRACT_CARRY_MAX`（默认 20）；读不到台账则**放弃补抽**（fail-safe）。产出写两处：
  当天 jsonl（当天入库）+ 源日期 jsonl（"已处理"标记，否则明天再补一遍）。
  `run_scan.sh` 编排位置：主抽取之后、normalize 之前。关闭开关 `EXTRACT_CARRY_DAYS=0`。
  **失败记账契约（2026-11-19 修，M28）**：主抽取与补抽的失败行都必须落**源日期**
  `search-log.md` 且写**完整** URL（计数按"源日期 + 完整 URL"对齐，`failed_attempts`
  只读源日期）—— 此前补抽失败写在执行日、URL 截 70 字符落痕，两个洞叠加使上限
  永远够不着 → "每抽必败"的存档每天无限重试烧 token。429 中断行不带 URL 不计数
  是刻意的（配额中断的存档从未真正尝试过，该被补抽带出来）。
- **台账过滤（2026-11-25，M49/M50）**：ePing 骨干回看 7 天窗口而存档/抽取去重只认
  当天 —— 同一份通报**逐日重存档重抽**（生产实测 ePing 候选 82% 是重存档），重抽
  是对 `action_type` 的重新掷骰子，标签一漂移就新开一条 `first_seen=当天` 的假新增
  （11-11 起逐日假新增 48/146；尼加拉瓜「一品一决议」型通报是重灾区，全库 top1）。
  修法三件套：①主抽取段调 LLM 前按**文档键**分流（`partition_by_ledger`，内容已在
  台账的重存档不再重抽；读不到台账全放行 fail-open）；②抽取段写
  `extract-skip.json`（当日每份存档的**去向账**，2026-12-19 起与「近期已拒」「本轮
  拒收」「已抽取且入库段跑完」一起算定论，见下文 E3），`run_scan.sh` 终检的「有存档
  但入库 0 条」闸按「全部存档都有定论」判合法安静日（文件缺失按 0 走保守方向）；
  ③存量清理走
  `merge_duplicates.py --ignore-action`（分组键**仅对 WTO 文档 URL** 忽略动作要素，
  主体冲突闸门照旧；非 WTO URL 保持四要素键）。
  **文档键三段式（M50）**：`26_xxxxx` 附件编号 / `DDFDocuments/` 路径段 /
  `viewData` 参数 —— 旧版把查询串剥掉，53 条 docs.wto.org 直链坍缩成 6 个键
  （一个键压 38 条），台账过滤若复用旧键会把所有无 PDF 通报误判成同一份文档。
  **动 `_doc_key` 或 `dedup_key` 前先在生产库上实测键碰撞分布，别只看单测**。

## 2026-11-20 巡检新增的合同变化（Agent 必读）

升级后做了一轮全仓复审（详见 `docs/known-issues.md` 的「2026-11-20 巡检」小节：
32 条发现，当日闭环 20 条、留册 12 条）。**下面几条是行为变化，Agent 写命令/做
判断时必须按新的来**：

- **抽取段会判失败并中止整轮**：①模型输出被 `max_tokens` 截断（`stop_reason=max_tokens`）
  一律判失败，走「max_tokens×2 加预算重问」，**半条记录不许当成功落盘** —— 原来截断
  在 `source_quote` 之后的输出能凑齐「标题/url/quote」三硬项被当成功，URL 随即被标记
  已处理 → 补抽永不重试 → **政策永久消失且全程无痕**；②抽取端校验已与入库端对齐
  （`country_cn`/`country_en`/日期齐备才放行），枚举会归一（`Animal`/`收紧(加严)`/
  `Tighten` 都归到合同取值），归不了就判「输出不合规格」走重试；③**抽取段全挂**
  （成功 0 且有失败）时 `extract_records.py` 返回 **1**，`run_scan.sh` 会**中止本轮、
  不推「今日无新增」**（与 H20 的取数闸门同构）——「推不出去」和「今天没有新政策」
  现在在退出码上可区分了。
- **入库端的顺序变了**：语义查重**先于**旧闻窗口（窗口外的同一政策现在能进合并，
  而不是被旧闻闸门先拒收）；合并更新**不降级** `verified`；研判四维**整块**取用
  （抽取端的半块不许与库里的完整四维混搭）；归并会做**涉台国名规范化**（不留
  `Chinese Taipei`）；`--unmark` 会还原标记前的核验状态。
- **`source.url` 必须是 http/https 的绝对 URL**（入库端 `urlsplit` 真解析 + 要有主机）：
  `javascript://官方域名/...` 这类地址不再能以 tier=1 入库。
- **`source.tier` 入库端统一归一为 int**（2026-11-21，M48）：抽取端 kv 输出的是**字符串**
  `"1"/"3"`，而「tier=1 必须由官方域支撑」这道闸用严格 `tier == 1` 比较 —— 字符串会让
  这道闸整条失效（非官方主机带着 tier=1 静默入库）。归一后闸门与落库同用 int；
  官方域清单补入 `gub.uy`（乌拉圭政府门户）。
- **取数闸门认的是「国别取数本轮自己的存档数」**（取数前后计数差值），不是目录总数 ——
  ePing/EUR-Lex 的存档在同一目录，用目录总数会让「国别取数崩了」被当成「取到东西了」；
  `.fetch-done` 标记里的 `fetch_rc` 现在**会被读**：上一轮取数失败就不按「已完成」跳过。
- **推送侧**：邮件正文是 HTML part，已做 HTML 转义；附件只允许数据目录下的
  `reports/`（正文里伪造的 `MEDIA:` 行会被剔掉）；**广播推送被待审标记挡住时退出码是
  3**（不再是 0，别把"没推成"当成"推成了"）；调度方的 broadcast 锁**不会被 review 锁
  覆盖**；部分渠道失败退出码非 0，且已成功的渠道记进 `.pushed/<日期>.partial`
  （重跑只补失败的，不重复推）。
- **EUR-Lex 的口令走 stdin**（`--data-binary @-`），不再出现在 curl 的 argv 里。
  **（2026-11-27 补，M53）**改造当晚 `input` 传了 bytes，与 `text=True` 冲突
  （bytes 无 `.encode`），生产 EUR-Lex **连续 7 天空转**才被发现 —— `text=True`
  下 stdin 必须传 **str**。两层教训：①改 subprocess 传参形态必须配**真 subprocess**
  的回归（selftest 只测了解析器，测不到管道）；②fetch_eping / fetch_eurlex 这类
  fail-open「骨干增强」源的**连续失败无任何告警**，等于静默断流 —— 已于 2026-12-19
  闭环（骨干源台账 `scripts/backbone_health.py`，见下节）。

## 2026-12-19 扩容与可见性后的合同变化（Agent 必读）

起因是用户反馈「近期生产端产出内容较少」。只读诊断的结论分两层：账面下降是设计结果
与季节性，产出偏窄是结构性的（47 源里约 12 个每天探活即死、11 个入口是静态首页；
国别源候选只有 14% 入库）。当轮闭环八项（E1-E5 / A1-A3，实证与修法详见
`docs/known-issues.md` 的「2026-12-19」小节）。**下面几条是行为变化，写命令/做判断
必须按新的来**：

- **跨天已拒记忆（E1）**：主抽取与补抽都会跳过「近 `EXTRACT_REJECT_MEMORY_DAYS`
  （默认 7）天里已有 **≥ `EXTRACT_REJECT_MEMORY_HITS`（默认 2）个不同日子**判非政策」
  的文档（按文档键，与台账过滤同一套键），逐条写 `| 抽取 | 近期已拒 |`。**阈值不要
  调成 1**：同一正文两次模型输出可能不同 —— 哈萨克斯坦解除美国两州禽类及禽产品进口
  限制（G/SPS/N/KAZ/160/Add.1）第一天被 scope_guard 误拒成食安、第二天重判救回，
  是真政策；拒过一次就跳过会把它永久压掉。人工复核发现某文档被**误拒两次**：从对应
  日期的 `rejected-policy.jsonl` 删掉该 URL 的行（或直接人工入库），下一个重存档日会
  重判 —— ePing 窗口只有 7 天，等记忆自然过期时通报多半已出窗。
- **额度中断认 402（E2）**：`HTTP 402` / `insufficient_balance` / 余额不足与 429 同样
  按「账号额度用尽」处理（本份记失败、其余留待下轮、不烧重试），日志区分
  「账户余额不足(402)」与「Token Plan 耗尽(429)」。
- **文档键保留查询串身份（E4）**：`_doc_key` 对非 WTO 链接不再整段去查询串，只去装饰
  参数（`utm_*` / `lang` / `ref` / `cachebuster`…），其余参数留在键里并按键名排序 ——
  `?id=1` 与 `?id=2`、BICON 的 `?elementPk=A/B` 现在是不同的文档（旧版同键 → 台账里
  进过一条，其余永不再抽）。
- **终检的安静日口径（E3）**：`extract-skip.json` 是当日**去向账**
  （`ledger_skip` / `recent_reject` / `rejected` / `extracted` / `pending`），每份存档都有
  定论才判「今日无新增」合法；其中 `extracted` 只在**入库段本轮跑完**（`NORM_OK`）时
  才算定论。入库段 rc=2（有拒收但流程完成）在出报推送后归零，不再被终检判失败。
  看到 cron 日志里的「[失败]」先核对是不是旧的假失败形态。
- **骨干源台账（E5，M54 闭环）**：`scripts/backbone_health.py` 每轮登记 ePing / EUR-Lex
  成败，终检打印近 14 天逐日状态，**任一骨干连续失败 ≥2 轮即计入 `MISSING`**（报告
  照常出并推送，但这一轮标红）；另列连续 ≥14 天死亡的国别源（只提示）。配套纪律：
  ①**骨干源脚本的失败必须体现在退出码上** —— `fetch_eurlex.py` 原来把查询失败与「确实
  0 条」都返回 0，只做台账的话对 M53 那种每轮必挂是瞎的；现在退出码 0=成功 / 1=失败 /
  **3=凭据未配置**（run_scan 记「未跑」，不记成功）。改这类脚本时不许再 `return 0`
  了事。②`dead_sources.py` 的「连死」从最近一天往回数。
- **ePing SPS 面免关键词预筛（A1）**：SPS 通报整面不再过 `_is_action`（全成员 30 天
  实测：201 条里 102 条被丢，至少 9 条是真检疫政策，标题是法规名/文号）。**不要再给
  SPS 面加「准入门」式的关键词预筛**；食品类由下游 scope_guard 与 LLM 挡。TBT 面不变。
- **取数验日期的队列轮转（A2）**：没见过的文章链接优先、每源每轮 ≤ `--verify-per-source`
  （默认 12），已见过的按最久没查的优先每轮 ≤ `--recheck-seen`（默认 3），整段
  `POLICY_VERIFY_TIME_BUDGET`（默认 45 秒）。旧实现只验前 2 条，高产站后面的几十到几百
  条永远轮不到。**给已见链接加请求量前先想对高产主机的礼貌性**：全量复查等于每轮对
  同一主机发上百个请求，有限流/封锁风险。
- **逐源配额（A3）**：sources.yaml 源块里的 `max_per_source`（1~20）覆盖全局单源配额
  （默认 2）；目前放到 5 的有 `uy-mgap` / `br-mapa` / `ar-senasa` / `uk-defra`，以及
  2026-12-21 新增的韩国农林部三个栏目源（`kr-mafra` / `kr-mafra-legis` / `kr-mafra-press`
  ——放开的理由不是「高产」而是「无关条目多、默认 2 会让相关条目被挤出 7 天窗口」，
  满一个月要按台账实测复核）。行尾注释
  只对这个键生效（url 里的 `#` 是合法字符），**其余键的注释必须独占一行**。非法值
  告警并回退默认。
- **标题预筛（A3）**：`scripts/title_screen.py` 在存档**之前**挡「一眼非政策」（会议/表彰/
  统计/执法个案…），不占配额、逐条写 `| 标题预筛 |`。方向是「宁可放过」：命中非政策
  信号且**不命中**政策信号才挡。词表在生产数据上回测过（入库 65 条零误杀）；给新语种
  补词前先拿该源被拒的标题回测，拿不准的不加。关闭：`POLICY_TITLE_SCREEN=0`。

## 2026-12-21 空转源入口调研后的源清单变化（Agent 必读）

12-19 八项上线后，近 14 天 search-log 里仍有 22 个源天天空转（9 个入口是首页、天天判
「未变」，2 个抽不出链接，11 个探活即死）。用户选了对华贸易大头里的 5 个先做只读调研
（澳 / 美 / 韩 / 加 / 越），实证与逐源结论见 `docs/known-issues.md` 的「2026-12-21」小节。
第二批（其余零产出源）同日做完：**没有一个能靠换入口救活**；查出取数内核三处缺陷
（`<base href>` / 日期扫描窗口 / HTTP 200 的反爬挑战页）并处置了十个零产出源，修的过程中
又查出上一批引入的回归 S6（ePing 关注面挂在在扫的国别源上）—— 当日全部修复
（S1~S3 / S5 / S6），实证与逐源表见 `docs/known-issues.md`「未修复」区 S1~S6（含 31 个
零存档源的分类表，以及「国别源值不值得留」的台账数据）。
**下面几条是行为变化与纪律**：

- **韩国农林部换成三个栏目列表页源**：`kr-mafra`（通知·公告）/ `kr-mafra-legis`
  （立法·行政预告）/ `kr-mafra-press`（报道资料），`entry_audit.py` 三个都是 A 级。
  旧入口 `/mafra/293/subview.do` 是「本站已停用」提示页。两个坑写在 `config/sources.yaml`
  的块前注释里：①别拿该站首页 `/sites/home/index.do` 当入口（把招聘等所有栏目混在一起，
  且它本身也是 A 级，看着能用）；②同部的农林畜产检疫本部 `www.qia.go.kr` **别加** ——
  首页列表带日期（A 级），但文章页一律被重定向回首页，带不带 Cookie 都一样，存档只会
  存到首页。
- **`au-agriculture` / `vn-mard` 退役为 `track: background`**：澳农业部主站与 BICON 被
  Akamai **按客户端指纹**拦截（TCP/TLS 通、请求后 0 字节；生产与开发机不同出口表现一致，
  换出口 IP、换 UA、换 HTTP 版本都没用），越农业部站点 443/80 端口不通。**别把它们或
  BICON 加回 policy 档**，也别再花时间调参数救 —— 两国的 SPS 通报面由 ePing 承接
  （Australia=C036 / Vietnam=C704）。**这条只在下一条的解耦修复之后才成立**：此前 ePing
  的关注标签取自在扫的源，源一退役通报面就丢。`test_smoke.py` 有断言钉着。
- **退源 ≠ 退通报面（S6，2026-12-21 修）**：ePing 骨干的关注成员 = `policy_watch_countries`
  里**全部国别行**的 `en` 标签（`scan_targets.country_labels()`）+
  `policy_eping_watch_countries`。此前它取的是 `_pick()` 的标签 —— 一个国家的国别源一改
  `track: background`，那个国家的 WTO 通报就跟着不拉（12-21 实测：澳越退役后少了
  Australia / Vietnam；新配置上线后的第一轮才会触发，所以在上线前修掉了）。口径：
  **国别行在，通报面就在；源的 track 只决定抓不抓那个网站**。要收缩某国的 ePing 面就改
  它的国别行，不要靠退源；给国别行加国家 = 给 ePing 加关注成员。部署后核对第一轮日志的
  `[fetch_eping] watch 成员` 一行含 `Australia=C036`、`Vietnam=C704`。
- **判断一个国别源值不值得留，看「存档 → 入库」转化率，不看存档量**：12-21 台账实测，
  近 60 天 306 条里 ePing 164 / 国别站 110 / EUR-Lex 26；「直接涉及中国」14 条里国别站占
  8 条（对华双边措施——出口商注册、议定书、针对具体企业的暂停——不向 WTO 通报，ePing
  里没有，这是国别源不可替代的部分）。而俄罗斯、哈萨克斯坦是每轮存档最多的两个源
  （14 天各 28 / 24 份），近 60 天进台账却只有 1 条 / 0 条（政策走 ePing，网站存档几乎全被
  抽取端拒掉）。**欧盟成员国的国家站默认低优先级**（政策主体在 EUR-Lex，成员国无权单独
  对第三国设禁令），只保留会发布对华双边议定书的站点。
- **判「为什么空转」先分层，再决定值不值得救**（这一批五源只有一个能靠换入口救活）：
  ①入口页本身错（语言选择页 / 停用提示页 / 门户首页）→ 换列表页可救；
  ②整站按指纹拦截或端口不通 → 不可救，退役；
  ③列表是前端渲染、HTML 里根本没有条目（APHIS `/news/releases`、`legislation.gov.au`）
  → 换入口没用，只能靠导航页上的少量链接加轮转验证（B 级），或单写骨干脚本走官方接口；
  ④列表可用但文章页重定向回首页 → 不可救。
- **A 级 ≠ 文章页有正文**：`entry_audit.py` 只看「列表带窗内日期 / 文章页验出窗内日期」，
  不看送模型的窗口里有没有正文。**准入前再抽一篇窗内文章页**，用
  `extract_records._page_text` + `_body_window(text, 锚文本[:120])` 看窗口 —— 韩农林部
  文章页可见文本前 ~2900 字全是导航，只看窗口开头会误判成「没正文」，要看总长与中段。
- **取数内核不支持 RSS/XML 入口**（`extract_links` 只认 `<a href>`）：10-31 遗留的
  「JS 壳站找 RSS 作入口」在没有内核支持前走不通，调研时别往这个方向报结论。
- 官方接口类骨干（美联邦公报 API，2026 年 100 份文件里约 17 条检疫相关；加 GC News
  Atom，全年约 12~15 条相关）都要**单写脚本**（同 `fetch_eping.py` / `fetch_eurlex.py`
  的形态：退出码体现成败、登记 `backbone_health.py`），不是改 sources.yaml 能解决的；
  排期时按这个量级估收益。澳 `legislation.gov.au` 是纯前端渲染，接口未调研。
- **零存档先按台账定名单，再分诊**（第二批的教训：第一批凭印象列名单，漏了一整组「站点
  活着、列表可用、却一条没存出来」的源）：近 14 天 `fetch-status.json` 逐源存档，12-21 实测
  47 源里只有 16 个出过存档。零存档分五类 —— 探活即死 / HTTP 200 的挑战页或指纹拦截 /
  纯前端或需 POST / **自身取数逻辑缺陷** / 结构性零产出 —— 处置完全不同。
- **HTTP 200 ≠ 抓到页面**：Incapsula 挑战页是 200 + 不到 1 KB 的 HTML（标记
  `_Incapsula_Resource` / `Request unsuccessful. Incapsula incident ID`），新西兰
  Beehive / MPI / biosecurity 与泰国畜牧厅都是这个形态；**RSS 不绕反爬**（被挡的站 RSS
  端点返回同一个挑战页）。看到「探活活、0 链接、天天未变」先看页面体积和这两个标记。
  探活现已识别挑战页并按死源记（死因 C，S3）；`entry_audit.py` 见到挑战页直接判 X。
  Akamai 指纹拦截的形态是 TCP/TLS 通、请求后 0 字节（澳农业部、加拿大 `www.canada.ca`），
  换 UA、浏览器头、HTTP 版本都无效 —— 别再试。欧盟站会对生产机回 429，归入 C（限流，
  正解是退避），不是「参数可救」。
- **`extract_links` 认 `<base href>`；日期读不出时以标题为锚补扫（S1 / S2，2026-12-21 修）**：
  S1 —— 页面声明了 `<base href>` 就按它解析相对链接（此前拿入口页 URL 拼，波兰 WetGIW 自
  11-07 换入口起文章链接全是 `/main/main/…` 404）；同站过滤仍认入口域，`<base>` 指向别的
  站也送不进候选。S2 —— `page_publish_date` 的旧扫描（前 20000 字符）原样保留，读不出才剥
  `<head>`、从正文标题之后找第一个日期（标题之前带日期的侧栏不算；定位不到标题仍返回
  None）。两处都是通用缺陷，不绑定具体源；波兰、乌克兰只是已知实例，实际增量都有限
  （乌克兰英文站近期几乎无新闻）。**改入口要同时验「相对链接拼得对不对」**：入口是站点根
  时 `<base>` 缺陷不暴露，换到栏目页才全错。
- 已处置（S5，2026-12-21）：de-fli 改 `track: outbreak`（疫情报告系统）；域名解析失败的
  kp-vet / la-mafd / mm-myanmar / ph-bpi / ru-rshn-khv 与结构性零产出的 us-state-agri /
  wto-eping / eu-eurlex / eu-sante-sers 改 `track: background`，policy 档 47 源 → 37 源
  （测试钉着分块 7 块：6×6+1）。**别把它们加回 policy 档**（通报面不靠它们，见 S6）。
  仍未处置、也**别去调参数救**的：被反爬挡死的 id-dvs（Cloudflare 403）/ in-ppqs
  （WAF 403）/ nz-beehive / th-dld / ro-ansvsa / tr-tarimorman；纯前端的 in-dahd / my-dvs /
  mn-vet / no-mattilsynet / ph-bai / mx-senasica。逐源实证见 known-issues 的 S 块。
- 调研已经试过、别重复试的几条路：加拿大 CFIA 的官方新闻全部挂在 `www.canada.ca`
  （Akamai 拦），自家域名 `inspection.canada.ca` 上没有新闻列表，GC News Atom
  （`api.io.canada.ca`）可达、精度高但条目只有 190~310 字符摘要、没有正文 —— 要做骨干
  只能做「仅摘要」，待定；墨西哥联邦公报的 RSS 筛选是 POST 表单（按机构/主题），需单写
  脚本；泰国农业厅 RSS 通但内容是 PR 新闻；新西兰政府公报可达但要改三处才可用、相关性低。
  RSS 可达的只有三家：波兰 WetGIW（以疫情通报为主，政策类仅双边议定书）、塞尔维亚农业部（`/feed/`，证书有问题要带
  宽松 TLS，10 条、最新 12-18；首页现有 211 个链接，11-07 记的「JS 壳、仅 4 个 href」已不
  成立，条目相关性未逐条核）、泰国农业厅（PR 新闻）。

## 取数内核(2026-10-29 起: urlwatch 移植版)

确定性取数段的内核已换成 urlwatch 2.29 引擎的移植版(`scripts/fetchlib/`), 领域层在
`scripts/policy_fetch.py`。**下游一行未改** —— 落盘契约与配额口径不变。

- **两层结构**: `scripts/fetchlib/` 是内核(插件元类 / 作业模型 / 过滤器链 / 缓存抽象 /
  状态机 / 四态判定, 零第三方依赖); `scripts/policy_fetch.py` 是领域层(源清单渲染 /
  链接启发式 / 配额 / 落盘 / 状态汇总)。
- **条件请求**: ETag / If-Modified-Since / 304 —— 上一轮抓过且未改的 URL 不再下载正文。
- **关注面判定**: 判定依据是 `html2text → strip → sha1sum` 的指纹, 不是整页文本 ——
  政府站点的导航栏/日期戳/页脚每轮都在变, 整页比对会把 47 个源全判成 changed 涌进
  LLM 抽取(2026-10-24 token 爆量事故的形态)。
  **指纹防截断(2026-10-30)**: stdlib html.parser 不做隐式闭标签, 页面里 `<form>`/`<svg>`
  等噪声标签没写闭合时其后正文会被当噪声吞掉(变更静默漏检)—— `html_to_text` 检测到
  未闭合噪声标签就把该类标签降级成普通标签重抽; `<script>`/`<style>` 未终结时 html.parser
  会把其后内容整个静默缓冲不交付, 降级救不回来, 检测 rawdata 残留直接正则兜底。
  方向是「宁可指纹多收正文, 不许吞正文」—— 降级只让指纹更敏感, 不会漏检。
- **快照事务(2026-10-30)**: 一个源的所有判定快照(入口页+候选文章页)**延迟提交** ——
  候选处理全程跑完才落库; 半途失败则一个都不提交, 下一轮入口页按旧凭据拿回 200 全文
  重新判「已变更」, 本源候选自动重驱。**两种 collect 失败形态都算「半途失败」**:
  ①`archive_body` 抛异常(60s 超时)→ 异常外抛, 事务自然作废; ②collect 子进程
  **rc≠0**(collect.py 自己崩了, 退出码 1)→ **事务作废 + 本源记失败**(进
  `fetch-status.json` 的 `sources_dead`, 不许伪装成 unchanged/安静日); 输出含
  `[拒绝]` 的当日触顶是全局预算条件、不是本源失败, 照常提交。
  若判定即落库(旧行为), 瞬时失败后下一轮 304/未变 → 整源被跳过, 候选直到列表页再变都
  不会被补抓 —— 瞬时失败被放大成永久丢候选。代价: 事务作废后下一轮重驱时, 本轮已存成
  的候选会再存一份(collect 不按 URL 去重, 只占当日配额; 抽取段按 URL 去重, 不重复烧
  LLM 调用)。
- **两级作业**: 外层一个作业 = 一个源(入口页); 内层按 URL 展开(条件请求的最小粒度)。
  抓取状态以 **URL** 为主键存 `database/fetch.db`(`EPIDEMIC_FETCH_DB` 指路), 不碰
  `epidemic.db`。
- **死源治理(2026-10-30)**: 47 源里 17 个探活即死, 且**死因当场被丢弃**(只留
  `(state=='ok')` 布尔, HTTP 码与降级 note 全丢)→ 事后完全无从分诊。三件事同时修:
  - **降级链补强**(`probe_channels.http_get_full`): 触发条件从字符串前缀
    `'curl-exit-6'` 改为按 **curl 退出码分类**(`RC_RETRYABLE`/`RC_HARD_DEAD`),
    补 `-4`(治 IPv6 半死: 收到响应头但传输卡死)与浏览器 UA 层; 死时把最后
    退出码写进 note —— 死因分诊就靠它。
  - **多入口**(`config/sources.yaml` 的 `alt_urls`): 探活逐个试, 任一入口活即算
    活, 并把**活的那个入口**带回给取数段(取数必须用同一个入口, 否则等于没救)。
    实测救回: co-minagricultura(主入口404/站点根200)、rs-minpolj(http→https)、
    az-afsa、de-fli、in-dahd、cn-sps-aggregator(省级 TBT 站)、ru-rshn-khv。
  - **死因留痕**: `fetch-status.json` 的 per_source 增 `probe_code`/`probe_note`/
    `entry_url`, 并单列 `sources_dead_detail`(含 `cause` A/B/C/D 分类); search-log
    的死源行带上码与 note。分诊脚本 `scripts/dead_sources.py`(逐源 × 逐日表)。
  - 生产实测: **存活 30 → 38 / 47**, 死源 17 → 9, 探活耗时 48.8s。
- **ePing 通报骨干(2026-10-31)**: measures 面的**骨干上游** —— WTO 官方 API
  (`api.wto.org/eping`, 规格 eping.yaml)按 watch 成员拉 SPS/TBT 通报, 通报本身
  就是政策法规变化的官方载体, 替代「各国首页捞新闻」。`scripts/fetch_eping.py`
  拉取→落 `data/raw/<日期>/eping.json`(parse_eping 直接可消费)→ 同款动作预筛
  → 综合通报元数据档案经 collect.py 落盘(溯源链不变, wto.org 在官方域白名单)
  → candidates.jsonl。**EPING_API_KEY 配在 ~/.hermes/.env**(永不入库); run_scan.sh
  fail-open 挂接, 未配 key 或拉取失败都不阻塞国别源主取数。红线: 中国成员码
  刻意排除(中国自身措施不入台账); 非成员(塞尔维亚/阿塞拜疆/朝鲜)自动跳过。
- **新增交付物**: `data/raw/<日期>/fetch-status.json` —— per-source 状态汇总
  (`sources_alive` / `infra_failure`), 是 `run_scan.sh` 产物终检的输入之一。
  **存活源 0 = 基础设施故障, 不是安静日**, 此时中止本轮、不推送「今日无新增」(H20)。
  **判定看的是「本轮取数段的成败」, 不是状态文件存不存在**(2026-10-29 审查 P0/P2 修):
  取数器崩在写状态文件之前时没有文件可读, 闸门若只看文件存在就会放行 → 空输入短接把
  「取数失败」当成「今日没有新政策」推出 0 条日报。故取数段非零退出 + 0 存档 = 取数失败,
  一律中止不推送(取数失败但已存到东西的不在此列: 有存档就继续加工, 保留断点);
  取数段开始前先清掉上一轮遗留的 `fetch-status.json`, 陈旧文件不参与判断。
- **回退开关**: `POLICY_FETCH_ENGINE=legacy` 切回旧取数器(`fetch_pages.py`)取基线/排障;
  逐日对照候选集合与存档条数, 连续 3 日无差异后删旧分支。
- **逃生开关**: `policy_fetch.py --no-conditional` 忽略条件请求强制重取(防服务器错误 304 漏检)。
- **不引入**: `ShellJob` / `shellpipe` / `diff_tool` 三处任意命令执行面**一律不移植**
  (urlwatch 自带的 shell 作业依赖 POSIX 权限模型, 在本仓库不成立; 且 H6 正在治理注入面)。
- 改内核前先读 `scripts/fetchlib/` 各模块头的来源标注(移植自 urlwatch 的哪一段)。

## 数据合同（改动需同步多处）

权威实现是 `scripts/normalize.py`；人类可读版是 `docs/event-schema.md`。改字段/枚举时必须同步：normalize.py、event-schema.md、两个 prompt、report.py/report_docx.py 展示层。

- **event_id**：sha1(policy|country_en|policy_domain|action_type|主体|生效日期) 前 12 位，幂等主键。重复入库默认按 event_id **合并更新**：空值和兜底默认值（`DEFAULT_SENTINELS`）不覆盖已有核验/研判结论；整行替换须显式 `--replace`。
- **旧闻不入库**：新增记录的发布时间（`source.publish_date`，缺省 `event_date`）距今天超过 `--max-age-days`（默认 7，`POLICY_MAX_AGE_DAYS` 覆盖，0 关闭）即拒收——日报"今日新增"按 first_seen 展示，旧公告一旦入库就会被当成当日新政策；只拦新增 event_id，合并更新不受影响，重放镜像 JSON 重建库时传 0。
- **业务时区固定东八区**（2026-10 新增）：生产 VPS 系统时区是 `Etc/UTC`，而 cron 按 `Asia/Shanghai` 触发。各脚本**不得**直接用 `datetime.date.today()`——北京时间早 07:30 跑批时 UTC 仍是前一天，日报文件名/旧闻窗口/first_seen 会整体错一天（实测 10-15 扫描产出 `2026-10-14-*` 报告）。统一用 `normalize.biz_today()` / `biz_now()`（`report.py` / `push_report.py` / `report_docx.py` / `collect.py` 的 `--date` 默认值都接它）；`run_scan.sh` 另显式 `export TZ` 并把 `$SCAN_DATE` 注入 prompt 与 `report.py --date`，不依赖 Agent 临场决定日期。
- **影响加权合同**（risk.py 强校验，须与 prompts/policy-impact.md 一致）：
  `impact_score = trade*0.35 + biosecurity*0.30 + response*0.25 + alignment*0.10`；≥3.5 高影响 / ≥2.0 中影响 / 其余低影响；高→立即关注、中→持续观察、低→常规记录。四维齐全时 score/level/focus 由代码推导，不得手写冲突值。
- **枚举值是中文**：action_type 收紧|放松|调整|恢复；policy_domain animal|plant|both|trade|measures；impact_type 约束|机会|中性；impact_level 高影响|中影响|低影响；china_relevance 直接涉及中国|间接影响|暂无明显关联；verification_status verified|single_source|unverified|false_positive|merged。
- **可溯源硬要求**：`source.url` 与 `source.quote`（≤120 字）必填；原文没有的信息填 null，严禁编造。**`source.tier=1` 只能由 `normalize.py` 的 `OFFICIAL_DOMAIN_SUFFIXES`（官方域）支撑**——第三方站点（行业媒体、他国贸易门户转述、商业检疫数据库）强制降 tier 3、**且整条拒收不入库**（只可写进 `search-log.md` 当线索），不得判 verified；该国官方域确未收录时在 `source` 里显式加 `official: 1`，此时入库端会自动写 `source.official_note` 留痕待人工复核。新增官方域时同步补进该列表。
- **同一政策跨轮次去重(2026-10-29, M19 根治)**：`event_id` 的 subject 段来自 `policy_key`/`disease_name_en`/`products`/`target_countries`/`scope`——全是**模型自由书写的文本**，同一份公告抽两次、措辞一变就换一个 id，台账里于是出现多条同内容记录（生产实测 283 条里 26 条同政策重复）。现改为：**入库前按语义键查重**，命中就复用已有 `event_id` 合并更新，不新开记录。语义键 = `source.url` + 生效日 + `policy_domain` + `action_type`（见 `normalize.dedup_key`）。**键里必须带领域与动作**：只用「url + 生效日」会并掉 7 条**真政策**（同一页同日既有收紧也有放松，如 gov.uk 动植检页；领域不同的通报也会被并）——2026-10-29 生产实测：带齐四要素可并 26 条、丢真政策 0 条。缺 url 或缺日期则不查重（宁可漏合不错合）。存量重复用 `scripts/merge_duplicates.py` 归并（默认 `--dry-run`，`--apply` 前自动备份），选主规则：已核验 > 已研判 > 正文更全 > `first_seen` 最早。**`event_id` 公式本身不改**（改了要重算全部存量 id，牵动历史引用不可追溯）。
  - **查重取候选走索引列 `source_url`**（`events` 表冗余列，`idx_events_source_url`）：`source.url` 原本只存在于 payload JSON 里，无法建索引，全表解 JSON 在台账上万条后不可接受。**加列 ≠ 生效**——`open_db()` 里必须带**存量回填**（只补 NULL 行，幂等），否则加列之前入库的记录在查重时形同隐身（生产实测：加列后 257 条里只有 19 条有值，其余 238 条永远查不到重）。回填用纯 Python 不用 `json_extract`——`open_db()` 是所有脚本（含只读的日报/面板）的必经之路，不能让它因缺 SQLite json1 扩展而整体报错。剩下三要素（生效日/领域/动作）在 **Python 侧**比对 `dedup_key` 而非塞进 SQL：payload 里的日期可能是 ISO 带时间（`2026-10-29T00:00:00`），与 `events.event_date` 列写法对不上，用列比会漏判重复。
  - **主体冲突闸门（2026-10-29 深夜补）**：语义键分不开**同一页面承载的多条措施**（ePing 一份通报含两条 / gov.uk "topical issues" 滚动页多条且同日同域同动作）。生产实测 19 个同键组里 **3 组是误并**（乌拉圭禁阿根廷禽类 vs 禁西班牙猪；英国禁纳米比亚鲜牛肉 vs 以色列牛胚胎；英国阿根廷禽类解限 vs 南非马匹）。`normalize.subject_conflict()` 以**病害名不相交**判为不同措施、不合并——该规则对 19 组逐条人工判读 **19/19 全对**。**只用病害名，不用目标国**：目标国中英写法不一致（蒙古/mongolia、巴西/brazil）会误伤真重复，且部分记录把「目的市场清单」填在目标国里，语义本身不稳。比较时须剔除泛词（`disease`/`virus` 等），否则 `foot-and-mouth disease` 与 `lumpy skin disease` 会因都含 `disease` 被当成同一病害。
  - **归并方向：更丰富者胜（2026-10-29 深夜修）**：`merge_duplicate()` **不得**让落选记录直接覆盖主记录的每个非空字段——那会把已核验的 SENASA 公告降级成 `Argentina.gob.ar` + `products='bovino'`（生产实测 123 处内容被改差，中影响 3.4 分掉到低影响 1.95 分）。现行语义：标量字段取**信息量更大**的一侧（等量取先到者）、数组字段（`products`/`target_countries`）取**并集**、`source` 按键合并、**研判四维整块取用不混搭**（四维齐全时 score/level/focus 由代码推导，混搭会产出互相矛盾的结论）、核验状态取**更强**的一侧（已核验 > 单源 > 误报标记 > 未核验）。
  - **冗余列必须与 payload 同源**：`upsert()` 用同一个 dict 写列与载荷，二者不得分叉。列是下游筛选依据（`risk.py` 用 `verification_status = 'verified'` 查**列**，`report.py`/面板读**载荷**），一旦不一致就会出现「系统当已核验、报告写待核实」的自相矛盾。历史分叉用一次性脚本修（方向：载荷 ← 列，前提是列上的 verified 来自官方域来源且是**更新的**人工核验动作）。

## 常用命令

测试是 stdlib unittest（无 pytest、无 linter 配置）：`scripts/test_fetchlib.py` 取数内核离线测试 + `scripts/test_smoke.py` 全链路冒烟测试，**改了代码提交前必跑 `python scripts/run_tests.py`**（两个测试文件 + `run_scan.sh` 的 bash 语法检查，任一失败退出非 0）。两个测试文件在 import 期就把数据目录指到临时目录、并桩掉全部外网访问，不碰 `data/` 与 `database/`；新增用例必须守住这条（外部命令走 `mock.patch`，别让测试真去联网）。依赖仅 openpyxl / python-docx / flask，全部**优雅降级**（缺 openpyxl 报告降级 CSV，缺 python-docx 跳过 Word，不要为此加硬依赖）。

```bash
pip install -r requirements.txt
python scripts/collect.py --url <url> --title <标题>  # 原文存档到 data/raw/（可溯源链第一环）
python scripts/policy_fetch.py --date YYYY-MM-DD          # urlwatch 内核取数(条件请求+关注面判定)
python scripts/dead_sources.py --days 10                 # 死源分诊表(逐源 × 逐日: 死因/连续死天数/假活)
python scripts/backbone_health.py --check               # 骨干源台账(ePing/EUR-Lex 近 14 天逐日成败与连续失败; 连续 ≥2 轮退出码 1)
python scripts/entry_audit.py --current                  # 源入口验收闸门(判级 A/B/C/X; 改 sources.yaml 的 url/alt_urls 前必跑, 只有 A 级准入)
python scripts/fetch_eping.py --date YYYY-MM-DD --archive  # ePing 通报骨干(WTO 官方 API, EPING_API_KEY 必配于 ~/.hermes/.env; --selftest 离线自检)
python scripts/policy_fetch.py --selftest                 # 内核离线自检(不联网, 闭环跑通条件请求→四态)
python scripts/policy_fetch.py --no-conditional --date X   # 忽略条件请求强制重取(防错误 304 漏检)
python scripts/run_tests.py                                # 一键回归(两个测试文件 + run_scan.sh 语法检查; 改代码后必跑)
python scripts/test_fetchlib.py                             # 取数内核离线测试(stdlib unittest, 不联网)
python scripts/test_smoke.py                                # 全链路冒烟测试(stdlib unittest, 不联网)
POLICY_FETCH_ENGINE=legacy scripts/run_scan.sh policy    # 临时回退旧取数器(取基线/排障)
python scripts/normalize.py --input <json> --db     # 入库（支持 - 读 stdin）；退出码 0=全成功 / 2=有拒收但流程完成(调度继续出报, B6) / 1=真失败
python scripts/merge_duplicates.py --db <库路径> --dry-run   # 存量同政策重复预览(默认不写库)
python scripts/merge_duplicates.py --db <库路径> --apply     # 执行归并(--apply 前自动备份)
python scripts/flag_food_scope.py                          # 存量食品类(非检疫口径)预览(默认不写库)
python scripts/flag_food_scope.py --apply                  # 标记为 false_positive(--unmark <id> 可撤回)
python scripts/prune_data.py                               # 数据清理预览(默认 dry-run, 不删任何东西)
python scripts/prune_data.py --apply                       # 执行清理(30 天前的取数存档/事件快照/日报/旧标记; 台账 DB 与 fetch.db 不动)
python scripts/risk.py --event-id <id> --dim trade=4 --dim biosecurity=3,...   # 影响写回
python scripts/report.py --date YYYY-MM-DD                # Markdown 日报（跑批只产这个）
python scripts/report.py --date YYYY-MM-DD --excel --docx   # 按需生成 Excel/Word（--policy 已废弃为 no-op）
python scripts/report.py --date YYYY-MM-DD --ensure-docx   # Word 日报缺失才补生成（幂等；人工按需入口——2026-10-25 起跑批/推送不再自动调）
python scripts/push_report.py --date YYYY-MM-DD --dry-run   # 推送预览（企业微信/钉钉/SMTP）
python scripts/push_report.py --date YYYY-MM-DD --review-channel weixin  # 只发微信会话（阶段 1，渠道会话必用；经 hermes send 投递）
python scripts/push_report.py --date YYYY-MM-DD --review-approved  # 审核通过，发完剩余渠道（阶段 2）
python scripts/push_report.py --date YYYY-MM-DD --broadcast    # 显式全量（仅定时任务，且需先有全量范围声明）
python scripts/push_scope.py --date YYYY-MM-DD --review-channel weixin  # 声明本轮只发某渠道（写范围锁）
python scripts/push_scope.py --date YYYY-MM-DD --broadcast     # 声明本轮全量（定时任务路径）
python scripts/push_report.py --date YYYY-MM-DD --force      # 当日已推送过，强制重发
python scripts/diagnose_push.py                              # 推送链路现场诊断（只读）
python webapp/app.py                                        # Flask 面板，默认 0.0.0.0:8000
scripts/run_scan.sh policy                                  # 定时扫描入口（am|pm|policy）
scripts/run_scan.sh policy --review-channel wechat          # 渠道会话触发的扫描：只发该渠道
scripts/run_scan.sh policy --broadcast                      # 定时任务扫描：全量（写全量范围锁）
scripts/run_scan.sh policy --stage fetch                    # 只跑取数段（会话/人工补数入口；写 .fetch-done 幂等标记）
scripts/run_scan.sh policy --refetch                        # 强制重取（清当日 .fetch-done 标记，显式留痕）
scripts/run_scan.sh policy --stage fetch --only-group 4     # 小token测试：只跑第 4 块（每块约 6 源对；不写标记、不挡正式取数）
scripts/run_scan.sh policy --agent                          # 回退旧 Agent 会话路径（默认为 P4 确定性管线）
python scripts/token_budget.py --date YYYY-MM-DD            # 当日 Hermes token 用量/预算检查（只读 state.db）
bash scripts/deploy_update.sh policy                        # 生产更新（git pull + 依赖 + 自检）
```

**数据清理口径（2026-11-21 用户拍板，`scripts/prune_data.py`）**：cron 每周日 03:17 自动 `--apply`（见 config/crontab.example）。清理"严格早于截止日（基准日期 − N 天，默认 30，下限 10）"的对象：`data/raw/<日期>/` 整目录（磁盘大头）、`data/events/<日期>/` 写透快照、`data/reports/<日期>-policy-report.*` 日报三件套、`.pushed/.review-pending/.push-scope` 旧标记。**台账 DB（events 表）暂不清**——删了丢面板历史与老政策的语义查重演化（WTO 通报天天重发靠库里旧记录做"更丰富者胜"合并更新），磁盘收益≈0；`database/fetch.db`（urlwatch 条件请求状态）**绝不能动**，动了 47 源全量重抓一轮；`data/geocache.json` 与 `logs/` 也不碰。`--days` 下限 10 是硬保护：保留窗口必须盖过补抽（3 天）与死源分诊（7 天）的回看窗口。默认 dry-run；`--apply` 先把删除清单写进 `data/reports/.prune/<时间戳>.log` 再动手（不留痕不执行）；日期解析不了的条目一律跳过。判定只看目录/文件名里的日期（东八区 `biz_today()` 口径），删"严格早于"，截止日当天保留。

## 模块边界与运行方式

- scripts 内**同级导入**：risk.py `from normalize import ...`；report.py 和 webapp/app.py 靠 `sys.path.insert` 引入 scripts/ 与 templates/（Excel 样式工具在 `templates/base.py`）。因此一律从**仓库根目录**以 `python scripts/xxx.py` 运行；`run_scan.sh` 特意 `cd "$REPO"` 即为此（勿删）。
- 数据落地：`data/raw|events|reports/` 与 `database/`、`logs/` 均不入库（gitignore）。**生产数据根就在 repo 内**（2026-11-22 用户拍板承认现状：`EPIDEMIC_DATA_DIR` / `EPIDEMIC_DB` 在 `.env` 与 systemd 均未配置，实际即 `repo/data` 与 `repo/database`；`/opt/global-epidemic-ai/data` 下是**旧数据，勿用勿清**）。两个环境变量仍支持覆盖（未来若迁移数据根，配了即生效），prune/诊断/面板读同一套解析逻辑，行为自洽。**备份注意**：按 `/opt/global-epidemic-ai/data` 做的备份备的是旧目录——要备就备 `repo/data` 与 `repo/database`（面板 radar.service 的 WorkingDirectory 是 repo，读的就是这两个）。
- 环境变量：run_scan.sh 自动加载 `~/.hermes/.env`；推送渠道 `WECHAT_WEBHOOK` / `DINGTALK_WEBHOOK`(+`DINGTALK_SECRET` 加签) / `SMTP_*`；Hermes 投递型渠道由 `hermes send` 自行读 `~/.hermes/.env` 的 `WEIXIN_*` / `FEISHU_*`，可用 `HERMES_PUSH_CHANNELS=weixin,feishu` 把它们纳入定时全量、`HERMES_CLI` 指定 hermes 命令路径；面板 `DASHBOARD_HOST/PORT`、`RADAR_GEO`、`RADAR_POLICY_GENERATE_CMD`、`RADAR_PUBLIC_URL`；Hermes 无头调用模板 `HERMES_RUN_CMD`（`{PROMPT}` 占位符，未配置时退化为待执行提醒推送）。
- **评审核闸门(2026-10-19 引入, 当晚加固)**：用户在某渠道（微信/钉钉/邮箱）提出测试类请求时，强调"反馈必须先在原渠道完成再扩散到其它渠道"。`scripts/push_report.py` 用 `--review-channel <渠道>`（等价 `REVIEW_CHANNEL` 环境变量）启用两段式：
  - **阶段 1**：`push_report.py --date X --review-channel weixin`（用户与 Hermes 说话的个人微信会话）→ 只发审阅渠道，写 `data/reports/.review-pending/<日期>.flag`（首行 `review_channel=<显示名>` 供阶段 2 读回），不写 `.pushed/`；其它渠道不推送。
  - **阶段 2**：用户在审阅端确认后再调 `push_report.py --date X --review-approved` → 把审阅渠道之外的剩余渠道发完，写 `.pushed/`，清理 `.review-pending/`。**审阅渠道以 `.review-pending` 标记里记录的渠道为准**（`--review-channel` 只作兜底）：阶段 2 换会话/换机器执行时容易忘带参数，原实现会静默退化成"全量推送"，让审阅渠道重复收到日报、直接违反"先在原渠道完成再扩散"的红线——2026-10-19 已修。
  - **默认不扩散**：不带 `--review-channel` / `--review-approved` / `--broadcast` 三个之一时，**脚本不推送并以退出码 2 提示**。全量推送必须显式 `--broadcast`（仅定时任务用）。这是刻意的 fail-closed：忘了指定的后果是"没发"（用户马上发现），而不是"发到所有渠道"（要等别人投诉）。
  - **fail-closed 取值校验**：`--review-channel` / `REVIEW_CHANNEL` 认不出的值（如 `weixn`）**报错退出**，不再静默丢弃——原实现丢弃后等价于"没设闸门"→全量推送，中文"企业微信"、简写"wx" 这类写法最常踩。中文别名（企业微信/钉钉/邮箱/微信/飞书）与简写（wx/wecom/email/weixin/lark）现已纳入白名单。
  - **两类渠道（2026-10-20 生产现场新增）**：①**webhook 型**（脚本自己 POST）——企业微信群机器人 `WECHAT_WEBHOOK` / 钉钉 `DINGTALK_WEBHOOK` / 邮箱 `SMTP_*`；②**Hermes 投递型**（借 `hermes send` 投到 Hermes 已配置平台）——**微信 `weixin`**（个人微信会话）/ 飞书 `feishu`。生产现场查证：`.env` 里**没有** `WECHAT_WEBHOOK`，用户说的"微信会话"是 Hermes 的个人微信通道（`WEIXIN_*`），脚本自己发不进去，只有 `hermes send --to weixin` 能把日报送进那个会话（支持 `MEDIA:<path>` 顺带发 Word 报告）。**"微信"→weixin、"企业微信"→wechat，别混**。
  - **Hermes 渠道默认不参与定时全量**：`--broadcast` 的推送集合 = 已配 webhook 渠道（钉钉）+ `HERMES_PUSH_CHANNELS` 指定的 Hermes 渠道（默认空）——免得日报突然开始刷屏用户微信。要把日报也送到微信，用 `HERMES_PUSH_CHANNELS=weixin` 显式打开。
  - **待审期间不得扩散**：存在 `.review-pending` 标记时，任何推送（含 `--force` 与 `--message`）都只发审阅渠道，`--broadcast` 会被挡下。
  - `--message` 自定义文本在**没有**待审标记、也**没有**指定审阅渠道时照常群发（cron fallback 的"待执行提醒"不能被卡）。
  - Hermes 在某渠道会话中复述"先在原渠道完成反馈"的口径时，应在该渠道对应的 `push_report.py` 调用中显式传 `--review-channel <该渠道>`；用户在原渠道确认后再以 `--review-approved` 释放剩余渠道。**不要用不带渠道参数的全量命令**。
- **推送范围锁(2026-10-20 钉钉误推事故后引入, 决定性)**：闸门此前是"提示式"的——「本轮是渠道会话还是定时任务」交给 Agent 临场判断，而 `run_scan.sh` 是 cron 与手动补跑**共用**的入口，手动补跑在 prompt 眼里就是"定时任务那条路"，于是 Agent 选了 `--broadcast`，日报发到了钉钉；且 `run_scan.sh` 里**根本没有 REVIEW_CHANNEL 传递机制**。现在推送范围**由发起方声明并落盘成锁**：
  - **锁文件**：`data/reports/.push-scope/<日期>.lock`（`scope=review|channel=…` 或 `scope=broadcast`），由 `scripts/push_scope.py` 写、由 `push_report.py` 读**执行**。作者：cron 路径 = `run_scan.sh <模式> --broadcast`；渠道会话 = `push_report.py --review-channel <渠道>`（阶段 1 自己会写锁）。
  - **`--broadcast` 不再自声明**：没有 broadcast 锁 → 拒绝（退出码 1，提示走 `run_scan.sh --broadcast` 或 `push_scope.py --broadcast --source <依据>`）；锁是 review → 拒绝（"本轮只发 X"）；只有调度路径声明过的 broadcast 锁才放行。**全量声明还必须写明依据**：`push_scope.py --broadcast` 的 `--source` 留空即拒绝（10-20 现场那条 `source=manual` 的锁就是一次没写依据的全量声明）。
  - **run_scan.sh 不再让 Agent 二选一**：`--review-channel <渠道>` / `--broadcast` 显式参数写进 prompt（确定性指令，无"若是…若是…"），并 `export REVIEW_CHANNEL` 给下游；两者都不给时，**cron 上下文**（祖先进程含 cron/crond）自动按定时任务全量处理，**其它上下文**（手动/Agent 触发）本轮**不扩散**（`--broadcast` 一律拒绝）。**显式 `--broadcast` 也必须在 cron 上下文里才成立**（非 cron 拒绝并退出码 2）——手动补跑与 cron 共用入口，允许它自称定时任务就是把"谁发起的"又交回给调用方。人工运维确需全量补发走 `push_scope.py --broadcast --source manual:运维补发` + `push_report.py --broadcast`（显式留痕）。
  - **阶段 2 无待审记录即拒绝**（原实现是"警告一下照常全量发"，又一个"忘了→发到所有渠道"的口子）。
  - **广播锁有有效期 + 失败即撤销声明**（2026-10-22 检索失败事故后加，红线级）：cron 在跑批**开始**时就写下 broadcast 锁，但那一轮可能根本没跑完（10-22 实测：检索卡死 44 分钟、Agent 放弃、rc=0 假成功，推送从未发生）。锁若无限期留着，当天任何时候 `push_report.py --broadcast` 都会被它放行 → 群发钉钉，**正是 10-20 事故的重演路径**，且 cron 上下文校验拦不住（锁是 cron 自己写的，来源看着就合法）。现在两道堵：①锁的有效期 `SCOPE_MAX_AGE_MINUTES=75`（跑批硬上限——取数拆组后最坏 ~70 分钟 + 推送余量；2026-10-24 由 60 调至 75），过期即拒绝放行并要求重新声明（人工运维须写明 `--source`）；②`run_scan.sh` 在那一轮没推成时**当场 `push_scope.py --clear`** 撤销声明。
  - **跑批"假成功"不得再发生**（2026-10-22 加固）：Agent 放弃时退出码是 0，`run_scan.sh` 直接透传会让 cron 记成功 → 故障静默一整天。现在 `run_scan.sh` 跑完**校验产物**（日报 md + 按范围锁决定的推送/待审标记，且必须是"这一轮新生成"的，按 mtime 判定），校验不过 → `[失败]` + 退出码 1；校验通过才补 Word。另有 `timeout` 硬上限（默认 2400s，防白烧 40 多分钟）与网关健康预检（`hermes status`，最多等 180s；10-20 实测撞上网关重启 `Gateway draining` 时整轮扫描 8 秒就废了）。
  - **取数段收尾产物兜底（2026-10-22 晚）**：拆段修复后仍有 3 轮实测失败——取数段 Agent 每轮都在"存档完成、写 `candidates.json` 之前"耗尽单轮工具调用预算（当天 6 条候选原文全部落盘，候选清单却始终没写出来），加工段按"文件不存在就跳过"指令空转出报，**6 条原文一条没进库**。两道修复：①取数段 prompt 把 `candidates.json` / `search-log.md` 从"收尾交付"改为"**每存档一条立即追加**"；②`run_scan.sh` 在取数段结束后（无论成败，`--stage process` 补跑同样）调用 `scripts/synth_candidates.py` 从当日 meta.json **无损合成**最小版候选清单（title/url/域名，`country_en`/`publish_date` 等语义字段留空，由加工段照抽取规则从存档原文补齐），脚本幂等、不联网、不编造、与已有 candidates.json 按 url 去重合并（Agent 已写的字段不会被覆盖）。
  - **加工段冷启动超时回归（2026-10-22 深夜）**：拆段后当晚三轮实测全部撞死在加工段 900s 超时——而拆段前旧单轮流程 10-11~10-21 每轮全程仅 3-7 分钟。根因：拆段把抽取留给了加工段，而加工段是**全新冷会话**，必须把全部存档原文读进上下文（12 条 ≈ 12 万 token）再逐条抽取，旧流程"搜到一条、趁原文在手当场抽取"的零成本优势被丢掉了。修复：**取数段就地抽取**——每存档一条，立即把该条的 policy 记录追加写进 `extracted-policy.json`（与 candidates.json 同一条边存边写纪律）；**加工段降级为轻收尾**——主输入改为 `extracted-policy.json`，对照 candidates.json 只补「已存档但未抽取」的漏条（先查 search-log.md 是否已判不合格，确实漏抽才读原文），严禁重读已抽取条目的原文，随后 normalize → risk → report → push。synth_candidates.py 兜底仍只合成 candidates.json（抽取需语义理解，脚本无法无损合成；取数段崩溃导致 extracted-policy.json 缺失时由加工段补抽兜底）。另两处同日修复：`run_scan.sh` 的 `timeout` 只能杀 CLI 等待进程、杀不死网关侧 Agent（超时判定失败后 Agent 仍在跑、仍在耗配额，13:01 一轮"超时后反而 rc=0 成功"即孤儿 Agent 侥幸写出日报），2026-10-23 已修（见下条）；Ubuntu cron 不认 crontab 里的 `TZ=` 调度（只当作业环境变量），当天误改成 `30 7` 后实际按 UTC 触发＝北京时间 15:30 跑批，已改回 `30 23`（UTC）＝北京 07:30。
  - **取数段 token 经济三连修（2026-10-23 引入）**：10-23 实测取数段 90 轮/22 分钟/输入 12.9M token（上下文 21k→233k 逐轮全量重发），与加工段合计 30 分钟灌 ~16M 进 MiniMax 窗口触发 429。三个病根与对应修复：①**约 20 个死通道每天重新探测**——新增 `scripts/channel_health.py`（确定性、只读、不联网），从近几日 search-log.md 提取不可用通道，`run_scan.sh` 在取数段启动前把名单注入 prompt（连续两日死→本轮直接跳过；单日死→至多一次 5 秒复检；通道名跨日写法有出入，匹配前做归一）；②**一通道一次调用 + 整页正文裸进上下文**——取数 prompt 改"批次化探测"（同组通道一个 bash for 循环一次探完，只回显状态清单）+"先落盘再摘录"（判断内容只准 grep/python 摘 ≤2KB，单次工具输出 >30KB 判违规）；③**就地抽取改从存档文件抽**（grep/python 摘 quote/日期，每次 ≤2KB、逐字摘自存档文件），并新增红线：取数段严禁运行 normalize/risk/report/push（防抢跑把 first_seen 记错日子——10-23 凌晨实收：收尾孤儿 Agent 在北京零点后入库，把前日存档记成当日 first_seen）。预期省 50-70% 取数段 token。**另(同日代码复查发现, 红线级)**: run_scan.sh 的 prompt 是双引号赋值、最终经 `eval` 拼进 `hermes -z "..."` —— prompt 文本与任何注入内容里**严禁出现 ASCII 双引号/反引号/$**：双引号会把赋值从中间切断, `bash -n` 不报错但运行时 `PROMPT_FETCH` 为空、整轮静默退化走错分支(cron 场景=空日报照常推送)。纪律: prompt 内示例命令一律用单引号(如 `curl -w '%{http_code}'`), 中文强调用「」; 通道体检名单在 channel_health.py 输出与 run_scan.sh 注入处做两道清洗。改动 prompt 后必须跑运行时干跑验证(桩掉 HERMES_RUN_CMD 落盘 prompt 再断言), `bash -n` 不够。
  - **孤儿 turn 终止（2026-10-23 引入）**：受控实验确认 `hermes -z` 只是把 prompt 经 websocket 提交给网关，turn 由网关守护进程执行——`timeout` 杀掉的 CLI 只是断开 ws（agent.log 可见 `client_disconnect`），网关侧照跑到 max_turns（10-22 实测孤儿跑满 90 轮 ≈ 8M token；10-23 取数段孤儿超时后仍多跑并抢跑 normalize）。网关没有按会话终止的 CLI（`pause` 只挡新 turn、`sessions` 无 stop、控制套接字无 interrupt 动词、`--resume` 新 turn 只会在 FIFO 里排队），且网关看门狗是**不活动**触发——活跃的孤儿永远打不断。唯一确定性手段：阶段超时（rc 124/137）后 `hermes gateway restart`——`restart_drain_timeout=0` 立即硬中断所有在跑 turn，被中断会话按 Hermes 语义"下条消息续跑"，用户微信在途消息只是晚点回。run_scan.sh 的 `_abort_gateway_orphans` 在取数/加工/单轮三处超时分支调用，重启后等待网关就绪再进下一段；`SCAN_ORPHAN_RESTART=0` 可关闭。
  - **取数幂等锁 + 日预算刹车(2026-10-24 token 爆量事故后引入, 红线级)**：当天 6 个扫描会话烧穿 Token Plan（429，连微信对话都调不动），而 6 条存档 09:39 已落齐——12:50/13:54/14:55 三轮重复取数零新增、白烧 ~126 万输入 token + 3200 万 cache 读（其中 4 个会话绕过 run_scan.sh 直接 `hermes -z`：无超时看护无幂等检查，12:50 那轮还在用部署前的旧 prompt 重读 58KB sources.yaml、12 个文件 125KB）。三道修复：①**取数幂等锁** `data/raw/<日期>/.fetch-done`——取数段跑过且交付（rc=0 或已有存档）即写标记，之后任何取数请求（含手动）看到标记直接跳过进加工，强制重取必须显式 `--refetch`（超时且 0 存档不写标记，允许下一轮重取）；②**日预算刹车** `scripts/token_budget.py`（只读 `~/.hermes/state.db`，可用 `HERMES_STATE_DB` 改路径，fail-open）——东八区当日 Hermes 折合消耗（input+output+cache_read×0.1，`SCAN_CACHE_WEIGHT` 覆盖）≥ 预算（默认 400 万，`SCAN_TOKEN_DAILY_BUDGET` 覆盖）时取数段不再启动，降级为只加工已有存档（数据不丢，损失止于当日增量），并在 search-log.md 留痕；③**统一发射口** `--stage fetch`——会话/人工补数一律走 run_scan.sh（自带超时看护/幂等锁/预算刹车，scope 强制 none 不碰推送），**严禁自行拼 hermes -z 扫描 prompt 或复刻取数指令**（global-policy-search skill 红线已同步）。
  - **取数分块 + 通道确定性预探(2026-10-24 P1, 10-25 晨跑再修)**：取数单作业不收敛——10-24 两轮 90/90、两轮 50/50 打满；10-25 必扫 21 源对单组仍 50/50 打满且 Agent 把候选**囤在对话里 0 交付**——①**按 6 源对/块切块**：`scan_targets.py` 把当日全部源对（必扫+轮转，按固定优先级序）按 `GROUP_CHUNK=6` 切成 K 块，`--group N` 渲染第 N 块、`--groups` 输出变长 `n1=.. nK=..`；run_scan.sh 逐块发起、超时按源对数加权（保底 360s）、单块打满只废单块（存档边存边写不受牵连），prompt 模板 `@@COUNTRY_BLOCK@@` 逐块替换、纪律含「进度自检：扫到第 3 个通道时 data/raw 下必须已有存档」；解析失败退回单组全量旧口径；②**通道 HTTP 探测前移出 Agent**：新增 `scripts/probe_channels.py`（curl 8 并发、单通道 6s、只看状态码，[dead]=非 2xx/3xx 或连接失败，与 channel_health「不可用」同口径），状态清单注入 prompt，Agent 对 [dead] 只记 search-log 一行不再花工具调用——治理后一轮仍有 26 terminal + 25 execute_code 的探测/摘录调用，这是砍掉的第一块；③`SCOPE_MAX_AGE_MINUTES` 60→75（分块后最坏 ~70 分钟，防止"这一轮还在跑"的合法广播锁被误判过期）。
  - **空输入短接(2026-10-25 晨跑事故后引入, P4 前后共用)**：取数 0 交付（0 存档且无候选/抽取记录）时，加工段**不派 Agent**——run_scan.sh 直接 `report.py`（只出 Markdown，Excel/Word 按需）确定性出报、按范围锁确定性推送（broadcast/review 才推）、自动补一份说明性 policy-findings.md。实测 10-25：空清单下加工 Agent 无视「不联网检索」红线自发联网重做取数（194 万折合、50 轮打满、入库/出报一步没跑到）。
  - **P4 确定性管线(2026-10-25 定稿, 10 分钟硬约束驱动)**：Agent 会话对「轮次上限 / Token Plan 耗尽(429) / 阶段超时」任一死法都是**整轮全损**(10-25 三连败实证: 50/50 打满 0 落盘、空输入抢跑、429 切断), 而用户约束全链路 ≤10 分钟。方案=脚本开车、LLM 只当顾问: ①`scripts/fetch_pages.py` 确定性取数(probe_channels 预探复用跳死通道 → curl 8 并发抓入口页 → 链接抽取 + 多语种日期窗口过滤(7 天) → collect.py 存档(单源 ≤2 条; 当日总条数 2026-10-28 起默认不限——取数零 LLM 后 12 条/日反成覆盖瓶颈, 10-28 实测配额被栏目页耗尽致 12 条全拒) → candidates.jsonl 逐条追加 → search-log 逐源留痕), **零 LLM**; ②`scripts/extract_records.py` 每份存档**一次** hermes -z 单轮微调用(prompt=字段模板+剥 head 后正文摘录≤8KB——2026-10-28 起读**全文**定位正文, 旧版只读文件头 8KB 让大 head 页面全军覆没(12 条全被「无正文」拒收, 阿根廷新城疫真政策被误杀), 输出 key=value 行, 本地解析嵌套 source.* 并校验 url/quote), 研判四维并入同一次调用, `--stage risk` 在 normalize 后按当日 url→event_id 确定性写回; 单份失败(429/超时/坏输出)重试 1 次后跳过留痕, **429 快速失败不烧重试**; ③`run_scan.sh policy` 默认走此管线, `--agent` 回退旧路径; prompt 模板与输出均不含 ASCII 双引号/反引号/$。**诚实取舍**: 链接启发式召回率低于 Agent 浏览(无日期线索只记 search-log 线索; 需 web_search 发现的条目如输华议定书类暂不覆盖), 覆盖率后续按源补 pattern(ePing 优先)。
  - **存档配额口径(2026-10-27 修正, A1)**：当日存档上限一律按**存档条数**计(`*.meta.json` 个数 = 条数), 交付文件(`candidates.jsonl` / `search-log.md` / `extracted-policy.jsonl` / `policy-findings.md` / `.fetch-done`)**不占配额**。原 `collect.py` 数的是目录**文件总数**, 而每条存档产出两个文件(正文 + `.meta.json`)再加交付文件 → 标称"≤12/日"实际只存得下 **6 条**, 而 `fetch_pages` 的 `already` 与 `run_scan.sh` 的 `RAW_N` 终检都按条数计, 两套口径不一致, 47 源的每日覆盖被悄悄压掉一半(隔离实测: 修复前第 7 次即被拒, 修复后第 13 次才拒)。现由 `collect.count_archives()` 统一口径, `fetch_pages` 复用同一函数; 参数改名 `--max-archives-per-day`, 旧名 `--max-files-per-day` 保留为别名(两个都给且不一致 → 报错退出)。
  - **工具输出硬上限(2026-10-24 P2)**：「≤2KB 摘录 / 8KB 单次红线」从 prompt 纪律升级为**脚本保证**——新增 `scripts/jsonl_append.py`（JSONL 单行追加器：只回执一行 `ok +N`、点号键落嵌套 `source.*`、空值存 null、缺标题/URL 拒追加防残行）与 `scripts/snip.py`（摘录器：默认/--grep 都硬性截到 ≤2KB 并带截断标注），取数/加工 prompt 已钉死两者用法，并**内联抽取键值模板**（顺带补上 92dbe1e 的缺口：prompt 禁读仓库文件、却让 Agent「按 prompts/policy-extraction.md 的字段规则」抽——字段规则既不在上下文里又不许读）。网关侧 `~/.hermes/config.yaml` 的 `tool_output.max_bytes` 部署时 50000→12000（全局硬兜底， 与 max_turns 同属 VPS 侧配置， 不在仓库内）。
  - **生产更新**：`bash scripts/deploy_update.sh policy`（git pull + 依赖 + 自检）。仓库只有 clone 没有更新机制，生产不 pull = 闸门加固根本没生效——这正是 10-20 事故的载体。
  - **现场诊断**：`python scripts/diagnose_push.py` 一次打印：运行代码 commit（与远端是否一致）、当日范围锁/待审/已推标记、渠道配置（自动读 `~/.hermes/.env`，只配一个渠道时会提示"先在微信审阅"跑不通）、crontab 是否显式声明范围、调度日志尾部（自动找 `cron.log`/`scan.log`，有无 `scope=` 标记＝新旧版 run_scan.sh）。推送内容尾部也带 `代码 <commit>` 指纹，`.pushed` 标记带**范围与声明来源**。
- **Word 附件（2026-10-20 现场发现 → 2026-10-25 调整为按需）**：10-20 的事故形态是"Word 由 Agent 照 prompt 执行 `--docx`、跑批漏了、推送侧 `if isfile` 静默跳过附件，用户以为有 Word 却只有正文"。当时修法是跑批/推送两道 `--ensure-docx` 自动补齐 + 如实标注。**2026-10-25 起语义反转：跑批只产 Markdown 日报，Excel/Word 按需人工生成**（`report.py --excel/--docx` 或面板一键生成），跑批与推送都不再自动生成/补齐：
  - 推送按"文件在才带附件"执行：Word 存在就随邮件/Hermes 附上；不存在正文页脚写「⚠️ 本次无 Word 附件(Word 按需生成: report.py --docx)」，控制台打 `[提示]`，`send_hermes` / `send_mail` 附件缺失仍打 `[WARN]` 不静默。
  - `report.py --ensure-docx` 保留为**人工按需入口**（幂等；md 缺失不补，防空壳 Word 掩盖跑批失败——10-22 教训）。
  - `report.py --docx` 的异常一律优雅降级但留痕（不崩、不装没看见）。
- **推送卡片内容口径（2026-10-27 用户定）**：IM 卡片每条 = **标题（超链到原文）+ 正文是整个政策的简介**。
  - 正文用抽取阶段写的 `summary_cn` **全文**（缺失退 `summary_en`，再缺则不写正文行——不拿标题冒充简介、不编造）；**不再**拿截断到 60 字的 `impact_rationale` 顶替（研判理由仍留在完整 Markdown/Word 报告里）。
  - 标题保留 `[标题](原文URL)`；无 URL 时不写空链接 `]()`。
  - **所有渠道同一份文本**：微信侧审阅推送的就是钉钉那份正式内容（用户原话「推微信侧的测试内容，需要和正式推送钉钉的要一致，不然就不是测试了」）——不做渠道特供渲染。
  - **条目之间留空行**：微信单条上限 2000 字且按 markdown 块打包，整段超限会被**静默截断**（`gateway/platforms/helpers.py` 的 `greedy_pack_blocks` overflow 分支）；留空行后每个条目自成一个块，超限时按条目边界切成多条，一条政策都不丢。
  - `_cut` 按渠道字节上限截断时必带「已截断」提示，不静默丢内容（企业微信 3800 字节上限的遗留见 `docs/known-issues.md` M18）。
  - 微信投递报错 `iLink sendmessage session not ready` 是**会话未就绪**（需对方先给机器人发消息），与 target 解析无关，**不要**为此加重试或改 `.env` target——见 `docs/known-issues.md` M17。

## 约定与注意事项

- 面向用户的文案（docstring、CLI 输出、校验报错、日报、文档）**一律中文**；代码注释也用中文，风格贴近现有 `%` 格式化、stdlib 优先（urllib 而非 requests）。
- 开发在 Windows（注意 CJK 字体：templates/base.py 按 platform 选 Microsoft YaHei / Noto Sans CJK SC），生产是 Linux VPS。
- webapp 面板只读 + 一键生成日报；events API 需显式 `record_type=policy` 才返回数据。勿裸暴露公网。
- 地理编码（2026-11-21 重做）：**内置离线质心表 `webapp/geo_centroids.json`（313 条，覆盖 ePing 全部 189 成员名）优先 → 磁盘缓存 `data/geocache.json`（只存成功结果，失败不落盘、加载时丢弃历史 None）→ Nominatim 在线兜底**（网络级失败关闸 10 分钟，防 /api/events 被逐国烧超时卡死）；坐标只用于打点，展示名仍是 country_cn（涉台表述不受影响）。`RADAR_GEO=0` 关闭；同国多点做确定性偏移。诊断用 `python scripts/diagnose_map.py`（只读）。**面板 API 带 gzip + ETag/304**（1.2MB → 0.2MB；数据没变 304 零传输）——别去掉，劣化传输路径下裸大响应会让前端 fetch 永远等不完、整页数据区死掉（known-issues H7）。
- **地图国界底图（2026-11-26 新增）**：面板原先只有 Esri 栅格底图 + 事件圆点，**没有国家面层**，无法按国家着色。现引入矢量底图：`scripts/build_map_geo.py` 按固定来源生成 `webapp/static/geo/{world,china}.geojson`（可复现，**底图固化进仓库，生产不依赖任何外部地图服务**——jsdelivr 实测被重置，与 M49 的 nominatim 同类教训），前端经 `/api/geo/<name>` 取（gzip + ETag/304）。**着色口径**：中国面（DataV 官方审图口径的分省数据）与争议领土一律红色，其余国家灰蓝；世界文件里已剔除 `China` 要素以免两套边界叠画；争议领土（克什米尔地区、中印边界未定界区、锡亚琴冰川）在世界文件里以 `tag=disputed` 标出，红色 + 虚线边界；右下角另有南海诸岛插图（官方地图惯例）。**图例只留影响等级色标，国家着色与数据来源一律不写文字说明**（用户 2026-11-26 两次拍板）。**体量是硬约束**：底图必须经抽稀（世界 eps=0.12°、中国 eps=0.03°，gzip 合计 ~175KB）——中国侧→海外 VPS 的劣化链路上未抽稀的 370KB 拉不完，**红色中国会整个不出现**（known-issues M52）；**改完抽稀参数必须跑 `python scripts/build_map_geo.py --check`**，它校验关键点位与各要素环数下限，抽过头直接红字报错。**改底图必须改 `build_map_geo.py` 并重跑**，别手改 geojson。
- cron 部署要求时区 Asia/Shanghai，且需在 crontab 手工补 PATH（见 config/crontab.example）。
- 提交信息用 conventional commits（feat/fix/docs/chore(scope)），详见 git log 风格。
- 敏感区改动前先读：`docs/event-schema.md`、`prompts/policy-impact.md`（研判口径）、`config/sources.yaml`（源分级 tier、track 轨道、schedule 档位与国别周轮转分片）。
- **源的 `track` 决定是否进入 policy 档主动扫描**：`policy`=政策动作源（主动扫）；`outbreak`=疫情事件源（不扫，仅研判背景）；`background`=中国侧与标准名录（不扫，仅背景）。2026-10 起 policy 档只扫 `track: policy`——疫情源在本分支几乎不产出政策动作却吃检索预算。改源清单时新增源必须显式写 `track`。
  - **例外（2026-10-15 确认, 2026-10-18 改）**：`cn-sps-aggregator` 在 2026-10-15 被放宽为 tier 1+`track: policy`；2026-10-18 决定**仅省级 TBT 咨询中心 + 商务部**留作 tier 1（5 个站），**`tbtsps.cn`（海关总署标法中心）撤除**——它同时大量转载中国海关总署公告与商务部贸易环境专刊，混进政策台账会绕过"中国自身措施不入台账"的红线，且其转载内容会被下一轮 cron 当原料回抓，形成信源同质化循环。`tbtsps.cn` 同步移出 `OFFICIAL_DOMAIN_SUFFIXES` 并加入 `THIRD_PARTY_HINTS` 双重保险。其余商业 `.com`/`.org` 聚合站（如 `tbtguide.com`、`c1f.com`）不在此列，仍强制降 tier 3。
- **国别主干（2026-10-25 起每日全扫）**：`policy_watch_countries` 六档**全部每天进清单**——P4 确定性取数（curl，零 LLM）后源数不再消耗 token（抽取成本只跟存档数走，单份极小；当日存档 2026-10-28 起默认不限，防洪水位是单源 ≤2），周轮转分片失去省 token 的存在前提，`shard` 字段与 `weekly_shards` 段已废弃（保留仅为兼容解析器，无过滤效果）。**新增 policy 源必须挂到某个国别的 `source_ids`**，否则不会被主动定位到（2026-10 修正了 16 个孤儿源，含 ru-fsvps/jp-maff/eu-sante-sers 等）。历史教训（H17）：10-24~10-25 期间轮转档因 `weekly_shards` 配置断裂导致 23 个源无任何调度日，每日全扫后此缺陷类别整体消除；自测有"任意两天清单一致 + 六档全在 + 7 天并集=每日清单"不变量防回归。
