# 已知问题与限制 (known-issues.md)

> 体检沉淀与工单跟踪。本文件登记代码库**已识别但未修复**的问题,按"高/中/低"分档。
> 修复后从"未修复"移入"已修复"区,保留作为历史与回归参考。
> 上次体检: **2026-12-21**(空转源入口调研两批: 第一批(澳 / 美 / 韩 / 加 / 越)韩国农林部换成三个栏目列表页源、澳越两个死源退役为 background, 五源只一源能靠换入口救活, 详见「已修复」区 2026-12-21 小节; 第二批(其余零产出源)没有一个能靠换入口救活, 查出取数内核三处缺陷(`<base href>` / 日期扫描窗口 / HTTP 200 的反爬挑战页)并处置了十个零产出源; 修的过程中查出**上一批引入的回归 S6 —— ePing 关注面挂在在扫的国别源上, 澳越退役后两国通报面会丢**, S1~S3 / S5 / S6 当日全部修复, **待部署**, 见「未修复」区 S1~S6), 此前 **2026-12-19**(产出偏低诊断 → 扩容与可见性八项 E1-E5 / A1-A3 当轮闭环; 其中两项**按生产实证改了设计**(E1 已拒记忆的阈值、E5 骨干源退出码必须在源头修), 一项收紧了范围(A2 已见链接复查); M54 随 E5 闭环, 回归 446 + 55 全绿; 详见「已修复」区 2026-12-19 小节), 此前 **2026-12-06**(全仓代码走查: 四线并行审计(取数编排/抽取·入库合同/投递展示·安全/运维工具·文档)共报 37 条实证发现, 高危 4 条(H1 配额截断静默丢政策 / H2 裸 url 键判成功永不重试 / H3 主机解析双口径绕过官方域与第三方黑名单 / H4 面板 `_geo_cache` 同名冲突致 `/api/events` 整块 500)**当场闭环**(各配回归用例, 修复前逐条失败), 其余 28 条留册(中危 8 / 低危 5 / 文档漂移 8 / 测试盲区 7); 完整报告 `docs/audit-2026-12-06.md`), 此前 **2026-11-20**(升级后全仓复审: 四线并行代码审计(取数编排/抽取/入库合同/投递展示与安全)共报 42 条实证发现, 去重后 **23 条当场闭环(13 高危 / 6 中危 / 4 低危)**、12 条留册; 详见文末「2026-11-20 巡检」小节), 此前 **2026-11-03**(e112315 口径收紧部署后生产验证: 存量清理 46 条实测误标 1 条已挽回, scope_guard 误杀模式与判定缺口入册 M22/M23/C13), 此前 **2026-10-29**(urlwatch 取数内核代码走查: 条件请求/关注面指纹/并发存档/取数闸门四组问题; P0 取数闸门与 P1 存档并发串扰当日修复, P2 陈旧状态文件同批修复, M20 及五项低危项入册), 此前 **2026-10-27**(P4 管线代码走查: 存档配额口径 / 空输入语义 / 研判写回 / 抽取契约四组问题; H19 当日闭环, H20 与 M14-M16 入册), 再此前 **2026-10-24**(全量代码审查: 推送链路 / 扫描编排 / 数据合同与展示层三线并行, 高危 H1/H2/H4/H5 当日修复, 见文末 2026-10-24 小节)。

---

## 未修复

### 高 (2026-10-24 体检新增, 建议立即排期)

#### H3 · 取数段非超时失败(rc=1/2)被静默吞掉 —— 空日报照常全量推送, rc=0 假成功
- 位置: `scripts/run_scan.sh` 取数段 FRC 分支(约 :366-372)
- 现象: `FRC` 只在 124/137(超时)时处理, 其它失败码只打一行日志"继续加工出报",
  之后不再被引用。取数段 CLI 以 rc=1/2 失败(ws 提交失败/网关瞬断)而加工段正常时:
  零存档空数据照样出报并 broadcast 推送"今日无新增", 产物校验因无存档目录全部放行
  → cron 记成功; 且该形态不触发孤儿清理, 网关侧孤儿 turn 继续烧配额。
- 建议处理: FRC 非 0 时置 MISSING 或至少记录失败因子, 与 1afdbbd 的"有存档 0 入库
  判失败"对偶补上"取数没跑成也不许判成功"。

#### H20 · "取数全挂"与"安静日"不可区分 —— 0 存档即推"今日无新增", rc=0 假成功
- 位置: `scripts/run_scan.sh`(确定性取数分支 ~:471-477、:605-614、:635-654 空输入短接)、`scripts/fetch_pages.py`(返回码)
- 现象: 取数段 rc 不为 0 时只打一行日志就继续; 而"47 个源全部预探 dead"这种**取数全挂**的
  形态里 `fetch_pages.py` 返回的**恰恰是 0**(逐源记 search-log 后正常收尾)—— 于是两条路都落到
  "0 存档 → 空输入短接 → 确定性出报 → 按范围锁推送 → 产物校验全过 → exit 0"。
  推送出去的是"今日无新增 0 条", 而真实原因是网络/网关/证书全线故障。
  `known-issues` 的 H3(取数失败被静默吞掉)在 Agent 分支已修, **P4 确定性分支等价形态仍在**。
- 关键点: 只把 `FRC≠0` 判失败**不够** —— 全挂时 rc 本来就是 0。
- 建议处理: `fetch_pages` 把预探结论(存活源数 / 全灭标记)写进当日 `search-log.md` 或独立状态文件,
  `run_scan.sh` 读它: 存活源数为 0 → 判**基础设施故障**(失败, 不推送"今日无新增"),
  并与"确有窗口内条目但一条没命中"区分开; 同时把 `FRC≠0` 也纳入失败因子(与 H1/H2 对偶)。
- 附带: `fetch_pages.py` 的 `already` 计数已改为复用 `collect.count_archives()`(H19 口径统一后),
  这也是把"预探存活数"一并落盘的自然落点。
- → **2026-10-29 闭合(新内核路径)**: urlwatch 取数内核(`scripts/policy_fetch.py`)按 per-source 状态汇总,
  落盘 `data/raw/<日期>/fetch-status.json`(`sources_alive` / `infra_failure`); `run_scan.sh`
  读它, 存活源 0 时判基础设施故障并**中止本轮、不推送「今日无新增」**, 同时撤销全量声明。
  同日审查再补两处(2026-10-29 P0/P2): ①闸门改看**本轮取数段的成败**, 而不是「状态文件存不存在」
  —— 取数器崩在写状态文件之前时没有文件可读, 原实现会放行 → 空输入短接把「取数失败」当成
  「今日没有新政策」出了一份 0 条日报还推送出去(H20 的事故形态换个触发原因而已); 现在
  「取数段非零退出 + 0 存档」一律判取数失败并中止(取数失败但已存到东西的不在此列);
  ②取数段开始前清掉上一轮遗留的 `fetch-status.json`, 陈旧文件不再参与判断 —— 否则 legacy
  回退取基线会被上一轮的「全挂」结论误伤中止。
  **旧取数器(`fetch_pages.py`)与 `--agent` 旧路径该缺陷仍在** —— `POLICY_FETCH_ENGINE=legacy` 时依旧, 见「已修复」段。

#### H6 · 展示/投递层注入三连(数据源自外部网页, 攻击面真实)
- 位置与形态:
  ① **Excel/CSV 公式注入**: `scripts/report.py` export_table —— `title_cn`/`summary_cn`/
     `source.name` 以 `=`/`+`/`-`/`@` 开头时, openpyxl 存为公式、CSV 裸写, 打开台账即
     触发 DDE/外链。修法: 写入前给危险前缀加 `'` 前缀。
  ② **面板 stored XSS**: `webapp/app.py` mdView 用 `marked.parse(t)` 直接赋 innerHTML,
     marked 默认放行内联 HTML; 标题含 `<img onerror=...>` 或 source.url 为
     `javascript://官方域名/...`(入库端只查域名后缀不查 scheme)即执行。修法: 配置
     marked sanitize 或引入 DOMPurify, 链接渲染前校验 scheme 白名单。
  ③ **MEDIA 附件注入**: `scripts/push_report.py` brief_text 把库内标题拼进正文不清洗
     换行, send_hermes 只在尾部追加 `MEDIA:` 行 —— 若 hermes 解析正文中任意 `MEDIA:`
     行[待验证: hermes 的 MEDIA 解析规则], 标题注入即可外发任意白名单路径文件(含
     G11 的凭据快照)。修法: 标题/正文剥离换行 + `MEDIA:` 路径白名单只认
     `data/reports/`(即 G11 处置②, 至今未落地)。

### 中 (建议排期修)

#### M1 · 合并 patch 不过滤空串, 且 source dict 整体替换抹掉 official_note 审计留痕
- 位置: `scripts/normalize.py` upsert merge(约 :656-661)
- 现象: `v not in (None, [], {})` 放过空串 `''` —— 重抽写 `summary_cn: ""` 会覆盖旧摘要;
  `source` 是 dict 整体替换, 旧记录经 `official:1` 逃生口生成的 `source.official_note`
  在下一次合并更新时必然丢失, 事后审计链断裂。
- 建议处理: patch 过滤加空串; source 按 key 深合并或至少保留旧 official_note。

#### M2 · B3 已修复项回归: dry-run 不再提示"今日已推送过"
- 位置: `scripts/push_report.py` dry-run 分支(git 证据: 0459442 重写时删除了 ea9b0e8 加的提示行)
- 现象: 当日已推送后 `--dry-run` 只打"将发送到 X", Agent 会被误导带 `--force` 补发
  造成重复推送(正是 B3 当初要防的场景)。
- 建议处理: 恢复 2026-10-18 B3 的提示行; known-issues"已修复"区该条与现实不符。

#### M3 · HERMES_PUSH_CHANNELS / HERMES_CLI 不在 PUSH_ENV_KEYS —— 人工直跑渠道集合静默不一致
- 位置: `scripts/push_scope.py` PUSH_ENV_KEYS(约 :159-160); `hermes_broadcast_channels`
  运行时读 env, `HERMES_COMMAND` 模块导入时固化
- 现象: 把 `HERMES_PUSH_CHANNELS=weixin` 写进 `~/.hermes/.env`(最自然的配置位置)后,
  cron 经 run_scan.sh source 全量 .env 正常, 人工/Agent 直跑只补 PUSH_ENV_KEYS 那 8 个
  webhook/SMTP 键 → 全量集合静默少发微信(G6 同族缺口)。
- 建议处理: 两个键补进 PUSH_ENV_KEYS; HERMES_COMMAND 改为用时读取。

#### M5 · 全链路无并发锁, am 与 policy 超时预算叠加后可撞车
- 位置: `scripts/run_scan.sh` 全文(无 flock); 单轮最坏 ≈56 分钟
  (预检 180 + 取数 1500 + 孤儿重启 600+180 + 加工 900)
- 现象: am(06:30)拖满即 07:26 结束, 余量稍大就与 policy(07:30)重叠; 手动
  `--stage process` 补跑也可与在跑轮次并发 → 双 Agent 抢配额、collect seq 撞号(C6)、
  范围锁/推送标记竞态。
- 建议处理: `exec 9>"$DATA_DIR/.scan.lock"; flock -n 9 || exit`; crontab.example 补约定。

#### M6 · run_scan.sh 未 export EPIDEMIC_DATA_DIR —— Agent 侧写入目录可能与校验目录分叉[待验证]
- 位置: `scripts/run_scan.sh`(DATA_DIR 就地取值不 export)
- 现象: Agent turn 在网关守护进程环境执行, 不继承 run_scan 的 shell 变量。若
  EPIDEMIC_DATA_DIR 只配在 cron/调用方环境而不在 `~/.hermes/.env`, 产物校验盯
  `$EPIDEMIC_DATA_DIR/reports` 而 Agent 写 repo 内 data/ → G13 的 100% 失败形态复活。
- 建议处理: run_scan.sh `export EPIDEMIC_DATA_DIR`(与 EPIDEMIC_DB 一并), 或校验前
  显式传给下游命令。

#### M8 · 推送幂等无文件锁: TOCTOU 双发 + 部分成功不写 .pushed 导致重发全部渠道
- 位置: `scripts/push_report.py` 幂等检查(约 :550-575)与发送+写标记(约 :706-743)之间无互斥
- 现象: ①并发调用两边都通过 isfile 检查 → 双发; ②广播中任一渠道失败(ok<len)→ 不写
  `.pushed` 也不写 pending → 下一次合法调用把已成功渠道再发一遍。
- 建议处理: 写标记改为"先占后发"(O_EXCL 创建 + 内容记录已发渠道), 失败重试只补发缺口。

#### M9 · 外部提供的 event_id 不校验 12 位 hex, 一条脏记录打崩整个面板
- 位置: `scripts/normalize.py` fill_defaults(约 :621, `e.get("event_id") or ...`) +
  `webapp/app.py` `_jitter`(`int(event_id, 16)` 无保护)
- 现象: 输入 JSON 手写 `event_id: "ZZ-9"` 原样入库; 该国地理编码命中时 `/api/events`
  抛 ValueError → 整体 500, 台账+地图全空, 无单条隔离。
- 建议处理: normalize 校验外部 event_id 为 12 位 hex; webapp _jitter 捕获异常回退 0 偏移。

#### M10 · policy_key 在 event_id_of 不做 strip/lower, 空白/大小写差异导致同一政策拆条
- 位置: `scripts/normalize.py`(约 :434 vs :445 —— `_subject_components` 有 strip,
  `event_id_of` 的 `e.get("policy_key")` 直接用)
- 现象: `' AB '` 与 `'AB'` 算出不同 event_id, 同一条政策 first_seen/研判结论分家(B2 同族)。
- 建议处理: event_id_of 对 policy_key 同样 strip().lower()。

#### M11 · 无斜杠 URL(`https://host?list=all`)整体绕过聚合页拦截
- 位置: `scripts/normalize.py` `_is_aggregate_url`(约 :316-322, 早退发生在 query 判定
  与 host 兜底之前)
- 现象: URL 在 host 后直接跟 query、无 `/` 时, 连 AGGREGATE_HOSTS 兜底都被跳过
  —— 2026-10-19 专门堵的目录页绕道口子在这类写法下重新打开(F5 的姊妹)。
- 建议处理: 早退前先完成 query 参数与 host 兜底判定。

#### M12 · geo 编码持全局锁做网络请求, 冷缓存时面板分钟级无响应(C12 叠加无自愈)
- 位置: `webapp/app.py` country_centroid(锁内 sleep 限速 + urlopen 8s 超时)
- 现象: 首次部署/缓存冷时一次请求串行查 N 国(N×1.1s+), 期间所有需要 geo 的请求排队;
  叠加 C12(失败永久缓存 None)后该国会从地图永久消失。
- 建议处理: 锁只护 cache 读写, 网络请求移出锁外; 失败不落缓存(与 C12 一并修)。

#### M13 · collect.py 抓 PDF 按 utf-8 强解成 mojibake, 且 resp.read() 无大小上限
- 位置: `scripts/collect.py` fetch(约 :43-51)
- 现象: ePing PDF 直链是流程明文要求存档的对象, `application/pdf` 无 charset →
  errors="replace" 解码后存档不可读, "source.quote 逐字摘自存档文件"对此类存档不可满足;
  超大响应全量入内存; 30s timeout 是 per-blocking-op, 慢滴流可拖更久。
- 建议处理: 二进制 Content-Type 直接落盘不解码; 流式读设上限(如 5MB)。

#### M14 · 研判写回按 source.url 唯一匹配 —— 同 URL 多条政策只有一条拿到四维
- 位置: `scripts/extract_records.py` writeback_risk(约 :273 `by_url = {u: eid for eid, u in rows if u}`)
- 现象: 匹配靠 `source.url → event_id` 的字典映射, **同 URL 出现多次时后者覆盖前者**。
  一份存档含多条政策(同一页面公告多个措施), 或多国引用同一份 EUR-Lex 文件时,
  只有最后一条被写回研判, 其余静默留在 `risk.py --list-pending` 里, 不报错也不告警。
- 建议处理: 改为"抽取记录 → event_id 列表"的一对多映射, 逐个写回; 或在抽取阶段就按
  (url + 政策主体)生成稳定关联键, 避免只靠 url 单键匹配。

#### M15 · `recommended_action` 在 P4 抽取模板里缺位 —— 建议动作栏被摘要顶替
- 位置: `scripts/extract_records.py` FIELD_TEMPLATE(无 `recommended_action` 键)、
  writeback_risk(约 :296 `--action` 传 `(rec.get("summary_cn") or "")[:60]`)
- 现象: `risk.py:70` 校验 `recommended_action` 必填, 而抽取侧没有这个字段 → 写回时拿
  **中文摘要**顶替。日报"建议动作"栏于是显示的是摘要文本, 不是动作建议
  ("立即核查准入" / "持续跟踪最终法规"这类)。
- 建议处理: FIELD_TEMPLATE 补 `recommended_action=<具体后续动作>` 键, 写回改用它;
  `summary_cn` 只作摘要。同时核对 `prompts/policy-impact.md` 的字段清单(它已要求
  `recommended_action`, 但 P4 模板未同步 —— 属 AGENTS.md 说的"改字段需同步多处")。

#### M16 · 抽取的非法枚举值导致整条拒收(兜底只对"缺失"生效, 不对"非法"生效)
- 位置: `scripts/extract_records.py` parse_kv_output/validate(只校验标题/url/quote)、
  `scripts/normalize.py` validate(约 :560-563 枚举强校验)与 fill_defaults(约 :608-609)
- 现象: 模型把 `action_type` 写成"严格"、"policy_domain` 写成"进出口"这类**非法值**时,
  一路活到 normalize 校验才被**整条拒收** —— 一份存档的抽取成本(一次 LLM 调用)全额作废。
  而 normalize 的兜底(`action_type="调整"` / `policy_domain="measures"`)是 `setdefault`,
  **只对字段缺失生效, 对字段存在但取值非法不生效**。
- 建议处理: 在抽取侧(`extract_records.validate`)加一层枚举归一 —— 取值不在枚举内时
  映射到对应哨兵值并在 `search-log.md` 留痕, 而不是把整条记录推向拒收;
  或在 normalize 侧把"非法枚举"与"缺必填"分级处理(前者降级为哨兵, 后者才拒收)。

#### M17 · 微信投递失败的根因是 iLink 会话未就绪, 不是 target 解析问题(交接件 §5 的诊断需修正)
- 位置: `scripts/push_report.py`(`send_hermes`)、Hermes 侧
  `/usr/local/lib/hermes-agent/plugins/platforms/weixin/adapter.py`(`_session_not_ready_error`)
- 现象(2026-10-27 生产实测): `push_report.py --review-channel weixin` 报
  `hermes send 退出码 1: Weixin send failed: iLink sendmessage session not ready: ret=-2
  errcode=None errmsg=prepare failed — the user must send the bot a message first (or re-pair)`。
  交接件 §5 记的修法方向是"配显式 target"(`WEIXIN_TARGET` 等), **该诊断不成立**:
  ①裸平台名 `weixin` 与显式 target 解析到**同一个** chat_id
  (`WEIXIN_HOME_CHANNEL=o9cq809LX2IHhKGOWRtQQBNMZGi0@im.wechat`, 生产 `.env` 已配),
  两者走同一个 adapter; ②adapter 源码写明该错误是**确定性**的 —— iLink 在对方
  再次给机器人发消息之前不准备 bot 主动发送, Hermes 侧也**不重试**。
  10-27 14:19 生产复测: 裸 `hermes send --to weixin` 已恢复成功(rc=0), 与"显式 target
  才能发"的假设不符 —— 该错误是**会话就绪状态**问题, 会自行恢复。
- 现状: 微信通道**可用**(14:19 已实推成功)。本条留档是为了纠正"必须配显式 target
  才能发微信"的错误结论, 避免下一个人照着去改 `push_scope`/`.env` 做无效功。
- 建议处理(真要加保险时): ①`send_hermes` 识别该错误串, 给出**可执行**的中文指引
  ("请先在微信里给机器人发一条消息, 再重推"), 而不是把英文堆栈抛给用户;
  ②可选: 支持 `WEIXIN_TARGET` 显式 target —— 但那是**路由**需求(家目录通道不是你想
  收报的那个会话), 不是本错误的修复手段; ③不要为此加重试 —— 该错误确定性, 重试只会
  白烧一次投递。

#### M18 · 企业微信渠道有 3800 字节上限, 卡片加长后会被截断(与"各渠道内容一致"冲突)
- 位置: `scripts/push_report.py`(`send_wechat` 的 `_cut(text, 3800)`)
- 现象: 卡片正文改用简介全文后, 11 条政策约 4821 字节, **超过企业微信 3800 字节上限**。
  现在截断会带"已截断"提示(2026-10-27 已加), 不再静默丢内容, 但该渠道仍拿不到
  完整内容, 与"微信侧内容 = 钉钉正式内容"的一致性要求相悖。
- 现状: 生产**未配置** `WECHAT_WEBHOOK`(用户说的"微信"是 Hermes 个人微信通道), 故
  当前不受影响; 钉钉上限 18000 字节、微信单条 2000 字且按条目边界切多条, 均不截断。
- 建议处理: 企业微信改为**按条目边界分多条 POST**(webhook 单条上限是硬约束, 只能分条),
  或接入企微"图文卡片/markdown 卡片"接口提高单条容量。

#### M19 · 同一措施被连续三天各存一条 —— event_id 依赖自由文本 policy_key, 措辞一变就换 id
- 位置: `scripts/normalize.py`(`event_id` 计算, 主体取 `policy_key`)、
  `scripts/extract_records.py`(`FIELD_TEMPLATE` 的 `policy_key` 行)、
  `prompts/policy-extraction.md`(字段要点)
- 现象(2026-10-27 生产实测): 阿根廷"因巴西禽场新城疫实施卫生措施"这一条**真政策**,
  10-25 / 10-26 / 10-27 各存了一份, 三个 event_id 不同 —— 因为 `policy_key` 被写成
  三种说法("巴西禽场新城疫卫生措施" / "因巴西禽场检测到新城疫出台卫生措施" / …)。
  后果: 日报"今日新增"每天重复报同一件事; 台账里同一措施有多份, 影响统计被稀释。
  (同期的"表彰福布斯""CPM 局会议"是**非政策内容**连存三天, 已由 2026-10-27 的
  非政策闸门堵住; 但真政策的跨日重复仍在。)
- 原因: `event_id = sha1(policy|country_en|policy_domain|action_type|主体|生效日期)`,
  其中"主体"是模型**自由写就**的 `policy_key` —— 同一件事换个说法就换 id, 幂等合并失效。
- 建议处理: ①把 `policy_key` 收敛成**规范化形态**(有文号用文号; 无文号用
  "国家+领域+措施对象+生效日"的固定模板), 由 prompt 约束 + normalize 归一 ——
  只改取值口径, 不动数据结构; ②或在入库端加"近 N 日同国同域同生效日"的相似合并
  (需谨慎, 避免把不同措施误并); 建议先做 ①。
- → **2026-10-29 已修复(改走②的变体: 语义键查重, 不动 event_id 公式)**:
  ①**入库端查重**: `normalize.py` 新增 `dedup_key` / `find_duplicate` / `merge_duplicate`,
     入库前按 **source.url + 生效日 + policy_domain + action_type** 查重, 命中就复用
     已有 `event_id` 合并更新(不新开记录)。**`event_id` 公式本身不改** —— 改了要
     重算全部存量 id, 283 条记录的对外引用(报告/推送正文/台账)全部要跟着变, 且历史
     不可追溯。②**存量归并**: 新增 `scripts/merge_duplicates.py`(默认 `--dry-run`,
     `--apply` 前自动备份), 生产实测 283 → 257(19 组 45 条, 合并 26 条)。
- **键的构成是实测定的, 不是拍脑袋**: 只用「url + 生效日」会**并掉 7 条真政策** ——
  同一页面上同一天既有「收紧」也有「放松」(gov.uk 动植检页 2026-09-25 两条措施)、
  领域不同的通报(measures vs plant)也会被并掉。带齐 domain + action 后: 合并 26 条,
  **丢真政策 0 条**。生效日同样不能省: 同一滚动页面上不同日期是不同措施。
  缺 url 或缺日期则**不查重**(宁可漏合不错合 —— 错合丢真政策, 漏合只留一条可清理的重复)。
- **归并正确性已实测核对**: 语义键集合完全守恒(257 组前后一致, 无丢失)、每组剩 1 条、
  组内有 verified 则存活记录必为 verified(0 违规)、false_positive 无复活(0 条)、
  已研判四维结论 0 丢失、落选记录的有效内容 0 遗漏。
- 选主规则: 已核验 > 已研判 > 正文更全 > `first_seen` 最早(保留"首次发现"这个真实时间信号)。
- 遗留: 抽取端 `policy_key` 仍是自由文本, 只是入库端有了兜底 —— ①的规范化口径
  仍值得后续做(可减少无谓的重抽), 但不再阻断台账正确性。

#### M20 · 新内核缺跨源 URL 去重 —— 同一篇文章可能被两个源各存一份
- 位置: `scripts/policy_fetch.py::process_source`(候选池归档循环)、`scripts/fetch_pages.py::run`
  (旧取数器有 `done_urls` 集合, 新内核**没有**对应的)。
- 现象(2026-10-29 审查发现): 旧取数器用全局 `done_urls` 保证同一 url 只存一份;
  新内核改成多源并行后, 跨源的 url 去重**没有对应物** —— 两个源各自的入口页若链到
  同一篇文章(如国家源与国际组织源都引同一份 WOAH 声明), 两条线程各自判定、各自存档,
  结果: 同一 url 存两份(`*.meta.json` 两条 + `candidates.jsonl` 两条) → 配额双倍消耗,
  抽取阶段对同一 url 跑两次 hermes 微调用(白烧 token)。
- 影响面: 台账本身不受损(`normalize` 按 event_id 幂等合并), 故不是数据正确性问题,
  是配额与 token 的浪费; 概率取决于「多源引同一文章」的实际频率(当前源清单里未量化)。
- 建议处理: 在 `ctx` 里加一个跨源共享的 `archived_urls` 集合, 归档前查重、登记时与
  `ctx['archive_lock']` 同一把锁(否则并发下查重仍会漏)。与 2026-10-29 的 P1 修复
  (临时文件唯一化)配套: P1 保证「存下来的正文与 url 对应」, M20 保证「同一个 url 只存一次」。
- 附: 同批审查还发现几项**未修**的低危项, 记录备查: ①`summary` 缺 `capped` 键 →
  控制台「触顶停止」永不打印, 触顶也不回速其余源; ②`JudgeResult.diff` 生成了但全仓
  无消费方(known-issues 里「unified diff 降级为送 LLM 的有界证据」这句尚未兑现);
  ③源清单为空时 `infra_failure` 会误报「全挂」(应加 `total > 0` 前置条件);
  ④5xx 重试若退化成 304 会被记成「未变」而非 error; ⑤`test_parity_with_legacy_candidate_set`
  实为子集断言(名字与文档都写「==」), 挡不住召回率塌陷。

#### M25 · extract_records 的 url 容错只覆盖前缀变形 —— 模型中段插段漏网 (2026-11-17 新增)
- 位置: `scripts/extract_records.py` `_url_rescuable`(a58fca7 引入的前缀容错)
- 现象(2026-11-17 生产实测): 尼加拉瓜 5 条通报抽取失败 —— 模型回显存档 url
  时在中段插了多余路径段(`.../SPS/N/NIC/26_058` vs 存档 `.../SPS/NIC/26_05893_
  00_s.pdf`), 归一化后既非前缀也非包含, 容错不命中 -> 判「url 与存档不符」。
  随机性: 同日重跑 5 条恢复 4 条(模型逐次转录不同)。
- 影响: 当日 1 条漏抽; 窗口内次日自然重试可自愈, 但高频源(尼加拉瓜)会反复
  消耗重试。
- 建议处理: url 归一化比较升级为**分段集合比对**(按 / 切段后忽略多出的段)
  或编辑距离阈值(如 ≤2); 收窄优先, 勿放行异主机。改动须过
  `test_validate_url_transcription_rescue` 全部用例。

#### M26 · 抽取段用 Agent CLI 跑"文本补全" —— 全局模型一换, 加工段慢 5 倍且 22% 调用跑偏成子 Agent (2026-11-18 新增) · **2026-11-18 已修复**
- 位置: `scripts/extract_records.py`(抽取主循环与调用层)、`scripts/token_budget.py`(预算汇总)、`scripts/push_scope.py`(范围锁)、`scripts/run_scan.sh`(环境变量与推送前刷新)
- 现象(2026-11-18 生产实测): 晨间跑批 07:30:01 → 08:14:55 共 **45 分钟**, 其中**确定性加工段 36 分 45 秒占 81%**; 取数段只 7 分 45 秒。逐次调用实测(`~/.hermes/state.db` 的 messages 时间戳): 跑批窗口内 74 次调用总耗时 36.9 分钟, 与加工段几乎完全重合 —— 时间全花在 LLM 调用上。
- 根因(三层):
  ① **全局模型被换**: `~/.hermes/config.yaml` 的 `model.default` 于 2026-11-16 从 `MiniMax-M2.5` 改成 `MiniMax-M3.1-Flash`(11-12 的备份 `config.yaml.bak-20261112T044434Z` 里还是 M2.5)。当天生产**零部署**(提交时间线 11-15 10:24 → 11-17 07:01), 故非代码回归; 仓库 `docs/`+`scripts/` grep 不到任何切换记录 —— **改的是全局配置, 没留痕**。
  ② **新模型行为变了**: 干净单轮均值 7.9s → 18.3s; 且 **22% 的调用脱离"单轮"契约**跑成 Agent 工具循环(均 70.7s, 最长 257.6s / 27 条消息 / 39,525 输出 token) —— 模型自己去 `read_file` 读 `scope_guard.py` 与 `prompts/policy-extraction.md`、`terminal` 查生产库 `epidemic.db`、`web_extract` 抓外网, 折腾完才吐出 key=value。**数据面拿到了执行面**。
  ③ **结构性根因: 用错了工具层级**。抽取只需要"一次确定性文本补全", 却用 Agent CLI 跑, 每份白付四笔: 注入整个仓库上下文(实测 74 次调用 `in=1,043,779` token, 我们自己发的 prompt 只占 89,600 —— **91% 是注入**)、CLI 启动 ~5s、全套工具 + `max_turns: 50`、`折合 171 万 token/日`。
- 量是放大器不是原因: 存档 11-08 的 12 份 → 11-18 的 64 份(WTO 附件 40, 其中尼加拉瓜一家 27; EUR-Lex 新源 4), 串行执行线性叠加。
- **修法**:
  ① 抽取改**直连 Anthropic 兼容端点**(`https://api.minimaxi.com/anthropic`, key 读 `MINIMAX_CN_API_KEY`, 永不入库) —— 无工具(结构上不可能跑偏)、无 CLI 启动、输入只有我们自己的 prompt。
  ② **模型钉死**(`EXTRACT_MODEL`, 默认 `MiniMax-M3.1-Flash`): 不再吃 `config.yaml` 的全局默认。选型依据(生产同机 6 份真实样本): M2.5 7.1s/份、27/27 字段齐全、out≈1026、validate 6/6 PASS; M3.1-Flash 22.3s/份、输出冗长 → 2/6 撞 max_tokens 被截断(kv=0 或 12)、validate 只 4/6 PASS。
  **2026-11-18 用户拍板: M2.5 将被淘汰** —— 抽取段必须在 M3.1 上跑通, 所以问题不是“换回 M2.5”, 而是**把 M3.1 的冗长与截断压住**(见第 ④⑤ 条)。
  ③ **并发 6 路**: 实测 6 份并发墙钟 8.4s vs 串行 40.6s(4.8×), 64 份推算 ≈ 72 秒。
  ④ **max_tokens 给到 8000**: 该端点把思考 token 也算进输出预算(实测 `thinking_tokens≈800~1100`), 给 1600/3000 都会在长记录上截断(截断 = 字段缺失 = validate 失败 = 重试 = 更慢)。
  ⑤ **失败重试时加预算重问**(`max_tokens × 2`): 原样重问只会再截断一次。配合 prompt 末尾"第一行必须直接是 `record_type=policy`, 不得写前言/解释/思考过程"的硬约束, 三道防线一起压住截断。
  ⑥ **额度上限是 MiniMax 的 Token Plan**(与 CLI 通道同一个 key、同一份额度): 直连不新增额度风险, 但跑批当天套餐打满时抽取段会拿到 429 —— 现有"快速失败、剩余留待下轮"语义已覆盖(并发下 429 置停止标志, 未开始的份数不烧重试)。
  ⑦ **CLI 兜底通道**保留但强制 `--safe-mode` + 显式 `-m`: 实测**去掉 `--yolo` 并不能阻止模型调工具**(1/4 仍跑偏), 真正的开关是 `--safe-mode`。
  ⑧ **预算闸门补洞**: 直连调用不写 `state.db`, `token_budget.py` 会看不见抽取用量(实测抽取占当日总量 95%) → 抽取自记 `data/raw/<日期>/extract-usage.json`, 预算侧合并进来。**不做这一步就是拿一个瞎的闸门守 171 万 token/日**。
  ⑨ **广播锁刷新**: 锁有效期 75 分钟(`SCOPE_MAX_AGE_MINUTES`), 而 11-18 整轮 45 分钟已吃掉窗口 60%、加工段 2205s 超设计预算(1800s)26% → 跑得慢的日子会在推送**之前**被判过期, `--broadcast` 被拒 → 当天日报静默推不出去。新增 `push_scope.py --refresh`: **只有当日日报已生成且非空**才允许刷新声明时刻(日报没出来 = 那一轮没跑完 = 锁必须继续按过期处理, 10-20/10-22 的防线不拆)。
  ⑩ **key 传不进子进程(2026-11-18 上线当场发现, 差点白上)**: `run_scan.sh` 用**普通 `source`** 加载 `~/.hermes/.env`(第 108 行, 没带 `set -a`), 变量只是 shell 变量, **不会传进 `python3` 子进程**。生产实测: source 之后当前 shell 里 `MINIMAX_CN_API_KEY` 有值(长度 125), 但子进程 `os.environ` 里**查不到**(加 `set -a` 才看得到)。于是直连通道拿不到 key → `call_model_direct` 返回 rc=2 → **静默回落 CLI 兜底**(就是刚淘汰的慢路径), 改造上了生产却一点没生效, 而且日志上看不出来(回落是设计内行为)。修法两处都做: `run_scan.sh` 显式 `export "$EXTRACT_API_KEY_ENV"`(与 `EPING_API_KEY` 同一套纪律); `extract_records._load_api_key()` 再从 `~/.hermes/.env` 补载一次(与 `fetch_eping._load_env_key` 同一套纪律)。**同一坑 `fetch_eping` 在 2026-10-31 已经踩过一遍**("挂接点检查到 key, python 却拿不到"), 这次差点重犯。
  ⑪ **顺带修掉 `~/.hermes/.env` 的一个语法错误**: 第 493 行 `EURLEX_WS_PASSWORD` 值末尾多了一个反引号 → 未闭合的命令替换把该行之后的赋值**一起吞掉**, bash source 后 `EURLEX_WS_USER`/`EURLEX_WS_PASSWORD` 实际缺失(每次跑批还会往 stderr 打两行语法错误)。`fetch_eurlex.py` 自己逐行读 .env 所以不受影响, 但这是 latent 陷阱。已修(备份 `~/.hermes/.env.bak-fix-backtick-20261118T100417Z`)。**纪律: 改完 `~/.hermes/.env` 一律 `bash -c '. ~/.hermes/.env; echo $?'` 验一遍语法**。
- 预期收益(按实测推算): 加工段 36 分 45 秒 → **约 1~2 分钟**; 抽取 token/日 171 万 → **约 13 万(8%)**; 工具循环率 22% → **0**; 抽取段权限面 从"terminal+生产库+外网" → **无**。
- **回归防线**: `EXTRACT_BACKEND=cli` + `EXTRACT_WORKERS=1` 即秒级退回旧行为(只改环境变量, 不改代码); 抽取段每份记 elapsed/in/out, 段末打 p50/p90 —— 下次变慢一眼可见, 不必再查一天。另新增 `scripts/test_smoke.py` 的 `ExtractionChannelTests`(14 例, 全离线)钉死: CLI 通道必须钉模型 + `--safe-mode`、**默认模型必须是 M3.1-Flash**、`max_tokens≥8000`、失败重试必须加 2× 预算、用量台账累加、预算能读到台账、锁刷新必须以"日报已生成"为前提、`run_scan.sh` 必须导出 `EXTRACT_*` **且必须显式 export key**、**key 只在 `~/.hermes/.env` 里时 `backend_name()` 也必须返回 `api`**。
- **上线验证记录(2026-11-18)**: 部署后现场复核发现 ⑩(key 传不进子进程)—— 若不修, 这次上线等于没生效。修完重跑: 本地全量 **334 例 1 失败**, 唯一失败项 `test_flag_food_scope_db_path_error_contract` 已在**改动前的 048ec21 干净 worktree 上原样复现**(Windows 路径, 历史遗留, 非本次回归); 新增 14 例全过。

#### M27 · 抽取失败的存档跨天没人再抽 —— 已抓到的政策内容会永久消失 (2026-11-18 新增) · **2026-11-18 已修复**
- 位置: `scripts/extract_records.py`(跨天补抽 `--stage carry`)、`scripts/run_scan.sh`(编排)
- 触发: 用户 2026-11-18 指示"明天检索时别把刚检索的新内容给丢了"。
- 现象(生产实测): 抽取失败(429 / 输出不合规格)的存档只在**当天**的 `search-log.md` 留一行痕, 而 `done_urls` 只认 `extracted-policy.jsonl` / `rejected-policy.jsonl` 两个文件 —— 跨天之后, 昨天的存档根本不在 `extract_records.py --date <今天>` 的扫描范围里, **没有任何机制会再抽它**。
- 实测口径(11-11~11-18 八天, 逐份核对台账):
  | 日期 | 抽取失败存档 | 内容仍在台账(被别的日期那次抽成功) | 真正从未入账 |
  |---|---|---|---|
  | 11-11 ~ 11-15 | 4/3/7/5/4 | 4/3/7/5/4 | 0 |
  | 11-16 | 4 | 3 | **1** |
  | 11-17 | 7 | 7 | 0 |
  | 11-18 | 2 | 2 | 0 |
  | 合计 | **36** | 35 | **1** |
  **别把"失败 36 份"说成"丢了 36 条政策"** —— WTO 通报每天重发, 同一政策会被反复归档, 抽成功一次就入账了(11-18 那 2 份尼加拉瓜 IPSA 决议今早抽失败, 但 11-13/11-14/11-16 就已入过账)。真正不可自愈的是"只被一个源抓到过一次 + 当次抽取失败"那个组合 —— 8 天 1 例(11-16 塞尔维亚 minpolj)。
  **但那 1 例也不是真丢**: 补抽实跑后模型判它是"渔业支持法草案圆桌会议的通知"(会议) → 按口径拒收, 本就不该入台账。
  **所以实测窗口内真正丢失的政策 = 0 条。** 洞是结构性的(今天没造成损失, 但机制上确实存在), 该补。
- 修法: `extract_records.py` 新增 `--stage carry`(独立一步, **不改主抽取路径**):
  ① 扫最近 `EXTRACT_CARRY_DAYS` 天(默认 3)的 raw 目录, 找**没进 done_urls** 的存档;
  ② **只补"内容确实不在台账里"的** —— 判据用**文档键**(`_doc_key`: 同一份 WTO 通报的 `_s/_e/_x.pdf` 附件共用 `26_xxxxx` 编号), 已在台账的不补, 否则台账会多出近重复记录(同件事但模型两次写的生效日/领域/动作略有不同 → event_id 不同 → 去重键也不同);
  ③ 失败次数达 `EXTRACT_CARRY_MAX_ATTEMPTS`(默认 3)的不再补 —— 防无限重试(也防烧 token);
  ④ 份数上限 `EXTRACT_CARRY_MAX`(默认 20)控花费;
  ⑤ 读不到台账 → **放弃补抽**(fail-safe: 宁可不补, 也不污染台账);
  ⑥ 产出写两处: 当天 `extracted-policy.jsonl`(让 normalize 当天就入库)+ 源日期同一文件(当"已处理"标记, 否则明天还会再补一遍)。
  关闭开关: `EXTRACT_CARRY_DAYS=0`。
- **编排位置**: `run_scan.sh` 在主抽取之后、normalize 之前跑 `--stage carry` —— 补到的内容当天就入库; 补抽失败只打 WARN, **不阻塞主链路**。
- **回归防线**: 新增 8 例(补抽发现/跳过已在台账/失败次数上限/文档键归组/写已处理标记/台账读不到则放弃/一键关闭/run_scan 编排顺序), 全离线。
- **生产实跑验证(2026-11-18, 部署前)**: 用新代码副本在生产隔离目录对 11-16/17/18 三天真存档实跑 —— 待补**恰好 1 份**(就是上面那份塞尔维亚的, 台账判据把其余 35 份全正确跳过, 零误补零漏补); 真实 API 调用 1 次(输入 3165 / 输出 3821 token, 29 秒); 补到的被判为会议 → 拒收; **已处理标记生效**(再跑一次"无待补"); **生产台账零改动**(412 条 / updated_at 未变)。

#### M28 · 补抽的失败次数上限形同虚设 —— "每抽必败"的存档每天无限重试 (2026-11-19 新增) · **2026-11-19 已修复**
- 位置: `scripts/extract_records.py`(主抽取失败落痕 / `run_carry` 失败落痕 / `failed_attempts` / `pending_carry`)
- 发现: 2026-11-19 代码审计(升级后复审), 隔离目录实跑复现, 未污染任何真实数据。
- 现象(两个洞叠加 = 纯无限重试烧 token, 恰是 M27 设计③声称要防的):
  ① **补抽失败写在执行日, 计数却只读源日期** —— `run_carry` 把「| 补抽 | 失败 |」写进执行日的 `search-log.md`, 而 `pending_carry` 只查**源日期**的 `failed_attempts`。补抽失败的次数永远挂在一个没有该存档的日期上: 实测 11-17 主抽取失败 1 次 → 11-18/19 补抽各失败 1 次 → 11-19 扫描时源日期计数**仍是 1**, 上限 3 永远够不着 → 该存档**每天被重抽一次, 无限重试**(每次 1~2 次直连调用)。`EXTRACT_CARRY_MAX=20` 只限当日份数, 挡不住跨天累积; 只有当它被别的日期重抓自愈或进入台账才停下来。
  ② **失败行把 URL 截到 70 字符落痕, 计数查找用完整 URL** —— 主抽取与补抽的失败行都是 `url[:70]`, `failed_attempts` 以截断串为键, `pending_carry` 用**完整** URL 查 → 实测 114 字符的 WTO docs 直链失败 1 次, 键对不上, 查到 0 次 → 无论失败多少次上限都拦不住。
- 测试为什么没抓住: `test_carry_respects_max_attempts` 只覆盖"同一天重跑主抽取 3 次"这一种计数路径(源日期日志天然有 3 行), 没有覆盖"补抽失败再补"的跨天累计与长 URL 落痕。
- 修法(失败记账契约, 已写进 `failed_attempts` docstring): 主抽取与补抽的失败行都必须落**源日期**的 `search-log.md`(补抽失败在执行日留的那份只当本轮审计痕)、且写**完整** URL —— 计数与查找按"源日期 + 完整 URL"对齐。429 中断行(`| 中断 |`)不带 URL 不计数是**刻意**的: 配额中断的存档从未真正尝试过, 该被补抽带出来。
- 回归防线: 新增 3 例(补抽失败计入源日期 / 跨天累计到上限后不再带出 / 主抽取失败行完整 URL), 全离线, 直接驱动真实 `run_carry`/`extract` 路径。修复后实跑: 11-17 失败 1 次 + 两天补抽失败 → 计数 2→3 → 第 4 天不再带出; 114 字符 URL 计数 1 次对得上。

#### M22 · scope_guard 误杀模式: products 清单里的食品复合词把真动物卫生限制拖进强信号 (2026-11-03 新增) · **2026-11-04 已修复**
- **修复方式**: 判定文本分两段 —— 散文（标题/摘要/原文引用）与商品（products/target_countries）。
  **强信号必须在散文里命中才算数**；只在商品字段命中 → **降权放行**并留痕（`scope_guard.DOWNGRADE_PREFIX`）。
  `flag_food_scope.py` 预览分「命中」与「降权放行」两段输出。三处接入点统一走 `scope_guard.classify_record()`。
  实证: 哈萨克活畜限制（`321bcf4df94f`）不再被判食安，下次 `--apply` 不会重新误杀；存量 45 条食安记录
  （欧盟饲料添加剂系列/宠物食品/MRL 等）信号都在标题里，判定不变。
- **残留(2026-11-04 生产实测)**: 45 条食安记录里 **1 条**（`baf9d7800a90` 沙特「新型生物技术饲料要求」）
  的强信号只出现在 products 里，新判定下降权放行 —— 它**仍保持 false_positive**（标记不会自动撤回），
  只是判定与库状态不一致，将来若要撤销标记需人工确认。**没把「饲料」加进信号表是有意的**：
  「饲料」出现在散文里会把「因口蹄疫暂停进口饲料」这类真题检政策误杀（实测这类表述存在）。
- 位置: `scripts/scope_guard.py` `classify_scope` / `record_scope_text`(products 与标题/摘要同权进判定文本)
- 现象(2026-11-03 生产实测): 哈萨克斯坦对俄四州活畜与畜产品进口限制(321bcf4df94f,
  动检主线)被 `flag_food_scope.py` 判为食品类 —— `products` 清单含「饲料及饲料添加剂」
  命中强信号, 而哈方函件措辞("临时进口及过境限制")无任何检疫专有词(检疫/疫区/证书/
  输华…), 无豁免路径。存量清理 46 条命中里此 1 条误标, 已 `--unmark` 挽回。
- 风险面: 动物疫病限制类通报的 products 清单常带长尾(整批限制清单: 肉类/乳制品/饲料/
  皮张/旧设备), 任何一项食品信号 + 函件无检疫专有词 → 整条误判。
- 建议处理: 检疫信号表补「活畜」「种用材料」类专有词; 「动物源产品」是否补入需先评估
  (食安侧"动物源性食品卫生标准"同样含它, 补了会开豁免口)。或对 products 命中单独降权
  (强信号须在标题/摘要命中才算)。改动须过 300 例冒烟 + 生产重新预览对照后再 apply。

#### M23 · scope_guard / ePing 判定缺口清单 (2026-11-03 部署后探针实测)
- 位置: `scripts/scope_guard.py` 信号表、`scripts/fetch_eping.py` `QUARANTINE_TBT_HINTS` / `archive_items`
- 实测缺口(逐条探针验证):
  - 英文缩写 **MRL(s)** 不在 `FOOD_SIGNALS_EN` —— "Revision of MRLs for chlorpyrifos"
    直接漏判(词边界匹配保证补 mrl 不误伤 myrtle, 补上零风险); `feed ingredient(s)`、
    `processing aid(s)`、`contaminant(s)` 同缺。SPS 面与非 ePing 路径只剩 LLM prompt 一道防线。
  - 泛检疫词**「标识」**给食品标签记录开豁免口(实测"预包装食品营养标签标识规范"被放行)
    —— 与已修的「进口准入」同型; 真检疫记录有「耳标」「检疫证」兜底, 「标识」可移除。
    「证书」同类但兽医卫生证书类真检疫记录依赖它, 收窄前先量化。
  - ePing 白名单宽词 `contaminat`/`surveillance` 放行霉菌毒素类食安 TBT(实测 "Maximum
    levels of mycotoxins contaminating cereals" 放行, 且 scope_guard 无对应信号)。
  - **SPS 面无食品预筛**: `archive_items` 只剔 TBT, 而 MRL 类通报主体形态是 SPS(G/SPS/N)
    —— 每条 SPS 食安通报照走 存档→LLM抽取→screen 拒收 全流程(占存档位 + 烧一次微调用)。
    可选: SPS 标题也套 FOOD_TBT_BLOCK(黑名单优先), 先观察 screen 拒收量再定。
    (2026-12-19: SPS 面的**动作词**预筛已取消, 见 A1 —— 此前被它一并丢掉的食安 SPS 现在
    都会走这条全流程, 量会上升。存档前再加一道食安预筛会把「标题带 MRL/饲料添加剂字样
    的真检疫通报」静默丢掉, 与 M22 的教训同形, 暂不加; 观察 `rejected-policy.jsonl` 的
    拒收原因分布再定。)
- 附: 两侧语义分叉属**有意设计**但需留痕防"统一" —— 同内容「MRL+检疫证书」在 TBT 面判死
  (黑名单优先, 用户拍板「农药残留+检疫证书也要挡住」)、在记录面判活(检疫词在场放行,
  「农药残留超标的检疫退货处置」曾被误杀)。别把任何一边"统一"掉。

### 中 (建议排期修) · 历史遗留
#### B1 · `normalize.upsert()` 缺事务边界, 并发写有 read-modify-write 丢数据风险
- 位置: `scripts/normalize.py:407-429`
- 现象: `SELECT payload → 内存 merge → INSERT OR REPLACE` 没有显式 `BEGIN IMMEDIATE`。当前生产基本不并发 (cron 30-60 分钟一跑), 但 webapp "生成今日日报" 按钮触发的 `subprocess.run(report.py)` 会在另一进程再开 DB; 两个写者都读到同一行旧 payload, 各自 merge 后再 INSERT, 后写覆盖前写结果。
- 建议处理: 把整个 read-modify-write 用 `with con:` 包裹(自动 BEGIN/COMMIT), 或在 upsert 入口 `con.execute("BEGIN IMMEDIATE")`。

#### B2 · `event_id` 用 `effective_date`, `published_date` 走 `source.publish_date` → 重抽时 event_id 漂移
- 位置: `scripts/normalize.py:243-255`(`event_id_of`) + `scripts/normalize.py:268-279`(`published_date`)
- 现象: 第一轮抽取时只有 `event_date=2026-10-15`, 第二轮补回 `effective_date=2026-10-20` 后两次 event_id 不同, 库被拆成两条。规范里说 event_id 稳定可区分, 实际它把"先知 vs 后知"当成两条不同政策。
- 建议处理: event_id 的日期成分只取 `event_date`(公告日), 把 `effective_date` 移出 hash 键空间; 或反过来统一口径, 在 `event_id_of` 与 `published_date` 之间保持一致。

#### B4 · `webapp/api_generate` 用 `subprocess.run(cmd, shell=True)` 跑 env 变量
- 位置: `webapp/app.py:233-236`
- 现象: `RADAR_POLICY_GENERATE_CMD` 是 env 来源的字符串, shell=True 解析; 能写环境变量的人就能 RCE。生产 VPS 没人能改 env, 但 AGENTS.md 强调过"勿裸暴露公网"——如果哪天套反代或挂 docker 共享 env, 这就是 RCE 入口。
- 建议处理: `shell=False` + `shlex.split(cmd)`, 或用 `[sys.executable, "scripts/report.py", "--date", date, "--excel", "--docx"]` 列表形式; env 里的命令仅作为参数列表解析。

#### B5 · `webapp/api_events` 每次请求都 `from normalize import ...`, DB 连接每次新建
- 位置: `webapp/app.py:178-187`
- 现象: Python 复用模块缓存所以不是真性能问题, 但同进程内 `_geo_cache` 是 module-level 全局, DB 连接每次新建——并发稍微大一点, "一边写一边读" 窗口被 B1 放大。
- 建议处理: `from normalize import load_events, open_db` 提到模块顶部; 长期用 gunicorn worker 模型替换 Flask dev server。

### 低 (可选/优化)

#### C1 · `datetime.datetime.utcnow()` 在 Python 3.12+ 已弃用
- 位置: `scripts/normalize.py:47, 53`
- 现象: 3.12 起 deprecation warning, 未来 hard error。
- 建议处理: 改 `datetime.now(timezone.utc)`。

#### M21 · 同一 URL 跨日重复存档 + 重复抽取（白烧一次 LLM 调用）
- 位置: `scripts/policy_fetch.py`（归档）、`scripts/extract_records.py::done_urls`（跳过集合）。
- 现象(2026-10-30 真跑实测)：`https://www.argentina.gob.ar/noticias/inundaciones-se-facilita-la-gestion-de-movimientos-para-evacuar-hacienda-por-el-fenomeno-el`
  10-29 与 10-30 **各存了一份**。原因是源入口页是滚动新闻列表（关注面指纹天天变 → 判「变更」），
  且 `done_urls(date_str)` 只查**当天** `data/raw/<日期>/` 的 `extracted-policy.jsonl` /
  `rejected-policy.jsonl` —— 昨天抽过的 URL 今天不在跳过集合里，于是今天又抽一次。
- 影响：**台账正确性不受影响**（入库端语义查重会把它合并回原记录，实测 10-30 日志
  `[去重] 第1条 与已有 ff7f09857ac1 同一政策…`，台账只 283→284 而不是 285，且原记录的
  `first_seen` 仍是 2026-10-29 没被刷成 10-30）；代价是**每次多烧一次 LLM 微调用**。
  滚动列表源越多（阿/哈/英等），每天的无效调用越多。
- 建议处理（择一）：①`done_urls` 扩展成跨日窗口（查最近 N 天的 `extracted-policy.jsonl` /
  `rejected-policy.jsonl`）；②归档前用 `fetch_state.last_archived` 判「最近 K 天内已存过」
  就跳过；③`policy_fetch` 对列表页只取「本轮新出现」的链接（用上轮快照的链接集合做差）。
  三者都属取数层改动，按惯例需先请示再动。
- → **重复抽取的半边已闭环**: 已入库的文档由 M49 台账过滤跳过(2026-11-25), 已拒收的
  文档由跨天已拒记忆跳过(2026-12-19, E1 —— 但保留一次独立的第二次判定, 两个不同日子都
  判非政策才不再送)。**重复存档本身仍在**(方案 ②/③ 未做): 滚动列表源的同一篇文章在窗口内
  仍会逐日重新落盘, 只是抽取段不再为它烧调用。

#### C3 · `upsert` 的 patch 过滤 `v not in (None, [], {})` 误把 `0`/`False` 当空值
- 位置: `scripts/normalize.py:411-412`
- 现象: 当前字段都是字符串, 影响小; 一旦新增数值/布尔字段就会丢。
- 建议处理: 改成白名单 `v is None or v == "" or v == [] or v == {}`, 显式可读。

#### C4 · `OFFICIAL_DOMAIN_SUFFIXES` 含 `"gov"` 通配, 跨检查清单时容易误放行
- 位置: `scripts/normalize.py:125-127`
- 现象: 实际 `.gov` 是受限 TLD, 第三方无法持有, 现实安全; 但理论上任何 `*.gov` 都被认官方, 跨检查时容易"伪官方站"漏检。
- 建议处理: 改成 `gov.us` 之类精确列表, 或让 `THIRD_PARTY_HINTS` 检查顺序在白名单之前(当前已经是)。

#### C5 · `collect.biz_now` 与 `normalize.biz_now` 一字不差地复制粘贴
- 位置: `scripts/collect.py:29-32`
- 现象: 时区口径漂移风险(虽然现在都是 +8h)。
- 建议处理: `from normalize import biz_now`, 删本地实现。

#### C6 · `collect.py` 序号 `seq` 在并发 collect 时会撞号, 文件互相覆盖
- 位置: `scripts/collect.py:67`
- 现象: 同一归档目录下两个进程并发时, 拿到相同 `seq`, 第二个写覆盖第一个。
- 建议处理: 用 `int(time.time()*1000)` 或 sha1(url)[:8] 替代递增号。

#### C7 · `sys.path` 注入 `templates/` 的写法与 `risk.py` / `report.py` 风格不一致
- 位置: `scripts/report.py:11-12`、`scripts/report_docx.py` 间接依赖
- 现象: 同一仓库里 import 风格分裂, 维护时容易漏改。
- 建议处理: 统一收口(例如在 `scripts/__init__.py` 或 `normalize.py` 里提供 `BASE_HELPERS` 一并 import)。

#### C11 · 第三方站点记录的"降 tier 3"与"整条拒收"口径曾不一致
- 位置: `AGENTS.md` / `docs/event-schema.md` / `scripts/normalize.py` `check_source_domain`
- 现象: 2026-10-19 前, 文档写"强制降 tier 3"(暗示保留为线索), 实现却是"降 tier 3 + 校验失败"= 整条拒收, 错误文案还写"[线索] ... 已将 tier 降为 3", 自相矛盾。
- 现状: 行为**保持拒收**(与 `skills/global-policy-search/SKILL.md` 红线"第三方命中不存档、不入库"一致, 且不重新打开 2026-10 堵住的"伪 tier 1"口子), 文案与文档已统一为"整条不入库"。
- 待办: 若业务上确实要保留 tier 3 线索条目, 需改行为并同步 event-schema.md / 两个 prompt / 报告展示层 —— 属口径变更, 不宜顺手改。

#### C12 · `webapp` 地理编码把"查询失败"也写进缓存
- 位置: `webapp/app.py:87`(`cache[country_en] = pos`, 失败时 `pos=None`)
- 现象: 一次网络抖动/限速导致查不到坐标, 结果被永久缓存成 `None`, 该国所有点此后都不显示在地图上, 且没有任何日志。
- 建议处理: 失败结果不写缓存(或短 TTL), 并打 `[WARN]` 日志。

#### C13 · `flag_food_scope.py` 错误路径 NameError: main() 引用未定义的 db_path (2026-11-03 新增) · **2026-11-04 已修复**
- **修复方式**: 库打不开的路径此前是**不可达的死代码**（`open_db` 从不返回 None，真打不开时是抛
  `sqlite3.Error` → 脚本崩成 traceback + 退出码 1，违背 docstring「退出码 2=库打不开」）。现在把异常接住
  并返回 2，同时修掉该分支引用未定义变量 `db_path` 的 NameError（改为 `args.db_path`）。已补一条
  触发真实 sqlite 错误的最小用例。
- 位置: `scripts/flag_food_scope.py:96`(main 里 `open_db` 返回 None 分支)
- 现象: 应为 `args.db_path` —— 照抄自 `flag_non_policy.py` 的 `_unmark`(那里 db_path 是
  参数名所以成立), 搬进 main 忘改。当前 `open_db()` 失败即抛异常、从不返回 None, 分支为
  死代码; 一旦激活即 NameError 退出码 1, 违背 docstring「退出码 2=库打不开」契约。
- 建议处理: 一行修复; 顺手给 `flag_food_scope` 补最小测试(目前 `FoodScopeTests` 覆盖了
  其余全部接入点, 唯此脚本零覆盖)。

### 2026-11-20 巡检新增(升级后全仓复审)· 12 条留册

> 背景: 模型升级(MiniMax-M3 + thinking)后重新做了一轮全仓代码走查 —— 四线并行
> (取数编排 / 抽取 / 入库合同 / 投递展示与安全) 共报 42 条实证发现, 另加自查补充,
> 去重后当日闭环 23 条(13 高危 / 6 中危 / 4 低危), 下面 12 条留册。
> 留册的判断依据: 要么改动会动到**已明确的产品决策**(红线), 要么收益不抵风险。

#### U1 · 抽取段没有整体截止时间 —— P4 分支三步裸跑, 最坏 ~42 分钟 (中)
- 位置: `scripts/run_scan.sh:415`(`PROCESS_TIMEOUT` 只包住 agent 路径)、`:774-790`(P4 分支)
- 现象: 单份最坏 = 90s(API 超时)× 2 次(重试)=180s; 64 份主抽取 + 20 份补抽、6 路并发
  → 最坏约 (64+20)/6×180 ≈ 42 分钟, 逼近广播锁 75 分钟有效期, 与下一轮 cron 重叠。
- 影响: 单轮跑批可能顶到下一轮; 且进程被杀时当日 token 用量账一起丢(见 U2)。
- 建议处理: 抽取段加独立预算(如 `EXTRACT_ROUND_TIMEOUT`, 默认 1200s), 到点提前收手
  (剩余留待下轮, 语义与 429 一致); `run_scan.sh` 对 P4 三步也加 `timeout`。

#### U2 · token 记账仍有两处缺口: CLI 通道全程无 usage; 执行器跑完才落账 (中)
- 位置: `scripts/extract_records.py`(`call_model_cli` 无 usage、`_write_usage` 在执行器之后)
- 现象: ①直连失败已修(调用次数照计), 但 **CLI 兜底通道**全程不记 usage; ②`_write_usage`
  只在 `with ThreadPoolExecutor` 正常退出后执行, 进程被 kill/超时 → 当日用量全丢。
- 影响: `token_budget.py` 的预算闸门对抽取段仍有盲区(而抽取占当日用量 95%)。
- 建议处理: `_write_usage` 加 `atexit`/信号兜底; CLI 通道至少记调用次数。

#### U3 · "当日入库 0 条"终检在推送**之后**执行, 且把"全是重复存档"误判成整轮失败 (中)
- 位置: `scripts/run_scan.sh` 推送段 vs 终检段(`NEW_N` 判定)
- 现象: 推送先发出, 终检再查当日入库条数; 而 `first_seen` 只在首次插入时写, 重复政策
  走合并更新不改 `first_seen` → "当日全是已入库政策的重复存档"会被判成整轮失败
  (日报已发出去, 批次却记红), 反向的"取到了东西却没入库"也已经推发出去了。
- 影响: 两种形态都是"假成功/假失败"在最后一刻才暴露。
- 建议处理: 把该判定挪到推送**之前**; 并把"新增 0 条"与"合并 0 条"分开计数 ——
  只有"新增=0 且合并=0"才判失败。
- → **「误判成整轮失败」的半边已闭环**(2026-12-19, E3): 终检改读当日**去向账**
  (`extract-skip.json`: 台账跳过 / 近期已拒 / 本轮拒收 / 已抽取且入库段跑完), 每份存档都有
  定论即判安静日; 入库 rc=2 也不再漏到终检。「终检在推送之后」的半边仍在 —— 判失败的
  那一轮, 「今日无新增」其实已经推出去了。

#### U4 · 预探超时比取数段严格得多 —— "慢而活"的源被整日判死 (中)
- 位置: `scripts/probe_channels.py:42`(`TIMEOUT_SECS = 6`, 降级上限 18s)、
  `scripts/policy_fetch.py:65`(`FETCH_TIMEOUT = 15`, 降级上限 45s)
- 现象: 入口页响应在 19~45s 之间(政府站常见)时, 预探超时判 dead, 取数段本可以拿到。
- 影响: 该源当天整轮被跳过, 且在死源分诊表里被归到"死源", 掩盖了"入口只是慢"。
- 建议处理: 预探与取数共用同一超时口径; 或对"超时(非明确 4xx/5xx)"的源降级为"慢源",
  在取数段放宽超时重试一次, 而不是直接判死。

#### U5 · `--max-filesize 400000` 让超大页面源"探活活、抓取死", 且死因不留痕 (中)
- 位置: `scripts/probe_channels.py:174-175`、`scripts/policy_fetch.py:66`
- 现象: 取数段才加 `--max-filesize`, curl 超过上限以退出码 63 终止 → 该源每轮判 error;
  预探不加该参数 → 同一页 200 判活。
- 影响: 该源每日静默失明(活但零产出), 且 `fetch-status.json` 里它的 `probe_code=200`、
  状态是 error —— 死因分诊从表面看不出是体积上限导致的。
- 建议处理: 对 rc=63 单独降级(去掉上限重试一次, 或按前缀正文处理); 把"体积超限"写进
  `probe_note`/死因分类。

#### U6 · `html_to_text` 的正则兜底把导航/页脚/脚本全文灌进指纹 (中)
- 位置: `scripts/fetchlib/filters.py:247-259`(兜底分支)、`:147-148`(`NOISE_TAGS`)
- 现象: 正常路径会剔掉 nav/header/footer/script/style; 但 `<script>`/`<style>` 未终结时
  走的兜底只做 `re.sub(r'<[^>]+>', ' ', html)` —— 标签被剥了, **标签里的文字全留下**。
- 影响: 这类页面的指纹每轮都变(页脚/日期戳)→ 该源每轮判 changed → 挤占单源 ≤2 的配额。
- 建议处理: 兜底路径也走一次去噪声再取指纹; 在 `fetch-status.json` 标记该源走了兜底。

#### U7 · 检疫豁免由"任意检疫词"授予, 含否定语境 (中)
- 位置: `scripts/scope_guard.py:186-197`(`quarantine` 对全文裸子串匹配)、`:73-77`(检疫词表)
- 现象: 判定顺序是"散文强信号命中 → 若 `quarantine` 在场则放行", 而 `quarantine` 不看语境:
  食安类记录只要正文里出现任何检疫词(含"**不涉及检疫**"这种否定)就整条放行。
- 影响: 食安类记录绕过抽取端与入库端两道闸门入台账。
  注: 跨层分叉(TBT 面判死/记录面判活)已按 M23 登记为"有意设计, 别统一掉", 本条是
  M23 未覆盖的触发面 —— 豁免由**任何**检疫词、**任何**语境授予。
- 建议处理: 豁免条件收紧为"检疫词出现在检疫动作上下文"(与 `_has_normative_action` 同思路),
  并显式排除否定语境; 按 M22/M23 的纪律先跑 300 例冒烟 + 生产预览对照。

#### U8 · `--message` 路径不受推送范围锁约束(产品决策, 待定) (中)
- 位置: `scripts/push_report.py` 的 `if args.message:` 分支(范围锁读在前, 但该分支只读不判)
- 现象: `--message` 不检查锁、不要求 `--broadcast`, `review_label` 为空时直接发全部已配渠道,
  且不落锁、不写 `.pushed`。
- 现状: **AGENTS.md 明确把它写成有意为之**(cron fallback 的"待执行提醒"不能被卡)。
- 影响: 日报路径被锁得死死的, `--message` 这条路却能无声明群发 —— 与 10-20 钉钉误推
  事故同形。
- 建议处理: 需要用户拍板。若收紧: `--message` 也要求"锁或显式 --broadcast", 且 cron
  fallback 改为先声明范围再发提醒。

#### U9 · 补抽的"已在台账就不补"判据取的是 normalize 之前的台账快照 (中)
- 位置: `scripts/extract_records.py` `run_carry()` 的 `skip = ledger_doc_keys()`;
  `scripts/run_scan.sh` 里 carry 在 normalize **之前**
- 现象: carry 读到的台账不含**当天**主抽取的结果, 而 carry 的目标是源日期的存档 → 同一
  URL(WTO 通报每天重发)会被主抽取和补抽各抽一次。
- 影响: 白烧一次 LLM 调用; 两次措辞不一致时语义键不同 → 台账出现近重复行。
- 建议处理: carry 的跳过判据补上"当天 extracted-policy.jsonl 已成功的 URL"(按文档键归组),
  与台账快照取并集。

#### U10 · 面板 `POST /api/generate` 无鉴权 (中)
- 位置: `webapp/app.py`(`/api/generate`), 面板默认监听 `0.0.0.0:8000`
- 现象: 任何能访问该端口的人/任何网页(表单跨站 POST 无需预检)都能触发全量出报
  (含 Excel/Word 生成与磁盘写入), 子进程 stdout/stderr 回显在响应里。
- 建议处理: 加共享密钥(`DASHBOARD_TOKEN`, 缺失即禁用该接口)或至少 CSRF + 同源校验;
  `shell=True` 改列表参数。

#### U11 · 范围锁"缺 declared_at 即永不过期"的尾巴仍在 (低)
- 位置: `scripts/push_scope.py` `scope_is_stale()`
- 现象: 本轮已修"声明时间在未来 → 判过期"; 但 declared_at 缺失/非法仍按旧格式锁放行
  (既有明确决定 + 回归用例 `test_scope_age_and_stale` 固化)。
- 影响: 手改的锁可以永久放行全量推送。
- 建议处理: 与 U8 一并拍板 —— 锁的 fail-closed 边界。

#### U12 · 文档与实现漂移(低, 多处)
- `docs/event-schema.md`: `source.official` 写成"归一化为 1; 缺省 0"(代码只读不归一)、
  缺 `date_precision` 行、`false_positive` 两种语义(非政策内容 / 食品类非检疫口径)未区分。
- `AGENTS.md`「常用命令」写"无测试套件" —— 实际有 `scripts/test_smoke.py`(350+ 例)与
  `scripts/test_fetchlib.py`(42 例)。
- 三处 CLI 错误/usage 文案只列 `wechat | dingtalk | mail`, 遗漏 `weixin`/`feishu` ——
  正是红线里点名的"微信 vs 企业微信"混; 渠道白名单应以 `REVIEW_CHANNEL_ALIASES` 生成。
- `skills/daily-report/SKILL.md`、`skills/global-policy-search/SKILL.md` 声称"推送前
  `push_report.py` 会自动补生成一次 Word" —— 自 2026-10-25 起**不再调用**
  `report.ensure_docx`, Agent 据此会省掉 `--docx`, 用户收到的日报只剩正文。
- `webapp/app.py` docstring 提 `RADAR_GENERATE_CMD`, 代码实际读 `RADAR_POLICY_GENERATE_CMD`。
- 建议处理: 逐条对齐(纯文本, 低风险)。

### 2026-12-06 审计新增(全仓代码走查)· 28 条留册

> 背景: 距上次巡检(2026-11-20, `ab60cc0`)又一轮全仓代码走查 —— 四线并行
> (取数编排 / 抽取·入库合同 / 投递展示·安全 / 运维工具·文档), 报 37 条实证发现;
> 高危 4 条(H1-H4)用户拍板**当轮闭环**, 下面 28 条留册(中危 8 / 低危 5 /
> 文档漂移 8 / 测试盲区 7)。完整报告: `docs/audit-2026-12-06.md`。
> 留册依据: 改动会动到已明确的产品决策(红线), 或收益不抵风险, 或属于纯文本漂移。

#### M1 · 推送侧「目标集合」被当成「当日全部渠道」→ 阶段 1 撞上既有 `.partial` 时误写终态 `.pushed` (中)
- 位置: `scripts/push_report.py:807-824`
- 现象: 上一轮有渠道失败留下 `.partial` 时, 阶段 1(`--review-channel`)实际**一条都没发**,
  却把 `.pushed` 写成「全部渠道在上一轮成功」、并清空 `.review-pending`; 阶段 2 随后被
  「已推送过」挡住 → 该渠道整日收不到日报, 批次记绿(rc=0), 审核闸门被清导致扩散死锁。
- 后果: `.partial` 与 `.pushed` 并存, 状态自相矛盾; `scripts/diagnose_push.py:144-174`
  只读 `.pushed`/`.review-pending`/范围锁, **不读 `.partial`** → 该状态在排障时完全不可见。
- 建议处理: 「全部完成」判定改用**当日全部已配渠道集合**而不是过滤后的 `target`;
  `diagnose_push.py` 补读 `.partial`。
- known-issues: **M40 的残留缺口**(M40 修了「部分失败写 `.partial`、重跑只补失败的」)。

#### M2 · `--broadcast --force` 撞待审标记 → 全量被静默降级为「只发审阅渠道」，退出码 0 (中)
- 位置: `scripts/push_report.py:634-636`、`:685`
- 现象: 广播被待审闸门挡下时只打印不 return 3; `--force` 又把整块闸门跳过 → 只发审阅渠道
  却 rc=0, 调度方判成功 → 当日钉钉/邮箱**从未收到**日报而批次记绿(与 M24 同形);
  审阅渠道还多收一份重复日报。
- 建议处理: 按 AGENTS.md 契约, 广播被待审挡住一律 exit 3; `--force` 只允许覆盖
  「已推送」锁, 不允许绕过待审闸门。
- known-issues: **M38 的残留缺口**(M38 只覆盖不带 `--force` 的早退路径)。

#### M3 · `merge_duplicate` 用「信息量」比较 source 字段 → **tier 序数语义倒置**: 官方 tier=1 被 tier=3 覆盖 (中)
- 位置: `scripts/normalize.py:728-738`(source 按键合并)、`:626-645`(`_richness`/`_pick_richer`)
- 现象: `tier` 是**序数**(1=官方原文最强, 3=一般媒体仅线索), 但 `_richness` 把 int 当数值大小比
  → `3.0 > 1.0` → tier=3 胜; 官方 tier=1 永远升不上去; `url` 也按字符串长度比。
- 影响: 命中「重复抽取」这条生产最高频路径(283 条里 26 条), 污染的是溯源字段本身;
  按 `verification-rules.md` 组合判定, Tier3 记录「仅线索、不得进入影响研判」→ 合并后记录被降级。
- 建议处理: `tier` 走「越小越好」的序数比较, 不进 `_richness`; `url` 按「有值优先」而非长度。
- known-issues: **全新**(M1 讲的是 upsert 路径「source dict 整体替换丢 official_note」)。

#### M4 · `flag_non_policy.py --unmark` 把人工核验结论 `verified` 静默降级为 `unverified`，且不可恢复 (中)
- 位置: `scripts/flag_non_policy.py:49`、`:50`、`:110`; 对照正确实现 `scripts/flag_food_scope.py:65-74`、`:177`
- 现象: `--unmark` 一律回落 `unverified` 并清掉 `verification_notes` → 人工核验结论**永久丢失**;
  该记录随即离开 `risk.py --list-pending`(只查 `verification_status='verified'`)与人工核验队列。
  `--apply` 又没把 `prev_status` 写进 notes, 信息**不可事后恢复**。
- 影响: AGENTS.md:148 明写「`--unmark` 会还原标记前的核验状态」—— 该脚本违约。
- 建议处理: 照 `flag_food_scope.py` 的写法记 `prev_status` 并在 `--unmark` 时还原。
- known-issues: **全新**。`scripts/test_smoke.py` 的 `--unmark` 回归用例**只测 flag_food_scope**
  → 这个缺陷长期存活(见 T2)。

#### M5 · 目录页片段按**子串**匹配路径 → `/archived-*` 一类正文页被整条拒收，且 URL 已被标记已处理 → 连带静默丢失 (中)
- 位置: `scripts/normalize.py:374`(`any(frag in path for frag in LIST_URL_PATH_FRAGMENTS)`)、`:251-286`
- 现象: 裸子串在整条路径里搜, 没有段边界 → `/archived-fy2026-notice` 命中 `/archive` 被整条拒收。
  与该表注释自述的「防止误伤常见业务子路径」意图相反。
- 连带: 抽取段早已把该 URL 写进 `extracted-policy.jsonl` 标记已处理(同 H2 链路)→ 政策既没入库
  也不会被重抽。
- 建议处理: 片段匹配改成**路径段边界**比较(`/archive` 只命中整段)。
- known-issues: **全新**(M11 讲「该拦的没拦」, 本条是「不该拦的拦了」)。

#### M6 · `synth_candidates.py` 遇一行截断 → 整份已有候选清单被丢弃并覆盖写 (中)
- 位置: `scripts/synth_candidates.py:91-94`、`:103-106`、`:124`
- 现象: 整份列表推导 + 一行坏 JSON → 整份抛错 → except 吞掉只打一行 WARN → 覆盖写。
  模块头承诺「**只做无损搬运**」「已有条目**原样保留**」; WARN 文案「忽略其内容」低估了后果。
- 影响: 下游 `run_scan.sh` 的 `CAND_N` 与「对照 candidates.jsonl 找漏条」都会跟着少。
- 建议处理: 逐行解析, 坏行跳过并留痕, 其余行原样保留。
- known-issues: **全新**。

#### M7 · 抽取端「裸 url」与入库端「可溯源硬要求」之间缺一道对齐闸 (中 · 与 H2 同源, 已随 H2 闭环)
- 位置: `scripts/extract_records.py` `validate()` / `scripts/normalize.py` `validate()`
- 现象: 抽取端放行顶层 `url`, 入库端只认 `source.url` → 两端口径不一致, 是 H2 的**根因**。
- 状态: **2026-12-06 随 H2 一并闭环**(顶层 url 归位到 source.url + `done_urls` 与之对齐),
  另加「两端口径对齐」的回归用例锁死; 此条保留作口径说明。

#### M8 · `push_scope.py` / `push_report.py` 的 `--date` 无格式校验 → 可在数据目录之外创建文件 (中)
- 位置: `scripts/push_scope.py:199-201`(`scope_path`)、`scripts/push_report.py:375`/`:378`/`:380`
- 现象: `--date` 直接拼进文件路径, 无 `YYYY-MM-DD` 校验; `os.path.join` 遇到 `../..` 正常拼接
  → 路径逃出 `data/reports/.push-scope/`。隔离实证: `push_scope.py --date "../../victim/evil"
  --broadcast --source manual:t` → rc=0 且越界文件真的落地(前提: 目标目录已存在; 目录不存在时
  抛裸 `FileNotFoundError` traceback)。
- 边界: 删除受 `.lock/.flag/.partial` 后缀限制, **删不到任意文件**; 写入内容仅
  `scope=`/`source=`/`declared_at=` 三行。真实危害面有限, 但这是「红线级闸门」的输入面无校验。
- 建议处理: 加一道 `YYYY-MM-DD` 校验(顺带消掉裸 traceback)。
- known-issues: **全新**。

#### L1 · `policy_fetch.FETCH_TIMEOUT = 15` 是**死代码** —— 实际传给 `http_get_full` 的是 30 (低)
- 位置: `scripts/policy_fetch.py` `make_transport()` / `fetchlib/urljob.py` `UrlJob.retrieve`
- 现象: `UrlJob.retrieve` 用 `self.timeout or DEFAULT_TIMEOUT`(30) 再位置传给 transport →
  `timeout_ or timeout` 里 30 恒真。降级链再乘 3, 单 URL 最坏 ≈210s。
- 影响: **U4 登记的数字前提(15s/45s)全部不成立**, 按 U4 原文去改会改错方向。
- 建议处理: 统一超时常量的传递口径, 并更正 U4 的数字。

#### L2 · `fetch-status.json` 不含 `capped` 键 → 「触顶停止」提示永远打印不出来 (低)
- 位置: `scripts/policy_fetch.py` 状态汇总
- 现象: 运维只能翻 `search-log.md` 才知道当日触顶。
- 建议处理: 状态文件补 `capped` 字段。

#### L3 · 触顶判定是**跨脚本中文字符串契约**(`"[拒绝]" in out`), 且 `subprocess.run(text=True)` 未带 `errors="replace"` (低)
- 位置: `scripts/policy_fetch.py` 的 `[拒绝]` 分支
- 现象: 非 UTF-8 locale 下解码失败会让触顶被误判成「collect 崩了」(本地 Windows/GBK 已实测到
  reader 线程 `UnicodeDecodeError`, stdout 变空)。
- 影响: 生产是 Linux/UTF-8, **今天不构成生产缺陷**, 但契约脆弱。
- 建议处理: 改用退出码/结构化信号判定触顶, 不靠中文子串。

#### L4 · `build_map_geo.py --check` 只打印 gzip 体积、不断言 → M52 的真实复发形态防不住 (低)
- 位置: `scripts/build_map_geo.py` `check()`
- 现象: 实测把产物体积放大 20 倍后 `check()` 仍返回 True; M52 的复发形态(抽稀不够 → 体积回涨 →
  劣化链路拉不完 → 红色中国不出现)没有防线。
- 建议处理: `check()` 对体积设上限断言。**注: 本条为子代理实证, 未独立复核。**

#### L6 · `source.url` 含换行可原样入库 → 钉钉/企业微信卡片与 Markdown 日报表格被伪造新行 (低)
- 位置: `scripts/normalize.py` 入库校验
- 现象: `urlsplit` 会先剥掉 `\r\n\t` 再解析, 校验通过但原串入库。
- 影响: `MEDIA:` 外发路径已堵死(`_hermes_body` + `_media_path_allowed`), 残留影响面仅在卡片/表格。
- known-issues: **H6-③ 的残留缺口**。

#### L7 · `deploy_update.sh` 只 pull 不重启常驻服务 → webapp 改动**不生效**(面板一直跑旧代码) (低)
- 位置: `scripts/deploy_update.sh`(只做 fetch/checkout/pull + 装依赖 + 只读自检)
- 现象: 2026-12-06 部署实证 —— 生产面板是 systemd 常驻服务 `radar.service`
  (`ExecStart=/usr/bin/python3 webapp/app.py`, `Restart=always`),
  `deploy_update.sh policy` 跑完 HEAD 已是新 commit, 但**进程不重启就不会加载新代码**:
  该进程当时已连续运行 10 天(自 2026-11-26 启动)。本次 H4 修的「底图缓存改名」若只 pull,
  面板会继续跑旧代码 —— 旧代码里底图 bytes 仍会污染地理编码缓存, `/api/events` 仍可能整块 500。
- 影响: 「拉了代码 = 生产生效」这个假设在有常驻服务的场景下不成立; 面板类改动会**静默不生效**
  (跑批类是每轮新起进程, 不受影响)。
- 建议处理: `deploy_update.sh` 末尾加一步「有变更则 `systemctl restart radar.service` 并等健康检查
  (`/api/summary` 返回 200)」, 或在脚本输出里显式提示「webapp 改动需手动重启面板」。
- 现状: 本次已手工 `systemctl restart radar.service` 并按 H4 原始顺序验收
  (`/api/geo/china` 200 → `/api/events` 200), 但**脚本缺口未修**。

#### 文档漂移(低成本可批量修, 低)
| # | 位置 | 漂移 |
|---|---|---|
| D1 | `docs/event-schema.md:13` | 把「食品/饲料添加剂与原料准入」列进记录范围, 与 `prompts/policy-extraction.md:29-48` 的红线相反 |
| D2 | `docs/verification-rules.md:23` | 写「入库即降级」, 实际是**整条拒收不入库**(C11 的同步漏项) |
| D3 | `docs/verification-rules.md:28` | 要求 `verified` 必须 `checked_urls` 非空 —— `normalize.validate()` **不校验**该字段 |
| D4 | `docs/event-schema.md:21` | event_id 公式漏了首段字面量 `policy`, 照文档算出的 sha1 与实际不符 |
| D5 | `AGENTS.md:258` | 「无测试套件」已过时(实有 412 + 45 例, 全绿) |
| D6 | `config/crontab.example:4` | 「服务器时区应为 Asia/Shanghai」与 AGENTS.md/normalize.py 的「生产 VPS 是 Etc/UTC, 脚本内固定东八区」矛盾, 会误导运维去改时区 |
| D7 | `skills/global-policy-search/SKILL.md:63` | 「兽药与违禁物质」缺 prompt 里的 ⚠️ 限定(缺了会把兽药残留当可收主题) |
| D8 | `docs/known-issues.md` U12 子项 | 「推送前自动补 Word」已实际闭环(两个 Skill 现写相反口径), 应从「未修复」区移出 |

#### 测试盲区(低)
| # | 缺口 |
|---|---|
| T1 | **`build_map_geo` 在 457 例里 0 处引用** → M52 复发防线零回归保护(含体积方向) |
| T2 | `--unmark` 用例只测 `flag_food_scope`, 未参数化到 `flag_non_policy` → M4 长期存活 |
| T4 | 目录页片段匹配没有「`/archived-*` 正文页不得误杀」用例 → M5 无防 |
| T5 | `synth_candidates` 只喂格式正确的 jsonl → M6 无防 |
| T6 | 推送侧没有「`.partial` 存在时阶段1 不得写终态 `.pushed`」「`--broadcast --force` 撞待审须 rc=3」用例 → M1/M2 无防 |
| T8 | 412 例共用一个模块级临时目录, 其中 3 个用例使用**完全相同**的路径 `TMP/raw/2026-11-18`, 各自 `shutil.rmtree` 清理 → 顺序依赖隐患面 |
| T9 | `push_scope` / `push_report` 没有「`--date` 非法格式必须拒绝(rc≠0 且不写任何文件)」用例 → M8 无防 |

> T3(抽取端 URL 键位无防)与 T7(`_source_host` 与 urlsplit 一致性无防)已随
> 2026-12-06 的 H2/H3 闭环补上, 见「已修复」区。

### 2026-12-21 空转源入口调研第二批 · S1~S6(S1 / S2 / S3 / S5 / S6 当日已修复待部署, S4 留册)

> 背景: 第一批(澳 / 美 / 韩 / 加 / 越)落地后把剩余零产出源全部过一遍。**先按台账定名单**
> 而不是凭印象: 近 14 天 `fetch-status.json` 逐源存档显示, 现行 47 源里**只有 16 个出过
> 存档, 31 个零存档** —— 其中一整组「站点活着、列表可用、却一条没存出来」的源(波兰 /
> 乌克兰 / 阿塞拜疆 / 加拿大 / 德国 / 欧盟 / 南非)第一批根本没进名单。零存档分五类, 处置
> 完全不同(见本块末的表)。十轮探测全在生产 VPS 上发 GET, 不写仓库与数据目录, 临时文件
> 已清; 澳 / 越 / 罗 / 土 / 新等国另从开发机(不同出口)对照过, 以区分「按 IP 封」与
> 「按客户端指纹封」。
>
> **国别源值不值得留, 看台账数据(12-21 只读查询, 共 508 条)**: 近 60 天 306 条里 ePing 164 /
> 国别站 110 / EUR-Lex 26; 高影响 ePing 25 / EUR-Lex 20 / 国别站 10; 「直接涉及中国」14 条里
> 国别站占 8 条(如阿根廷「输华大麦、小麦、大豆、高粱和玉米出口商登记」、巴西「多国暂停进口
> 巴西禽产品, 中国暂停圣卡塔琳娜州禽肉」)。对华双边措施——出口商注册、议定书、针对具体
> 企业的暂停——不向 WTO 通报, ePing 里没有, 这是国别源不可替代的部分。反过来, 俄罗斯、
> 哈萨克斯坦是每轮存档最多的两个源(14 天各 28 / 24 份), 近 60 天进台账却只有 1 条 / 0 条
> (它们的政策走 ePing, 网站存档几乎全被抽取端拒掉)。所以口径不是「要不要国别源」, 而是
> **按每个源的「存档 → 入库」转化率取舍**; 欧盟成员国的国家站默认低优先级(政策在 EUR-Lex)。

#### S6 · ePing 的关注面挂在「今天在扫的国别源」上 —— 退役一个国别源, 那个国家的 WTO 通报就跟着不拉 (高) · **2026-12-21 已修复, 待部署**
- 现象: `fetch_eping.main` 拿 `scan_targets._pick()` 返回的国别标签当 watch 成员。一个国家的
  国别源改 `track: background` 之后, 它的标签就没了。12-21 按配置离线推算: 上一批 a360b4d
  把澳、越退役后, 标签集少了 `Australia` / `Vietnam`; a360b4d 是当天 07:30 那轮之后才部署的,
  所以**新配置上线后的第一轮(12-22 07:30)就会停止拉两国的 SPS/TBT 通报** —— 而配置注释与
  AGENTS.md 里写的恰恰是「两国的 SPS 措施由 ePing 承接」。再退一批源(第二批的 la-mafd /
  mm-myanmar)还会连带丢掉老挝、缅甸; 波兰若也退, 「欧盟」标签的来源只剩罗马尼亚。
- 根因: 「某国要不要抓网站」与「某国的通报要不要拉」是两个决定, 却共用同一份清单。10-30
  多入口机制以来一直如此, 只是此前退役的标签恰好匹配不上成员(或另有源兜着), 没暴露。
- 修法: 新增 `scan_targets.country_labels()`, 按配置里**全部国别行**取标签; `fetch_eping`
  改用它, 不再读 `_pick()`。口径: **国别行在, 通报面就在; 源的 track 只决定抓不抓那个
  网站**; 要收缩某国的 ePing 面, 改它的国别行, 不要退源。修后标签集与退役前一致(65 个,
  含澳 / 越 / 老 / 缅 / 欧盟 / 美)。
- 回归: `test_eping_watch_faces_do_not_depend_on_source_track`(现行配置断言 + 临时 YAML 单元
  + 骨干脚本不得再读 `_pick`), 修复前失败。**部署后核对点**: 第一轮日志的
  `[fetch_eping] watch 成员 N 个:` 一行必须仍含 `Australia=C036`、`Vietnam=C704`、`Laos=C418`、
  `Myanmar=C104`。

#### S1 · `extract_links` 不认 `<base href>` —— 波兰 WetGIW 自 11-07 换入口起文章链接全部 404 (中) · **2026-12-21 已修复, 待部署**
- 现象: 列表页 `wetgiw.gov.pl/main/aktualnosci` 声明 `<base href="https://www.wetgiw.gov.pl/">`,
  文章 href 是相对路径 `main/komunikaty/…/idn:3295`; `extract_links` 拿入口页 URL 做 `urljoin`
  → `https://www.wetgiw.gov.pl/main/main/…` → 404。fetch.db 里这些地址 `tries` 2~3、
  `last_status=None`(反复失败), 近 14 天零存档。
- 影响: **这是通用缺陷, 不只是波兰的问题** —— 任何声明了 `<base>`、入口又不是站点根的源
  都会踩。波兰条目本身的相关性有限: 近期十条样本里疫情通报四条(本分支不收的疫情事件)、
  访问 / 宣传 / 活动类五条, 算政策的只有「签署波中禽源加工蛋白饲料出口议定书」这一类
  (对华双边议定书, 不在 EUR-Lex 也不通报 WTO)。欧盟成员国的政策主体在 EUR-Lex,
  成员国国家站的价值只在这类双边议定书, 一年几条。
- 实证: 按 `<base>` 正确解析后抽 4 篇文章页: 全部 200, 文章页自带 ISO 日期(2026-12-11 等,
  现行 `page_publish_date` 读得出)。修后用真实列表页复验: 10 条 `idn:` 链接全部解析正确,
  `/main/main/` 为 0 条。
- 处理(2026-12-21): `extract_links` 开头读 `<base href>`(`_document_base`: 只在前 64KB 找,
  值先按入口页解析一次, 结果不是 http(s) 就当没有), 用它替代入口页 URL 做 `urljoin`;
  `pick_candidates` 的同站过滤仍认入口域, `<base>` 指向别的站也送不进候选。回归
  `test_extract_links_honors_base_href`, 修复前失败。**改入口要同时验「相对链接拼得对不对」**
  —— 11-07 的入口修正(首页 → 栏目页)正好踩中: 首页当入口时相对链接恰好拼对。

#### S2 · `page_publish_date` 只扫前 20000 字符且不剥 `<head>` —— 发布日期靠后的文章页一律读不出日期 (中) · **2026-12-21 已修复, 待部署**
- 现象: 乌克兰 DPSS 文章页 `posted 05 October 2026` 在去标签文本的**第 40735 字符**处(总长
  72160, head 残留与菜单占了大头), 旧扫描返回 None; 剥掉 `<head>` 后同一日期落在窗口内、
  可解析。页面没有 JSON-LD / `article:published_time` / `<time>` 结构化线索可依赖。
- 影响: B 级源全靠文章页验日期。读不出 → `process_source` 判「过期」并**提交快照**
  (`expired_urls` 分支) → 这条链接不再重试 → 整源静默零产出(ua-dpss 近 14 天零存档,
  每天白验 12 篇)。
- 处理(2026-12-21): 旧扫描(前 20000 字符)**原样保留**, 读不出才补一步 `_date_after_title`:
  剥掉 `<head>`, 以正文标题为锚(`<title>` 主标题前 40 个非空白字符, 逐字忽略空白比对),
  从标题之后开始找第一个日期。以标题为锚是为了跳过排在正文前面、带日期的「最新消息」
  侧栏(旧文配侧栏当日日期 = 旧闻天天被当新文存档); 标题定位不到仍返回 None, 与旧行为一致。
  回归 `test_page_publish_date_finds_date_buried_after_title`, 修复前失败。真实页面复验
  (生产机出口): 三个文章页旧扫描均读不出, 新逻辑分别读出 2026-10-05 / 2026-09-18 / 2026-05-07,
  与页面 `posted` 日期一致。
- 附带结论: 机制修好了, 但乌克兰英文站近期几乎不发新闻(首页 90 条待验里窗内 0 条),
  **实际增量接近零** —— 记在这里, 免得以后再把「修好了」当成「有产出」。

#### S3 · HTTP 200 的反爬挑战页被当成「抓取成功」—— Incapsula 站点在台账里是「假活」而不是死源 (中) · **2026-12-21 已修复, 待部署**
- 现象: nz-beehive(及 MPI / biosecurity.govt.nz)、th-dld 返回 Incapsula 挑战页: **HTTP 200 +
  0.2~1 KB 的 HTML**, 带 `_Incapsula_Resource` / `Request unsuccessful. Incapsula incident ID`
  标记; 换浏览器 UA 一样; **RSS 端点返回的是同一个挑战页**(RSS 不绕反爬)。内核拿到 0 链接,
  记「未变」。
- 影响: `dead_sources.py` 归为「假活」(提示「入口页选错」), 分诊方向被带偏; 探活每轮照发请求。
- 处理(2026-12-21): 放在**探活层**(`probe_channels.probe_one`)—— 取数段的入口页走条件请求,
  已存的挑战页可能被 304 挡住永远看不到正文; 探活每次都是全新请求。正文本来就要整页下载
  (过去直接丢进 /dev/null), 留下来只多占一点内存。200 但正文命中标记 → 该入口不算活, 与连不上
  同样处理(试下一个入口, 都不行按死源记, note 带 `challenge-page:incapsula`);
  `classify_dead_cause` 认它, 并把 **429**(欧盟站对生产机限流)一并归入 C-反爬封锁 —— 正解是
  退避, 不再提示「改降级链参数」。`entry_audit.py` 见到挑战页直接判 X。真实页面复验:
  `https://www.beehive.govt.nz/` → `state=dead · 死因=C-反爬封锁`。回归
  `test_probe_one_detects_challenge_page`, 修复前失败(判成 ok)。
  没做的: 文章页层面的挑战页识别(整站被挡的站进不了取数段, 暂无实例)。

#### S4 · 日期模式缺「日-缩写月-年」「泰文月份」「阿塞拜疆月份」(低)
- 现状: 「7 Dec 2026」(英式日-缩写月写法, 新西兰公报在用)只支持月在前(`Dec 7, 2026`)与
  全称日-月-年; 泰文月份 `15 ธันวาคม 2569`(泰农业厅, 还要减佛历 543); 阿塞拜疆
  `18 Dekabr 2026`(阿食品安全局)。
- 实测: 阿塞拜疆补月份名后首页能读出日期, 但内容以食品安全为主(监督总结 / HACCP 培训),
  动植物条目少; 泰国农业厅 RSS 通但内容是 PR 新闻; 新西兰公报的公告链接不带日期、路径形态
  不被认作文章, 要改三处才能用。**三者即便补了模式, 产出价值也低, 不建议为此单独改**;
  备查于此, 以后遇到同写法的高价值源可以直接补。

#### S5 · 结构性零产出源占着源数 —— 4 个源在确定性取数下本来就不会产出 (低) · **2026-12-21 已处置, 待部署**(用户同意按建议处置)
- de-fli(德国 FLI): 名与实都是疫情报告系统(TSIS), 首页带日期的链接是疫情风险评估 PDF ——
  属 `track: outbreak` 而非 policy; 主入口 `tsis.fli.de/Reports/Info.aspx` 已 404。
- us-state-agri: NASDA 的州农业部门名录页(`method: search`, Agent 时代的检索入口), 不是新闻列表。
- wto-eping: `epingalert.org` 是前端应用, 真正干活的是骨干脚本 `fetch_eping.py`;
  eu-eurlex: 一个 CELLAR 资源地址(`method: api`), 真正干活的是 `fetch_eurlex.py`;
  eu-sante-sers: 疫病专题导航页(抽出 73 条待验链接却没有一条带日期的公告, 近 14 天零存档),
  且探活常拿到欧盟站的 429(限流)。
- 影响: 不产出却计入「存活源」, 「47 源存活 35」的健康度被稀释, 也让产出率分母失真。
- 处置(2026-12-21): de-fli 改 `track: outbreak`; 上述四个 + 域名解析失败的 kp-vet / la-mafd /
  mm-myanmar / ph-bpi / ru-rshn-khv 改 `track: background`, 各在块内注释留痕。policy 档
  47 源 → 37 源(分块 7 块: 6×6+1), 测试里钉着的数量同步改。骨干脚本由 `run_scan.sh` 无条件
  调用、不读这些块的 track, 不受影响。**这批退役曾经会连带丢掉老挝、缅甸的 ePing 通报面
  (见 S6)—— 先有 S6 的解耦, 这批才敢部署。**

**31 个零存档源的分类**(近 14 天; kr-mafra 旧入口已在第一批换掉, 两个新韩国源为当日新增):

| 类 | 源 | 关键实证 | 处置 |
|---|---|---|---|
| 探活即死 / 整站不可达 | id-dvs | Cloudflare 403「Attention Required!」 | 不可救 |
| | in-ppqs | WAF 403, VPS 与开发机一致 | 不可救 |
| | kp-vet / la-mafd / mm-myanmar / ph-bpi / ru-rshn-khv | DNS 解析失败(curl-exit-6), 连死 14 天 | 域名已失效, 已退役(background, S5) |
| | ro-ansvsa | VPS 上 443/80 连接超时(强制 IPv4 / IPv6 / http / 裸域都一样), 开发机 503 | 不可救 |
| | tr-tarimorman | TCP 通、TLS 握手不完成, 开发机同 | 暂不可救 |
| | za-dalrrd | 时通时断(`ssl-retry`, 现为连接被拒) | 观察 |
| 反爬(挑战页 / 指纹) | nz-beehive(含 MPI / biosecurity)、th-dld | Incapsula 挑战页, HTTP 200, RSS 同被挡 | 不可救; 探活现已记死因 C(S3) |
| | au-agriculture、`www.canada.ca` | Akamai: TCP/TLS 通、请求后 0 字节, 浏览器 UA + 完整浏览器头 + HTTP/1.1 与 HTTP/2 均无效 | 不可救(澳已退役) |
| 纯前端 / 需 POST | in-dahd | 8 KB 壳, 0 链接 | 不可救 |
| | my-dvs / mn-vet / no-mattilsynet | 列表由 JS 加载 | 不可救 |
| | ph-bai | 公告列表是 DevExpress 网格(JS + AJAX) | 不可救 |
| | mx-senasica | 联邦公报只有表单检索; RSS 筛选是 POST 表单(按机构 / 主题勾选) | 需单写脚本 |
| | th-doa | 列表日期是泰文月份 + 佛历; RSS 通但内容是 PR 新闻 | 低价值, 暂不做 |
| | ca-cfia | 入口是语言选择页; 新闻全在 `www.canada.ca`(Akamai 拦); GC News Atom 可达但条目只有 190~310 字符摘要、无正文 | 需决定是否做「仅摘要」骨干 |
| 自身取数逻辑缺陷 | pl-wetgiw | `<base href>`(S1) | 链接已修复(S1); 条目以疫情通报为主, 政策类仅双边议定书 |
| | ua-dpss | 日期在第 40735 字符(S2) | 机制已修复(S2); 英文站近期几乎无新闻, 增量≈0 |
| | az-afsa | 日期「18 Dekabr 2026」(S4); 内容以食品安全为主 | 可救但低价值 |
| 结构性零产出 | de-fli / us-state-agri / wto-eping / eu-eurlex / eu-sante-sers | 见 S5 | 已处置(de-fli → outbreak, 其余 background) |

> 另查过但**不是源、也不建议加**的入口: 新西兰政府公报 `gazette.govt.nz`(可达、不在
> Incapsula 后面, 但检索结果不带日期、公告路径要改链接启发式才认, 且进口卫生标准多数
> 不逐份登公报); 韩国农林畜产检疫本部 `www.qia.go.kr`(文章页重定向回首页, 第一批已记)。
>
> 顺带核实的一条: 塞尔维亚 `minpolj.gov.rs/feed/` 带宽松 TLS 可达(证书有问题, curl 退出码
> 60, 生产降级链本就带 `-k` 重试; 10 条, 最新 12-18), 首页现有 211 个链接 —— 配置块里
> 11-07 记的「JS 壳、仅 4 个 href」已不成立; 该源近 14 天已有 6 份存档, 本轮未动, 条目
> 相关性未逐条核。

---

## 已修复 (历史)

### 2026-12-21 · 空转源入口调研(第一批: 澳 / 美 / 韩 / 加 / 越): 韩国农林部换栏目入口, 澳越退役

> 发现路径: 12-19 八项上线后的下一步。近 14 天 search-log 里 47 源仍有 22 个天天空转
> (9 个入口是首页、天天判「未变」: ca-cfia / in-dahd / kr-mafra / mn-vet / mx-senasica /
> my-dvs / no-mattilsynet / th-doa / us-state-agri; 2 个抽不出链接: nz-beehive / th-dld;
> 11 个探活即死)。用户选定先调研 5 个对华贸易大头。**只读调研**(生产 VPS 上发 GET,
> 不写仓库与数据目录), 结论是**只有韩国能靠换入口救活**; 这五个源的预期增量由调研前
> 口头估的「最好 1~2 条/天」下修为 **0.2~0.3 条/天**(近期含口蹄疫疫情, 偏高)。

- 方法(可复用): 生产同款 `probe_channels.http_get_full`(同 UA / `--http1.1` / 降级链)抓
  种子页 → `fetch_pages.extract_links` / `pick_candidates` 看列表 → 抽窗内文章页用
  `extract_records._page_text` + `_body_window` 看送模型窗口 → `entry_audit.py --batch`
  出正式判级; 连通性用 curl 分步计时(DNS / 连接 / TLS / 首字节)定位; 澳越两站另从
  开发机(不同出口 IP)对照, 以区分「按 IP 封」与「按客户端指纹封」。
- 逐源结论:

  | 源 | 原入口的问题 | 调研结论 | 关键实证 |
  |---|---|---|---|
  | 韩国农林部 `kr-mafra` | `/mafra/293/subview.do` 返回「本站已停用」提示页 | **换栏目列表页, 可救** | 三个栏目(791 通知·公告 / 788 立法·行政预告 / 792 报道资料)`entry_audit` 均 A 级, 2026-12-20 窗内 8 / 2 / 10 条; 近 19 天 5 条明确相关(口蹄疫临时移动限制令 ×2、《家畜传染病预防法》施行令与施行规则修订预告 ×2、对秘鲁葡萄出口检疫); 生产参数实测 200 / ~5s |
  | 韩国农林畜产检疫本部 `www.qia.go.kr` | (候选, 未入库) | **不可用** | 首页列表带日期(A 级), 但文章页一律被重定向回首页, 带不带 Cookie、Referer 都一样 —— 存档只会存到首页 |
  | 美国 APHIS `usda-aphis` | 首页不带日期; `/news/releases` 列表是前端渲染 | 小改善, 本次不改 | `/news` 导航页 B 级(5 条公告链接; 文章页 `page_publish_date` 读出 2026-12-11, 窗口含正文); 联邦公报网页版返回「Request Access」、要求自动化访问走 API; API 2026 年 100 份文件里约 17 条检疫相关 |
  | 加拿大 CFIA `ca-cfia` | 入口是语言选择页(4 个链接) | 换入口救不了 | `/en` 与各栏目页没有带日期的列表; `entry_audit` 给 plant-health / animal-health 的 A 级是假象(栏目页的子页面带「最近更新」日期); 官方新闻 GC News 是 Atom, 2026 年约 12~15 条相关, 需单写脚本 |
  | 澳大利亚 `au-agriculture` | 主站与 BICON 被拦 | **不可救, 退役** | TCP/TLS 通、请求后 0 字节(换 IPv4 / 浏览器 UA / HTTP2 均同), BICON 403 带 Akamai 参考号; 开发机(不同出口)表现一致 → 按客户端指纹拦截; `legislation.gov.au` 纯前端渲染, `haveyoursay.agriculture.gov.au` 根路径 404 |
  | 越南 `vn-mard` | 农业部站点连不上 | **不可救, 退役** | 443/80 端口连接超时, 开发机同; 政府法律文件门户 `vanban.chinhphu.vn` 可达(A 级)但是全部委文件流、无按部委筛选, 近 4 天农业农村环境部 2 份文件均与检疫无关 |

- 落地: `config/sources.yaml`(韩国换入口 + 新增两个栏目源并挂到韩国, 配额 5; 澳越改
  `track: background` 并在块内注释留痕; 源总数仍 47)、`scripts/test_smoke.py`(清单断言:
  韩国三源必须在、澳越必须不在)、`AGENTS.md`(新增「2026-12-21」小节)。
- 调研中确认的三个坑:
  - **A 级 ≠ 文章页有正文**: `entry_audit.py` 只看列表或文章页有没有窗内日期, 不看送模型
    的窗口里有没有正文。检疫本部就是 A 级但文章页是首页。准入前要再抽一篇窗内文章页验
    `_body_window`; 且**只看窗口开头会误判** —— 韩农林部文章页可见文本前 ~2900 字全是
    导航菜单, 正文在中段, 总长 4000~6700 字符仍在窗口(8192)内。
  - **门户首页当入口会混进无关栏目**: 韩农林部首页也是 A 级(窗内 15 条), 但把招聘、说明
    资料全混进来; 用栏目列表页才能按栏目分源、各自配额。
  - **取数内核不支持 RSS/XML 入口**(`extract_links` 只认 `<a href>`): 10-31 遗留的
    「JS 壳站找 RSS 作入口」走不通。
- 遗留(未做):
  - 韩语标题预筛词: 等上线后拿该源实际被拒的标题回测再补(仓库纪律)。
  - 官方接口骨干(美联邦公报 API / 加 GC News Atom): 量级都不大, 需单写脚本, 排期待定;
    澳 `legislation.gov.au` 的接口未调研。
  - 美 APHIS 入口维持首页(B 级, 靠 A2 轮转验证); 如要改成 `/news` 需先定「闸门是否
    放宽到 B 级」。
  - 三个韩国源的配额 5 是按「无关条目多」放的, 满一个月按台账实测复核。
  - 第二批空转源调研(其余零产出源)当日完成: **没有一个能靠换入口救活**; 查出取数内核三处
    缺陷(`<base href>` / 日期扫描窗口 / HTTP 200 的反爬挑战页)并处置十个零产出源, 当日修复;
    修的过程中发现**本小节澳越两行的「由 ePing 承接」在本批部署后并不成立**(ePing 标签取自
    在扫的源, 源一退役通报面就丢) —— 已解耦修复, 见「未修复」区 S1~S6。

### 2026-12-19 · 产出偏低诊断: 扩容与可见性八项(E1-E5 / A1-A3, 当轮闭环)

> 发现路径: 用户反馈「近期生产端产出内容较少」。只读诊断(生产库 + 调度日志 +
> search-log, 11-13 ~ 12-19)的结论分两层: **账面下降**是设计结果与季节性(11-25 起
> 不再产生尼加拉瓜「一品一决议」的假新增, 每月 48 条; SPS 通报冬季回落约 15%),
> **产出偏窄**是结构性的(47 源按入口验级 A13 / B12 / C7 / X15, 每天约 12 个源探活
> 即死、11 个源的入口是静态首页; 国别源 422 份候选只入库 60 份 = 14%)。另有四类
> **静默漏损**(E1 / E4 / A1 / A2)与两类**假失败 + 一类无告警**(E3 / E5)。八项全部
> 当轮闭环, 均有隔离实证与回归用例(446 + 55 全绿)。**上线前在生产数据上复核时,
> 有两项按实证改了设计、一项收紧了范围**(E1 / E5 / A2), 记在各条里。
> 未做的后续项: 接 gov.uk / Federal Register 官方 API 做骨干、ePing 扩到全成员、
> 修换长期死源的入口。

#### E1 · 同一文档被逐日重判(近 30 天 505 次拒收判定里 172 次 = 34% 是重复)→ 跨天已拒记忆, **阈值必须是 2** (中 · 已修)
- 位置: `scripts/extract_records.py`(`EXTRACT_REJECT_MEMORY_DAYS` / `EXTRACT_REJECT_MEMORY_HITS`、
  `recent_rejected_keys()`、`extract()` / `pending_carry()` / `run_carry()`), `scripts/run_scan.sh`(导出两个变量)
- 现象: `rejected-policy.jsonl` 只认**当天**; ePing 骨干回看 7 天窗口, 同一份通报逐日
  重存档, 第一天被判非政策, 之后每天原样再送 LLM 判一次。按文档键统计拒收天数
  (近 30 天, 333 个被拒键): 1 天 273 / 2 天 20 / 3 天 12 / 4 天 5 / 5 天 4 / 6 天 18 / 8 天 1。
- **设计纠正(上线前在生产库实证)**: 初版是「近 7 天拒过一次就跳过」, 可省全部 172 次。
  复核「既拒收过、又在别的日子抽取成功」的 URL 找到 **1 例真政策**: 哈萨克斯坦解除
  美国俄勒冈州/西弗吉尼亚州禽类及禽产品临时进口限制(G/SPS/N/KAZ/160/Add.1)——
  12-11 与 12-12 两天的存档正文**逐字节相同**, 只是模型两次输出不同: 第一次的
  source_quote / products 只落到「饲料添加剂」上, 被 scope_guard 判成食安拒收; 第二次
  带出检疫信号入库。阈值 1 会把它永久压掉, 且此后条件请求 304、存档不再重抓,
  连 7 天后重判的机会都没有。
- 修法: 按文档键计**不同源日期**的拒收次数(不按行数 —— 补抽的拒收会同时写执行日与
  源日期, 那是同一次判定), ≥ `EXTRACT_REJECT_MEMORY_HITS`(默认 **2**)才跳过; 主抽取
  与补抽同口径; 跳过逐条写 `| 抽取 | 近期已拒 |`。等于给每份文档保留一次独立的第二次
  判定(与旧行为相同的自愈机会)。代价: 可省 112 次/30 天(阈值 1 是 172)。
- 回归防线: `test_smoke.py` `RejectMemoryTests` 6 例(含「第二次判定救回真政策」与
  「阈值 1 会压掉它」的对照)。

#### E2 · HTTP 402 余额不足不在额度词表 → 每份原样重试一次 (中 · 已修)
- 位置: `scripts/extract_records.py` `_is_quota_error()` / `_quota_label()`
- 现象(2026-12-03 生产): 套餐打满后按量余额也不足, 端点回
  `HTTP 402: {... "type": "insufficient_balance_error"}`。词表只认 "429" / "Token Plan"
  → 不当额度中断 → 每份重试一次再失败, 一轮 64 份烧了 91 次调用。
- 修法: 402 / insufficient_balance / insufficient balance / 余额不足 一并按额度中断
  处理(本份记失败, 其余留待下轮, 不烧重试); 留痕短语区分「账户余额不足(402)」与
  「Token Plan 耗尽(429)」。
- 回归防线: `ExtractQuotaErrorTests` 2 例。

#### E3 · 入库 rc=2 被终检当整轮失败(近一个月 11 天假失败) + 全部被拒收的日子被判「取到了东西却没入库」 (中 · 已修)
- 位置: `scripts/run_scan.sh`(确定性加工分支的 `RC=0` 归零; 文末终检的安静日判定)
- 现象: `normalize.py` 的 rc=2 是「有拒收但流程完成」, 报出了也推成了, 但文末终检只认
  RC=0 → 判失败、退出码 1、撤销全量声明 —— 日报其实 07:33 就推出去了, cron 却天天
  记失败(近一个月 11 天), 真失败混在里面看不出来。另一半: 安静日放行只认「台账跳过」
  一种去向, 12-06、12-14 存档 25 / 29 条**全部被拒收**的日子同样被记失败。
- 修法: ①入库 / 出报 / 推送都完成后 `RC=0`; ②`extract-skip.json` 从单个数变成当日
  **去向账**(ledger_skip / recent_reject / rejected / extracted / pending), 四类有定论的
  存档都算定论 —— 其中 `extracted`(抽取成功)只在**入库段本轮确实跑完**(`NORM_OK`)时
  才计: 新入库 / 合并更新 / 入库闸门拒收都不产生当日新增; 「抽取成功但入库没跑」正是
  10-22 假成功的形状, 不放行。文件缺失或字段解析失败仍按 0 走保守方向。
- 回归防线: `RunScanSettledDayTests` —— 从 `run_scan.sh` 里**切出终检那一段真的用 bash
  执行**(6 种去向组合), 不只是断言文本里含某个词。

#### E4 · `_doc_key` 对非 WTO 链接整段去查询串 → 同一路径的不同文档互相同键 (中 · 已修)
- 位置: `scripts/extract_records.py` `_doc_key()` / `_query_identity()` / `_COSMETIC_QUERY_KEY`
- 现象: M50 只给 WTO 的查询串身份链接提了键, 其余链接仍然整段去掉查询串。生产库
  484 个 URL 里有 3 个这样的碰撞键, 其中一个是 BICON 的进境条件变更通知
  (`ProcessImportCase.aspx?elementPk=…`)—— 台账里进过一条, 同路径的其余文档全部被判
  「已在台账」**永不再抽**(M49 台账过滤与补抽共用这套键)。
- 修法: 非 WTO 链接保留查询串身份, 只去掉**不承载文档身份的装饰参数**(utm_* / lang /
  locale / ref / cachebuster…), 余下按键名排序(`?lang=kk` 与 `?lang=ru` 仍同键)。
  WTO 三段式键(`26_xxxxx` / `DDF:` / `EP:`)不变。
- 回归防线: `DocKeyIdentityTests` 2 例(身份参数保留 / 装饰参数归一)。

#### M54 · fail-open「骨干增强」源连续失败无告警 → 骨干源台账 + **源头退出码** (中 · 已修)
- 位置: 新增 `scripts/backbone_health.py`; `scripts/run_scan.sh`(登记 ×2 + 终检 `--check`);
  `scripts/fetch_eurlex.py`(`discover()` / `run()` / `main()`); `scripts/dead_sources.py`
- 现象: 原登记见「未修复」区(2026-11-27 由 M53 引出)。**做台账时发现只做台账不够**:
  `fetch_eurlex` 把「查询失败」与「确实 0 条」都返回 `(0, [])`、退出码 0 —— 空响应与
  SOAP Fault 都走 `not resp or "searchResults" not in resp` 之后静默返回; 存档崩溃也只是
  `return n_arch`。按 rc 记账会把 M53 那类故障记成 **○ 成功**, 台账对它要防的事故是瞎的。
- 修法: ①源头: `discover()` 首页无有效响应抛 `DiscoveryFailed` → 退出码 1; collect
  崩溃抛异常 → 1; 尝试 ≥3 份且全部取不到文 → 1; 凭据未配置 → 退出码 **3**(run_scan
  记「未跑」, 既不记成功也不记失败)。后续页失败不抛(已取到的照常处理)。
  ePing 侧 `_api_get` 本就对 HTTP 错误抛出、rc 可信, 未改。②台账: 每轮登记
  `data/raw/<日期>/backbone-status.json`; 终检打印两个骨干近 14 天逐日状态与连续失败
  天数, 任一骨干连续失败 ≥2 轮 → 退出码 1 → 计入 `MISSING`(报告照常出并推送, 但本轮
  标红); 同时列出连续 ≥14 天死亡的国别源(只提示不判失败)。当天没登记不中断计数,
  更早没有记录则中断(新部署首日不误报)。③`dead_sources.py` 的「连死」改为从最近一天
  往回数(原来顺着数: 「死两天、活一天、又死」显示连死 2, 方向正好相反)。
- 回归防线: `BackboneHealthTests` 8 例、`FetchEurlexFailureVisibilityTests` 3 例、
  `DeadSourcesTests.test_consecutive_dead_counts_back_from_latest_day`;
  `fetch_eurlex --selftest` 补 4 项。

#### A1 · ePing SPS 面的关键词预筛静默丢真检疫政策 → SPS 整面免预筛 (高 · 已修)
- 位置: `scripts/fetch_eping.py` `_passes_prescreen()` / `archive_items()`
- 现象(全成员 30 天实测, 截止 12-19): 201 条 SPS 通报里 102 条被 `_is_action` 丢掉。
  多数是食品类(丢得对, 下游闸门也会拒), 但**至少 9 条是真检疫政策** —— 萨尔瓦多
  《植物卫生条例》《动物卫生条例》、菲律宾 BAI 备忘录通函推迟实施、泰国 DLD 非洲猪瘟 /
  禽流感恢复程序(两份)、智利第 11.094 号决议、摩尔多瓦动物卫生证书样式与准入国家名单。
  共同点: 标题是法规名 / 标准名 / 文号, 不含动作词; `NEGATIVE_HINTS` 里的
  "notification of" / "circular" 还会把通函类正面命中成「非措施」。丢弃不留痕。
  (与 M51 同类: M51 只补了英文词表, 没动「用关键词当准入门」这件事本身。)
- 修法: SPS 通报按定义就是卫生与植物检疫措施, **整面不再过 `_is_action`**; 食品类由
  下游确定性闸门(scope_guard)与 LLM 挡。TBT 面不变(食品黑名单 → 检疫白名单 → 动作词);
  `area` 缺失时保持旧行为(不因形状漂移整面放开)。每轮打印「SPS 免关键词预筛: N 条
  标题无动作词(旧版会被丢)」留痕。
- 代价: 此前被一并丢掉的食安 SPS 现在会走「存档 → 一次调用 → 拒收」; 同一文档在
  7 天窗口内最多判 2 次(E1)。见「未修复」区 M23 的说明(存档前不加食安预筛的理由)。
- 回归防线: `fetch_eping --selftest` 补 3 项(SPS 法规名 / TBT 表单 / area 缺失),
  `FetchEpingTests.test_sps_notifications_skip_the_keyword_prescreen`。

#### A2 · 文章页验日期只验前 cap 个 → 高产源的积压永远轮不到 (高 · 已修)
- 位置: `scripts/policy_fetch.py` `process_source()` 验日期段; 新增 `--verify-per-source`
  (默认 12) / `--recheck-seen`(默认 3) / `POLICY_VERIFY_TIME_BUDGET`(默认 45 秒)
- 现象(12-19 生产入口验级): 验日期只验 `to_verify` 的**前 cap 个**(cap = 单源配额 2),
  而 `to_verify` 是稳定的文档序 —— 前两条一旦验成旧文(快照提交), 之后每天验的还是
  这两条, 后面的 60~334 条**永远轮不到**。47 源里 12 个 B 级源就这么结构性卡死:
  巴西 MAPA 前 40 篇待验里 21 篇在窗内(含木质包装合规计划的公众咨询), 生产口径 0 条。
- 修法: **没见过**(fetch.db 里没有内容快照)的链接优先, 每源每轮最多验 12 个, 文档序
  —— 积压逐轮消化; **已见过**的链接按最久没查的优先(LRU)每轮最多复查 3 个(只为发现
  同一 URL 换了内容的滚动页); 整段 45 秒时间闸。快照语义不变(H1): 出窗 / 读不出日期
  的提交, 窗内没抢到配额的不提交。
- **范围收紧(实现中自查)**: 初版对已见链接**全部**发条件请求。一个 334 条待验的高产站
  每轮要对同一主机发上百个请求 —— 旧内核只验前 2 条, 突然放大百倍有触发对方限流 /
  封锁的风险(把活源打成死源), 故改为每轮限额的 LRU 轮转。
- 回归防线: `test_fetchlib.py` `VerifyRotationTests`(积压 2+2+1 三轮存完且不重复 / LRU
  限额 / 时间闸); `QuotaTruncationSnapshotTests` 仍绿(H1 未回归)。

#### A3 · 最好的源被单源配额 2 天天截断 + 非政策新闻占满配额 → 逐源配额 + 标题预筛 (中 · 已修)
- 位置: `config/sources.yaml`(`max_per_source: 5` × 4)、`scripts/scan_targets.py`
  `parse_sources()`、`scripts/policy_fetch.py` `load_source_options()` / `process_source()`;
  新增 `scripts/title_screen.py`
- 现象: 全局单源配额 2 是 Agent 时代防 LLM 洪水的口径。取数零 LLM 之后它只截断最好的源
  (uk-defra 15 天里 12 天触顶、uy-mgap 10 天、ar-senasa 7 天); 而占配额的多是农业部综合
  新闻 —— 国别源 422 份候选只有 60 份入库(14%), ru-fsvps(56 份 → 0)、kz-agri(57 → 0)
  整月零产出。
- 修法: ①逐源配额: `max_per_source`(1~20), 只给 4 个高产源放开到 5, 默认 2 不动
  (零产出源不会被顺带放大); 非法值告警并回退。②标题级确定性预筛(存档**之前**): 命中
  「非政策信号」且不命中「政策信号」→ 不存档、不占配额、逐条留痕; 两个都命中 → 放行
  (误杀是静默丢政策, 放过只是多一次调用)。词表在生产数据上回测(同窗口 604 份去重
  候选): 入库的 65 条**零误杀**, 被模型拒收的 356 条挡掉 116 条(33%)。关闭开关
  `POLICY_TITLE_SCREEN=0`。
- 回归防线: `TitleScreenTests` 5 例(含 6 条真实入库标题)、`VerifyRotationTests` 的配额与
  预筛用例、`SourceOptionsTests` 3 例。

### 2026-12-06 · 代码审计四条高危当场闭环(H1-H4)

> 发现路径: 距上次巡检(2026-11-20)又一轮全仓代码走查, 四线并行审计(取数编排 /
> 抽取·入库合同 / 投递展示·安全 / 运维工具·文档), 报 37 条实证发现; 高危 4 条用户
> 拍板当轮闭环。完整报告 `docs/audit-2026-12-06.md`。四条里有**三条的形态是
> 「静默丢政策且全程无痕」** —— 与本仓库反复吃过的那类事故(H20 / M19 /
> 2026-11-20 的截断消失)同形。全部改动均有隔离实证 + 回归用例, 修复前新用例
> 逐条失败(14 例), 修复后 412 + 45 全绿。

#### H1 · 单源配额截断 → 快照照常提交 → 窗内政策被**永久排除**，日志零留痕 (高 · 已修)
- 位置: `scripts/policy_fetch.py` `process_source()`(验日期阶段 / 配额 `break` / `_commit_snapshots()`)
- 现象: 验日期阶段对候选文章页做 `judge_url(..., defer_save=True)`, 其 `pending_save`
  被收进 `pendings`; 这些文章页随后**没抢到单源配额**(默认 `max_per_source=2`),
  但 `_commit_snapshots()` 把**全部** `pendings` 一律提交 → 未存档的文章页被标记成「已见」→
  下一轮源被重驱时判 `unchanged` → 直接踢出候选池 → **永远进不了存档**。
  隔离实证: 第 1 轮存档两条带日期条目, 两篇无日期线索的文章「快照已提交但从未进候选清单」;
  再跑 5 轮(列表页每轮都变、源每轮都被重驱)它们**始终没回到候选池**。
  事后从台账侧**无法发现**(没进库 = 没痕迹), 而源状态仍是 `changed`, 看起来完全健康。
- 修法: 把快照语义收紧为「这个 URL 的当前内容我处理完了」——
  ①只提交**真正存档过**(`archived_urls`)与**明确不会再被存档**(日期在窗外且在过去 /
  日期读不出, `expired_urls`)的候选快照; ②**窗内却没抢到配额**的候选快照**不提交**;
  ③**配额截断时入口页快照一并作废** → 下一轮入口页按旧凭据拿回 200 全文 → 本源被重新
  驱动 → 被挤掉的候选重驱补上(这是 H1 的第二个半边: 否则入口页 304 → 整源跳过 →
  候选仍永久出局); ④未来日期(`d > today`)刻意**不提交**快照(将来会进窗);
  ⑤`[拒绝]`(全局触顶)分支同样按截断语义处理(仍**不**记本源失败、不进 `sources_dead`,
  符合 AGENTS.md 契约); ⑥截断补一行留痕(`| 配额截断 | 单源上限 N 已满, 未存档候选留待下轮重驱 |`)
  —— 旧行为是**零留痕**。
- 影响: 修复后「快照已提交但从未进候选清单」计数为 0(修复前为 2), 被挤掉的候选在下一轮
  正常进池并被存档; 触发面是「当天有 ≥2 条新条目」的源, 也就是绝大多数活跃源。
- 回归防线: `scripts/test_fetchlib.py` 新增 `QuotaTruncationSnapshotTests` 3 例(修复前逐条失败)。

#### H2 · 抽取端把「URL 键不叫 `source_url`」当成功 → URL 被标记已处理 → 入库端拒收 → **政策静默丢失且永不重试** (高 · 已修)
- 位置: `scripts/extract_records.py` `validate()` 与 `done_urls()`
- 现象: prompt 里同时出现两种写法 ——【存档元信息】是 `url=%s`, 输出模板是
  `source_url=<存档URL>`。模型照抄元信息块(或写成 `URL: https://…`, `parse_kv_output` 的
  `k.lower()` 会把它变成 `url`)时 URL 落在**顶层**: 抽取端闸门 `src.get("url") or
  rec.get("url")` 接受它 → 判**成功**; `done_urls` 又恰好认顶层 url → 把这条
  **永远无法入库**的记录标记成「已成功处理」。两个口子方向相反。
  隔离实证: 第 1 轮 `n_ok=1 n_fail=0`, 落盘记录 `source` 里**无 url** → 入库端 validate 报
  「source.url 必填」; `done_urls` 已标记该 URL; 第 2 轮 LLM 调用 **0 次** → 该政策当天消失,
  `search-log.md` 里**没有失败行**, 日报呈现为「今日无新增」。
- 修法: ①顶层 `url` **归位**到 `source.url`(顶层是模型自由书写的, 必须与 `source_url`
  走完全相同的反幻觉校验 —— 与存档不符照样拒收重试), 归位后清掉顶层 `url`
  (两处并存时 `done_urls` 会把两条都标记已处理, 另一个 URL 就再也抽不到了);
  ②`done_urls` 的 `extracted-policy.jsonl` **只认 `source.url`**(与入库端一致);
  `rejected-policy.jsonl` 的顶层 `url` 保持不变(拒收台账按 URL 索引, 是它自己的正确格式)。
- 影响: 三种 URL 写法(模板 `source_url=` / 照抄元信息 `url=` / 自然语言 `URL:`)现在
  全部归位并通过入库端校验, 第 2 轮不再重抽; 修复前它们都是「判成功 → 入库拒收 → 永不重抽」。
- 回归防线: `scripts/test_smoke.py` 新增 `ExtractionUrlKeyTests` 5 例(含端到端:
  落盘记录能被 `normalize.validate` 接收且被标记已处理)。

#### H3 · 主机解析两套口径 → 官方域白名单与第三方黑名单**双双**被绕过 (高 · 已修)
- 位置: `scripts/normalize.py` `_source_host()`
- 现象: `_source_host` 手搓 `split("//")[1].split("/")[0].split("@")[-1]`, 把 query/fragment
  里的 `@` 当成 userinfo 分隔符 → `https://eurlexa.com?ref=@wto.org` 被解析成 `wto.org`;
  而同一函数下一行的 scheme/netloc 校验用的却是 `urlsplit` —— 同一串 URL 两个解析器给出
  **不同的 host**, 所有基于 host 的闸门用的都是错的那个。`eurlexa.com` 是
  `THIRD_PARTY_HINTS` 里明确列名的 EUR-Lex 商业镜像, 却能以 **tier=1 + verified**
  落进台账(直接违反 AGENTS.md 与 event-schema 的「可溯源硬要求」)。
- 修法: `_source_host` 改用 `urllib.parse.urlsplit(url).hostname` —— 正确剥离 userinfo
  (`user@host` → host)与 query/fragment(`?a=@b` 里的 @ 不参与), 且已小写; 保留旧的
  fail-closed 语义(解析不出主机名就返回空串, 调用方据此拒收, 不给「无 scheme 就能绕过
  两道闸门」留口子)。
- 影响: 三个绕过 URL(query 藏 @ / fragment 藏 @ / 第三方域藏 @)全部被拒收并降 tier 3;
  真 userinfo 形态 `https://eurlexa.com@wto.org/x` 正确解析为 `wto.org`(真 host)。
- 回归防线: `scripts/test_smoke.py` 新增 `SourceHostParsingTests` 4 例(含「不得把对的改坏」
  的 userinfo / fail-closed 守卫)。

#### H4 · 面板 `_geo_cache` 变量名冲突 → 磁盘地理缓存彻底失效 + `/api/events` 整块 500 + geocache.json 被写坏 (高 · 已修)
- 位置: `webapp/app.py`(地理编码缓存哨兵 / 底图 geojson 进程内缓存 / `_load_geo_cache` /
  `_save_geo_cache` / `api_geo`)
- 现象: 2026-11-26 的 M52 底图提交新增了第二个 `_geo_cache = {}`, 覆盖了地理编码缓存的
  `None` 哨兵 → ①`_load_geo_cache()` 的「是 None 就读盘」分支**永不成立** → 磁盘
  `geocache.json` 从不被读(进程重启后所有非内置表国家重新走在线查询); ②`_save_geo_cache()`
  用同一个 dict 覆盖写盘, 历史条目被静默丢弃; ③`/api/geo/*` 往这个 dict 里塞 **bytes** →
  下一个�有国家走在线命中 → `json.dump` 撞 bytes → **TypeError → 整个 `/api/events` 500**
  (不是单条隔离)。隔离实证: `GET /api/geo/china` → 200, 紧接着 `GET /api/events` → **500**;
  不请求底图直接取 → 200。故障形态与 2026-11-21「地图无法显示」那次一模一样(台账+地图全空),
  只是这次是硬 500。
- 修法: **双重修复** —— ①改名治本: 底图进程内缓存 `_geo_cache` → `_geojson_cache`,
  `api_geo` 改用它; ②落盘加固防复发: `_load_geo_cache()` 只留 `[lat, lon]` 形态条目,
  `_save_geo_cache()` 只序列化坐标形态条目并把落盘异常包成一行 WARN(缓存只是加速手段,
  丢了只是下次重查, 不该带走接口)。
- 影响: `/api/events` 从 500 回到 200, 磁盘 geocache 恢复可读, bytes 不再污染落盘。
- 回归防线: `scripts/test_smoke.py` 新增 `GeoCacheSeparationTests` 4 例(含端到端:
  先请求底图再请求 `/api/events` 必须 200)。

### 2026-11-21 · 生产端面板地图整块无法显示: 大响应 × 劣化传输路径 × 前端零兜底

> 现象: 生产面板统计/台账/地图全部空白(页头与静态图例正常)。用户报障
> "地图无法显示"。本地复现两轮: 第一轮误判为地理编码问题(见下一条 M49),
> 死盯生产才拿到真因。

#### H7 · /api/events 裸奔 1.2MB: 无压缩无条件请求, 劣化路径下传输永不完成 (高, 已修)
- 位置: `webapp/app.py`(`api_events`/`api_summary`/前端 `refresh()`)
- 生产实证(SSH 现场实测, 2026-11-21):
  - VPS 本机 curl `/api/events`(1.21MB): **0.09s** —— 服务器完全健康;
  - 本机(中国侧)经 Tailscale 隧道 curl: `/api/summary` 185 字节竟 **13.8s**;
    `/api/events` **90s 只传出 700KB** —— 大响应在隧道上永远传不完;
  - 浏览器实测生产页面: HTML/静态资源/JS 解析全部正常(`leafletLoaded=true`),
    但 `refresh()` 里裸 `Promise.all([jget('/api/summary'), jget('/api/events')])`
    **永远 pending** → `renderStats/renderTable/renderMap` 一个都不执行 →
    `mapReady=false`, 地图区域连 Leaflet 都未初始化(截图与用户所见一致)。
- 为什么"最近"才爆: 台账涨到 454 条后响应体过 1.2MB 且只增不减, 劣化路径
  (Tailscale DERP 中继/NAT)过了临界点; 数据量增长是确定趋势。
- 修法(服务端双闸 + 前端兜底):
  ① **gzip**: after_request 对 200 的 application/json(≥1KB)压缩 —— 实测
     1.21MB → 0.20MB(-84%); stdlib 实现, 不加依赖;
  ② **ETag/304**: `/api/events` 与 `/api/summary` 带 sha1 ETag + `Cache-Control:
     no-cache` —— 数据没变的日子(绝大多数)二次打开是 304 空响应, **零传输**;
  ③ 前端 `jget` 加 **AbortController 超时**(默认 45s), `refresh()` 两个接口
     **分块隔离** —— 单接口挂掉只降级那一块(统计/台账/地图各自尽力渲染)并
     toast 提示, 不再互相拖死整页; 5 分钟轮询同样加 try/catch。
- 回归防线: `PanelApiCompressionTests`(gzip 交付/明文回退/304 命中/ETag 轮换/
  前端分块与超时断言)5 例。
- **第二层叠加故障(部署 gzip 修复后当场暴露)**: 统计/台账恢复了, 地图**仍然**
  空白 —— 页面内实探抓到 `TypeError: (e.products||[]).join is not a function`:
  存量记录(fill_defaults 的数组归一 2026-10-28 才加)在 DB payload 里
  products/target_countries 是分隔符字符串(生产实测 **21 条 products + 9 条
  target_countries**, 全是 10-18 入库), renderTable 对它 .join 当场 TypeError,
  而 renderTable 在 try 外一死就带走 renderMap → 地图还是不渲染。修法:
  ④ `slim_event` 运行时归一(`_as_list`, 拆分口径与 fill_defaults 一致,
     **不改写存量行**——可溯源字段不重写);
  ⑤ renderTable 的 join 改 `Array.isArray` 防御; **渲染块也各自进 try**
     (renderTable/renderMap 互不拖累)。
  教训: "分块隔离"要隔离到**渲染**这一层, 不只 fetch; `||[]` 只防 null/undefined,
  不防类型错。回归增补 1 例(slim_event 归一) + 断言 2 条(渲染块 try / join 防御)。

#### M49 · 地理编码把失败的查询永久写进缓存 —— 一次网络故障 = 一国从地图上永久消失 (中, 已修)
- 位置: `webapp/app.py`(`country_centroid`)
- 现象(本地实测, 中国侧网络): `nominatim.openstreetmap.org` 整体不可达
  (curl 12s 超时, 百度 200 正常), 旧实现把查不到的 None **无条件写进
  geocache.json 并永久命中** → 5 个测试国家全部查不到 → `/api/events` 首响
  **41.2 秒**(8s 超时 + 1.1s 限速间隔 × 5 国)、打点为零且网络恢复也不自愈。
  生产 geocache 里同样躺着 8 条 None(模型编造的"多国字符串/IPPC"类名字)。
  11-04 涉台规范化后台湾记录换新缓存键 "Taiwan, China", 又是一次必然失败的
  在线查询 —— 本地部署形态下台湾的点也会消失。
- 修法(四件套):
  ① **内置离线质心表** `webapp/geo_centroids.json`(313 条, Natural Earth 派生
     + 4 条手工补点: Taiwan/Hong Kong/Macao/European Union): 覆盖 ePing 全部
     **189 个通报成员名 100% 命中** + WTO/ISO 长格式别名, 查找顺序
     磁盘缓存(只存成功) → 内置表 → Nominatim 兜底; 内置表命中**不联网不落盘**,
     地理编码从此不依赖任何网络;
  ② **失败不落盘**: 查询失败一律不写缓存; 加载时丢弃历史 None 条目(存量自愈);
  ③ **网络闸门**: 网络级失败(超时/拒答)关闸 10 分钟, 闸门期内其余国家零 HTTP
     调用 —— /api/events 不会再被逐国烧 8s 超时卡死几十秒;
  ④ **进程内负缓存**: 确实查不到的名字(如 "Demo Land")1 小时内不重试,
     TTL 过后自动重问。
- 回归防线: `GeoCenterTests` 6 例(内置表命中零联网零落盘/失败不持久化/
  网络闸门/成功落库/None 自愈/RADAR_GEO=0)。
- 附带交付: `scripts/diagnose_map.py`(只读现场诊断: RADAR_GEO 状态/geocache
  毒缓存体检/按国坐标覆盖/内置表命中/接口自测/可选 Nominatim 实探),
  与 `diagnose_push.py` 同先例。

### 2026-11-26 · 面板地图国界底图: 中国与争议领土红色标示

> 需求: 用户"把中国的地图显示为红色, 关于争议领土都放入红色"。面板此前只有 Esri
> 栅格底图 + 事件圆点, **没有国家面层** —— 想按国家着色, 先得把边界矢量搬进来。
> 用户随后补充: 图例**不必把"中国含哪些"逐项用文字写明**(2026-11-26), 再次收紧为
> 图例只保留影响等级色标, 国家着色与数据来源都不写文字。

#### M52 · 地图无国界面层 → 中国与争议领土无法着色(已修)
- 位置: `scripts/build_map_geo.py`(新)、`webapp/static/geo/{world,china}.geojson`(新)、
  `webapp/app.py`(`/api/geo/<name>` 路由 + `initMap/loadGeo/drawGeo/initSCS` + 图例/插图)
- 前提与教训: 边界数据**不能挂在线 CDN** —— 中国侧 jsdelivr 实测连接被重置
  (与 M49 的 nominatim 整体不可达同一类: 生产在中国侧, 外部地图服务不可靠)。
  故底图**固化进仓库**, 由 `build_map_geo.py` 按固定来源可复现生成:
  ① 中国面 = DataV.GeoAtlas 全国分省边界(官方审图口径, 各争议部分与三沙市均在其内);
  ② 印段十段线 = 同源 `100000_JD` 要素(存成 10 段细长多边形, 渲染即红色短划);
  ③ 世界其他国家 = ECharts 4.9.0 world.json(216 要素), **剔除 `China` 要素** ——
     与 DataV 两套中国面叠画会互相盖边, 口径也以 DataV 为准。
- 争议领土口径(用户要求"都放入红色"): world.json 里两个无名要素按几何范围判定命名
  (克什米尔地区 / 中印边界未定界区) + `Siachen Glacier`, 以 `tag=disputed` 标出,
  红色填充 + **虚线**边界(与中国的实线区分), 鼠标悬停出名称。
- 图例文案(用户 2026-11-26 两次拍板): 图例**只保留影响等级色标**; 国家着色(中国/争议领土/其他国家)与
  底图口径、数据来源说明**一律不写文字** —— 地图上红色本身就是说明。
- 涉台表述: 底图里第三方数据源写的是"台湾省", 构建脚本在**生成时**改写为
  「中国台湾省」, 与台账/日报的涉台口径一致(用户 2026-11-04 拍板)。
- 踩坑(已修): `style: f=>GEO_STYLE[f.properties.tag]` 在 tag 为 `province/taiwan/hk/mo`
  时返回 **undefined**, Leaflet 退回默认蓝色 `#3388ff` —— **中国根本没变红**(首轮实测
  截图发现)。修法: 加显式映射表 `GEO_TAG_STYLE`(tag → 样式), 未知 tag 一律落
  `china` 而不是 undefined。
- 分层与兜底: 新建两个 pane(`geoBase` 350 / `geoChina` 360), 事件打点仍在
  overlayPane(400) 之上, 不会被面层盖住; 底图拉不到 → **退回栅格底图 + toast**,
  地图不空(地图整块空白是生产踩过的坑, H7); `#map` 容器加深色底 —— 栅格被墙时
  地图不至于白屏; 右下角另有**南海诸岛插图**(官方地图惯例, 主图 + 小图两处一致)。
- 传输: `/api/geo/<name>` 走既有 gzip + ETag/304 通道(底图 480KB → 约 150KB gzip),
  文件进程内缓存, 生产不产生额外外部请求。
- **生产实测补的一课: 底图太大, 慢链路上根本拉不到(2026-11-26 部署当天)**。
  部署后从本机经 Tailscale 打开生产面板, **90 秒超时, `GEO_STATE=failed`** ——
  地图退回栅格底图, 用户要的红色中国**根本没出现**(接口本身健康: 服务器本机
  curl `/api/geo/world` 53ms 返回)。真因是链路带宽: 中国侧→海外 VPS 走
  Tailscale DERP 中继, 实测 <3KB/s, 而底图 gzip 后 **370KB**。
  三件事一起做:
  ① **抽稀**: 构建脚本加 Douglas-Peucker(世界面 eps=0.12°, 中国面 eps=0.03°),
     gzip 后 370KB → **175KB**(世界 119KB + 中国 56KB);
  ② **中国面优先加载**: 前端先取 `/api/geo/china` 画红色中国, 再取世界面 ——
     慢链路上红色先出现, 世界底图后补; 取数失败自动重试一次;
  ③ **ETag/304 兜底**: 底图不变, 二次打开是 304 空响应(实测 4.8ms), 零传输。
- **抽稀的两道护栏(第一版把要紧的东西抽没了)**: 第一版抽稀后自检发现 ——
  **钓鱼岛、赤尾屿、黄岩岛、曾母暗沙、澳门丢了, 十段线只剩 5 段**。
  根因两条, 都已写进 `build_map_geo.py`:
  ① DP 抽稀把小环**塌成一条线**后被当成无效环丢弃 → 现在塌了就**保留原环**;
  ② 容差相对整块面太大时, 边界被挪动"半个面"(澳门全城 7km, eps 3.4km →
     边界挪 3km, 探针点落空) → 现在**小面(diagonal < eps×20)不抽稀**。
  另加**不丢碎岛/小国**(少一个国界比多几 KB 难看得多)。
  回归防线: `build_map_geo.py --check` 校验 11 个关键点位(台北/高雄/澎湖/钓鱼岛/
  赤尾屿/香港/澳门/藏南/达旺/阿克赛钦/三亚)+ 各要素**环数下限**
  (台湾省 14/香港 9/澳门 2/海南 130/十段线 10) —— 抽稀参数改过头就红字报错。
- 未做: 未接 `审图号` 官方标准地图服务, 未加比例尺/指北针; 底图数据每月随
  `build_map_geo.py` 重跑更新即可。

### 2026-11-27 · EUR-Lex 发现层断流 7 天: stdin 传参类型错, fail-open 无闸门可见

> 发现路径: 用户问"今天为什么只有 2 条产出"→ 逐环节对账(34 存档 = 10 台账跳过 +
> 2 入库 + 22 拒收, 全部站得住)→ 顺带查 EU 面 → scan.log 里 11-21~11-27 **连续 7 天**
> 同一行 `[fetch_eurlex][WARN] 运行失败(不阻塞主取数): 'bytes' object has no
> attribute 'encode'`。当日 2 条与 EUR-Lex 无关(那 2 条是阿根廷/英国的真政策)。

#### M53 · soap_query 的 stdin 传了 bytes —— `text=True` 要求 str, 生产 Python 当场 AttributeError (高, 已修)
- 位置: `scripts/fetch_eurlex.py` `soap_query()`
- 根因: M30(9ad4106, 11-20)把口令改走 stdin 时写成
  `subprocess.run(cmd, input=body.encode("utf-8"), text=True, ...)` —— `text=True`
  下 stdin 是 TextIOWrapper, `write(bytes)` 抛 `AttributeError: 'bytes' object has
  no attribute 'encode'`。异常被 `main()` 的 `except Exception` 吞成一行 WARN,
  `run_scan.sh` 对骨干增强源 fail-open(设计内), 于是**每天 07:31 准时报错、
  准备好被所有人忽略**。
- 生产实证(SSH 现场): 11-20 最后一轮成功(`PD>=2026-11-13 共 310 条, 新存档 12 条`),
  11-21~11-27 连续 7 轮同一报错; 生产 Python 3.10.12 + curl 7.81.0 回环复现旧写法
  精确报 AttributeError、新写法 194 字节 stdin 往返 OK(不联网、不带凭据)。
- 数据损失评估: `WINDOW_DAYS=7`(PD>=今天-7), 部署后下一轮自动补回 11-21 起的
  全部通报(done-URL 去重防重放); normalize 旧闻窗口同为 7 天 —— **11-29 07:30
  之前部署可零损失自愈**, 之后再部署, 窗口最老端的通报将按旧闻拒收逐日流失。
- 修法: `input=body`(str)。回归防线: `FetchEurlexSoapTests` 2 例 ——
  ①`text=True` 下 stdin 必须是 str 且凭据在请求体里; ②argv 绝不含凭据(M30 契约,
  `@-` 在场)。selftest 补不了这个: 它只测解析器, 测不到 subprocess 管道。
- 教训: ①改 subprocess 传参形态必须配**真 subprocess 形态**的回归(记录器断言
  kwargs 类型即可, 不必联网); ②fail-open 源没有失败可见性 = 静默断流, 见
  未修复区 M54。

### 2026-11-20 巡检 · 升级后全仓复审: 13 高危 + 6 中危 + 4 低危当场闭环(23 条)

> 触发: 用户"又升了级, 代码可以重新分析啦"。方法: 四线并行代码审计(取数编排 /
> 抽取 / 入库合同 / 投递展示与安全), 每条发现都要可复现或给出可核对的静态推理链;
> 再由主线程逐条复核(剔掉 1 条误报), 只保留证据充分的。
> 规模: 四线共报 42 条实证发现, 当日闭环 23 条, 留册 12 条(见上)。

#### H6-① Excel/CSV 公式注入 —— 台账里的标题以 `=` 开头会在打开时执行 (高, 已修)
- 位置: `scripts/report.py` `export_table()`
- 现象: 台账的标题/摘要/来源名来自外部网页(LLM 抽取), 以 `=`/`+`/`-`/`@` 开头时,
  openpyxl 把它当公式存进 xlsx, CSV 被 Excel 打开时同样当公式 → 打开台账即触发
  (=cmd|' / DDE 外链)。
- 修法: xlsx 侧把危险前缀的单元格强制成字符串类型(`data_type='s'`, 值保持原样,
  打开台账看不出异样); CSV 侧加前导单引号(CSV 没有"字符串类型"可用)。
- 回归防线: `InjectionSurfaceGuardTests.test_xlsx_dangerous_cell_stays_string` /
  `..._csv_dangerous_cell_gets_apostrophe`。

#### H6-② 面板 stored XSS —— 日报里的标题能带 `<img onerror=...>` (高, 已修)
- 位置: `webapp/app.py`(日报 Markdown 渲染 + 台账表格 + 地图气泡)
- 现象: `marked.parse(t)` 直接赋 innerHTML, marked 默认放行内联 HTML; markdown 链接
  不查 scheme; `source.url` 入库端只查域名后缀**不查 scheme** → `javascript://官方域名/...`
  能入库, 面板渲染成可点脚本链接。
- 修法(三处同时上): ①面板覆盖 marked 的 `html`/`link`/`image` 渲染器(原始 HTML 转义,
  链接只放行 http/https/mailto/相对路径); ②`safeUrl()` 白名单同时用于台账表格与**地图气泡**
  (两处渲染点口径必须一致); ③**入库端**加 scheme 白名单(`urlsplit` 真解析, 要求
  http/https + 有主机) —— 源头的闸门。
- 验证: 用仓库自带的 `webapp/static/marked.min.js`(v4.3.0)实跑, 7/7 项通过
  (`<img`/`onerror`/`<script>`/`javascript:`/远程图片全挡, 正常 https 链接保留)。
- 回归防线: `InjectionSurfaceGuardTests.test_panel_markdown_renderer_hardened` +
  `SourceDomainTests.test_non_http_scheme_rejected`。

#### H6-③ MEDIA 附件注入 —— 标题里的换行能把本机文件发进你的微信 (高, 已修)
- 位置: `scripts/push_report.py`(`_title`/`_summary`/`send_hermes`)
- 现象: 台账标题/摘要来自外部网页, 带换行就会在推送正文里**伪造出新的一行**;
  `hermes send` 按行解析 `MEDIA:<path>` → 标题里藏一行 `MEDIA:/opt/.../.env` 就能把
  本机任意文件发进用户的微信会话(凭据外发)。
- 修法: ①台账文本进正文前压成单行(`_safe_text`); ②`_hermes_body` 剔掉正文里任何
  `MEDIA:` 开头的行(附件行只能由它自己追加); ③附件路径白名单(只认数据目录下的
  `reports/`); ④正文口径 `docx_ok` 改用**同一个**判据 —— 否则正文宣称"见 Word 报告"
  而实际没带附件, 与 10-20"用户以为有附件却没有"同形。
- 回归防线: `InjectionSurfaceGuardTests.test_entry_block_cannot_forge_media_line` /
  `..._hermes_body_drops_media_lines` / `..._hermes_attachment_path_restricted`。

#### H6-④ 邮件正文是 HTML part —— 注入三连的第四个入口(此前未登记) (高, 已修)
- 位置: `scripts/push_report.py` `send_mail()`
- 现象: `MIMEText(text.replace("\n","<br>"), "html", "utf-8")` 把推送正文当 HTML 发信,
  而标题/摘要来自台账且**只做了换行压平、没有 HTML 转义** → 收件人客户端执行脚本/
  渲染钓鱼链接/回传追踪像素。面板与 Excel 两路本轮已加固, 邮件这路没跟上。
- 修法: 先 `html.escape` 再换行换 `<br>`。

#### M29 · 取数闸门与完成标记被跨子系统存档污染 —— 国别源当日静默失明 (高, 已修)
- 位置: `scripts/run_scan.sh`(取数段前后计数、`.fetch-done` 写/读、失败闸门)
- 现象: 闸门里的「0 存档」数的是整个 `data/raw/<日期>/` 目录的 `*.meta.json`, 而
  **ePing / EUR-Lex 的存档落在同一个目录**。于是国别取数崩溃(rc≠0)时, 只要 ePing 存了
  ≥1 条, 计数就 >0 → 失败闸门不触发 → 照常出报并推送一份**只有 ePing 通报的残缺日报**;
  同一时刻还会写下"已完成"标记(标记里的 `fetch_rc` **全仓库无人读**)→ 当天后续轮次
  全部跳过取数 → **47 个国别源当天静默失明**。
- 修法: ①取数前后各数一次, 差值 = 国别取数**本轮自己**的产出(ePing/EUR-Lex 在其后运行,
  不计入); ②`.fetch-done` 标记里的 `fetch_rc` 改为**被读**: 非 0 时不按"已完成"跳过,
  当场清标记让本轮重取。
- 回归防线: `ScanFailureGuardTests` 里补两条(见本次巡检新增用例)。

#### M30 · EUR-Lex 明文密码出现在 curl 命令行里 —— 同机 `ps` 可见 (高, 已修)
- 位置: `scripts/fetch_eurlex.py` `soap_query()`
- 现象: 整段 SOAP 信封(含 `<wsse:Password>`)作为 `--data-binary` 的**参数值**交给 curl
  → 口令出现在 argv → `ps auxww` / `/proc/<pid>/cmdline` 任何同机用户都能读到
  EUR-Lex 账号口令。对照: `EPING_API_KEY` 走 HTTP 头, 不入 argv, 那条是对的。
- 修法: 改用 `--data-binary @-` + `subprocess.run(input=...)` 从 stdin 送请求体,
  argv 里只剩 URL。

#### M31 · 输出被 max_tokens 截断的"半条记录"被判成功 —— 政策永久消失且全程无痕 (高, 已修)
- 位置: `scripts/extract_records.py` `call_model_direct()` / `validate()`
- 现象: 只取 `content[].text`、**从不检查 `stop_reason`**; 校验只看标题/url/quote 三硬项。
  于是一份截断在 `source_quote` 之后的输出(国家/日期/领域/动作全缺)被当成功 → 写进
  `extracted-policy.jsonl` → URL 标记"已处理" → 入库端拒收 → **补抽永不重试** →
  该政策从台账消失且 search-log 一行不留。生产实测形态"kv=12"(部分输出)证明它真实发生过,
  而原有三道防线只覆盖 kv=0 与"缺标题"。
- 修法: ①`stop_reason == "max_tokens"` 一律判失败并走 max_tokens×2 的加预算重问;
  ②抽取端校验与入库端对齐(国家/日期齐备才放行), 让截断产物回到重试分支而不是落盘。
- 回归防线: `PipelineP4Tests.test_truncated_response_is_failure` /
  `..._test_extract_validate_requires_ingest_fields`。

#### M32 · 抽取端零枚举校验 —— 一次大小写差异就让整条政策被入库端拒收并永久丢失 (高, 已修)
- 位置: `scripts/extract_records.py` `validate()`
- 现象: `FIELD_TEMPLATE` 要求英文枚举(`policy_domain=animal|plant|both|trade|measures`),
  但抽取端**不校验任何枚举**(docstring 还写着"宽松校验"), 而入库端严格且不做 lower()。
  模型写 `Animal`、写 `收紧(加严)`、写 `Tighten` → 整条在入库端被拒; 而抽取端已把它写进
  jsonl(URL 已标记已处理)→ 补抽不重试 → **整条政策丢失**。
- 修法: 抽取端加枚举归一(大小写/括注/英文写法都能归一; 归不了判"输出不合规格"走重试),
  脏值不再进台账。
- 回归防线: `PipelineP4Tests.test_extract_validate_normalizes_enums`。

#### M33 · 抽取段"全挂"与"安静日"不可区分 —— 坏端点/过期 key 会推出"今日无新增 0 条" (高, 已修)
- 位置: `scripts/extract_records.py` `main()`、`scripts/run_scan.sh` 加工段
- 现象: `extract()` 返回 `(n_ok, n_fail)` 但 `main()` **恒 return 0** → run_scan 的 RC 恒 0;
  H20 等价闸门只覆盖**取数段**。端点 500 / key 过期 / 套餐打满时每一份都失败, 流程照常
  normalize→report→push, 推出去的是"今日无新增 0 条" —— H20 的事故形态在抽取段原样复现。
- 修法: ①`main()` 在"失败 >0 且成功 =0"时返回 1; ②run_scan 的加工段把抽取 rc=1 视为
  整轮失败 → **中止本轮、不推「今日无新增」**, EXIT trap 撤销全量声明, 不留残锁。
  (部分失败不算: 单份失败只废那一份。)

#### M34 · 同 event_id 的合并更新逐字段覆盖已核验/已研判结论 (高, 已修)
- 位置: `scripts/normalize.py` `upsert()`
- 现象: 合并 patch 只剔除 `event_id/first_seen`, **不剔除研判四维、不按强弱取核验状态**;
  `DEFAULT_SENTINELS` 只护住 `verification_status="unverified"` 精确值。后果: ①抽取端给的
  `impact_type/china_relevance/impact_rationale` 覆盖人工研判, 而 score/level 因新记录为
  None 被保留 → **混搭**, 台账里出现"score=3.4 / level=中影响 / 四维却是新的"这种自相矛盾
  的行(`risk.py` 对同一行会判"score 与四维不一致"而拒写); ②`verified` 被 `single_source`
  降级 → 该记录从 `risk.py --list-pending`(查列)与人工核验队列里静默消失。
- 修法: ①核验状态**不降级**(verified 不被重抽打成 single_source; 升级与显式误报标记
  照旧生效); ②研判四维**整块**取用 —— 新记录只有半块而旧记录是完整四维时, 保留旧整块,
  不混搭(risk.py 的整块写回照旧生效)。

#### M35 · 旧闻窗口闸门排在语义查重之前 —— 窗口外的同一政策无法进入查重合并 (高, 已修)
- 位置: `scripts/normalize.py` `main()` 的入库循环
- 现象: `stale_reason` 用**新算出的** event_id 判存在性, 而措辞漂移会让 event_id 变 →
  窗口外的记录在进入 `find_duplicate` **之前**就被拒收 → M19 的语义查重与"更丰富者胜"
  对所有超过 7 天的政策完全失效(台账冻结在首次抽取的贫瘠版本), 与合同"只拦新增
  event_id, 合并更新不受影响"冲突。
- 修法: 先查语义重复, 命中即视为合并更新, 不受旧闻窗口限制。

#### M36 · 存量归并不做涉台国名规范化 —— 台账留下 `Chinese Taipei` 半规范化行 (高, 已修)
- 位置: `scripts/normalize.py` `merge_duplicate()`
- 现象: 归并按"信息量更大者胜"取字符串, `Chinese Taipei`(14) 比 `Taiwan, China`(13)
  长 → 规范化之前入库的存量行归并后**保留 WTO 成员名**, 而 `country_cn` 又被规范化 →
  同一行"中规范化", 违反 2026-11-04 用户拍板的表述统一。
- 修法: 归并落库前统一调 `normalize_country_names()`(幂等)。

#### M37 · `--unmark` 不可逆丢失原核验状态 (高, 已修)
- 位置: `scripts/flag_food_scope.py`(同构问题在 `flag_non_policy.py`)
- 现象: 标记前不记录原状态, 撤回时一律恢复 `unverified` → 一条**人工核验为 verified**
  的记录被判错后撤回, 核验结论被静默降级且不可逆, 记录同时从待研判队列里永久消失。
- 修法: 标记时把原状态记进 `verification_notes` 的 `prev_status=`, 撤回时据此还原;
  没有 prev 记录的老记录才回落 `unverified`。

#### M38 · 残留待审标记静默挡掉当日 cron 广播 —— "没推成"与"推成了"退出码不可分 (中, 已修)
- 位置: `scripts/push_report.py` 待审早退分支
- 现象: 早退 `return 0` → run_scan 的 PR_RC 判成功 → 当日全量推送静默丢失
  (M24 记的"钉钉漏发一天"形态)。
- 修法: **广播路径**被挡时返回非 0(批次红, 人看得见); 渠道会话路径仍返回 0
  ("待审中等确认"是那条路的正常状态)。标记**不**自动清理 —— "先在原渠道完成再扩散"
  是红线, 标记时效怎么定由人决定(见 U8 决策)。

#### M39 · `--broadcast --force` 会把调度方的 broadcast 锁覆盖成 review 锁 (中, 已修)
- 位置: `scripts/push_report.py` 阶段 1 写锁处
- 现象: 覆盖之后调度路径再跑 `--broadcast` 会被自己的 review 锁拒绝 → 当天钉钉/邮箱
  再也收不到日报, 且现场看不出是"锁被覆盖"造成的。
- 修法: 广播锁不被 review 锁覆盖(只提示); review 锁只在该轮确实没有广播声明时写。

#### M40 · 部分渠道失败仍返回 0 且不写 `.pushed` → 重跑对已成功渠道重复推送 (中, 已修)
- 位置: `scripts/push_report.py` 发送循环与终态标记
- 现象: 3 个渠道里 1 个失败 → 退出码 0("2/3 成功")、`.pushed` 不写 → 下一轮把**全部
  渠道**再推一遍, 已成功的渠道收到重复日报。
- 修法: 已成功的渠道记进 `.pushed/<日期>.partial`, 重跑只补失败的; 部分失败返回非 0。

#### M41 · 范围锁的有效期可被绕过 —— `declared_at` 在未来即永不过期 (中, 已修)
- 位置: `scripts/push_scope.py` `scope_is_stale()`
- 现象: `age > limit` 判定, 负数(未来时间戳)不满足 → `declared_at=2099-01-01` 的锁
  **永不过期**, 持续放行全量推送 —— 10-20/10-22 残锁事故的复发路径, 且这次不需要
  跑批失败来制造残锁。
- 修法: 声明时间在未来也判过期。("缺 declared_at 即永不过期"这条尾巴仍在, 见 U11。)

#### M42 · CLI 兜底通道保留 `--yolo` 与 `--safe-mode` 并存 (中, 已修)
- 位置: `scripts/extract_records.py` `_cli_command()`
- 现象: 产出是 `hermes --safe-mode -m MiniMax-M3.1-Flash --yolo -z ...`; 两者同时在场
  时哪个优先, 仓库里没有断言。若 CLI 以 `--yolo` 为准, 兜底路径会重新拿到工具集 ——
  正是 M26 事故的原始形状。
- 修法: 注入 `--safe-mode` 时**主动移除** `--yolo`, 不赌旗标优先级。
- 回归防线: `PipelineP4Tests.test_cli_fallback_drops_yolo_flag`。

#### M43 · token 记账: HTTP 级失败调用完全不计 (中, 已修)
- 位置: `scripts/extract_records.py` `_record_usage()`
- 现象: usage 为 None 时直接 return → 端点报错/套餐打满这类**最该被看见**的失败调用
  在账上完全不存在, 预算闸门对抽取段失明。
- 修法: usage 为 None 也计调用次数, token 按可得值计。(其余两处缺口见 U2。)

#### M44 · 中文冒号输出整行被静默丢弃 (低, 已修)
- 位置: `scripts/extract_records.py` `parse_kv_output()`
- 现象: 模型偶尔输出 `title_cn：某公告`, 该行因不含 `=` 被**整行跳过** —— 字段静默消失,
  不报错、不重试、不留痕。
- 修法: 按第一个 `=` / `：` / `:` 切分。
- 回归防线: `PipelineP4Tests.test_extract_parse_accepts_chinese_colon`。

#### M45 · 降权放行的原因在抽取端被丢弃 —— "留待人工核验"在抽取面不成立 (低, 已修)
- 位置: `scripts/extract_records.py` `screen_food_scope()` / `screen_non_policy()`
- 现象: `scope_guard` 对"只在商品字段命中强信号"的记录返回降权放行 + 原因, 但抽取端
  在"不是定罪"时把原因直接扔掉 → 静默放行, 既不拒收也不留痕。
- 修法: 原因原样透传, 抽取/补抽各写一行「降权」(不是「失败」, 不影响失败计数)。

#### M46 · 烟测里的 Windows 编码假失败 —— 挂在"历史遗留项"名下很久了 (低, 已修)
- 位置: `scripts/test_smoke.py` 的 `subprocess.run(..., text=True)`
- 现象: 子进程吐 UTF-8, 父进程按 locale(cp936/GBK)解码 → 中文报错解成乱码 → 断言
  "打开数据库失败"必然失败。生产 Linux 两边都是 UTF-8, 所以这是**开发机专属**的假失败,
  此前一直挂在"Windows 路径历史遗留项"名下。
- 修法: `subprocess.run` 显式 `encoding="utf-8", errors="replace"`。

#### M47 · `normalize.py` 缺 `--input` 时返回 2 —— 参数错误混进"部分成功"退出码 (低, 已修)
- 位置: `scripts/normalize.py` `main()`
- 现象: 2 的合同含义是"有拒收但流程完成, 调度继续出报"; 参数错误返回 2 会让调度继续往下
  跑, 把空输入报成当日"零新增"。
- 修法: 参数错误返回 1(真失败)。

#### M48 · `source.tier` 类型不归一 —— tier=1 的官方域校验对新记录**整条失效** (中, 已修)
- 位置: `scripts/normalize.py` `check_source_domain()`; 抽出 `_normalize_tier()`
- 发现时间: 2026-11-21 上午核对生产当天产出时发现(**不在 11-20 巡检的覆盖范围内**)
- 现象: 抽取端 prompt 写的是 `source_tier=<1|3>`, kv 解析出来必是**字符串** `"1"/"3"`;
  而闸门判定用严格 `tier == 1` → 字符串 `"1"` 让「tier=1 必须由官方域支撑」这道闸
  整条失效 —— 不在第三方黑名单里的第三方主机, 带着 tier=1 静默入库。
  生产实测: 台账 454 条里 tier 为 str 216 / int 230 / 空 8, **当天新增的 15 条全是
  str** —— 官方域校验对它们全部失效。
- 影响: 当前实际危害为 0 —— 全库只有 3 条「str-tier1 且主机不在白名单」(乌拉圭
  `www.gub.uy`, 11-04/07/10 入库), 且 0 条被判 verified(「第三方不得判 verified」
  那条判定不依赖 tier, 一直有效)。但那 3 条属**侥幸入库**: 若 tier 是 int 1, 官方域
  校验会拒收它们。
- 修法: ①`_normalize_tier()` 把可识别的 tier 归一为 int(1/3), 闸门与落库同用归一值;
  ②补官方域 `gub.uy`(乌拉圭政府门户, 部级新闻页在 `www.gub.uy/ministerio-*`, 与
  已收录的 `mgap.gub.uy` 同源)。
- 回归: 新增 2 例(字符串 tier 的两道闸都生效 + 落库为 int; `gub.uy` 官方域放行),
  含反向证明: 把归一退化成恒等后, 「非官方主机 + tier='1'」零错误放行(洞确实存在)。

#### M49 · ePing 7 天窗口 × 逐日重存档 × 重抽掷骰子 —— 旧政策反复伪装成「今日新增」(高, 已修)
- 位置: `scripts/extract_records.py`(`partition_by_ledger` + `extract()`)、
  `scripts/run_scan.sh`(终检放行口)、`scripts/merge_duplicates.py`(`--ignore-action`)
- 发现时间: 2026-11-25(用户问「为什么今天日报全是尼加拉瓜」, Hermes 分析给了 4 因素,
  复核后确认 4 条都在但**漏了主因**)
- 现象(生产实测, 只读核查脚本跑在生产库上):
  - `fetch_eping.py` 默认 `--days 7` 回看窗口, 而 `archive_items()` 的存档去重只认
    **当天** `candidates.jsonl` —— 同一份通报在窗口内**逐日重新存档**;
    11-11~11-25 实测: ePing 候选 508 份, 其中重存档 **418 份(82%)**;
  - 抽取段 `done_urls()` 也只认当天 → 重存档被**逐日重抽**。每次重抽是对
    `action_type` 的一次重新掷骰子(「一品一决议」型通报无前态可比, 收紧/调整
    本来就难分), 标签一漂移, `dedup_key` 四要素键就不同 → 入库端**新开记录**
    且 `first_seen=当天` → 旧政策进日报「今日新增」;
  - 台账里同一 WTO 文档多记录 **95 组 / 多出 109 条**(58 组是 WTO 单文档,
    其中 46 对仅动作不同); 11-11 起逐日「假新增」合计 **48/146**。
  - 2026-11-25 当天: 日报 7 条「新增」里 2 条(`26_06116`/`26_06121`)是 11-21
    就入过库的旧通报换了动作标签; 全库 top1 尼加拉瓜 80/479 条, 直接现象即此。
- 修法(三件套):
  1. **主抽取段加台账过滤**: `extract()` 调 LLM 前按**文档键**分流(`ledger_doc_keys`
     已有, 补抽段在用) —— 内容已在台账的重存档不再重抽, `first_seen` 不再被刷新;
     读不到台账时全放行(fail-open, 不因台账故障中断抽取)。跳过逐条落
     search-log(`| 抽取 | 已在台账 |` 行)。
  2. **终检放行口**: 全部存档被台账过滤跳过的日子, 库里没有 first_seen=当天,
     `run_scan.sh` 的「有存档但入库 0 条 = 流程断了」闸会误判成跑批失败。
     抽取段写 `data/raw/<日期>/extract-skip.json`(ledger_skip/extracted/failed),
     终检读到 `ledger_skip >= RAW_N` 判合法安静日; 文件缺失按 0 走保守方向。
  3. **存量清理**: `merge_duplicates.py --ignore-action` —— 分组键对 **WTO 通报
     文档 URL**(crnattachments/26_xxxxx、DDFDocuments 直链、ePing viewData)
     忽略动作要素; 非 WTO URL 保持四要素键(滚动页同日多条措施, 主体冲突闸门
     对无病害名的记录救不了, 宁漏合不错合)。主体冲突闸门照旧生效。
- 回归: 6 例(doc_key 查询串身份 / 台账分流 / extract-skip.json / ignore-action
  分组×4)。**验证时差点踩的坑**: 直接复用旧版 `_doc_key` 会把所有 DDF 直链坍缩
  成一个键(见 M50), 台账过滤会把所有无 PDF 通报误判成同一份 —— 先在生产库上
  实测键碰撞分布才定的修法。

#### M50 · `_doc_key` 把查询串身份链接坍缩成 6 个键 —— 一个键压 38 条(中, 已修)
- 位置: `scripts/extract_records.py` `_doc_key()`
- 发现时间: 2026-11-25(做 M49 时对生产库实测键碰撞分布发现)
- 现象: 无 PDF 附件的通报走 `docs.wto.org/imrd/directdoc.asp?DDFDocuments/T/G/SPS/
  NTHA807A1.docx` 直链, **身份在查询串里**; 旧版「非 WTO 一律去查询串」把它们
  全部剥成 `https://docs.wto.org/imrd/directdoc.asp` —— 生产台账 53 条这类链接
  坍缩成 **6 个键, 一个键压 38 条**。M49 的台账过滤若直接复用旧键, 所有 DDF
  存档会被误判成「同一份已在台账的文档」而整片跳过(丢真政策)。ePing 旧 Agent
  时代链接(`eping.wto.org/...?viewData=G%2FSPS%2F...`)同理。
- 修法: 文档键识别三段式 —— `26_xxxxx` 附件编号(原样保留)/ `DDFDocuments/` 路径段
  (取小写)/ `viewData` 参数(URL 解码后取大写); 其余仍去查询串。
- 回归: `test_doc_key_keeps_query_string_identity`(不同 docx 不同键、同 viewData
  不同转义同键、与普通 URL 键不碰撞)。

#### M51 · `_is_action` 预筛漏英文检疫通报体 —— IHS 标准名/裸文号标题整片被丢(中, 已修)
- 位置: `scripts/parse_eping.py` `EXTRA_HINTS`
- 发现时间: 2026-11-25(生产全历史回扫, 与 Hermes 报的「8 条被误杀」对账: 实为
  22 份非食品 SPS 被丢, 其中真检疫 6 份, Hermes 漏了 CHL/902)
- 现象: 生产实测(2026-09-19~11-25 窗口, 按文号去重)非食品被丢 22 份, 真检疫 6 份:
  新西兰 IHS 系列(`NZL/797` Import health standard: Plants for Planting、
  `NZL/798` Citrus/Prunus 种苗、`NZL/785/Add.1` Vehicles/Machinery、
  `NZL/787/Add.1` Adoption Date)、韩国 `KOR/248/Add.29`(Add of prohibited host,
  穿孔线虫禁用寄主)、智利 `CHL/902`(Modifica resolución, 西语修订决议)。
  共同点: 标题是**标准名或裸文号**, 无任何既有动作词; 英文侧缺口与多语种无关
  (西语 `requisitos fitosanitarios` 本就能通过预筛)。
- 修法: `EXTRA_HINTS` 补 4 个词根(只在标题上匹配, 与既有纪律一致):
  `modifica` / `import health standard` / `plants for planting` / `prohibited host`。
  食品类标题(如 "Flavoured Milk")不在词表, 照旧被丢 —— kw 标签不作数的原则不变。
- 回归: `test_english_quarantine_titles_are_matched`(6 例: 5 真检疫放行 + 1 食品
  保持丢弃)。

#### 复核剔除的误报(留档, 免得下次再查一遍)
- 「`fetch-status.json` 陈旧文件在跳过取数的轮次仍参与基础设施判定」—— 不成立:
  `run_scan.sh` 的取数段是 `if [ -n "$FETCH_SKIP" ] … elif [ "$AGENT_MODE" != "1" ]` 结构,
  跳过取数时整块都不执行, `:540` 的 `--status-only` 判定根本不会跑。
- 「扫描指纹把导航页脚灌进指纹」—— 成立但已由 U6 记录(兜底路径), 正常路径无此问题。


### 2026-11-06 · B6 退出码三分: 部分拒收不再炸掉当日日报

#### B6 · `normalize.py` 退出码: 部分拒收返回 1 被误读成整批失败 → 已修(2026-11-06 生产实锤后闭环)
- 位置: `scripts/normalize.py` `main()`、`scripts/run_scan.sh` 确定性加工链
- 病根: 旧闻拒收/校验失败与真失败共用退出码 1。2026-11-06 生产实锤——1 条记录缺
  country_en → normalize rc=1 → `run_scan.sh` 的 `if RC -eq 0` 短路跳过 report.py →
  当日日报 md 没生成 → 产物校验判「本轮未完成」+ 撤销全量锁(本条预言的故障形态首次
  真实引爆; 钉钉卡片因 push 直读 DB 而幸存, 但 md 产物与轮次状态全错)。
- 修法: 退出码三分 —— **0=全成功 / 2=有拒收但流程完成(部分成功) / 1=真失败**(输入
  不可读、崩溃, 旧口径误标 2)。run_scan 对 rc=2 继续研判与出报、最终判定不把 2 当
  失败, 并打印 `[提示] 入库部分完成(...rc=2)` 留痕。
- 影响: 校验失败/旧闻拒收不再炸掉当日日报; 输入不可读从 2 改 1(旧口径会继续出报,
  掩盖真问题)。回归防线: `test_main_exit_code_contract_partial_and_fatal` +
  `test_main_gate_rejects_new_stale_but_merges_known_id`(rc=2 断言)。

### 2026-10-30 傍晚 · 17/47 死源: 死因留痕 + 降级链补强 + 多入口(存活 30 → 38)

#### H21 · 「17 个死源」查不出原因 —— 死因当场被丢弃, 降级链漏形态, 且没有第二个入口
- 位置: `scripts/probe_channels.py`(降级链 / 探活)、`scripts/policy_fetch.py`(预探与状态汇总)、
  `scripts/scan_targets.py`(源表解析)、`config/sources.yaml`(alt_urls)、新增 `scripts/dead_sources.py`
- 现象(生产实测, 非推演): 2026-10-30 当日 47 源里 **17 个探活即死**, 存活 30;
  日志只留一行「预探 dead」, **HTTP 码与降级 note 当场被丢掉**
  (`alive[sid] = (state == "ok")`), 事后完全无从分诊 —— 「17 个死源」拖了一天
  才靠人工在 VPS 上重跑 curl 才捞出死因。
- 逐源死因(VPS 实测, 17 个):
  - **A 参数可救 4**: ca-cfia/th-doa/za-dalrrd/no-mattilsynet —— SSL 证书链不完整
    (curl rc=60); ru-fsvps —— **IPv6 半死**(rc=28 但已收 16088 字节, 换 -4 即 200/3.5s)。
    根因: 降级链第②层的触发条件是字符串前缀 `'curl-exit-6'`, **漏掉 rc=28 形态**
    (H18 已实证「6s 超时先于证书错误出现」), 且全链**没有 -4**(IPv6)这一层。
  - **B 入口配置错 3**: co-minagricultura(主入口 /paginas/default.aspx **404**, 站点根 200)、
    rs-minpolj(http 入口 302 → https, 而 https 侧 TLS 坏)、az-afsa(http 入口 302 → https)。
    根因: 源表**只有单一 url**, 主入口死了就没有第二次机会(ru-fsvps 当年也是这么修的)。
  - **C 反爬 4**: id-dvs/in-ppqs/cn-sps-aggregator/usda-aphis —— 403, 去掉 UA 与换浏览器 UA 都被拒。
  - **D 源已失效 4**: in-dahd/la-mafd/mm-myanmar/kp-vet —— **DNS 根本不解析**(rc=6),
    域名/站点已废; 另有 ph-bpi(rc=6)、ru-rshn-khv(rc=7 连不上)同类。
  - 不可达 3: vn-mard/ro-ansvsa/de-fli(rc=28 连接超时)、au-agriculture(超时 0 字节)。
- 修法(本次一并落地):
  ①**降级链按退出码分类**(RC_RETRYABLE / RC_HARD_DEAD), 补 `-4`(治 IPv6 半死)与
  浏览器 UA 层; 死时把**最后一个 curl 退出码写进 note** —— 死因分诊就靠它;
  ②**多入口**: `config/sources.yaml` 新增 `alt_urls`, 探活逐个试, 任一入口活即算活,
  并把**活的那个入口带回给取数段**(取数必须用同一个入口, 否则等于没救);
  ③**死因留痕**: `fetch-status.json` 的 per_source 增 `probe_code`/`probe_note`/`entry_url`,
  并单列 `sources_dead_detail`(含 `cause` A/B/C/D 分类); search-log 死源行带码与 note;
  ④新增 `scripts/dead_sources.py`: 逐源 × 逐日的分诊表(死因 / 连续死天数 / 假活 / 建议动作)。
- 验证(生产 VPS 实跑, 独立副本, 未动生产代码):
  - 探活 **存活 30 → 38 / 47**, 死源 17 → 9, 探活耗时 48.8s;
  - 复活: co-minagricultura(站点根)/rs-minpolj(https)/az-afsa(https)/de-fli(fli.de)/
    in-dahd(dahd.gov.in)/cn-sps-aggregator(hntbt.org.cn)/ru-rshn-khv(无 www)/
    ru-fsvps(-4);
  - 端到端跑一轮 policy_fetch: **存档 5 条 → 18 条**, 10 个源产出政策
    (co-minagricultura/ippc/mx-senasica/sa-mewa/tr-tarimorman/uk-daera/kz-agri 各 2,
    uk-defra/usda-aphis 各 1, ar-senasa 2);
  - 回归: `test_fetchlib.py` 42 例全绿 / `test_smoke.py` 280 例全绿 / `--selftest` 通过。
- 遗留(未做, 按用户决策分轨):
  - C 类 2 个 403(id-dvs/in-ppqs)与不可达 3 个(vn-mard/ro-ansvsa/de-fli)走**替代上游**:
    WTO ePing 按 member 覆盖(允许按 tier 1 官方源入库, source 域记 wto.org),
    `parse_eping.py` 已就绪但**尚未挂进确定性管线**;
  - D 类 6 个源失效(in-dahd/la-mafd/mm-myanmar/kp-vet/ph-bpi/ru-rshn-khv)需重新定位
    官方域名, 或降级出「每日必扫」清单;
  - **假活比死源更大**: 30 个活源里 30 个当日零产出(见 `dead_sources.py` 第三段)——
    多数是「入口页选错」(抓到首页不是新闻列表页)或「列表页不带日期线索」,
    与死源是两回事但同样吃覆盖, 下一杠杆;
  - 死源/覆盖率**尚未进日报与推送**(用户已决定要进, 待 report.py/push_report.py 落地)。

### 2026-10-31 · 假活治理第一杠杆: 入口验收闸门 + 行内日期上下文 + 和历/佛历 + 首批 4 源换列表页

#### H22 · 「30 活源 28 零产出」—— 入口是门户首页, 且列表页日期在锚文本外读不到
- 位置: `scripts/fetch_pages.py`(extract_links/parse_date)、新增 `scripts/entry_audit.py`、
  `config/sources.yaml`(4 源 url + 8 源 alt_urls)
- 现象(生产实测 + 用户逐站人工核查「用首页应付」): 2026-10-31 存活 30 源里 28 个零候选 ——
  search-log 三元组实锤: br-mapa 链接 984/带窗内日期 0、jp-maff 312/0、cl-sag 163/0、
  uk-defra 162/0; 仅 2 源产出 3 条且全为非政策内容(会议报道/贷款解析/宠物科普) → 0 入库,
  日报「新增 0 条」照常推送, 终检**事后**才判失败撤锁(时序缺陷, 见遗留)。
- 根因两层: ①入口自建库起就是站点首页, 不是新闻/公报列表页; ②列表页日期在锚文本之外
  (jp-maff `标题</a>（令和8年10月30日）` 纯文本尾随型、gov.br 同级 `<span>30/10/2026</span>` 型),
  且 `parse_date` 不认识和历(令和/平成/昭和)与泰国佛历(25xx) → 「几百条文章链接 0 条进窗」。
- 修法(三件套):
  ①**入口验收闸门** `scripts/entry_audit.py`: 与管线同款 extract_links→pick_candidates→文章页
    验日期, 判级 A(窗内候选≥1, 准入)/B(有文章型链接但窗内 0 日期)/C(首页壳/JS 站, 禁入)/X(死口);
    以后改 sources.yaml 的 url/alt_urls **前必跑**, 从制度上杜绝「拿首页应付」;
  ②`extract_links` 零宽前瞻捕获 `</a>` 后 120 字符行内上下文(在 `<a`/`</li>`/`</tr>` 边界截断,
    不吞下一条、不跨条目归日期); `parse_date` 补和历(令和=2018+N/平成=1988+N/昭和=1925+N, 元年=1)
    与佛历(BE−543);
  ③**首批 4 源换新闻列表页**(全部 A 级实测): jp-maff→`/j/press/index.html`、uk-daera→`/news`、
    cl-sag→`/noticias`、uy-mgap→gub.uy `comunicacion/noticias`。
- 验证(VPS 生产网段实测): 二轮审计 16 站 **A=4**(jp-maff 验出窗内日期, 和历修复当场生效)/B=9/X=3;
  回归: `test_smoke.py` 284 例全绿 / `test_fetchlib.py` 42 例全绿。
- 遗留(三轮, 未做):
  - B 级 9 站(br-mapa/ua-dpss/usda-aphis/pl-wetgiw/mn-vet/no-mattilsynet/ca-cfia/th-doa/ippc):
    日期在锚文本**前方**布局或卡片式前端, 逐站定捕获策略或改 RSS;
  - X 级 3 站(tr-tarimorman/uk-defra/za-dalrrd): 列表页路径需重查(gov.uk /news 竟 404, 结构变过);
  - JS 壳 4 站(kr-mafra/mx-senasica/nz-beehive/th-dld): 找 RSS 作入口;
  - **ePing API 挂接已落地**(2026-10-31 当日完成): `scripts/fetch_eping.py`
    (WTO 官方 API api.wto.org/eping, 拉取+成员别名匹配+动作预筛+collect 存档,
    `--selftest` 11 项离线自检)+ run_scan.sh fail-open 挂接 + parse_eping 认
    API 字段(notifiedDocumentLink/spsKeywords)。**等 EPING_API_KEY 配进
    ~/.hermes/.env 后生效**(用户注册中); 中国成员码按红线刻意排除;
  - **终检时序缺陷**: 「存档>0 但 0 入库」的失败判定发生在推送之后(2026-10-31 实测: 钉钉先收到
    「新增 0 条」才判失败撤锁)——应前移到推送前, 并区分「拒收=安静日照推」与「抽取故障=中止不推」。

### 2026-10-29 深夜 · M19 根治的三处补漏(source_url 索引 / 存量回填 / 列载荷一致)

#### ① `source_url` 加了列却没回填 —— 238 条存量记录在查重时形同隐身
- 位置: `scripts/normalize.py::open_db` / `::find_duplicate` / `FIND_DUP_SQL`。
- 病根: M19 根治给 `events` 表加了 `source_url` 冗余列 + `idx_events_source_url` 索引,
  但**加列 ≠ 生效**。①`open_db()` 没有回填 —— 加列之前入库的存量记录这一列仍是 NULL,
  生产实测 257 条里只有 19 条有值(归并脚本写的), 其余 238 条永远查不到重, 跨轮次去重
  对存量记录完全失效。②`find_duplicate()` 压根没用这个索引列, 还在
  `json_extract(payload, '$.source.url')` 全表解 JSON —— 加列的目的整个落空。
- 做法: ①`open_db()` 里加**幂等回填**(只补 NULL 行, 回填完成后每次 open 空转),
  放在建索引之前(一次建好, 免得回填完再重建一遍索引); 回填用**纯 Python** 不用
  `json_extract` —— `open_db()` 是所有脚本(含只读的日报/面板)的必经之路, 不能让它
  因缺 SQLite json1 扩展而整体报错; ②`find_duplicate()` 改为只按 `source_url` 取候选
  (命中索引), 剩下三要素(生效日/领域/动作)在 **Python 侧**比对 `dedup_key`。
- 为什么三要素放 Python 侧而不是塞进 SQL: payload 里的日期可能是 ISO 带时间
  (`2026-10-29T00:00:00`), 与 `events.event_date` 列的写法对不上, 用列比会漏判重复。
  顺带修掉一个边角: 生效日带 ISO 时间(`2026-10-15T00:00:00`)与纯日期(`2026-10-15`)
  本属同一天, 旧实现拿 `event_date` 列比字符串判不出重复。
- 生产实测(2026-10-29 23:40): 回填后 `source_url` NULL 归零(238 → 0), 257 条记录的
  语义键四要素**全部齐全**(可查重 257/257), 台账内同键重复 0 组; 端到端探针
  (措辞改写 + 换 event_id)走真实 `normalize.py` 入库路径 → 命中 `[去重]`, 记录数
  257 → 257, 探针 id 未单独成行。

#### ② 5 条记录「列=verified / 载荷=unverified」—— 2026-10-15 临时脚本只改列没同步载荷
- 位置: 生产库 `database/epidemic.db`(数据问题, 非代码问题)。
- 现象: `verification_status` **列**说 `verified`、`payload` 说 `unverified`, 共 5 条。
  列是下游筛选依据(`risk.py` 用 `verification_status = 'verified'` 查**列**),
  载荷是展示依据(`report.py`/面板读**载荷**) → 同一批记录在系统里"当已核验"、
  在日报里"写待核实", 自相矛盾。
- 归因: 2026-10-15 07:44:35-48 生产机上跑过一次**临时脚本**(不在本仓库), 只更新了列,
  没同步 payload; 载荷里的 `unverified` 是更早的残留(07:44:22 的研判写回快照里
  也是 `unverified`), 后来被一次重抽取冲成了默认值。列上的 `verified` 是**更新的、
  有意的**人工核验动作 —— 这 5 条来源全是官方域(`wto.org` / `agriculture.gov.au`,
  tier=1), 符合 AGENTS.md「verified 只认官方域」的硬要求。
- 处理: 方向取**载荷 ← 列**(把两边拉回一致, 不新增任何核验主张; 反向修会把已核验
  结论抹掉, 那是不可逆的人工投入损失)。先备份 `epidemic.db.bak-consistency-20261029-224137`,
  同步 5 条载荷 + 刷新对应 JSON 快照; 复核**剩余不一致 0 条**。
- 遗留纪律: 今后任何绕过 `upsert()` 直接改库的脚本, 必须同时更新 payload 与列 ——
  `upsert()` 用同一个 dict 写两处, 两处本该同源; 列与载荷分叉只可能来自仓库外的直写。

#### ③ `merge_duplicates.py` 缺 `--dry-run` —— 文档写了参数、实现没有
- 位置: `scripts/merge_duplicates.py::main`。
- AGENTS.md「常用命令」里写着 `--dry-run`, 实现却没有, 照文档敲会报 unrecognized
  arguments。补上(显式声明只预览)并与 `--apply` 互斥(两个都给则报错退出 2)。
- 测试: `scripts/test_smoke.py` 275 例全绿(270 → 275, 新增 5 例: 存量行回填 /
  存量行回填后能被查重命中 / 查重查询命中 `idx_events_source_url` / ISO 日期不再漏判 /
  冗余列与载荷一致); `scripts/test_fetchlib.py` 32 例全绿。新用例做过**反向验证**:
  回退 `normalize.py` 后 3 例变红(1 例因 `FIND_DUP_SQL` 缺失报错), 确认能抓住回归。

### 2026-10-29 深夜 · M19 根治的两处缺陷修正（归并方向写反 / 语义键分不开同页多条措施）

#### 背景：283→257 那次归并的复核结论是错的
- 当时汇报「带齐四要素可并 26 条、**丢真政策 0 条**」——**这个结论是错的**。当时只核了
  「语义键集合守恒（257 组前后一致、无丢失）」，**没有逐组人工判读**。深夜逐组读完 19 个
  同键组后发现：**3 组是误并**，而且因为归并方向写反，这 3 条真政策的内容在台账里被
  **覆盖掉了**（不只是多了重复条目）。
- 三个误并组（同一页面承载多条措施）：
  ① 乌拉圭 ePing `G/SPS/N/URY/106-Add.2` 一页两条 —— 禁阿根廷禽类(HPAI) vs 禁西班牙猪(ASF)；
  ② gov.uk "topical issues" 滚动页 —— 禁纳米比亚鲜牛肉(FMD) vs 禁以色列牛胚胎(LSD)；
  ③ 同一滚动页 —— 阿根廷禽类解限(HPAI) vs 南非马匹(AHS)。
- 另：归并方向写反导致**主记录内容被落选记录冲掉**，生产实测 123 处内容被改差。例如一条
  已核验的 SENASA 公告（商品 cattle/buffalo/horse、中影响 3.4 分）被降级成
  `Argentina.gob.ar` + `products='bovino'` + 低影响 1.95 分。

#### 修复一：归并方向 → 「更丰富者胜」
- 位置：`scripts/normalize.py::merge_duplicate`。
- 旧实现：`merged[k] = v` —— 落选记录的每个非空字段直接覆盖主记录。新实现：
  标量字段取**信息量更大**的一侧（等量取先到者）／数组字段（`products`、`target_countries`）
  取**并集**／`source` 按键合并（冲突键取信息量更大的一侧）／**研判四维整块取用不混搭**
  （四维齐全时 score/level/focus 由代码推导，混搭会产出互相矛盾的结论）／核验状态取
  **更强**的一侧（已核验 > 单源 > 误报标记 > 未核验）。

#### 修复二：新增主体冲突闸门
- 位置：`scripts/normalize.py::subject_conflict`、`scripts/merge_duplicates.py::split_conflicts`。
- 语义键分不开**同一页面承载的多条措施**（ePing 一份通报含两条 / gov.uk 滚动页多条且
  同日同域同动作）。以**病害名不相交**判为不同措施、不合并。
- 规则选型：只用病害名，**不用目标国** —— 目标国中英写法不一致（蒙古/mongolia、
  巴西/brazil）会误伤真重复，且部分记录把「目的市场清单」填在目标国里，语义本身不稳。
  比较时剔除泛词（`disease`/`virus`/`syndrome` 等），否则 `foot-and-mouth disease` 与
  `lumpy skin disease` 会因都含 `disease` 被当成同一病害。
- 验证：生产 19 个同键组逐条人工判读，规则 **19/19 全对**（16 组真重复全判对，
  3 组误并全抓到）。

#### 处置：存量回退到归并前 283 条（用户决定：存量先不归并）
- 回退动作：从 `database/epidemic.db.bak-mergedup-20261029-140529` 覆盖回现库 →
  **283 条**；重跑 `open_db()` 的 source_url 回填（备份里该列 283 条全为 NULL，回填后 0）；
  重建被归并脚本删掉的 31 份 JSON 快照（覆盖 283/283）；修 5 条「列=verified / 载荷=unverified」
  历史分叉。复核：**283 条 / 当日新增 3 条 / source_url NULL 0 / 列载荷不一致 0 / 快照 283/283**。
- **遗留（按用户决定保留未归并）**：台账里仍有 **16 组 / 23 条**同政策重复。随时可归并：
  `python3 scripts/merge_duplicates.py --db database/epidemic.db`（先预览）→ `--apply`
  （自动备份）。新逻辑预览实测：命中 16 组、可合并 23 条，3 个误并组已正确排除。
- 报告同步：2026-10-29 日报四份产物按 283 条台账重新生成（新增 3 条 / 中影响 3 条），
  已用 `--review-channel weixin --force` 重发到**微信**供审阅；钉钉等用户在微信确认后
  用 `--review-approved --force` 补发（**必须带 `--force`**，否则被 `.pushed/` 静默跳过）。
- 测试：`scripts/test_smoke.py` 280 例全绿（新增 5 例：病害冲突不判重 / 同病害仍判重 /
  泛词剔除 / 归并不降级主记录 / 已核验侧四维整块保留）；`scripts/test_fetchlib.py` 32 例全绿。

### 2026-10-29 · 取数内核换成 urlwatch 移植版: 条件请求 + 关注面变更判定

#### P1 · 取数层换成 urlwatch 引擎内核, 旧取数器降为对照开关
- 位置: 新增 `scripts/fetchlib/`(内核八模块)与 `scripts/policy_fetch.py`(领域层);
  `scripts/probe_channels.py` 抽出 `http_get_full`(字节模式 + 条件请求头 + 响应头捕获);
  `scripts/run_scan.sh` 取数段加内核开关与产物终检。
- 起因: 旧取数器(`fetch_pages.py`)每轮**全量重下** 47 个源的入口页与候选文章页,
  没有任何条件请求与快照比对; 未变的页面照下照存, 靠"发布日期在 7 天窗口内"这一个
  粗筛 + LLM 抽取后的 event_id 合并去重。代价是带宽与 token。
- 做法: 移植 urlwatch 2.29 的引擎骨架(`TrackSubClasses` 插件元类 / `JobBase` 作业模型 /
  `FilterBase` 过滤器链 / `CacheStorage` 存储抽象 / `JobState` 状态机 / 四态变更判定),
  三处第三方依赖换 stdlib 等价实现(`requests`→curl 四层降级传输 / `lxml`+`cssselect`
  →放弃 css/xpath 过滤器、关注面压缩改用 stdlib `html.parser` / `minidb`→`sqlite3`),
  裁掉 `ShellJob`/`shellpipe`/`diff_tool` 三处任意命令执行面。
- 收益: ①条件请求(ETag / If-Modified-Since / 304)—— 上一轮抓过且未改的 URL 不再下载;
  ②关注面指纹(`html2text → strip → sha1sum`)—— 导航栏/日期戳/页脚变化不算"变了",
  未变页面不进 LLM 抽取(直击 10-24 token 爆量与 10-28 大 head 页面全军覆没);
  ③per-source 状态汇总(`fetch-status.json`)—— 存活源 0 时判**基础设施故障**并中止本轮,
  与"安静日"可区分(H20 闭合); ④unified diff 降级为送 LLM 的**有界证据**(变化行)。
- 不变: 落盘契约(`*.meta.json` 成对落盘)与配额口径(`collect.count_archives()`)完全不变,
  下游 `extract_records.py` / `normalize.py` / `risk.py` / `report.py` / `push_report.py`
  **一行不改**; 链接启发式与多语种日期解析直接复用 `fetch_pages.py` 的函数, 不另起一套。
- 回退: `POLICY_FETCH_ENGINE=legacy` 一键切回旧取数器(取基线/排障), 逐日对照无差异后删旧分支。
- 测试: 新增 `scripts/test_fetchlib.py`(32 例, 离线不联网)覆盖 A1-A10 验收用例与
  10.3 对照验收; `scripts/test_smoke.py` 263 例全绿。

### 2026-10-30 · 取数内核复审: 快照事务与指纹防截断(候选永久丢 / 变更静默漏检)

内核移植(3dbc37d)次日的代码复审发现两处命中「漏检政策」核心风险面的缺陷, 当日修复。

#### R1 · 判定即落库 → 瞬时失败后候选被「未变」永久跳过(结构丢候选)
- 位置: `scripts/fetchlib/runner.py::judge_url` + `scripts/policy_fetch.py::process_source`。
- 起因: 入口页判为 new/changed 时**立即**把新快照(指纹+etag)写进 fetch.db, 而链接抽取
  与候选存档在其后。若候选处理半途失败(存档 60s 超时 / collect.py 崩溃 / 进程被杀),
  下一轮入口页 304/未变 → 整源跳过 —— 这批候选**直到列表页再变都不会被补抓**。
  旧取数器每轮全量重取、天然重试, 这是内核化引入的最大行为回退, 且当时仅有
  `--no-conditional` 人工逃生。轮内已判定并落库的文章页快照同样把重驱堵死:
  下轮整源重判时, 这些文章页已判「未变」→ 跳过 → 一样丢。
- 做法: **整源快照事务** —— `judge_url` 新增 `defer_save`(new/changed 的快照挂
  `_PendingSave` 句柄不落库), `process_source` 把本源全部判定(入口页+文章页)攒着,
  候选处理全程跑完才逐个提交; 半途异常则一个都不提交。下一轮按**旧**凭据发条件请求
  → 服务器拿旧 etag 对不上新内容 → 回 200 全文 → 重新判「已变更」→ 候选自动重驱
  (已存档的由 collect 按日去重, 不会重复)。关键点: **新 etag 不提交就不落库** ——
  落了库下轮就是 304, 重驱通道即被堵死。触顶停止(`[拒绝]`)是全局预算条件不是本源
  失败, 照常提交。unchanged/304/error 路径不受影响, 照旧立即落库。
- ~~残余(有意接受): 存档环节 `rc≠0` 但源处理正常完成时, 该文章快照仍会提交 ——
  collect 拒收多为确定性原因(重复/格式), 重试无益~~ —— **这条是错的, 已改掉
  (2026-10-30 复审)**: `rc≠0` 有两种形态, 只有一种是确定性的:
  - ①输出含 `[拒绝]` = 当日存档触顶(全局预算条件, 不是本源失败)→ 照常提交快照;
  - ②**其余 `rc≠0` = collect.py 自己崩了**(未捕获异常 → 退出码 1; collect.py 的
    带内非零退出只有触顶与参数冲突, 后者本调用方不会触发)→ **瞬时**失败。原实现
    把它 `continue` 掉、源处理照常「正常完成」→ 入口页新快照照样提交 → 下一轮
    304/未变 → 整源跳过 → **候选永久丢**(与本节要修的病根是同一个)。原文档写的
    「collect 拒收多为确定性原因(重复/格式)」与 collect.py 实际行为对不上。
  - 现在 ② 走: **本源事务作废**(一个快照都不提交, 含入口页)+ **本源记失败**
    (进 `fetch-status.json` 的 `sources_dead`, 不再伪装成 unchanged/安静日)→
    下一轮入口页按旧凭据拿回 200 全文, 整源重驱, 候选自动补上。
  - 代价(已知): 事务作废后, 下一轮重驱时本轮**已存成**的候选会再存一份(collect.py
    不按 URL 去重, 只按当日条数配额; 抽取段按 URL 去重, 不会重复烧 LLM 调用)。
- 回归: `test_fetchlib.py` 新增 6 例 —— runner 层 3 例(延迟期不落库+提交幂等 / 失败轮
  不提交下轮重判 changed+提交后 unchanged / **新 etag 未提交不落库**——下轮旧凭据
  才能换回 200 全文, 这是重驱通道的安全关键路径) + unchanged 路径不受延迟开关影响
  1 例 + 进程级 2 例(存档抛异常 → 下轮候选补齐 / **collect 子进程 rc≠0 → 事务作废
  → 下轮候选补齐**, 后者即上面补漏的那条)。

#### R2 · 未闭合噪声标签吞指纹 → 其后变更静默漏检
- 位置: `scripts/fetchlib/filters.py::_TextExtractor` / `html_to_text`。
- 起因: stdlib html.parser 不做隐式闭标签, `noise_depth` 是纯计数器 —— 页面里
  `<form>`/`<svg>`/`<nav>` 等噪声标签没写闭合(政府站并不罕见)时永不清零, 其后**所有**
  正文都被当噪声丢弃 → 指纹坍缩成前缀, 之后的任何变更都比对不出来。正则兜底只在
  解析器抛异常时触发, 这种语义性截断不抛异常, 兜不住。
- 做法: `_TextExtractor` 改用**开-闭配对的噪声栈**(按标签名弹出, 容忍交错嵌套、忽略
  多余闭合); 解析完若栈非空, 把未闭合的**那几类**标签降级成普通标签重抽一遍 —— 它们的
  内容进正文, 其余噪声(nav/script/…)照旧剔除。方向是「宁可指纹多收正文, 不许吞正文」:
  降级只让受影响页面的指纹更敏感(多跑抽取)而非更迟钝, 且同一页面降级结果确定, 指纹仍
  稳定可比。**`<script>`/`<style>` 未终结是例外**: html.parser 对未终结 CDATA 会把其后
  内容整个静默缓冲、永不交付(`goahead` 在 cdata 模式下找不到闭合就 break), 降级重抽
  也救不回来 —— 检测 `rawdata` 残留, 直接走正则兜底(JS 文本会进指纹, 但页面本就烂了,
  漏检比脏一点严重)。
- 回归: `test_fetchlib.py` 新增 4 例 —— 未闭合 form 后正文保留且 nav/footer 照旧剔除 /
  未闭合 svg 之后的正文变化能改变指纹 / 未闭合 script 后内容经正则兜底保留 /
  多余闭合标签不得把已闭合容器重新打开。

### 2026-10-29 · 审查发现的两处缺陷修复(P0 取数闸门 / P1 存档并发串扰)

#### P0 · 取数段崩了却照样推送「今日无新增」—— H20 未真正闭合
- 位置: `scripts/run_scan.sh` 取数段闸门 + 中止点; `scripts/policy_fetch.py` 退出码语义。
- 起因: 闸门只认「`fetch-status.json` 这个文件存不存在」, 不认「取数段本身成没成功」。
  取数器崩在写状态文件之前(未捕获的 `sqlite3.OperationalError`、`scan_targets._pick`
  抛错、`main()` 已捕获的 `ValueError`→rc=2)时没有状态文件可读 → 闸门放行 →
  空输入短接判定「0 存档且无候选」→ 出一份 0 条日报 → 按范围锁推送出去 → 退出码 0。
  真实原因是「取数失败」, 推送出去的却是「今日没有新政策」—— 正是 H20 描述的事故形态。
  同一轮里 636 行已判定「rc≠0 且 0 存档 → 下一轮可重取」(即脚本认定这是失败),
  673 行却把同一状态当安静日出报推送, 两种定性互相打架。
- 做法: 闸门改看**本轮取数段的成败** —— 取数段非零退出即置 `FETCH_FAILED=1`;
  中止点同时判「存活源 0(`FETCH_INFRA`)」与「取数失败且 0 存档(`FETCH_FAILED` + `RAW_N_NOW==0`)」,
  一律中止本轮、撤销全量声明、退出码 1。取数失败但**已经存到东西**的不在此列:
  有存档就继续加工(保留断点), 与写 `.fetch-done` 的既有语义一致。
- 附带(同日 P2): 取数段开始前 `rm -f "$FETCH_DIR/fetch-status.json"` —— 陈旧文件不再参与
  判断。否则两种误判都会发生: ①legacy 回退取基线时读到上一轮的「全挂」结论 → 本轮被误伤
  中止(文档承诺的回退退路被自己的闸门堵死); ②本轮取数崩了(没写文件)时沿用上一轮结论 → 闸门放行。
- 回归: `test_smoke.py` 新增 2 例静态断言(闸门必须排在「0 存档 → 出报 + 推送」之前;
  清理必须排在调用取数器之前)。

#### P1 · 存档临时文件按标题命名且写入在锁外 → 正文与 source.url 错配(破溯源硬要求)
- 位置: `scripts/policy_fetch.py::archive_body`。
- 起因: 临时文件名只由**标题**推导, 而标题来自链接锚文本 —— `fetch_pages` 对无锚文本的链接
  统一填「(无标题)」, 于是不同源的空锚链接拿到同一个文件名; 写入又发生在 `archive_lock`
  **之外**, 于是一个线程的重写会截断另一个线程正在被 collect.py 读取的正文 → 存下来的是
  「url 指向 A 页、正文却是 B 页」的错配, 下游 `source.quote` 摘到非所引页面的原文,
  直接违反「`source.url` + `source.quote` 必须出自同一原文」的硬要求。
  旧取数器是单线程循环, 没有这个窗口 —— 这是并行化引入的新风险。
- 做法: 临时文件名改为「slug + url 的 sha1 前 10 位 + 唯一后缀」, 每次调用各写各的文件,
  天然不串; 锁仍只负责序列化 collect.py 调用(序号与配额是「先数后写」)。
- 回归: `test_fetchlib.py` 新增 1 例并发用例(两个不同 url、同一个标题「(无标题)」并发存档),
  断言每份存档的正文与自己的 url 对应、且两者用不同临时文件。
  已实测: 临时回退修复后该用例**如实变红**(url_b 的存档拿到了 url_a 的正文), 修复后转绿。

### 2026-10-27 下午 · 推送卡片内容口径: 标题超链 + 正文改为整个政策的简介

#### P1 · IM 卡片正文是截断的研判理由, 不是政策简介; 且各渠道内容必须一致
- 位置: `scripts/push_report.py`(`brief_text` / 新增 `_summary` / `_entry_block` / `_cut`)
- 用户口径(2026-10-27 原话): "推送内容的检索标题可以超链, 内容是整个政策的简介";
  "推微信侧的测试内容, 需要和正式推送钉钉的要一致, 不然就不是测试了"。
- 现象: ①"重点关注"条目的正文是 `impact_rationale` **截断到 60 字**的研判语, 读起来
  是半截话, 看不到政策本身; ②"其他新增"条目**没有正文**(只有标题 + 标签); ③标题虽已是
  `[标题](URL)` 形式, 但微信纯文本投递下链接原样显示, 且各渠道渲染不统一, 微信侧与
  钉钉侧内容对不上; ④`_cut` 按渠道字节上限截断时**静默砍尾巴**, 用户收到半截日报却
  以为看全了(与"Word 附件缺失如实标注"同一类问题)。
- 改法: ①正文改用抽取阶段写的 `summary_cn` **全文**(缺失退 `summary_en`, 再缺则不写
  正文行 —— 不拿标题冒充简介, 也不编造); 研判理由不再顶替正文, 仍留在完整
  Markdown/Word 报告里; ②标题保留 `[标题](原文URL)` 超链, 无 URL 时不写空链接 `]()`;
  ③**所有渠道同一份文本** —— 微信侧审阅推送的就是钉钉那份正式内容, 不做渠道特供
  渲染(用户: "推微信侧的测试内容需要和正式推送钉钉的要一致, 不然就不是测试了");
  ④条目之间留空行 —— 微信单条上限 2000 字且按 markdown 块打包, 整段超限会被**静默
  截断**(`gateway/platforms/helpers.py` 的 `greedy_pack_blocks` overflow 分支 →
  `truncate_message`), 留空行后每个条目自成一个块, 超限时按条目边界切成多条;
  ⑤`_cut` 截断时追加"已截断"提示, 不静默丢内容。
- 验证: 本地自测 **230 项全绿**(基线 222 + 新增 8: 标题超链 / 简介全文不截断 /
  研判理由不再顶替 / 条目空行 / 缺 URL 不写空链接 / 简介回退链 / 各渠道同源 /
  截断显式标注); 生产实推微信(阶段 1 审阅渠道)成功, 卡片 2678 字 → 微信按条目边界
  切成 2 条(1906 + 770), **无条目被截断**, 各渠道文本逐字一致。
- 遗留: 企业微信渠道 3800 字节上限 → 见 M18。

### 2026-10-27 · 存档日上限口径错配: 标称 ≤12 条/日, 实际只存得下 6 条

#### H19 · collect.py 按目录文件总数判上限 —— 每条存档占两个文件, 交付文件还挤占配额
- 位置: `scripts/collect.py`(上限判定)、`scripts/fetch_pages.py`(already 计数与透传)
- 实证(隔离实测, 临时目录, 上限 12): 修复前第 6 次成功(目录 12 个文件 / **6 条存档**),
  第 7 次被拒 —— 因为 `collect.py` 用 `len(os.listdir(out_dir))` 数**目录文件总数**,
  而每条存档产出**两个**文件(正文 + `.meta.json`), 取数段还会写 `candidates.jsonl` /
  `search-log.md` / `extracted-policy.jsonl` / `.fetch-done` 等交付文件。
  而 `fetch_pages` 的 `already` 与 `run_scan.sh` 的 `RAW_N` 终检都按 `*.meta.json`
  计**存档条数** —— 两套口径不一致, 系统各处以为能存 12 条, 真实每日只有 6 条,
  47 个源的每日覆盖被悄悄压掉一半。
- 修法(当日闭环): ①`collect.count_archives()` 统一口径(数 `*.meta.json`, 交付文件不占配额),
  两处上限判定(抓取前/抓取后)都改用它; ②`fetch_pages` 复用同一函数算 `already`,
  透传参数改名 `--max-archives-per-day`(旧名 `--max-files-per-day` 保留为别名;
  两个都给且不一致 → 报错退出, fail-closed); ③`run_scan.sh` 的 `RAW_N` 口径本已正确, 无需改动。
- 验证: 隔离实测(预置 4 个交付文件 + 逐次存档)第 12 次成功、第 13 次被拒;
  自测 222 项全绿(含新增 3 项: 条数口径触顶 / 交付文件不占配额 / 参数别名与冲突拒绝)。
- 遗留: 无。**后续新增交付文件不再影响配额** —— 口径已收口到单一函数。

### 2026-10-25 傍晚 · 20/47 死源分诊与修复(5 源复活)

#### H18 · 47 源中 20 个预探死亡, 覆盖缺口致"巴西居多"观感
- 位置: `scripts/probe_channels.py`(http_get 降级链)、`scripts/fetch_pages.py`(curl 委托)、
  `config/sources.yaml`(ru-fsvps 入口)
- 实证(2026-10-25 双 UA 分诊 + 逐源 curl 错误码): 20 死源三种死因 ——
  A 类参数可救: ca-cfia/th-doa/no-mattilsynet(SSL 证书链不完整, curl 退出 60,
  且 6s 超时先于证书错误出现)、au-agriculture(HTTP/2 流错误 err 92)、
  co-minagricultura(504 慢站); B 类配置: usda-aphis(WAF 拦爬虫 UA,
  默认 UA 反而 200)、ru-fsvps(入口路径 404, 站点根 200);
  C 类真封锁: 403 反爬(cn-sps-aggregator/in-ppqs/id-dvs)与连接超时
  (朝/老/缅/越/南非/印度 dahd/德 FLI 等), curl 无解。
- 修法(220a77b + 6f1cf68 + 5ffc018 三连, 第三笔抓到真凶):
  ①`http_get` 四层降级: --http1.1 常驻 / SSL 错误或超时 → -k + 超时三倍重试 /
  403 → 去 UA 重试 / 5xx → 加长重试, 触发留 note; ②真凶: TLS 失败时 `-w` 仍输出
  000(stdout 非空), 按"stdout 空"判连接层失败永远不触发重试 —— 改 rc!=0 即判;
  ③fetch_pages.curl 委托 http_get(探活与取数同口径, 消灭两份 curl 拼装);
  ④ru-fsvps 入口改站点根(normalize 的 fsvps host 防护是 host+路径联合判断,
  /news/ 深文章放行, 可端到端入库)。
- 验证: 220 测试全绿(降级链逐层桩验证, 桩曾两次与真实 curl 行为不符被
  生产实测抓回); 生产探活 20 → 16 dead, 复活 ca-cfia/th-doa/no-mattilsynet/
  usda-aphis(输出带 no-ua-retry)/ru-fsvps 五源; usda-aphis 当轮即产出第一条
  一手存档(德州新世界螺旋蝇通报)。
- 遗留: C 类 16 源(真封锁/超时)curl 无解, 由 ePing 接入兜底(parse_eping.py
  已存在, 待挂入确定性管线) —— 下一杠杆; az-afsa/rs-minpolj 属间歇抖动,
  每日预探自然覆盖。

### 2026-10-25 午后 · 轮转档 23 个政策源无任何调度日(每日全扫决策)

#### H17 · weekly_shards 配置断裂: border_neighbours/export_partners 两档永远扫不到
- 位置: `scripts/scan_targets.py`(ALWAYS_TIERS/shard 过滤)、`config/sources.yaml`(weekly_shards)
- 实证(本地逐日渲染 10-20~10-26): policy 源 47 个, 一周不重复并集仅 24 个 —— 
  23 个源(俄罗斯×2/越南/哈萨克/蒙古/日本/韩国/朝鲜/老挝/缅甸/土耳其/波兰/塞尔维亚/
  乌克兰/罗马尼亚/挪威/阿塞拜疆 + 澳/新西兰/乌拉圭/沙特/墨西哥/英国)没有任何调度日。
  根因链: 10-14 `029941f`+`2beb2e5` 建立五档轮转 + 条目级 shard(commit 明言
  "逐日 31-33 源, 7 天全覆盖零孤儿"); 10-24 `92dbe1e` 新建 scan_targets.py 时
  ALWAYS_TIERS 只列 3 个必扫档, 而 weekly_shards 周一~五/周日 scan 全空 ——
  两个轮转档没有任何一天被调度, 条目 shard 永远轮不到检查, 与 AGENTS.md
  "7 天全覆盖"的文档合同直接冲突。失明恰含 10-14 特意标注"高疫区邻国显式
  每日扫"的俄/越/哈/蒙。失明窗口: 10-24 确定性管线上线起 2 天(此前 Agent
  时代自行读 sources.yaml, 配置上覆盖)。
- 修法(当日闭环, 依用户决策"每日全扫"): P4 确定性取数(curl, 零 LLM)后源数
  不再消耗 token —— 抽取成本只跟存档数走(每日 ≤12 硬上限), 周轮转失去存在
  前提。①ALWAYS_TIERS 扩为六档全列; ②shard 过滤删除(字段保留解析兼容旧
  YAML); ③weekly_shards scan 全部清空(段保留兼容解析器); ④_pick 按源 id
  去重(同源跨档/跨国重复挂载只扫一次); ⑤tier_today 去重防周六重复档。
- 验证: 自测 218 全绿, 含新不变量(任意两天清单完全一致/六档全在/轮转档源
  ru-fsvps·uk-defra·jp-maff 等在场/同源不重复/7 天并集=每日清单);
  渲染 47 源对 → 8 块(6×7+5)。
- 取舍登记: 47 源并行 curl(8 并发, 单页 15s)预计 2-6 分钟, 在 10 分钟约束内;
  当日 12 存档上限下高优先档先扫先占坑(picked 固定优先级序), 触顶时低优先
  档候选次日还有机会。若常态化触顶, 再议调上限或按档配额。

### 2026-10-25 晨 · 新链路 cron 首跑失败(囤积不落盘 + 加工段抢跑)

#### H16 · 249.6 万折合换 0 入库: 取数 Agent 囤积候选不落盘, 加工 Agent 空输入下自发联网重做取数
- 位置: `scripts/run_scan.sh`(分块循环/空输入短接/prompt 纪律)、`scripts/scan_targets.py`
  (GROUP_CHUNK 分块)、`scripts/probe_channels.py`(--group 放开)
- 实证(scan.log + state.db, 北京时间):
  - 07:30:12 组1(必扫 21 源对, 上限 1200s)启动; 取数会话 239f3a86 **api 50/50 打满**,
    84 次 terminal/131KB、web_search 2 次, 最终产出是**纯文本候选清单**(13 条带 URL 日期
    + 9 个死通道 + 「收尾建议(未执行)」)——0 存档、0 个交付文件(search-log/candidates/
    extracted 全没写), 07:40:33 rc=2 结束。病根: 「每找到一条立刻三步」纪律未约束住模型,
    Agent 选择先全部浏览、收尾统一存档, 轮次耗尽在收尾之前; 且 21 源对 × ~4-5 轮/源
    本身就装不进 50 轮(10-24 晚 --only-group 2 实测 21 轮/4 源对)。
  - 07:40:35 加工会话 e549106a 启动: 输入清单全空, prompt 指令「直接跳到第 4 步出报」被
    无视, Agent **自发联网重做取数**(违反「不联网检索」红线), 07:56-07:58 落了 6 份真实
    存档(泰国 DLD 第 247 号令/WTO 秘鲁/哥伦比亚/乌克兰通报/巴西 MAPA ×2), 自己也
    **50/50 打满**(568k 输入/401k 输出/9.7M cache 读 ≈194 万折合), 入库/出报没跑到;
    08:10 CLI 超时被杀后孤儿 turn 继续跑到 08:29(网关 restart deferred 等活跃 turn)。
  - 终检正确判失败(缺日报/推送/入库 0), 广播锁当场撤销; 全天折合 249.6 万、无 429、
    无 90 轮狂奔、单条工具输出受控(execute_code 均 2.7KB)——token 护栏全部生效,
    输的是**功能**, 不是消耗。
- 修法(6345ac5):
  · **分块化(治囤积+不收敛)**: 当日全部源对按 `GROUP_CHUNK=6` 切成 K 块(周日 21 对 →
    6/6/6/3 四块), run_scan.sh 逐块发起(变长 `n1=.. nK=..` 解析/超时按源对加权/块间预算
    复查), 单块打满只废单块; 取数纪律加**进度自检**「扫到第 3 个通道时 data/raw 下必须
    已有存档, 否则你在囤积候选」+ 点名 10-25 教训。
  · **空输入短接(治抢跑)**: 0 存档且无候选/抽取记录时加工段**不派 Agent** —— run_scan.sh
    直接 `report.py --excel --docx` 确定性出报、按范围锁确定性推送(broadcast/review 才推)、
    自动补说明性 policy-findings.md; 加工段红线加「严禁联网检索与 collect.py 抓取新原文,
    日报 0 新增是诚实结果」。
  · 附带: 产物计数统一(jsonl 缺失时 wc 不再抛 bash 报错行); --only-group 放开为任意块号。
- 验证: 自测 211 → **212 全绿**(分块不变量: 块号连续/每块 ≤6/各块和=全量/块K=全量第 K 段;
  空输入短接静态断言; 进度自检进 prompt); VPS 干跑: `--groups` 输出 n1=6 n2=6 n3=6 n4=3,
  空输入全流程 hermes 调用恰 4 次(仅取数块, **零加工调用**), 确定性出报 rc=0 产物校验通过。
- 遗留观察: ①6 对/块是否够收敛要看下一个工作日 cron 实测(必要时 GROUP_CHUNK 降到 4-5);
  ②网关 restart 对活跃 turn 的 deferred 等待(本轮 ~20 分钟)仍是已知慢点, 未动。

### 2026-10-24 晚 · 一天 6 会话烧穿 Token Plan(重复取数 + 不收敛 + 输出纪律失守)

#### H15 · 当日 Token Plan 打穿(429): 全部存档 09:39 已落齐, 之后三轮重取零新增
- 位置: `scripts/run_scan.sh`(幂等锁/预算刹车/拆组循环)、新增 `scripts/token_budget.py`
  / `scripts/probe_channels.py` / `scripts/jsonl_append.py` / `scripts/snip.py`、
  `scripts/scan_targets.py`(--group/--groups)、`scripts/push_scope.py`(锁时效 60→75)
- 实证(state.db 会话明细 + scan.log + messages 表 chars 下钻, 均为北京时间):
  | 时间 | 会话 | 发起方 | api 轮 | 输入 | cache 读 | 结果 |
  |---|---|---|---|---|---|---|
  | 07:30 | 8192ea35 | cron(撞 PROMPT_FETCH 空串缺陷跑成单轮) | 70 | 411k | 17.3M | 出报+推送 |
  | 09:27 | 9e2a31ae | 手动 run_scan.sh | **90(打满)** | 374k | 16.4M | **09:39 落齐全部 6 条存档**后超时 |
  | 12:50 | 3d45b052 | 网关侧 ad-hoc(scan.log 无记录, **旧 prompt**) | **90(打满)** | **614k** | **19.4M** | read_file 12 次 125KB(含 58KB sources.yaml); 零新增 |
  | 13:54 | 569361b6 | 网关侧 ad-hoc(新 prompt, **无超时看护裸跑 48 分钟**) | **50(打满)** | 226k | 5.0M | 零新增 |
  | 14:55 | 39303181 | ad-hoc + 委派 | **50(打满)** | 182k | 3.6M | 零新增 |
  | 14:57 | aad0682d | 上轮 delegate_task 派生 | 36 | 234k | 4.4M | 完成推送 |
  当日合计 ≈204 万输入 + 130 万输出 + 6600 万 cache 读 / 386 次 API, 产出 = 6 存档 4 入库
  (存档 mtime 证明全部来自 09:27 那轮); 16:21 起 errors.log 连续 429「Token Plan 用量
  上限」, 连微信对话都调不动。三个病根: ①**重复扫描无闸** —— hermes -z 是开放入口,
  任何会话可拼扫描 prompt 发射, 绕开超时/幂等/日志, 而"今日取数是否已完成"无任何锁;
  ②**取数段不收敛** —— 每轮都撞 max_turns(90/90 ×2、50/50 ×2), 打满即整轮作废重来,
  叠加"每轮全量重发上下文"的计费结构, 单轮成本 ≈ 上下文 × 轮数; ③**输出上限靠
  prompt 约束不住** —— 治理后单次 execute_code 仍 13.4KB(红线 8KB), 25 次累计 115KB。
- 修法(三提交四件套, 依「确定性优先」路线):
  · **e84f277 幂等锁+预算刹车**: `data/raw/<日期>/.fetch-done`(取数交付即写, 后续
    任何取数请求见标记直接跳过进加工, 强制重取显式 `--refetch`; 超时且 0 存档不写、
    允许重取); `token_budget.py` 只读 state.db 统计东八区当日折合消耗
    (input+output+cache_read×0.1), ≥400 万(可覆盖)即 rc3 → run_scan.sh 降级为只加工;
    `--stage fetch` 统一发射口(自带看护, scope 强制 none)。
  · **560ae37 拆组+预探**: 取数按档位拆两组逐个发起(必扫档/轮转档, 超时按源对数
    加权、保底 360s, 单组打满只废单组); `probe_channels.py` 用 curl 8 并发预探当日
    全部源入口, [dead] 清单注入 prompt(Agent 对死通道零工具调用); 分支条件查
    `PROMPT_FETCH_TPL` 的静默退化 bug 由干跑抓到并修; `SCOPE_MAX_AGE_MINUTES`
    60→75 防合法锁被误判过期。
  · **f9ca490 输出硬上限**: `jsonl_append.py`(追加只回执一行)/`snip.py`(摘录硬性
    ≤2KB)把纪律变成脚本保证, prompt 内联抽取键值模板(补上「禁读文件却让按
    policy-extraction.md 抽」的缺口); 部署时 VPS `tool_output.max_bytes`
    50000→12000(全局兜底)。
- 验证: VPS 真机干跑 5 场景全过 —— 预算刹车(真实 state.db 当日 998 万折合 → 拦截
  +search-log 留痕 +fetch-only 判失败 rc1)/取数写标记/幂等跳过(prompt 不再生成)/
  --refetch 重取/分组双轮(组1 21 源对 1008s + 组2 4 源对 360s, 预探实探 25 源,
  ca-cfia 连接失败/usda-aphis 403 与 search-log 历史记录一致); 两组 prompt 零 ASCII
  双引号/反引号/$; jsonl_append/snip 冒烟通过(冒烟抓到 title_cn/source.url 误拒
  bug 一处, 已修)。自测 193 → **208 全绿**(TokenBudgetBrake 6 + FetchGrouping 6 +
  ToolOutputCap 4, 另更新 TokenEconomy 1 条断言随行为)。
- 二级小token实测(21:52, --only-group 2 州级档, 4 源对): 会话 12667b2f
  **api=21 轮 / 折合 26.4 万**(对照出事日同类取数 50-90 轮 / 170-300 万),
  最大单条工具输出 11.3KB ≤ 网关新上限 12KB —— 经济学验收达标; 轮转档当天
  无新政策、0 新增存档属正常。测试同时抓到并当日修复一个真 bug(1053529):
  **调用方传的 STAGE_FETCH_TIMEOUT 会被 ~/.hermes/.env 的值覆盖**(与 10-22
  HERMES_RUN_CMD 同类), 实测 600s 被顶成 1200s 跑满 20 分钟; 阶段超时已进
  「调用方优先于 .env」保护名单, 修复后假 .env 复验通过。另: 当日 18:01 的
  误启 am 扫描(f77ade00, 无参防护修复 4c74fcc 的起因)在 Token Plan 恢复后
  实际计费 **折合 ~167 万**(46 万输入 + 34 万输出 + 875 万 cache 读, 跑满
  50 轮才被网关重启打断) —— 此前「损耗为零」的判断有误, 以 state.db 为准。
- 预期: 重复取数被幂等锁挡死; 单轮不收敛的爆炸半径从整轮缩到单组; 死通道/探测
  从每轮 20-40 次工具调用归零; 输出放大被硬上限压住。次日 cron 实测校准。

### 2026-10-24 下午 · 取数段 token 二次治理(复杂度反噬)

#### H14 · 取数段单轮消耗 65k→200k: 治超时的复杂度本身成了预算杀手
- 位置: `scripts/run_scan.sh`(prompt 重写)、新增 `scripts/scan_targets.py`、
  `scripts/normalize.py`(_load_input)、`scripts/synth_candidates.py`(JSONL 化)
- 实证(state.db 逐日曲线): f7ae1c4 前单轮流程 ~65k/轮; 10-22 拆段+10-23 三连修后
  实测 200-250k/轮(10-24 取数段 60 轮 10.1M 输入, 60 轮里把当日 Token Plan 打掉 75%)。
  同口径工具构成对照(旧 10-13 会话 39 轮 vs 10-24 取数段 60 轮):
  ① 代码/终端调用 21 次(平均 461 字符)→87 次(平均 2.6KB) —— 「边存边写」把每条
  候选从 1 次调用变成 5-9 次(collect+grep+python 读改写+打印验证);
  ② read_file 4 次→11 次, 最大单次 58KB(Agent 临场读 AGENTS.md/SKILL.md —— prompt
  第一步就叫它读 sources.yaml/SKILL.md); ③ web_search 10 次→≈0(三连修的成果,
  方向正确)。结论: **差距不在检索量, 在流程复杂度反噬** —— 为治理预算引入的
  纪律让每条候选成本翻了 3 倍。
- 修法(四件套):
  · **当日清单预渲染注入**: 新增 `scan_targets.py`, 跑批前把当天相关国别/源入口
    (必扫档+周轮转档)确定性渲染成 ~30 行注入 prompt, 取数段**严禁 read_file/cat
    任何仓库文件**; 渲染失败退回旧指令不阻塞。
  · **写盘 JSONL 化**: candidates/extracted-policy 改 .jsonl 逐行追加(open 'a' 写
    一行、**不打印任何内容**、写完不回读不验证) —— 消灭"python 读改写整个 JSON,
    每追加一条读回一次"的上下文放大; normalize._load_input 支持 .jsonl(坏行跳过
    计数); synth_candidates 兼容读旧数组版与 jsonl、输出 jsonl。
  · **prompt 瘦身**: 取数/加工段 prompt 重写, 删理由解释与重复强调, 纪律条目化;
    单次工具输出红线从 30KB 收紧到 8KB。
  · **轮次上限(部署侧)**: Hermes config.yaml 顶层 max_turns 90→50(取数段正常
    30-40 轮, 上限兜底; 不改 repo, VPS 上调整)。
- 验证: 干跑桩掉 HERMES_RUN_CMD 落盘 prompt, 断言清单真实注入(ca-cfia 等源 URL
  直出)/关键指令齐全/无断串; 自测 188 → **193 条全绿**(TokenEconomyTests 5 条)。
- 预期: 取数段单轮回到 ~65-90k, 一轮总输入 10M → 3-4M(待下一轮 cron 实测校准)。

### 2026-10-24 全量体检 (高危四条当日闭环)

#### H1 · EXIT trap 撤锁机制被初始化语句的位置错误整体杀死
- 位置: `scripts/run_scan.sh`(8a3ac17 引入; 修复: 布防初始化移到范围声明 case 之前)
- 现象: `_BROADCAST_ARMED=0` 写在 case 块**之后**无条件执行, 把 broadcast 分支刚设的
  1 立刻清零 —— `trap _revoke_broadcast_lock EXIT` 在**任何**退出路径上都空转,
  "任何非正常退出一律撤销广播锁"的保护(183 行注释自宣)形同虚设。网关预检失败
  exit 1 / SIGTERM / OOM 场景下 broadcast 锁残留盘上 ≤60 分钟, 窗口内
  `push_report.py --broadcast` 被放行 → 群发钉钉(10-20 事故重演路径)。
- 修法: 初始化移到 case 之前(set -u 下 trap 函数需要它已定义); 成功路径 476 行的
  disarm 保留。行为级验证: 新顺序 trap 输出"撤锁生效", 旧顺序输出"空转(锁残留)"。
- 回归: `test_smoke.py::ScanFailureGuardTests::test_run_scan_trap_armed_before_scope_case`
  (静态断言初始化 < case < 置 1 的行序)。

#### H2 · 产物校验把交付文件当"存档"计数 —— 安静的一天必判失败, 满额日误判超限
- 位置: `scripts/run_scan.sh` RAW_N(419-437)
- 现象: 原先"数所有非 meta 文件"把取数段 prompt **强制**创建的交付文件
  (candidates.json / extracted-policy.json / search-log.md, 要求"哪怕 0 条也要建空
  数组")与加工段产物(policy-findings.md)全数进去 —— 安静的一天 RAW_N 也 ≥3,
  「当日有存档却 0 入库」恒触发 → policy 档每天必红, "安静的一天允许成功"分支
  永不可达; 满额日(6 html + 6 meta + 交付文件)还撞 `>12` 误判"穷举下载"。
- 修法: RAW_N 改为只数 `*.meta.json`(collect.py 每条存档恰写一个), 计数即真实存档
  条数, 交付/中间文件天然排除。验证: 2 条存档+6 个交付文件场景, 新计数=2, 旧计数=7。
- 回归: `test_smoke.py::ScanFailureGuardTests::test_run_scan_counts_meta_files_only`。

#### H4 · DEFAULT_SENTINELS 缺 action_type/policy_domain —— 合并更新时兜底值洗掉真实结论
- 位置: `scripts/normalize.py`(修复: 哨兵表补两键)
- 现象: `fill_defaults` 给缺省的 `action_type` 填 `"调整"`、`policy_domain` 填
  `"measures"`, 但合并保护表 DEFAULT_SENTINELS 只有 verification_status/policy_status
  两键 —— 同一显式 event_id(镜像回放/增量更新路径)二轮重抽没识别出动作/领域时,
  兜底值照常进 patch 把库里的 `收紧`/`animal` 洗掉, 直接违反"空值和兜底默认值
  不覆盖已有核验/研判结论"的合同(单测复现)。
- 修法: DEFAULT_SENTINELS 补 `action_type: "调整"`、`policy_domain: "measures"`,
  与 fill_defaults 的兜底保持一致。
- 回归: `test_smoke.py::NormalizeMergeTests::test_fill_default_sentinels_do_not_overwrite_real_conclusions`。

#### H5 · 阶段 2 的"无待审记录即拒绝"可被 REVIEW_CHANNEL/范围锁兜底绕过 —— 未经确认即群发
- 位置: `scripts/push_report.py`(修复: 阶段 2 只认 .review-pending 待审标记)
- 现象: `review_label = pending_label or lock_label or env_label` 的兜底链让"无待审
  记录即拒绝"只在三者全空时生效。而 `run_scan.sh --review-channel` 路径既
  `export REVIEW_CHANNEL` 又写 review 锁 —— Agent 跳过阶段 1 直接 `--review-approved`
  就会向"除审阅渠道外全部渠道"群发(钉钉照收), 违反"先在原渠道确认再扩散"红线;
  `--review-approved --review-channel` 显式组合同样无检查。
- 修法: ①阶段 2 的 review_label **只认待审标记**(它是"审阅版已发出"的唯一凭证,
  范围锁/env 只能证明"声明过范围"); ②`--review-approved` 与 `--message` 互斥
  (自定义文本没有可批准的待审对象); 拒绝文案同步改口径。
- 回归: `test_smoke.py::PushReportReviewGateTests::test_stage2_with_env_or_lock_but_no_pending_is_refused`
  (env/锁/显式参数三场景)与 `::test_message_with_review_approved_is_mutually_exclusive`;
  同步修正既有断言 `test_stage2_without_any_review_channel_is_refused` 的文案。
- 自测: 183 → 188 条全绿。

### 2026-10-20 推送范围锁改造 (G1 加固之后)

#### G2 · 推送范围由 Agent 临场判断 → 手动补跑被当成定时任务, 日报又发到钉钉(用户实测)→ 改为范围锁
- 位置: `scripts/run_scan.sh`(参数解析/推送范围声明/prompt 组装);
  `scripts/push_report.py`(`main()` 范围锁判定/阶段 2 早退/`brief_text` 指纹);
  新增 `scripts/push_scope.py`(范围锁)、`scripts/buildinfo.py`(代码指纹)、
  `scripts/diagnose_push.py`(现场诊断)、`scripts/deploy_update.sh`(生产更新);
  `skills/daily-report/SKILL.md`; `skills/global-policy-search/SKILL.md`;
  `AGENTS.md`; `README.md`; `TROUBLESHOOTING.md`; `ARCHITECTURE.md`; `config/crontab.example`
- 用户实测反馈(2026-10-20): 07:30 定时扫描因 Gateway draining 失败 → 手动补跑成功
  入库 1 条(欧盟修订高致病性禽流感受影响成员国名单)→ **又推送到钉钉**。
  用户指认: "闸门逻辑在脚本里可能没生效, 需要在代码端检查 `run_scan.sh` 是否正确传递
  `REVIEW_CHANNEL`"。
- **根因(三条, 缺一不可)**:
  1. **判断权错位**: G1 修完后闸门虽然 fail-closed, 但"本轮是渠道会话还是定时任务"
     这个**客观事实**仍被写成 prompt 里的二选一, 交给 Agent 临场判断。而
     `run_scan.sh` 是 cron 与手动补跑**共用**的入口 —— 手动补跑在 prompt 眼里就是
     "定时任务那条路", 于是 Agent 选了 `--broadcast`。
  2. **`run_scan.sh` 根本没有 REVIEW_CHANNEL 传递机制**(用户的指认属实): 渠道信息
     只以自然语言出现在 prompt 里, 靠 Agent 照着拼命令; 脚本本身既不读也不传
     `REVIEW_CHANNEL`, 也没有任何地方承载"本轮是谁发起的"。
  3. **`--broadcast` 是"自声明"的**: 谁喊一声都能全量, 脚本无从判断这是不是定时任务。
     G1 修完的只是"忘了指定就不推", 没堵住"随便指定成 broadcast 就全量"。
- **修法(把判断权从 Agent 手里拿走)**:
  - **推送范围锁**: 新增 `scripts/push_scope.py`, 把范围落盘成
    `data/reports/.push-scope/<日期>.lock`(`scope=review|channel=…` 或 `scope=broadcast`)。
    `push_report.py` **读锁执行**:
    · lock=review → 本轮只允许发该渠道, `--broadcast` 被**拒绝**(退出码 1);
    · lock=broadcast → 才放行全量;
    · 没有锁 → `--broadcast` 被拒绝(全量只能由调度路径声明)。
    阶段 1 自己写 review 锁, 阶段 2 发完清锁。
  - **`run_scan.sh` 显式化**: 新增 `--review-channel <渠道>` / `--broadcast` 互斥参数,
    **先写范围锁再调 Hermes**, 并 `export REVIEW_CHANNEL` 真正传给下游;
    prompt 改成**确定性指令**(不再有"若是…若是…"), 杜绝 Agent 临场二选一。
    两个都不给时: cron 上下文(祖先进程含 cron/crond, 刻意不含 systemd)自动按定时
    任务处理; 其它上下文**不扩散**(`--broadcast` 一律拒绝)。`config/crontab.example`
    同步加 `--broadcast`。
  - **阶段 2 无待审记录即拒绝**: 原实现"警告一下照常全量发", 是又一个
    "忘了 → 发到所有渠道"的口子。
  - **锁与参数冲突即拒绝**: 锁是微信而命令行指定钉钉 → 拒绝(同一轮不得改投其它渠道)。
  - **可观测**: 推送内容尾部带 `代码 <commit>` 指纹; 新增 `scripts/diagnose_push.py`
    (只读)打印代码版本(与远端是否一致)/范围锁/待审与已推标记/渠道配置/crontab 是否
    显式声明范围/cron 日志尾部(有无 `scope=` 可区分新旧版 run_scan.sh);
    新增 `scripts/deploy_update.sh` 消除"生产不 pull = 加固没生效"这个根因载体。
- 回归: `scripts/test_smoke.py::PushScopeLockTests` 新增 18 条(范围锁读写/CLI/四条拦截/
  放行/消息路径落锁/dry-run 不落锁/诊断脚本/编排层静态断言), `PushReportReviewGateTests`
  相应改写(`--broadcast` 需先有全量声明; 阶段 2 无待审记录改为拒绝); 自测 108 → 126 条全绿。
- **未闭环(需现场确认)**: 本地无生产环境, 无法直接证明 10-20 那次是"旧代码"还是
  "新代码 + Agent 选了 --broadcast"。两条路径都已封死, 且新增 `diagnose_push.py`
  可在 VPS 上一条命令给出答案; 另需确认生产 crontab 是否已加 `--broadcast`。

### 2026-10-20 生产现场复盘 (G2 落地后)

#### G5 · "只发微信审阅"在生产上根本跑不通 —— 脚本发不进用户那个微信会话 → 新增 Hermes 投递型渠道
- 位置: `scripts/push_scope.py`(渠道表 / 别名 / 可用性判定);
  `scripts/push_report.py`(`send_hermes` / `_build_channels` / 审阅渠道可用性判定);
  `scripts/diagnose_push.py`(渠道报告); `skills/daily-report/SKILL.md`;
  `skills/global-policy-search/SKILL.md`; `AGENTS.md`; `README.md`; `TROUBLESHOOTING.md`
- 现场事实(SSH 到生产查证): `.env` 里**没有** `WECHAT_WEBHOOK`、没有 SMTP, 只有
  `DINGTALK_WEBHOOK`; 用户与 Hermes 说话的"微信会话"是 **Hermes 的个人微信通道**
  (`WEIXIN_TOKEN` / `WEIXIN_HOME_CHANNEL` / `WEIXIN_BASE_URL`)。也就是说:
  **脚本自己 POST 永远发不进用户那个会话** —— `--review-channel wechat` 只会报
  "审阅渠道 企业微信 未配置"并中止。用户反复要求"先发微信审阅"却总看到钉钉收到,
  根子在这里: **审阅渠道本身是空的**。
- 修法: 借 Hermes 自己的投递通道(它复用网关凭据, 不走 LLM):
  - 新增 **Hermes 投递型渠道** `weixin`(微信)/ `feishu`(飞书), 由
    `hermes send --to <平台> --file -` 投递(正文走 stdin; docx 存在时追加
    `MEDIA:<path>` 顺带发 Word 报告)。
  - **渠道名正名**: "微信" → `weixin`(个人微信/Hermes); "企业微信" → `wechat`
    (群机器人 webhook)。原先 "weixin" 是"拼错的例子", 现在是合法渠道。
  - **可用性判定分两类**: webhook 型看环境变量, Hermes 型看 `hermes` CLI 是否在
    PATH; 不可用时明确报错(不再静默退回"发所有渠道")。
  - **Hermes 渠道默认不参与定时全量**(`HERMES_PUSH_CHANNELS` 才纳入), 免得日报
    突然开始刷屏用户微信; 但 `--review-channel weixin` 随时可用 —— 这正是"先在
    微信审阅"要的效果。
  - `diagnose_push.py` 改用 `hermes send --list` 判定真实可投递渠道, 不再误报
    "先在微信审阅跑不通"。
- 回归: `scripts/test_smoke.py::PushHermesChannelTests` 新增 12 条(别名/正名/
  只发微信/写 review 锁/默认全量不含微信/HERMES_PUSH_CHANNELS 打开才含/
  阶段 2 不重复发微信/hermes 缺失即中止/send_hermes 走 stdin 且带附件/失败抛错);
  另修正 3 条老用例(把 `weixin` 当拼错名字的样本); 自测 130 → 142 条全绿。

#### G6 · 人工在普通 shell 里跑 push_report.py 必然"未配置任何推送渠道" → 脚本自己补齐 .env
- 位置: `scripts/push_scope.py`(`load_hermes_env`); `scripts/push_report.py`(`main()` 开头调用);
  `scripts/diagnose_push.py`(改用共享实现)
- 现象(生产现场实测): `python3 scripts/push_report.py --date 2026-10-20 --broadcast --dry-run`
  输出「未配置任何推送渠道(WECHAT_WEBHOOK / DINGTALK_WEBHOOK / SMTP_*)」——
  **渠道配置在 `~/.hermes/.env` 里, 而只有 `run_scan.sh` 会 source 它**。
  于是: cron 路径正常(run_scan.sh 加载过), Hermes agent 路径正常(继承网关进程环境),
  唯独人工 shell 路径是空的 —— 白跑一趟, 还会让人误判"生产没配渠道"。
- 修法: `push_scope.load_hermes_env()` 从 `~/.hermes/.env` 补齐**推送渠道相关**
  变量(只补 `PUSH_ENV_KEYS` 那几个键, 已存在的同名变量不覆盖, 不把其它密钥带进
  子进程); `push_report.py` 在 `main()` 开头调用, 让任何入口的渠道集合一致。
- 回归: 自测 142 → 143 条全绿(新增"人工 shell 场景下渠道能从 .env 补齐"一条)。

#### G7 · Word 日报"生成靠 Agent 记性 + 附件缺失静默跳过" → 推送出去的可能只有正文
- 位置: `scripts/report.py`(`ensure_docx` / `--ensure-docx`); `scripts/push_report.py`
  (`brief_text` / `send_hermes` / `send_mail` / `main()` 日报分支); `scripts/run_scan.sh`(跑批结束兜底)
- 现场证据(2026-10-20 端到端验证时发现): 生产 `data/reports/` 里 10-19 有
  `.md/.xlsx/.csv/.docx` 四件套, **10-20 只有 `.md/.xlsx/.csv` —— 缺 `.docx`**。
  追因: Word 日报由 `report.py --docx` 生成, 而这一步是 **Agent 照 prompt 执行**的
  (`run_scan.sh` 只把 `report.py --date X --excel --docx` 写进 prompt), Agent 这次
  漏了 `--docx`; 而推送侧是 `if docx_path and os.path.isfile(docx_path)` ——
  **文件不存在就静默跳过附件**, 一声不吭。
- 后果(比"少个附件"严重): 用户收到的是纯文本, 却以为带 Word; **事后从推送记录里
  完全看不出来** —— 邮箱/Hermes 通道都没留下"附件缺失"的痕迹, 等用户发现时已经
  过了好几天, 而且**每一次推送都这样**。
- 修法(两道确定性兜底 + 如实标注):
  - `report.py` 新增 `ensure_docx(date)`: Word 缺失时补生成一次, 已有则幂等不动;
    补不上返回 1 并打 `[WARN]`。新增 `--ensure-docx` 入口供脚本调用。
  - `run_scan.sh` 跑批结束(Hermes 执行完、推送之前)调一次 `--ensure-docx` —— 修
    "扫描产物不完整"这个根因。
  - `push_report.py` 推送前再兜一次 —— 覆盖手工跑、面板跑、Agent 直接跑等所有入口;
    补不上就在正文页脚明确写「⚠️ 本次无 Word 附件」, 不再无条件宣称
    "全文见 Markdown / Word / Excel"。
  - `send_hermes` / `send_mail` 附件缺失时打 `[WARN]`, 不再静默。
  - `report.py` 的 `--docx` 分支把 `ImportError` 以外的异常也接住, 优雅降级但留痕。
- 回归: 自测 143 → 151 条全绿(新增 `ReportAttachmentTests` 8 条: 幂等/补生成/补不上/
  推送前补齐/正文如实标注/页脚标注/渠道侧告警/SystemExit 降级)。

#### G8 · 诊断脚本把"历史日志里没有 scope= 标记"一律报成"生产在跑旧版" → 误报
- 位置: `scripts/diagnose_push.py`(`check_cron_log` 的 scope= 判据 + 新增
  `_current_run_scan_has_scope`)
- 现象(2026-10-20 部署后跑生产自检): 报「[警告] scan.log 里没有 scope= 标记
  —— 说明这次跑的是 2026-10-20 之前的旧版 run_scan.sh」。**误报** —— 判据只看了
  累积的历史日志, 而最近那次跑批(10-20 07:30)本来就发生在新 run_scan.sh 部署
  **之前**, 缺 scope= 是预期内的; 生产代码早已是新版、闸门是生效的。误报会让
  每次部署自检都"发现 1 个问题", 反而让人以为闸门没上线。
- 修法: 判据改成看**当前代码**(`scripts/run_scan.sh` 里是否含 `scope=`)——
  当前代码有 → 打印说明("最近那次跑批早于本次部署, 下一次跑批起就会有"), 不报警;
  当前代码也没有 → 照旧报警。**不比对日志时间戳**: 日志时间戳是东八区
  (`run_scan.sh` 里 `export TZ`), 文件 mtime 是服务器本地时区(UTC), 直接比会差 8 小时。
- 回归: 自测 151 → 153 条全绿(新增"当前代码有 scope= 不误报"与"当前代码没有
  scope= 仍报警"两条)。

### 2026-10-22 检索失败事故 (G9)

#### G9 · 跑批"假成功" + 残留广播锁放行全量推送 + 取数无降级顺序
- 位置: `scripts/run_scan.sh`(看门狗 / 产物校验 / 网关预检 / 失败即撤销声明);
  `scripts/push_scope.py`(`SCOPE_MAX_AGE_MINUTES` / `scope_age_minutes` / `scope_is_stale`);
  `scripts/push_report.py`(`--broadcast` 过期校验); `scripts/report.py`(`ensure_docx` 语义);
  `skills/global-policy-search/SKILL.md`(取数工具纪律)
- **现场事实(10-22 07:30 定时跑批)**: 检索阶段卡死 44 分钟, Agent 自行放弃, 但
  **rc=0** —— 一条没入库、一份日报没出(raw 目录都没有), 监控完全看不出来。
  日志只有一行 `I stopped retrying because I kept running web_search 50 times`。
  网关日志同时段: `CDP supervisor ... connect failed (attempt 1..5/5): Connect call
  failed ('127.0.0.1', 37149)` ×4 组, 随后 `Blocked web_search: this turn has
  already made 50 web searches ... runaway search loop`。
- **四个代码缺陷(缺一不可)**:
  | # | 缺陷 | 后果 |
  |---|---|---|
  | ① | `run_scan.sh` 直接透传 Agent 退出码, **不校验产物** | Agent 放弃也是 rc=0 → cron 记成功 → **故障静默一整天** |
  | ② | cron 早上写下的 broadcast 锁**没有有效期** | 那一轮没推成, 锁留在盘上 → 当天任何时候 `push_report.py --broadcast` 都被放行 → 群发钉钉(**10-20 事故重演**, 且 cron 上下文校验拦不住: 锁是 cron 写的) |
  | ③ | 取数**没有降级顺序与搜索预算**(skill 未约束) | CDP 连不上就死磕同一工具, 50 次打转到撞上限, 白烧 44 分钟 |
  | ④ | `--ensure-docx` 在**整份日报都没生成**时也补 Word | 补出 62KB **空壳日报**, 看着像"报告已出", 实际当天 0 条记录 —— 比缺文件更坏 |
- **修法**:
  - `run_scan.sh`: 跑批加 `timeout` 硬上限(默认 2400s); 跑完**校验产物**
    (日报 md + 按范围锁决定的推送/待审标记, 且必须是"这一轮新生成"的, 用 mtime 判定);
    校验不过 → `[失败]` + 退出码 1(不再假成功); 校验通过才补 Word。
    另加**网关健康预检**(`hermes status`, 最多等 180s): 10-20 实测撞上网关重启
    (`Gateway draining`)时整轮扫描 8 秒就废了。
  - **失败即撤销声明**: 那一轮没推成 → `run_scan.sh` 当场 `push_scope.py --clear`。
  - `push_scope.py`: 广播锁加 `SCOPE_MAX_AGE_MINUTES=60`(跑批硬上限 40 分钟 + 推送余量);
    `scope_is_stale()` 判定过期; 解析不出 `declared_at` 的旧锁不判过期(不误伤历史锁)。
  - `push_report.py`: `--broadcast` 遇过期锁 → 拒绝并提示重新声明(写明依据)。
  - `report.py`: `ensure_docx` 改为**同源 md 缺失就不补**(补出来是空壳, 掩盖失败)。
  - `skills/global-policy-search/SKILL.md`: 新增「取数工具纪律」——
    优先级 `collect.py` 直抓 > `web_fetch` > 浏览器(**sources.yaml 里已���官方入口 URL,
    不要用搜索去找官网**); 同一工具失败 2 次就换; 单轮 `web_search` ≤ 15 次;
    浏览器失败就放弃浏览器; 宁可少收也不要卡死。
- **回归**: 自测 153 → 162 条全绿(新增 `ScanFailureGuardTests` 9 条: 过期锁拒绝/
  窗口内锁放行/新鲜锁放行/锁龄计算/产物校验/看门狗/网关预检/skill 纪律/空壳不补)。

#### G10 · 环境层: 网关双服务冲突 + 浏览器 CDP 端口残留(非本仓库代码, 但影响跑批)
- **现场事实**: 系统级 `hermes-gateway.service` 在跑(自 10-19 23:30 UTC 起), 同时
  **用户级** `~/.config/systemd/user/hermes-gateway.service` 处于 `activating (auto-restart)`
  崩溃重启循环(`status=75` = 锁 `/root/.hermes/gateway.lock` 被系统级那个占着)。
  后果: 每隔几秒空转一次(`CPU: 3.730s`/次), 并让"网关是否就绪"难以判断。
- **CDP 连不上的真因**: 网关里的 browser supervisor 记着一个**已死的 CDP 端口**
  (37149) —— 该端口上没有任何进程监听(`ss -ltnp` 只有网关 38929 与手工起的
  cdptest chrome 39999)。 supervisor 反复重连 5 次失败后放弃。
  另有 4 个 14 天前遗留的孤儿 `browser_harness.daemon`(ppid=1, RSS 0–76KB)。
- **内存真相(与"6 个浏览器守护进程吃掉 1975MB"的说法不同)**: 真正的内存大头是
  **网关主进程本身**(RSS 601MB, systemd 口径 923MB, 已连续运行 2 天);
  那 6 个 `browser_harness` 里 4 个是 RSS≈0 的空壳, 2 个新的各 40–45MB。
  杀掉它们最多释放约 85MB, **且不会修好 CDP 端口残留**。
- **处置**: 禁用用户级服务(只保留系统级那个); 重启系统级网关 —— 一次同时解决
  ①释放 601MB ②清掉陈旧 CDP 端口记录 ③清掉卡死的 44 分钟会话与 50 次搜索计数。

#### G11 · Hermes 快照脚本把全部环境变量明文落盘(含凭据), 且落在媒体投递白名单目录里
- 位置: `/root/.hermes/cache/scratch/hermes-snap-*.sh`(Hermes 自身产生, **非本仓库代码**)
- **现场事实(10-22 只读核查, 全程未读取任何值)**:
  - 快照脚本用 `declare -x` 把 **110 个环境变量逐条明文写盘**; 其中至少 8 个是凭据类:
    `DINGTALK_SECRET` / `DINGTALK_WEBHOOK`、`HERMES_CUSTOM_CHAT_INTERN_AI_ORG_CN_API_KEY` /
    `HERMES_CUSTOM_DEVELOPER_AMD_COM_CN_API_KEY` / `HERMES_CUSTOM_LLM_LONGAI_VIP_API_KEY`、
    `X_ADMIN_TOKEN`、`TERMINAL_DOCKER_SHARED_CONTAINER_KEY`、`HERMES_REDACT_SECRET`。
  - 文件权限 `600 root:root`、目录 `700 root:root` → **本机其他用户读不到**(不是裸奔)。
  - **但 `HERMES_MEDIA_ALLOW_DIRS` 包含 `/root`**, 而 Hermes 以 root 运行 →
    该目录整体落在**媒体附件投递白名单**内。本项目推日报时用 `MEDIA:<path>` 送 Word,
    若哪一轮把 `hermes-snap-*.sh` 当成附件发出去(例如路径写错、或把 scratch 目录
    整目录作为附件), **凭据即随日报外发到微信/钉钉/邮箱**。
  - 危害路径是"投递"而不是"本机读取", 所以收紧文件权限**挡不住**这条路径。
- **处置(待执行, 需谨慎)**: ①Hermes 侧改为**只导出白名单变量**(非凭据类),
  凭据类不落盘 —— 这是根治; ②在 `push_report.py` 的附件选择上**只允许日报自身目录**
  (`data/reports/`) 下的文件, 不接受任意 `MEDIA:` 路径; ③把 `~/.hermes/cache/scratch`
  从 `HERMES_MEDIA_ALLOW_DIRS` 剔除; ④现存快照文件**轮转即清**(旧的不删也行,
  但不应有新的)。
- **注意**: 本条涉及真实凭据, **任何处置都不得把密钥值写进代码、提交、文档或回复**;
  报告只写"哪些键名被落盘"。

#### G12 · ePing 行式列表的真实行形状与文档不一致, 按下标解析会全军覆没
- 位置: `scripts/parse_eping.py`(`_from_text`); `skills/global-policy-search/SKILL.md`
- **现场事实(10-22 生产实机首跑)**: 10-21 成功轮的产物 `sps_list.txt`(26 行)真实形状是
  `序号 | 成员 | 日期 | 文号+标题 | 直链`, 而 skill 文档写的是
  `成员 | 日期 | 文号 | 标题 | 直链`。两处差异:
  ①行首有**序号列**, 成员在第 2 段; ②**文号与标题合并在一段**(空格分隔),
  没有独立标题列; ③日期段可能**有两个**日期 —— 第一个是发布日(dist), 第二个通常是生效日。
- **后果**: 按固定下标解析的真实结果是「窗口内 0 条 / 26 条无发布日期」= **全军覆没**;
  而"解析不出日期"的行若被误当成"无日期"就会在后续流程里引发逐条下载核日期 ——
  正是 10-22 卡死 40 分钟的路径。
- **修法**: 行式解析改为**按内容判定**(文号正则 / 日期正则 / URL / 序号数字),
  **不依赖下标**; 行式产物形状会随 Agent 的解析写法漂移, 固定下标一漂移就全废。
  动作判定同时看 kw 与**标题**(行式没有关键词列, kw 为空)。
- **回归**: 自测新增真实形状 2 条(序号列不能被当成员 / 双日期都要留住);
  全量 179 → **181 条全绿**。生产实机复验: 26 条全部正确解析, 收敛出 17 条候选,
  **零 PDF 下载**。

#### G13 · `run_scan.sh` 产物校验路径写死 `repo/data`, 与其余脚本的 `EPIDEMIC_DATA_DIR` 不同源
- 位置: `scripts/run_scan.sh`(`REPORT_MD` / `PUSH_FLAG` / `PENDING_FLAG` / `RAW_N` 四处)
- **不一致的证据(10-22 审计实测)**: 全仓库只有 `collect.py` 与 `normalize.py` 读
  `EPIDEMIC_DATA_DIR` / `EPIDEMIC_DB`; `report.py` / `report_docx.py` / `push_report.py` /
  `push_scope.py` / `diagnose_push.py` 都 `from normalize import DATA_DIR`(同源, 没问题);
  **只有 `run_scan.sh` 的产物校验绕开了它, 直接拼 `$REPO/data/...`**。
- **后果**: `README.md:129-130` 明确教生产设 `EPIDEMIC_DATA_DIR=/opt/global-epidemic-ai/data`。
  一旦照做, Agent 的日报落在 `$EPIDEMIC_DATA_DIR/reports/`, 而校验盯的是
  `$REPO/data/reports/` → 跑批**每一轮**都判 `缺少: 日报Markdown` 并退出 1, 即 100% 失败,
  且失败信息指向错误原因。生产现在**只是因为恰好没设这两个变量**(数据落在 repo 内)才没炸。
- **现场佐证**: 生产 `~/.hermes/.env` 里没有 `EPIDEMIC_*`, 而 repo 外
  `/opt/global-epidemic-ai/database/epidemic.db`(24KB, 0 行, 连 `first_seen` 列都没有)
  与 `/opt/global-epidemic-ai/data/raw|reports`(停在 09 月)就是**当年设过、后来被撤**留下的孤儿数据。
  两个路径都存在且内容分叉, 正是这个不一致的历史后果。
- **修法**: `run_scan.sh` 统一 `DATA_DIR="${EPIDEMIC_DATA_DIR:-$REPO/data}"`, 四处校验全走它。
- **配套(同日发现, 环境层)**: 生产 crontab 被写成 `30 23 * * *` 且带一行
  `SCAN_TIMEOUT=900` —— 与文档/`run_scan.sh` 头注释的 07:30 不符, 且该变量会**静默把
  所有定时跑批压到 15 分钟**上限(历史成功轮约 5 分钟, 慢一点就必超时)。
  已改回 `30 7 * * *` 并删除该行; crontab 里不再放任何 `SCAN_*` / `HERMES_*`。

#### G3 · 诊断/更新脚本自身有三个坑, 现场第一次跑就卡住 → 全部修掉
- 位置: `scripts/deploy_update.sh`; `scripts/diagnose_push.py`; `scripts/buildinfo.py`;
  `.gitignore`; `scripts/push_report.py`(`.pushed` 标记)
- 现场: 10-20 在生产 VPS 上第一次跑 `bash scripts/deploy_update.sh policy` +
  `python3 scripts/diagnose_push.py`, 暴露三个问题:
  | # | 现象 | 后果 |
  |---|---|---|
  | ① | 更新脚本用 `git status --porcelain` 判脏, **未跟踪文件也算** | `data/geocache.json` 是运行时缓存, 永远未跟踪 → 更新**永远做不成** → 闸门加固永远落不到生产(这正是 G2 的根因载体, 差点自己复发) |
  | ② | 诊断脚本只查 `cron.log`, 生产实际日志叫 `scan.log` | 关键证据(日志里的 scope 标记)读不到, 等于没诊断 |
  | ③ | 诊断脚本只看当前 shell 的环境变量, 不读 `~/.hermes/.env` | 手动跑时误报"企业微信未配置" —— 差点据此误判生产配置 |
- 修法:
  - 更新脚本只拦**已跟踪文件**的改动(`--untracked-files=no`), 未跟踪文件仅提示;
    `data/geocache.json`、`scripts/_audit*.py` 补进 `.gitignore`。
  - 诊断脚本按候选名自动找日志(`cron.log` / `scan.log` / `run_scan.log`),
    `--log` 可显式指定; 并自动读取 `~/.hermes/.env` 补齐渠道配置(已存在的同名
    变量不覆盖), 报告里区分"当前 shell"与".env 补齐"。
  - `buildinfo.is_dirty()` 只看已跟踪文件(否则 geocache 让版本指纹永远"+脏"),
    新增 `untracked_files()` 单独列示。
  - `.pushed` 标记补记**范围与声明来源**(`范围=全量(定时任务) · 声明来源=...`),
    下次事故复盘能一眼定性: 定时任务广播的, 还是有人手动声明的。
- 回归: 自测 126 → 128 条全绿(新增诊断读 .env / 自动找 scan.log 两条)。

#### G4 · 全量推送的"声明"仍可被随手做掉(现场锁 source=manual 暴露)→ 声明须写明依据 + 须发生在 cron 上下文
- 位置: `scripts/push_scope.py`(`--broadcast` 的 `--source` 校验); `scripts/run_scan.sh`
  (`--broadcast` 的 cron 上下文校验)
- 现场证据: 10-20 生产上当日范围锁为 `scope=broadcast · source=manual ·
  declared_at 12:34:47`, 紧接着 12:34:48 推送落钉钉。`manual` 正是
  `push_scope.py --source` 的**默认值** —— 说明有人/有 Agent 直接敲了
  `push_scope.py --broadcast` 就把那一轮变成全量。
  **G2 把"广播需要声明"做成了硬约束, 却没管住"声明本身谁都能做"**:
  Agent 只要照着文档敲一条 `push_scope.py --broadcast`, 就能绕开闸门。
- 修法:
  - **全量声明必须写明依据**: `push_scope.py --broadcast` 不再接受默认来源,
    `--source` 留空即拒绝(退出码 1), 必须写清 `run_scan.sh:policy:cron自动识别`
    或 `manual:运维补发` 这类依据, 并落进锁里供事后审计。
  - **全量声明必须发生在 cron 上下文**: `run_scan.sh --broadcast` 在**非 cron
    上下文**(手动/渠道会话触发)一律拒绝并退出码 2 —— 手动补跑与 cron 共用入口,
    允许它自称定时任务, 就等于把"谁发起的"又交回给调用方。
    人工运维确需全量补发, 走 `push_scope.py --broadcast --source manual:运维补发`
    + `push_report.py --broadcast` 这条**显式留痕**的路。
- 回归: 自测 128 → 130 条全绿(全量声明缺来源被拒 / 编排层静态断言)。

### 2026-10-19 专项复审 (commit 0459442 之后)

#### G1 · 评审核闸门有 5 条漏法, "只发微信"实际会发到钉钉(用户实测)→ 全部 fail-closed
- 位置: `scripts/push_report.py`(`main()` 渠道判定 / `--message` 分支 / 幂等早退块);
  `scripts/run_scan.sh`(am/policy 档 prompt、fallback 提醒); `skills/daily-report/SKILL.md`;
  `skills/global-policy-search/SKILL.md`; `AGENTS.md`; `README.md`; `TROUBLESHOOTING.md`
- 用户实测反馈: "测试环节只把内容推送到微信, 刚刚的测试还是发了钉钉群"。
  逐条复现后确认 5 条漏法(每条都用探针实跑, 不是推测):

  | # | 漏法 | 复现结果 | 后果 |
  |---|---|---|---|
  | ① | 渠道名写错/写中文时**静默丢弃** | `REVIEW_CHANNEL=weixin` → 发出 `['wechat','dingtalk']` | 等价于"没设闸门"→ 全量。中文"企业微信"、简写"wx" 最常踩 |
  | ② | `--force` 绕过待审保护 | 阶段 1 后 `--force` 忘带参数 → `['wechat','dingtalk']` | 钉钉收到 |
  | ③ | `--message` 完全绕过闸门 | 带 `REVIEW_CHANNEL=wechat` 仍 `['wechat','dingtalk']` | 钉钉收到 |
  | ④ | 待审期间 `--message` 仍群发 | 阶段 1 后 `--message` → `['wechat','dingtalk']` | 钉钉收到 |
  | ⑤ | **默认就是全量**(结构性) | 不带任何参数 → `['wechat','dingtalk']` | 任何一次"忘了指定渠道"都会扩散 |

- 根因: 闸门是 **opt-in + fail-open** 设计 —— ①脚本层靠环境变量 opt-in, 认不出的值被
  静默丢弃(后果是"发所有渠道"而不是"报错不发"); ②`--force` / `--message` 两条路径
  直接绕过; ③**编排层默认全量**(`run_scan.sh` 的 policy prompt 与两个 skill 的推送
  步骤写的都是"推送到已配置渠道", "只发审阅渠道"只是附带条件); ④"本轮来自哪个渠道"
  这个信息没有任何地方承载, 全靠 Agent 每次记得手动设环境变量。
- 修法(脚本层 + 编排层一起改):
  - **脚本层 fail-closed**: 认不出的渠道名 → **报错退出**(不再静默丢弃); 新增
    `--review-channel` 显式参数(优先于环境变量, 命令行里可见可审计)并把中文别名
    (企业微信/钉钉/邮箱)与简写(wx/wecom/email)纳入白名单; `--broadcast` 与
    `--review-channel` 互斥。
  - **消除两条旁路**: 待审期间(存在 `.review-pending`)任何推送, 含 `--force` 与
    `--message`, 一律只发审阅渠道; `--broadcast` 会被待审标记挡下。
  - **默认不扩散(堵住 ⑤)**: 日报推送必须显式给出 `--review-channel`(阶段 1)/
    `--review-approved`(阶段 2)/`--broadcast`(定时全量)之一, 否则**不推送**并以
    退出码 2 打印三种写法。理由: "忘了指定"的后果应是"没发"(用户马上发现),
    而不是"发到所有渠道"(要等别人投诉才发现)。定时任务入口 `run_scan.sh` 已改为
    显式 `--broadcast`, 不受影响。
  - **编排层**: `run_scan.sh` 的 am/policy 档 prompt 把"推送前**必须先判定本轮是否
    来自单一渠道会话**"写成前置步骤并给出两条分支命令; `daily-report` skill 把
    "判定渠道"提为推送的第 0 步; `global-policy-search` skill 同步。
- 回归: `scripts/test_smoke.py::PushReportReviewGateTests` 新增 12 条
  (含 5 条漏法逐条锁死 + 2 条对照组: 定时 `--broadcast` 仍全量、阶段 1 仍只发微信);
  自测 95 → 108 条全绿。
- 旧用例修正: 4 条老用例把"漏法"当正确行为写死了(其中一条明确断言"非法值应退化为
  全量"), 已按新合同改写 —— 这本身说明旧测试没能拦住这些漏法。

#### A3 · 脏日期可以让整条日报崩, 还能绕过旧闻窗口混进台账(闭环)
- 位置: `scripts/normalize.py` `_parse_date` / `_norm_date` / `validate` / `stale_reason`;
  `scripts/report.py` `policy_date` / `collect` / `policy_row` / `make_policy_detail` / `export_table`;
  `scripts/report_docx.py`; `webapp/app.py` `slim_event`
- 现象(三个叠加的口子, 逐个修掉):
  1. **入库端不校验日期语义**: `_norm_date` 只按**长度**判断, "2026-13-45"(10 位, 但
     13 月 45 日)被原样返回; `validate()` 也不查日历合法性 → 脏日期直接进库。
  2. **脏日期能绕过旧闻窗口**: 窗口用**字符串**比较, "2026-13-45" > "2026-10-12"
     → 被判成"比窗口还新"→ **放行入库**。也就是说, 越脏的日期越容易混进台账。
  3. **日报展示层原样端出脏日期**: `active` 桶会 WARN 跳过, 但 `new` 桶(按 first_seen
     筛)根本不查日期, "2026-13-45" 会原样出现在日报表格、Word 简报与 Excel 的日期列,
     读者无法分辨那是脏数据还是真实日期。
- 修法(源头 → 窗口 → 展示, 三层闭环):
  - **入库端**: 新增 `_parse_date()` 解析真实日历日期(接受 YYYY / YYYY-MM / YYYY-MM-DD
    与 ISO 日期时间前缀); `validate()` 对 `event_date` / `effective_date` 做日历合法性
    校验, 非法即拒收(脏数据不再进库, 也就没有 event_id 漂移风险)。
  - **旧闻窗口**: `_norm_date` 改为语义感知(非法返回 None); `stale_reason` 在
    "日期全部解析不了"时按**日期不明**拒收(fail closed, 技能红线: 日期不明的条目不入库),
    不再放行; `source.publish_date` 写坏时打 `[WARN]` 并退回 event_date 判定。
  - **展示层**: 新增 `report.policy_date()` 统一口径(依次取 effective_date / event_date,
    解析不了就显示"日期异常"), Markdown / Excel / Word / 面板全部改用它; `new` 桶里的
    存量脏日期**保留条目并打 WARN**(不能因为日期坏就把今天的政策从日报里抹掉),
    但日期列显示"日期异常"而不是原始脏串。
- 回归: `scripts/test_smoke.py::DirtyDateGuardTests`(10 条)
- 附: C2(`_norm_date` 对坏值原样返回)随本次一并闭环, 已从"未修复"移出。

#### F0 · `report.collect()` 对非法 `--date` 抛裸 TypeError, 日报与推送一起丢
- 位置: `scripts/report.py` `collect()`; 调用方 `report.py` / `push_report.py` / `report_docx.py`
- 现象: A3 把 `_date()` 改成"解析失败返回 None", 而 `collect()` 拿它做日期减法
  (`_date(date) - datetime.timedelta(days=days_back)`)。**库里非空时**,
  `report.py --date 2026-13-45` 与 `push_report.py --date 2026-13-45` 都抛
  `TypeError: unsupported operand type(s) for -: 'NoneType' and 'datetime.timedelta'`,
  当天日报与推送一起丢, 且是裸 traceback(非中文提示)。空库时因提前 `return None`
  走不到这行, 更难复现 —— 这正是 A3"半修"留下的坑。
- 修法: `collect()` 开头解析并校验 date, 非法即抛 `ValueError`; 三个调用方捕获后打
  中文错误、退出码 2(不再有裸 traceback)。回归: `scripts/test_smoke.py::ReportDateGuardTests`。
- 影响: 非法/手误日期不再静默丢日报, 报错可读, 退出码可被监控区分。

#### F1 · 评审核闸门阶段 2 忘设 `REVIEW_CHANNEL` → 闸门静默失效, 审阅渠道重复收报
- 位置: `scripts/push_report.py` `main()` 阶段选择 + `_mark_pending` / 新增 `_pending_channel`
- 现象: 阶段 2 的"发审阅渠道之外渠道"完全依赖环境变量 `REVIEW_CHANNEL`; `.review-pending/<日期>.flag`
  里明明记了"已发至 企业微信"却从不读回。阶段 2 换个会话/换台机器执行忘了带这个变量时,
  代码静默退化成"全量推送"——**微信(已审阅渠道)重复收到日报**, 钉钉也照收, 日志还显示
  "推送完成(全量)", 看不出闸门没生效。直接违反用户"反馈必须先在原渠道完成再扩散到其它渠道"的红线。
- 修法: `.review-pending` 标记首行写机器可读的 `review_channel=<显示名>`; 阶段 2 以标记里
  记录的渠道为准(环境变量只作兜底), 标记缺失才回退环境变量; 输出显式打印"已排除审阅渠道 X"。
  旧版本写的标记没有该行 → 读回 None → 自动回退, 向后兼容。
- 回归: `scripts/test_smoke.py::PushReportReviewGateTests`
  (`test_stage2_without_review_channel_env_still_excludes_review_channel` /
   `test_stage2_pending_flag_wins_over_mismatched_env` / `test_pending_flag_records_review_channel`)。

#### F2 · `risk.derive_missing()` 遇 `dimension_scores: null` 抛 TypeError, 整批写回中断
- 位置: `scripts/risk.py` `derive_missing`; `scripts/normalize.py` `fill_defaults`
- 现象: `setdefault` **不覆盖显式 null**。Agent 研判输出 `"dimension_scores": null`
  (判"无法评估")或库里记录本身是 null 时, `dims_complete(None)` 抛
  `TypeError: argument of type 'NoneType' is not iterable`; `risk.py --from-file` 批处理时
  一条坏记录就让**整批**中断(前面已写回的保留, 后面的全丢)。
- 修法: `derive_missing` 对非 dict 维度归一为 `{}`; `normalize.fill_defaults` 同样归一;
  `risk.py --from-file` 逐条 try/except, 单条异常只跳过该条、退出码如实反映失败数。
- 回归: `scripts/test_smoke.py::RiskNullDimsTests`

#### F3 · IM 卡片"重点关注"漏掉"高影响"
- 位置: `scripts/push_report.py` `brief_text`
- 现象: 口径只认"中影响 or 收紧", 把合同里最重的一档**高影响**丢进"其他新增"——
  用户第一眼看的微信/钉钉卡片反而把最该关注的政策藏起来了; 且 `report.py` 同一口径用的是
  "高影响 or 收紧", 两处显示层不一致。
- 修法: 统一为"高影响/中影响/收紧"进重点关注, 排序 高影响 > 中影响 > 收紧;
  重点条目附研判依据的条件也补上高影响。
- 回归: `scripts/test_smoke.py::BriefTextFocusTests`

#### F4 · 目录型主机兜底只精确匹配 host, 同站子域漏网
- 位置: `scripts/normalize.py` `_is_aggregate_url` / `AGGREGATE_HOSTS` / `_host_matches`
- 现象: `host in AGGREGATE_HOSTS` 是精确匹配, `mcx.fsvps.gov.ru` 这类同站子域不在名单内,
  同样形态的长描述型目录页可绕过兜底; 顺带发现 `_host_matches` 定义了却**零引用**(死代码)。
- 修法: 改用后缀匹配(`host == s or host.endswith("." + s)`), 死代码 helper 同时启用。

#### F5 · 目录页黑名单里两条 query 规则是死规则
- 位置: `scripts/normalize.py` `LIST_URL_PATH_FRAGMENTS` / 新增 `LIST_URL_QUERY_PARAMS`
- 现象: `"/index.php?list"` 与 `"/?list="` 写在**路径**黑名单里, 但 `_is_aggregate_url`
  先剥 query 再匹配路径 —— 这两条永远匹配不上。于是 `index.php?list=5`、
  `notices?list=all&page=2` 这类目录页能绕过拦截(实测 aggregate=False)。
- 修法: 剥 query 后单独判列表型 query 参数名(`list` / `list[]` / `catid` / `rubric`);
  取名偏紧以免误伤正文页。

#### F6 · `source.official: 1` 逃生口无留痕, 且白占 `verification_notes`
- 位置: `scripts/normalize.py` `check_source_domain`
- 现象: 该分支原来只有一句 `e.setdefault("verification_notes", None)` —— 既没留痕,
  又把本该由核验环节书写的 `verification_notes` 字段占住(写进去还是 None)。
  `official: 1` 意味着"该条 tier=1 不靠官方域名库支撑、只靠抽取环节的显式声明",
  这种记录事后无法与"域名库放行"的记录区分。
- 修法: 自动写 `source.official_note` 审计留痕(注明主机未收录、需人工复核);
  `verification_notes` 保持给核验环节。行为不变(tier=1 仍放行)。

#### F7 · `webapp` 报告列表显示名残留疫情分支前缀
- 位置: `webapp/app.py` `loadReports()`
- 现象: 剥的是 `-daily-report.md`(疫情分支旧命名), 而政策日报落盘名是
  `<日期>-policy-report.md` → replace 落空, 列表里显示成 "2026-10-19-policy-report.md"。
- 修法: 同时剥 `-policy-report.md`。

#### F8 · `webapp/api_summary` 的 `focus_now` 与 `high` 是同一个指标
- 位置: `webapp/app.py` `api_summary()`
- 现象: 两个字段算的都是"高影响"条数, 名字不同值相同, 看的人会以为是两个不同指标。
- 修法: `focus_now` 改按关注档"立即关注"计数(可执行口径), `high` 保持影响等级口径。

#### F9 · `prompts/policy-extraction.md` 的 quote 上限(80 字)与代码(120 字)不一致
- 位置: `prompts/policy-extraction.md` 规则 5
- 现象: 提示词比代码严 40 字, Agent 抽取时切得太短, 浪费可溯源信息(运行时不会报错)。
- 修法: 按 known-issues 建议放宽提示词到 120 字, 与代码/文档一致。

#### F10 · `prompts/policy-impact.md` 未提示"四维齐全时不要手写 score/level/focus"
- 位置: `prompts/policy-impact.md` 等级映射段
- 现象: 提示词只给了加权公式, 没明说"由代码推导"。Agent 手写的 score 与四维加权结果
  相差超过 0.05 分即被 `risk.py` 拒绝写回, 整条研判白跑。
- 修法: 补一条"四维齐全时留空 score/level/focus, 由 risk.py 推导"。

#### F11 · `run_scan.sh` 在 `$HOME` 未设时因 `set -u` 整段退出
- 位置: `scripts/run_scan.sh:19`
- 现象: `[ -f "$HOME/.hermes/.env" ]` 在 HOME 未设置时被 `set -u` 直接打断, 脚本退出,
  cron/systemd 环境下 HOME 可能 unset。
- 修法: 改为 `[ -n "${HOME:-}" ] && [ -f "$HOME/.hermes/.env" ] && . ...` 双层守卫。

#### F12 · `skills/daily-report/SKILL.md` 缺"补发/自定义消息"用法
- 位置: `skills/daily-report/SKILL.md` 步骤 2
- 现象: 新人不知道"日报已发过怎么补发", 也不知道 `run_scan.sh` fallback 走 `--message` 路径。
- 修法: 补 `--force` 补发、`--message` 自定义文本、评审核闸门三段用法。

### 2026-10-18 体检 (commit f7ae1c4 起)

#### A1 · webapp 面板三处用 `datetime.date.today()`, 与生产 VPS UTC 时区冲突 → 修
- 位置: `webapp/app.py:21, 151, 157, 229`
- 修法: 删除 `import datetime`; `from normalize import DATA_DIR, REPO, biz_today` 增加 `biz_today`; 三处 `datetime.date.today().isoformat()` 全替换为 `biz_today()`。
- 影响: 面板"今日新增""生成今日日报"按钮按东八区日期落盘, 与其他脚本口径一致。

#### A2 · `push_report.py` 幂等命中时静默 return 0, 监控看不出 → 修
- 位置: `scripts/push_report.py:175-180`
- 修法: 日志前缀从 `[跳过]` 改为 `[WARN]`, 加注释说明外部监控只盯 exit code 时 WARN 前缀便于 grep。return code 仍保持 0(语义"非错误")。
- 影响: 今天`data/reports/.pushed/<日期>.flag` 已存在时, 日志会发 `[WARN]` 警告, 而不是悄悄看起来"成功了"。

#### B3 · `push_report.py` dry-run 不显示 flag 状态 → 修
- 位置: `scripts/push_report.py:202-214`
- 修法: dry-run 分支中, 当 `flag_path` 存在时, 在 `[dry-run] 将发送到: ...` 之前打一行 `[提示] 今日日报已推送过(标记: ...), --dry-run 仅预览不会重发; 要重发请加 --force`。
- 影响: Agent 看到 dry-run 输出时能立即知道今天已发过, 不会再被 `[dry-run] 将发送到 X` 误导以为没发过。
- 与"今日 bug"关系: 这条 + A2 是昨晚那条"日志显示是 dry-run(试运行)"的二次防御。即便 Agent 再被 `AGENTS.md:40` 的 dry-run 示例误导, 至少监控和 Agent 自己都能看出"flag 已存在"。

---

## 2026-11-02 体检（收录口径：食品类政策混入台账）

背景：用户指出「近期引入了很多食品方面的政策，这个不需要，主要还是动植物检验检疫政策变动」。追查发现食品类政策从**三个并行口子**进来，且各口子口径不一 —— 这正是本仓库反复吃过的亏（多套判定必然漂移）。

### C1 · 食品类政策从 ePing 通报面批量涌入 → 已修
- 位置: `scripts/fetch_eping.py` 的 `QUARANTINE_TBT_HINTS` / 新增 `FOOD_TBT_BLOCK`
- 病根: 2026-10-31 收紧 TBT 时，白名单把 `pesticid` / `residue` / `mrl` / `veterinar` / `feed additive` 全放行了 —— 那是**食品安全**口径。各国 MRL 修订、农药不续批是 ePing 面的高产项，大量挤占动检通报名额并进日报。
- 修法: 白名单重列为准检疫**专有**词（植物检疫/动物卫生/检疫证/有害生物/口岸查验…）；新增 `FOOD_TBT_BLOCK` 黑名单（农药/残留/MRL/兽药/饲料/宠物食品/肥料/营养补充剂），**黑名单优先于白名单**（"农药残留限量 + 检疫证书"这类两边都命中的要挡住）。
- 影响: ePing 面只保留动植物检疫主线通报。

### C2 · 检索词库主动去找食安政策 → 已修
- 位置: `config/sources.yaml` 的 `policy_keywords.commodities` / `.regulations` / `policy_queries.product_access` / `.country_sweep`
- 病根: 词库含「食品添加剂 / 饲料原料 / 宠物食品 / 违禁物质(MRL) / 维生素D3」等词条，检索式直接去搜「pet food import conditions」「gelatin OR chondroitin sulfate ... import」—— 检索面在**主动找**食安政策。
- 修法: 移除上述词条与两条专项检索式；`country_sweep` 的 `(animal OR plant OR feed OR veterinary)` 收窄为 `(animal OR plant OR quarantine OR phytosanitary)`。保留 EC 1069/2009（动物副产品）与 EC 853/2004（动物源产品卫生检疫）—— 这两部是动物源产品**检疫要求**的主体，属动检主线。
- 影响: 检索面不再引入食安类线索。

### C3 · 抽取面主题清单把食安列为常见主题 → 已修
- 位置: `prompts/policy-extraction.md`（Agent 路径）、`scripts/extract_records.py` 的 `SCOPE_RULES`（P4 管线）
- 病根: `policy-extraction.md` 的主题清单含「食品/饲料添加剂与原料」「兽药与违禁物质」，抽取时照着抽；P4 管线的 `SCOPE_RULES` 只有"只收变化"的粗规则，无食品口径。
- 修法: 两处 prompt 都加**不得收录**红线段（残留限量/农药兽药/饲料与食品添加剂/食品安全标准/农业投入品），并写明判据是"主管对象是不是动植物检疫"，例外是"进口动植物产品的检疫要求本身"。
- 影响: 规则进上下文（2026-10-27 踩过的坑：规则不写进 prompt 等于没有）。

### C4 · 缺少确定性闸门，规则只写在 prompt 里 → 已修
- 位置: 新增 `scripts/scope_guard.py`；接入 `scripts/extract_records.py`（抽取端第五道闸门）与 `scripts/normalize.py` 的 `validate()`（入库端）
- 病根: 抽取是 LLM 单轮调用，prompt 里既列主题又要求排除，模型有概率两边规则都"沾"一点就放行；且 prompt 规则对 Agent 会话路径之外的手工 JSON 无效。
- 修法: 判定逻辑**单一来源**放 `scope_guard.py`（抽取端与入库端共用同一套信号表，避免口径漂移）；入库端是所有上游路径必经关口，在那里拦才是确定性保证。
- 影响: 食品类记录在入库前被拒收，并给出可读原因。

### C5 · 存量台账里已混入的食品类记录 → 已修（工具就绪）
- 位置: 新增 `scripts/flag_food_scope.py`
- 修法: 用同一套判定（`scope_guard.classify_scope`）扫存量，命中的标成 `verification_status=false_positive` —— **不删数据**（台账有对外引用，删除会让历史报告与推送正文里的 event_id 悬空），判错了用 `--unmark <event_id>` 撤回。默认只预览，`--apply` 才写库。
- 影响: 存量里的食安记录不再进日报"今日新增"，同时保留痕迹。

### C6 · 判据踩过的两个坑（留作回归防线）→ 已修
- **标签 ≠ 内容**: WTO SPS 通报的 `keywords` 字段里 "Food safety" 是 WTO 自己的**主题分类标签**（与 "Pesticides"/"Veterinary drugs" 同级），几乎每条动检通报都挂着它。拿它当食品信号会把真检疫通报**整片误剔**（自检实测：一条"植物检疫证书要求"通报因 kw=Food safety 被剔）。现判定只看**标题与产品字段**，不看 kw。
- **检疫信号只能是"检疫专有词"**: 「进口」「准入」「措施」这类两边都有的泛词留在检疫信号表里，会给食安记录开很大的豁免口子 —— 实测「宠物食品**进口准入**条件」就是这样被漏放的。现检疫信号只认检疫/疫区/有害生物/证书/口岸查验/通关/进境等专有词。
- 回归防线: `scripts/test_smoke.py` 的 `FoodScopeTests`（14 例）钉死上述全部行为，含"农药残留超标的检疫退货处置"这类**不得误杀**的用例。

---


- 体检频率: 每月一次或在出现生产事故后; 由本次负责人在本文件顶部更新"上次体检"日期。
- 优先级定义:
  - **高** — 已在生产或下一次 cron 必踩; 立即排期 (≤ 1 周)。
  - **中** — 生产偶发, 排期 (≤ 1 月)。
  - **低** — 优化项, 视精力而定; 不进生产事故响应通道。
- 修复闭环: 修复时从"未修复"移到"已修复"区, 保留位置/修法/影响三栏, 方便后续回归。
