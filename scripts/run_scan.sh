#!/usr/bin/env bash
# 疫见全球 · 定时扫描入口(crontab 调用)
#
# 用法: run_scan.sh [am|pm|policy] [--review-channel <渠道> | --broadcast]
#   am     晨扫(全量, 建议 06:30): 完整五段流程, 产出日报并推送; 周一自动附加 weekly 档源
#   pm     晚扫(增量, 建议 18:00): 仅官方源+核心病害, 完成后刷新当日日报
#   policy 政策扫(建议 07:30): 各国动植物检疫/进出口管控政策变化, 产出政策日报
#
# 推送范围(2026-10-20 钉钉误推事故后引入, 决定性)
# ------------------------------------------------------------------
# 此前推送范围写在 prompt 里让 Agent 临场二选一("渠道会话 → --review-channel,
# 定时任务 → --broadcast"), 而本脚本是 cron 与手动补跑**共用**的入口 —— 手动
# 补跑在 prompt 眼里就是"定时任务那条路", 于是 Agent 选了 --broadcast, 日报发
# 到了钉钉(2026-10-20 实测)。本脚本也确实**没有任何 REVIEW_CHANNEL 传递机制**。
#
# 现在推送范围由**发起方**声明, 并落盘成范围锁(data/reports/.push-scope/<日期>.lock),
# push_report.py 读锁执行, 不再采信 Agent 的临场判断:
#   --review-channel <渠道>  本轮来自该渠道会话 → 只发该渠道; 写 review 范围锁
#   --broadcast              本轮是定时任务     → 全量; 写 broadcast 范围锁
#   两者都不给               → 若是 cron 上下文自动按定时任务处理; 否则**本轮不推送**
#                             (只生成日报), 避免"忘了声明"被当成"发所有渠道"
#
# Hermes 调用方式由环境变量 HERMES_RUN_CMD 指定(模板, {PROMPT} 为占位符), 例:
#   HERMES_RUN_CMD='hermes run --prompt "{PROMPT}"'
# 未配置 HERMES_RUN_CMD 时, 退化为向已配置的推送渠道发送"待执行提醒"(范围同声明)。
# 环境变量自动加载自 ~/.hermes/.env(若存在)。
set -u

usage() {
  cat <<'EOF'
用法: run_scan.sh [am|pm|policy] [--review-channel <渠道> | --broadcast]
                  [--stage all|process|fetch] [--refetch]

  --review-channel <渠道>  本轮来自该渠道的会话, 只发该渠道, 等用户确认后才扩散
                          渠道取值: wechat | dingtalk | mail(也认企业微信/钉钉/邮箱)
  --broadcast              本轮是定时任务, 全量推送
  两者都不给                cron 上下文自动按定时任务处理; 其它上下文本轮不推送
  --stage fetch            只跑取数段(不加工不推送), 结束写 .fetch-done 幂等标记
  --refetch                清除当日取数标记强制重取(与幂等锁配对, 显式留痕)
  --only-group <N>         只跑第 N 块取数(每块约 6 源对; 小token测试用,
                          不写 .fetch-done, 不会挡住之后的正式取数; 仅 --agent 模式)
  --agent                  取数/加工退回 Agent 会话模式(默认: 确定性管线,
                          fetch_pages 零LLM取数 + extract_records 单轮微调用抽取)
EOF
}

MODE=""
SCOPE=""            # review | broadcast | none
SCOPE_CHANNEL=""
STAGE="all"         # all | process(policy 档: 跳过取数, 直接加工 data/raw 已有的存档)
                    #    | fetch (policy 档: 只跑取数段, 不加工不推送 —— 会话/人工补数入口)
REFETCH=0           # 1 = 清除当日 .fetch-done 标记, 无视幂等锁强制重取
ONLY_GROUP=""       # N = 只跑该块取数(小token测试/补单块; 仅 --agent 模式, 测试语义不写完成标记)
AGENT_MODE=0        # 1 = 取数/加工用 Agent 会话(旧路径); 0 = 确定性管线(P4 默认)
while [ $# -gt 0 ]; do
  case "$1" in
    am|pm|policy) MODE="$1"; shift ;;
    --review-channel)
      if [ $# -lt 2 ]; then echo "[错误] --review-channel 需要渠道参数"; usage; exit 2; fi
      SCOPE="review"; SCOPE_CHANNEL="$2"; shift 2 ;;
    --review-channel=*) SCOPE="review"; SCOPE_CHANNEL="${1#*=}"; shift ;;
    --broadcast) SCOPE="broadcast"; shift ;;
    --stage)
      if [ $# -lt 2 ]; then echo "[错误] --stage 需要参数(all|process|fetch)"; usage; exit 2; fi
      STAGE="$2"; shift 2 ;;
    --stage=*) STAGE="${1#*=}"; shift ;;
    --only-group)
      if [ $# -lt 2 ]; then echo "[错误] --only-group 需要块号参数(≥1)"; usage; exit 2; fi
      case "$2" in ''|*[!0-9]*) echo "[错误] --only-group 只认正整数块号"; usage; exit 2 ;; esac
      [ "$2" -ge 1 ] || { echo "[错误] --only-group 从 1 起"; exit 2; }
      ONLY_GROUP="$2"; shift 2 ;;
    --only-group=*)
      _og="${1#*=}"
      case "$_og" in ''|*[!0-9]*) echo "[错误] --only-group 只认正整数块号"; usage; exit 2 ;; esac
      [ "$_og" -ge 1 ] || { echo "[错误] --only-group 从 1 起"; exit 2; }
      ONLY_GROUP="$_og"; shift ;;
    --refetch) REFETCH=1; shift ;;
    --agent) AGENT_MODE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1"; usage; exit 2 ;;
  esac
done
# 无参数不再默认 am(2026-10-24 修复): 原实现静默按 am 起一轮真实扫描 ——
# 手滑/写错参数的后果是"直接烧一轮 token", 与本仓库 fail-closed 取向相反。
#忘了指定模式的后果必须是"没跑"(马上发现), 而不是"跑了个没料到的模式"。
if [ -z "$MODE" ]; then
  echo "[错误] 未指定模式(am|pm|policy)。"
  usage
  exit 2
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON_BIN:-python3}"

# 调用方显式给的值**优先于** ~/.hermes/.env(后者只是默认配置源)。
# 10-22 实测踩到: source .env 会把外部传入的 HERMES_RUN_CMD 等覆盖掉,
# 于是"用空跑批验证一下"实际上启动了真扫描(两个 Agent 抢资源)。
# 2026-10-24 二级测试再踩同类坑: STAGE_FETCH_TIMEOUT=600 被 .env 的 1200
# 覆盖 —— 想收紧单轮超时做小规模测试, 实际跑了整整 20 分钟。阶段超时同入
# 保护名单。所以先记下调用方给的值, source 之后再还原。
_caller_run_cmd="${HERMES_RUN_CMD-__unset__}"
_caller_health="${HERMES_HEALTH_CMD-__unset__}"
_caller_timeout="${SCAN_TIMEOUT-__unset__}"
_caller_gw_wait="${GATEWAY_WAIT-__unset__}"
_caller_tz="${SCAN_TZ-__unset__}"
_caller_fetch_to="${STAGE_FETCH_TIMEOUT-__unset__}"
_caller_process_to="${STAGE_PROCESS_TIMEOUT-__unset__}"
[ -n "${HOME:-}" ] && [ -f "$HOME/.hermes/.env" ] && . "$HOME/.hermes/.env"
# ePing key 要传给子进程(fetch_eping.py 读 os.environ): 上面的 source 未 set -a,
# shell 变量不导出 —— 2026-10-31 实测挂接点检查到 key、python 却拿不到。
# 只显式 export 这一个键(与 fetch_eping._load_env_key 双保险)。
[ -n "${EPING_API_KEY:-}" ] && export EPING_API_KEY
[ "$_caller_run_cmd" = "__unset__" ] || export HERMES_RUN_CMD="$_caller_run_cmd"
[ "$_caller_health" = "__unset__" ] || export HERMES_HEALTH_CMD="$_caller_health"
[ "$_caller_timeout" = "__unset__" ] || export SCAN_TIMEOUT="$_caller_timeout"
[ "$_caller_gw_wait" = "__unset__" ] || export GATEWAY_WAIT="$_caller_gw_wait"
[ "$_caller_tz" = "__unset__" ] || export SCAN_TZ="$_caller_tz"
[ "$_caller_fetch_to" = "__unset__" ] || export STAGE_FETCH_TIMEOUT="$_caller_fetch_to"
[ "$_caller_process_to" = "__unset__" ] || export STAGE_PROCESS_TIMEOUT="$_caller_process_to"

# 抽取通道(2026-11-18 性能事故后引入)。抽取段不再走 hermes CLI:
#   · 直连 Anthropic 兼容端点 → 无工具、无仓库上下文注入、无 CLI 启动开销;
#   · 模型显式钉死 → 不吃 ~/.hermes/config.yaml 的全局默认(11-16 全局模型一换,
#     64 份抽取的耗时从 7 分钟涨到 36 分 45 秒, 仓库里毫无记录);
#   · 6 路并发 → 64 份推算约 1~2 分钟。
# 回滚开关(不需要改代码): EXTRACT_BACKEND=cli + EXTRACT_WORKERS=1。
export EXTRACT_BACKEND="${EXTRACT_BACKEND:-auto}"
export EXTRACT_MODEL="${EXTRACT_MODEL:-MiniMax-M3.1-Flash}"
export EXTRACT_WORKERS="${EXTRACT_WORKERS:-6}"
export EXTRACT_MAX_TOKENS="${EXTRACT_MAX_TOKENS:-8000}"
export EXTRACT_TIMEOUT="${EXTRACT_TIMEOUT:-90}"
export EXTRACT_API_BASE_URL="${EXTRACT_API_BASE_URL:-https://api.minimaxi.com/anthropic}"
export EXTRACT_API_KEY_ENV="${EXTRACT_API_KEY_ENV:-MINIMAX_CN_API_KEY}"
# 跨天补抽(2026-11-18): EXTRACT_CARRY_DAYS=0 可一键关闭。
export EXTRACT_CARRY_DAYS="${EXTRACT_CARRY_DAYS:-3}"
export EXTRACT_CARRY_MAX="${EXTRACT_CARRY_MAX:-20}"
export EXTRACT_CARRY_MAX_ATTEMPTS="${EXTRACT_CARRY_MAX_ATTEMPTS:-3}"
# 跨天已拒记忆(2026-12-19): 近 7 天已有 ≥2 个日子被判非政策的同一文档不再重判
# (省掉约三分之一的重复调用)。EXTRACT_REJECT_MEMORY_DAYS=0 一键关闭; HITS 不要调
# 成 1 —— 「拒过一次就跳」会压掉靠第二次判定救回的真政策(哈萨克斯坦 Add.1 实证,
# 见 extract_records.py 该常量的说明)。
export EXTRACT_REJECT_MEMORY_DAYS="${EXTRACT_REJECT_MEMORY_DAYS:-7}"
export EXTRACT_REJECT_MEMORY_HITS="${EXTRACT_REJECT_MEMORY_HITS:-2}"

# 抽取通道的 key 必须**显式 export**。上面的 source(第 108 行)没带 set -a,
# 变量只是 shell 变量, **不会传进 python3 子进程** —— 生产实测(2026-11-18 上线当场):
# source 之后当前 shell 里 MINIMAX_CN_API_KEY 有值(长度 125), 但子进程
# os.environ 里查不到, 加 set -a 才看得到。不 export 的话直连通道拿不到 key →
# 静默回落 CLI 兜底(刚淘汰的慢路径), 改造等于没生效且日志上看不出来。
# 与 EPING_API_KEY 的处理是同一套纪律(见第 112 行)。
export "$EXTRACT_API_KEY_ENV" 2>/dev/null || \
  echo "[警告] EXTRACT_API_KEY_ENV='$EXTRACT_API_KEY_ENV' 不是合法变量名, 直连通道不可用"

# 数据根目录: 与 normalize.py / report.py / push_*.py 保持同一来源。
# 2026-10-22 审计发现: 产物校验曾把路径写死成 "$REPO/data/reports/...", 而其余脚本
# 一律读 EPIDEMIC_DATA_DIR。README 教生产设 EPIDEMIC_DATA_DIR=/opt/global-epidemic-ai/data,
# 一旦照做, Agent 的日报落在 $EPIDEMIC_DATA_DIR 而校验盯着 repo 内 —— 跑批**必然**报
# "缺少: 日报Markdown" 并退出 1, 即 100% 失败。现在统一走 DATA_DIR。
DATA_DIR="${EPIDEMIC_DATA_DIR:-$REPO/data}"

# 生产 VPS 系统时区是 Etc/UTC, 而 cron 按 Asia/Shanghai 触发。若不显式固定,
# `date +%F` 取到 UTC 日期, 北京时间早间跑批会整体错一天(2026-10 实测: 10-15
# 的扫描产出 2026-10-14-* 报告, 且 report.py 缺 --date 时回退到 UTC 今天)。
export TZ="${SCAN_TZ:-Asia/Shanghai}"
SCAN_DATE="$(date +%F)"

# ---- 当日国别/源清单(2026-10-24 引入, 取数段 token 减量的关键一环) ----
# 实测(10-24 state.db): 取数段 prompt 原先让 Agent 自己读 sources.yaml/SKILL.md,
# Agent 临场 read_file 了 58KB 的 AGENTS.md + 16KB 的 SKILL.md —— 全量进上下文
# 且逐轮重发, 是单轮消耗 65k→200k 的主因之一。改为跑批前把**当天相关**的
# 国别/源入口确定性渲染成 ~30 行注入, 取数段不再需要读任何仓库文件。
# 渲染失败(sources.yaml 格式漂移)时退回"允许读 sources.yaml"的旧指令, 不阻塞跑批。
COUNTRY_BLOCK="$("$PY" "$REPO/scripts/scan_targets.py" --date "$SCAN_DATE" 2>/dev/null || true)"
if [ -n "$COUNTRY_BLOCK" ]; then
  # 与 HEALTH_BLOCK 同款清洗: 注入内容可能含 ASCII 双引号/反引号/$(源名/URL),
  # 这些字符经 eval 拼进 hermes -z 会切断引号(10-23 实测), 一律替换/剔除。
  COUNTRY_BLOCK="$(printf '%s' "$COUNTRY_BLOCK" | sed -e 's/"/」/g' -e 's/`//g' -e 's/\$//g')"
else
  COUNTRY_BLOCK="(当日清单渲染失败 —— 本轮允许读 config/sources.yaml 的 policy_watch_countries 段自行确定当日国别)"
fi

# 保守判定"本轮是不是 cron 触发的"。
# 刻意**不把 systemd 算进来**: Hermes 若以 systemd 服务运行, 它拉起的子进程也带
# systemd 祖先, 那样手动/渠道触发的扫描会被误判成定时任务 —— 正是 10-20 事故形态。
_is_cron_context() {
  local pid=$$ ppid comm
  for _ in 1 2 3 4 5 6 7 8; do
    ppid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')"
    [ -z "$ppid" ] && return 1
    case "$ppid" in *[!0-9]*) return 1 ;; esac
    [ "$ppid" -le 1 ] && return 1
    comm="$(ps -o comm= -p "$ppid" 2>/dev/null | tr -d ' ')"
    case "$comm" in cron|crond) return 0 ;; esac
    pid="$ppid"
  done
  return 1
}

if [ -z "$SCOPE" ]; then
  if _is_cron_context; then
    SCOPE="broadcast"
    SCOPE_SOURCE="cron自动识别"
  else
    SCOPE="none"
    SCOPE_SOURCE="未声明(非定时任务上下文)"
  fi
else
  SCOPE_SOURCE="显式参数"
fi

# --stage fetch 只取数不加工不推送(2026-10-24): 给会话/人工一个**带看护的补数入口** ——
# 它同样享受超时看护/幂等锁/预算刹车, 而不是让调用方自己拼 hermes -z 裸奔。
# 因此强制 scope=none: 不写范围锁、不携带推送指令, 推送范围声明对本轮无意义。
if [ "$MODE" = "policy" ] && [ "$STAGE" = "fetch" ] && [ "$SCOPE" != "none" ]; then
  echo "[WARN] --stage fetch 本轮不加工不推送, 推送范围声明被忽略(scope 强制 none)。"
  SCOPE="none"
  SCOPE_SOURCE="--stage fetch(只取数)"
fi

# 显式 --broadcast 也必须发生在 cron 上下文里(2026-10-20 事故后加固):
# 手动补跑/渠道会话触发时, run_scan.sh 与 cron 走的是同一个入口 —— 允许它自称
# 定时任务, 就等于把"谁发起的"这个判断权又交回给了调用方, 10-20 的钉钉误推
# 正是这么来的。人工运维确需全量补发, 走 push_scope.py 显式声明(见下方报错提示)。
if [ "$SCOPE" = "broadcast" ] && ! _is_cron_context; then
  echo "[错误] 全量推送只能由 cron 调度声明, 本轮不是 cron 上下文(手动/渠道会话触发), 已拒绝。"
  echo "       10-20 事故正是'手动补跑被当成定时任务'导致日报发到了钉钉。"
  echo "       · 渠道会话(先在原渠道完成, 确认后再扩散):"
  echo "         scripts/run_scan.sh $MODE --review-channel <渠道>"
  echo "       · 人工运维确需全量补发(人已确认扩散):"
  echo "         python3 scripts/push_scope.py --date $SCAN_DATE --broadcast --source manual:运维补发"
  echo "         python3 scripts/push_report.py --date $SCAN_DATE --broadcast"
  exit 2
fi

# ---- 声明本轮推送范围(落盘成范围锁) ----
# push_scope.py 会校验渠道名: 认不出就报错退出, 绝不静默当成"没设闸门"。
# 布防标记必须在 case **之前**初始化(set -u 下 EXIT trap 函数要读它)。
# 2026-10-24 修复: 原先初始化写在 case 结束之后, 把 broadcast 分支刚设的 1
# 无条件清零 —— EXIT trap 撤锁在任何退出路径上都空转, 残锁保护形同虚设。
_BROADCAST_ARMED=0
case "$SCOPE" in
  broadcast)
    # 全量推送时清掉可能残留的 REVIEW_CHANNEL: 它与 --broadcast 互斥,
    # .env 里若留着调试用的值会让定时推送直接报错停摆。
    unset REVIEW_CHANNEL
    "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --broadcast \
      --source "run_scan.sh:$MODE:$SCOPE_SOURCE" || exit 1
    # 锁已写下: 从这一刻起, 任何非正常退出都要靠 EXIT trap 把它撤掉。
    _BROADCAST_ARMED=1
    PUSH_INSTRUCTION="推送: 执行 python3 scripts/push_report.py --date $SCAN_DATE --broadcast (本轮是定时任务, 全量范围已声明并写入范围锁; 不要自行判断渠道, 不要改用 --review-channel)。"
    ;;
  review)
    if [ -z "$SCOPE_CHANNEL" ]; then
      echo "[错误] --review-channel 需要渠道参数(wechat | dingtalk | mail)"
      exit 2
    fi
    "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" \
      --review-channel "$SCOPE_CHANNEL" --source "run_scan.sh:$MODE:$SCOPE_SOURCE" || exit 1
    # 把渠道真正传给下游: push_report.py 的 REVIEW_CHANNEL 环境变量兜底,
    # Agent 即便漏写 --review-channel 参数, 也只会发这个渠道(范围锁兜底)。
    export REVIEW_CHANNEL="$SCOPE_CHANNEL"
    SCOPE_LABEL="$("$PY" "$REPO/scripts/push_scope.py" --print-label \
      --review-channel "$SCOPE_CHANNEL")" || exit 1
    PUSH_INSTRUCTION="推送: 执行 python3 scripts/push_report.py --date $SCAN_DATE --review-channel $SCOPE_CHANNEL (本轮来自 $SCOPE_LABEL 会话, 只允许发该渠道, 范围锁已写入, 脚本会强制执行; 严禁 --broadcast)。等用户在 $SCOPE_LABEL 确认后, 再执行 python3 scripts/push_report.py --date $SCAN_DATE --review-approved 发完其余渠道。"
    ;;
  none)
    # 不动 REVIEW_CHANNEL: 它若已被声明(渠道会话), 推送最多也只是"发那一个渠道",
    # 属安全收窄; 清掉反而会让用户的渠道会话收不到日报(多一次手动指定)。
    echo "[WARN] 本轮未声明推送范围(非 cron 上下文, 也没给 --review-channel/--broadcast)。"
    echo "       本轮**不扩散**: 严禁 --broadcast。若本轮由用户在某个渠道发起, 只能发"
    echo "       该渠道(见下方推送指令); 否则只生成日报不推送。"
    echo "       定时任务请在 crontab 里显式加 --broadcast。"
    PUSH_INSTRUCTION="推送: 本轮未声明推送范围, **严禁 --broadcast**(全量推送只能由定时任务路径声明)。若本轮由用户在某个渠道发起, 只能发那个渠道: 执行 python3 scripts/push_report.py --date $SCAN_DATE --review-channel <渠道>; 若本轮与任何渠道会话无关, 就只生成日报, 不要推送。"
    ;;
esac

# ---- 广播锁生命周期: 只有本轮真正跑完才保留 ----
# 10-22 审计发现(红线): 撤销逻辑原先只挂在"产物校验 MISSING"这一条分支上。
# 于是**其它所有提前退出**都会把 broadcast 锁留在盘上, 且它 60 分钟内一直放行全量推送:
#   · 网关预检不就绪直接 exit 1(run_scan.sh 的 GATEWAY_WAIT 分支)
#   · 脚本被 SIGTERM/SIGKILL/OOM 杀掉
#   · 任何以后新增的 exit 1 分支
# 这正是 10-20 钉钉误推事故的重演路径, 只是触发点从"跑批没跑完"换成"网关抖动"。
# 现在改成 EXIT trap: 只要本轮没走到"done", 退出(含超时/信号/预检失败)一律撤销。
_revoke_broadcast_lock() {
  if [ "$SCOPE" = "broadcast" ] && [ "$_BROADCAST_ARMED" = "1" ]; then
    if "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --clear >/dev/null 2>&1; then
      echo "[$(date '+%F %T')] run_scan: 本轮未正常完成, 已撤销全量声明(不留残锁)"
    fi
  fi
}
trap _revoke_broadcast_lock EXIT
trap 'exit 143' INT TERM

case "$MODE" in
  am) PROMPT="生成 $SCAN_DATE 的政策监测日报: 仅检索外国政府动植物疫情管控政策变化, 完成政策抽取、核验、对华影响研判, 然后用 scripts/report.py --date $SCAN_DATE 生成 Markdown 政策日报(不要带 --excel/--docx: Excel 与 Word 按需人工生成, 跑批不产出)。$PUSH_INSTRUCTION" ;;
  pm) PROMPT="执行 $SCAN_DATE 的政策晚扫增量: 仅检索外国政府官方检疫/进出口政策变化, 对新增政策完成抽取、核验、影响研判, 然后用 scripts/report.py --date $SCAN_DATE 刷新当日 Markdown 政策日报(不要带 --excel/--docx: Excel 与 Word 按需人工生成, 跑批不产出)。$PUSH_INSTRUCTION" ;;
  policy)
    # 2026-10-22 结构修复(同日两轮实测失败驱动): 拆成两次独立调用。
    # run3: 检索到 49 条候选, 预算耗尽前 collect/normalize/risk/report 一步没跑。
    # run4: 加了"硬预算 + 边检索边入库"prompt, 落了 3 份存档, 但仍没走到入库与出报。
    # 结论: 单轮作业装不下"跨国检索 + 抽取 + 核验 + 研判 + 出报", 且 prompt 里的
    # 自然语言预算约束不住模型。所以取数与加工分成两段, 中间以 data/raw/<日期>/ 断点。
    #
    # 2026-10-22 深夜再修: 拆段后加工段冷启动要重读全部存档原文(~12 万 token 上下文),
    # 900s 预算当晚三轮实测全超时(旧单轮流程 10-11~10-21 每轮全程仅 3-7 分钟)。
    # 拆段把抽取成本转移成了"冷读全部原文"。恢复旧流程快的根本原因 —— 搜到一条、
    # 趁原文在手就地抽取: 取数段边存边写 extracted-policy.json, 加工段降级为轻收尾
    # (补漏 → 入库 → 研判 → 出报 → 推送)。
    # 2026-10-24 token 体检重写: f7ae1c4 前单轮流程 ~65k/轮, 拆段+纪律后实测
    # 200-250k/轮 —— 差距不在检索量, 在流程复杂度反噬: ①prompt 让 Agent 临场
    # read_file sources.yaml/SKILL.md(实测读了 58KB AGENTS.md + 16KB SKILL.md,
    # 全量进上下文逐轮重发); ②「边存边写」用 python 读改写整个 JSON, 每追加一条
    # 就把已增长的文件读回一次, 还打印整条记录「验证」(实测单次 execute_code
    # 输出 11KB, 红线 2KB 平均超标 50%); ③prompt 越写越长。本次: 当日清单预渲染
    # 注入(见上方 COUNTRY_BLOCK)、写盘全部改 JSONL 追加一行且不打印、严禁读仓库
    # 文件、prompt 本身瘦身。
    # 2026-10-24 P1 再修: 取数单作业不收敛(当天两轮 90/90、两轮 50/50 打满,
    # 打满即整轮作废)——按档位拆组逐个发起, 单组打满只废单组; 通道 HTTP 探测
    # 前移出 Agent(probe_channels.py 确定性预探, 治理后一轮仍有 26 terminal +
    # 25 execute_code 的探测/摘录调用)。模板内 @@COUNTRY_BLOCK@@ 由循环逐组替换。
    PROMPT_FETCH_TPL="执行 $SCAN_DATE 政策变化**取数阶段**(东八区)。只做两件事: 找政策原文存档 + 趁原文在手就地抽取。禁止入库/研判/出报/推送 —— 那是加工段的事。**所有规则都在本 prompt 里, 严禁 read_file 或 cat 任何仓库文件**(当日清单与通道探测结果已在下方注入, SKILL.md/AGENTS.md/scripts 都不需要读, 按本 prompt 字面执行)。
【本组国别与源清单】(当日通道已按档位拆组, 本轮只扫这一组; 清单外通道不扫、不用惦记, 别的组另有轮次)
@@COUNTRY_BLOCK@@
【纪律】
1) 通道探测已由脚本完成(见下方【通道探测结果】): [dead] 通道在 search-log.md 记一行状态后直接跳过, 不再花任何工具调用; 只对 [ok] 且可能有候选的通道继续。下方体检点名的死通道同样照指示跳过或复检一次。仅当下方**没有**【通道探测结果】时才自行批次化探测: 一个 bash for 循环一次探完, 每通道 curl -m 5 -sL -o /dev/null -w '%{http_code} 地址'(地址即 url), 只看汇总状态清单。
2) 抓任何页面**先落盘**(collect.py 或 curl -o), 需要判断内容时只用 python3 scripts/snip.py <存档文件> --grep <关键词>(脚本硬性只回显 ≤2KB); 严禁把整页正文留在对话里; 单次工具输出超过 8KB 即违规。
3) web_search 本段不超过 15 次; 同一工具连败 2 次就换; 浏览器失败就弃用浏览器。
4) WTO ePing 只走列表页: 行式列表存盘后用 python3 scripts/parse_eping.py <列表文件> --days 7 预筛, 只对窗口内条目下载, PDF 直链就在列表行里不要自己拼。
5) 每找到一条**立刻**三步, 不留到收尾(2026-10-25 实测教训: Agent 把 13 条候选囤在对话里打算收尾统一存档, 50 轮打满只留下文本清单、0 条落盘):
   ① 存档: python3 scripts/collect.py --url <直链> --title <标题>;
   ② 候选: python3 scripts/jsonl_append.py data/raw/$SCAN_DATE/candidates.jsonl title=<标题> url=<直链> country_en=<英文国名> publish_date=<YYYY-MM-DD> source_name=<源> brief=<一句话> —— 脚本只回执一行(ok +1), **不打印记录内容**; 参数值含空格用单引号括起;
   ③ 抽取: 先用 snip.py 从刚落盘的存档摘标题/发布日期/关键句, 再用 python3 scripts/jsonl_append.py data/raw/$SCAN_DATE/extracted-policy.jsonl 追加一行, 键值模板: record_type=policy title_cn=<中文标题> title_en=<英文标题> country_cn=<国名> country_en=<英文国名> policy_domain=<animal|plant|both|trade|measures> action_type=<收紧|放松|调整|恢复> event_date=<YYYY-MM-DD> effective_date=<YYYY-MM-DD> products=<英文逗号分隔> summary_cn=<中文摘要> source.tier=<1|3> source.name=<源名> source.url=<直链> source.publish_date=<YYYY-MM-DD> source.quote=<≤120字逐字摘录> —— 原文没有的信息留空(存 null), **不打印记录内容**。
   **进度自检**: 扫到第 3 个通道时 data/raw/$SCAN_DATE/ 下必须已有存档文件 —— 没有就说明你在囤积候选, 立即停下先把已找到的存档入库再继续。本轮结束前清单里的候选若还没存档, 视为未完成。
   写完不回读、不打印验证 —— 记录对不对由加工段 normalize 校验兜底。
6) 每条必须有 source.url 与 source.quote(≤120 字, 逐字摘自存档文件); source.publish_date 用页面自己的发布日期, 不得用抓取日; 原文没有的信息填 null, 严禁编造; 旧闻(超 7 天)与第三方站点不写入, 只在 search-log.md 记一行线索。
7) 单轮交付存档 ≤12 条(经 collect.py 落盘, 代码强制防穷举), 触顶或时间到立刻交卷, 剩余通道记进 search-log.md。
【交付】data/raw/$SCAN_DATE/ 下: 存档(html+meta) / candidates.jsonl / extracted-policy.jsonl / search-log.md(逐通道一行状态)。哪怕 0 条也要创建两个空的 .jsonl 文件。
【红线】严禁 --broadcast; 严禁穷举下载 PDF; 严禁第三方站点当 tier=1; 严禁运行 normalize/risk/report/push_report(抢跑会把 first_seen 记错日子)。"
    PROMPT_PROCESS="执行 $SCAN_DATE 政策变化**加工阶段**(东八区)。输入是本地文件, 不联网检索; 轻收尾, 正常几分钟。**严禁 read_file 或 cat 仓库规则文件**(SKILL.md/AGENTS.md/scripts), 用法都在本 prompt。
1) 主输入 data/raw/$SCAN_DATE/extracted-policy.jsonl(逐行 JSON)。对照 candidates.jsonl 找「已存档但未抽取」的漏条: 先看 search-log.md 是否已记为线索或不合格(第三方/旧闻), 确实漏抽的才用 python3 scripts/snip.py 摘该存档原文(硬性 ≤2KB), 再用 python3 scripts/jsonl_append.py data/raw/$SCAN_DATE/extracted-policy.jsonl <键值对> 补抽追加一行(键: record_type/title_cn/title_en/country_cn/country_en/policy_domain/action_type/event_date/effective_date/products/summary_cn/source.tier/source.name/source.url/source.publish_date/source.quote, 原文没有的留空存 null) —— **不要重读已抽取条目的原文, 不要打印记录内容**。两个清单都空或不存在时直接跳到第 4 步(仍要出报)。
2) 入库: python3 scripts/normalize.py --input data/raw/$SCAN_DATE/extracted-policy.jsonl --out data/events/$SCAN_DATE/ --db --max-age-days 7。tier=1 只认官方域名; 第三方站点整条拒收, 只在 search-log.md 记为线索。
3) 研判: 对已入库 verified 记录逐条写回四维与结论, 先用 python3 scripts/risk.py --list-pending 看缺哪些, 再逐条 python3 scripts/risk.py --event-id <id> --impact-type <约束|机会|中性> --china-relevance <直接涉及中国|间接影响|暂无明显关联> --action <...> --rationale <...> --dim trade=N --dim biosecurity=N --dim response=N --dim alignment=N。
4) 出报(无论几条都必须执行): python3 scripts/report.py --date $SCAN_DATE; 补写 data/raw/$SCAN_DATE/policy-findings.md。不要带 --excel/--docx —— Excel 与 Word 按需人工生成, 跑批不产出。
【红线】严禁 --broadcast; 严禁为了让日报好看而入库旧闻; 严禁编造 quote; **严禁联网检索与 collect.py 抓取新原文**(2026-10-25 实测: 空输入下加工 Agent 自发联网重做取数, 194 万折合白烧、50 轮打满 —— 本段只处理 data/raw/$SCAN_DATE/ 已有存档, 没有就直接出报, 日报显示 0 新增是诚实结果)。
$PUSH_INSTRUCTION"
    PROMPT="$PROMPT_PROCESS" ;;
  *) echo "用法: $0 [am|pm|policy] [--review-channel <渠道> | --broadcast]"; exit 2 ;;
esac

# 周一晨扫: 附加 weekly 档源(EPPO / IPPC / 沙漠蝗旬报等)
if [ "$MODE" = "am" ] && [ "$(date +%u)" = "1" ]; then
  PROMPT="$PROMPT(今天是周一: 请一并检查 sources.yaml 中 weekly 档位的周更源)"
fi

STAMP="$(date '+%F %T')"
echo "[$STAMP] run_scan mode=$MODE date=$SCAN_DATE tz=$TZ scope=$SCOPE src=$SCOPE_SOURCE start"
cd "$REPO"  # agent 依赖仓库相对路径(config/sources.yaml, scripts/*)

# ---- 跑批开始的时间戳: 产物新鲜度判定用(同名文件可能是上一轮留下的) ----
SCAN_START_EPOCH="$(date +%s)"

# 产物是否"这一轮才生成的": 存在、非空、且 mtime 不早于跑批开始。
_fresh() {
  [ -s "$1" ] || return 1
  local m
  m="$(stat -c %Y "$1" 2>/dev/null)" || return 1
  [ "$m" -ge "$SCAN_START_EPOCH" ] || return 1
  return 0
}

if [ -n "${HERMES_RUN_CMD:-}" ]; then
  # ---- 网关健康预检(2026-10-22 加固) ----
  # 10-20 实测: cron 恰好撞上网关重启(Gateway draining), 整轮扫描 8 秒就废了。
  # 跑批前先探一次; 不就绪就短暂等待后重试(重启窗口通常几十秒),
  # 一直不就绪就明确失败退出 —— 而不是把一整轮扫描耗在必然失败的重试上。
  HEALTH_CMD="${HERMES_HEALTH_CMD:-hermes status}"
  if command -v hermes >/dev/null 2>&1; then
    GATEWAY_WAIT="${GATEWAY_WAIT:-180}"
    WAITED=0
    while :; do
      GW_LINE="$(timeout -k 5 20 $HEALTH_CMD 2>&1 | grep -E 'Gateway:' | head -1)"
      if [ -z "$GW_LINE" ]; then
        echo "[$(date '+%F %T')] 网关状态无法解析, 跳过预检继续"
        break
      fi
      case "$GW_LINE" in
        *"not running"*|*"draining"*|*"stopped"*|*"failed"*|*unavailable*)
          if [ "$WAITED" -ge "$GATEWAY_WAIT" ]; then
            echo "[失败] 网关在 ${GATEWAY_WAIT}s 内始终不就绪($GW_LINE), 本轮放弃。"
            echo "       10-20 实测: 撞上网关重启(Gateway draining)时整轮扫描直接废掉。"
            exit 1
          fi
          sleep 15
          WAITED=$((WAITED + 15))
          echo "[$(date '+%F %T')] 网关未就绪($GW_LINE), 等待重试... ${WAITED}s/${GATEWAY_WAIT}s"
          ;;
        *) break ;;   # running / 解析不出关键字 → 视为就绪, 不拦
      esac
    done
  else
    echo "[WARN] 找不到 hermes 命令, 跳过网关健康预检"
  fi

  # ---- 看门狗: 跑批超时直接终止 ----
  # 10-22 实测: 检索阶段卡死 44 分钟(web_search 撞单轮上限, Agent 反复重试到
  # 自行放弃), 白烧 40 多分钟 CPU。给硬上限, 超时即 kill 并报失败。
  #
  # 2026-10-22 结构修复: policy 档拆成**两次独立 Hermes 调用**。
  # 实测(同日两轮, run3/run4)单轮作业无论 prompt 怎么写都会失败: Agent 把整轮
  # 预算都花在检索上, normalize/risk/report 一步都跑不到 —— run3 拿到 49 条候选、
  # run4 落了 3 份存档, 两轮都是 0 入库、0 日报。prompt 里的"硬预算"是自然语言,
  # 约束不住模型。拆开后每段各自独立计时、独立收尾:
  #   fetch   段 = 上网(批次化探测+落盘) + collect.py 存档 + 就地抽取(从存档
  #               文件摘录) + search-log/candidates/extracted-policy 边存边写
  #               (不入库、不出报)
  #   process 段 = 只读 extracted-policy.json 补漏 -> 入库 -> 研判 -> 出报(不联网)
  # process 段输入是本地文件, 体量可控, 必然跑得完; fetch 段超时也不影响已存档数据。
  SCAN_TIMEOUT="${SCAN_TIMEOUT:-2400}"
  FETCH_TIMEOUT="${STAGE_FETCH_TIMEOUT:-1500}"
  PROCESS_TIMEOUT="${STAGE_PROCESS_TIMEOUT:-900}"
  _run_agent() {
    # $1=超时秒数 $2=prompt
    eval "timeout -k 30 $1 ${HERMES_RUN_CMD/\{PROMPT\}/$2}"
  }

  # ---- 孤儿 turn 终止(2026-10-23, 受控实验驱动) ----
  # `hermes -z` 只是把 prompt 经 websocket 提交给网关, turn 由网关守护进程执行;
  # timeout 杀掉的 CLI 只是断开 ws, 网关侧照跑到 max_turns —— 10-22 实测孤儿跑满
  # 90 轮(~8M token), 10-23 取数段孤儿超时后仍多跑并抢跑 normalize。网关没有按
  # 会话终止的 CLI(pause 只挡新 turn, sessions 无 stop, 控制套接字无 interrupt
  # 动词), 看门狗又是"不活动"触发 —— 活跃的孤儿永远打不断。唯一确定性手段是
  # restart: restart_drain_timeout=0 立即硬中断所有在跑 turn; 被中断会话按
  # Hermes 语义"下条消息续跑", 用户微信在途消息只是晚点回, 影响有限。
  # SCAN_ORPHAN_RESTART=0 可关闭。
  _abort_gateway_orphans() {
    [ "${SCAN_ORPHAN_RESTART:-1}" = "1" ] || return 0
    command -v hermes >/dev/null 2>&1 || return 0
    echo "[$(date '+%F %T')] [孤儿清理] 阶段被 timeout 终止, 网关侧 turn 仍在跑 —— 重启网关硬中断"
    # 600s 上限: 实测重启 ~164s(新进程启动慢), CLI 内部对"在跑 turn+drain"的等待
    # 上限是 2745s —— 套壳防极端情况挂住整轮 cron(重启本身是 systemctl 级, 超时
    # 杀掉的只是等待进程, 重启仍会完成)。
    if timeout -k 30 600 hermes gateway restart >/dev/null 2>&1; then
      echo "[$(date '+%F %T')] [孤儿清理] 网关已重启"
    else
      echo "[WARN] 网关重启命令未按时返回(重启可能仍在后台进行), 继续就绪等待"
    fi
    # 后续加工段要立刻用网关, 就绪等待(与预检同款判定; 实测启动最慢 ~165s)
    _waited=0
    _ready=0
    while [ "$_waited" -lt 180 ]; do
      _gw="$(timeout -k 5 20 hermes status 2>&1 | grep 'Gateway:' | head -1)"
      case "$_gw" in
        *"✓ running"*) _ready=1; break ;;
      esac
      sleep 5
      _waited=$((_waited + 5))
    done
    if [ "$_ready" -eq 1 ]; then
      echo "[$(date '+%F %T')] [孤儿清理] 网关就绪(等待 ${_waited}s)"
    else
      echo "[WARN] 网关重启后 ${_waited}s 仍未就绪, 下一段大概率失败 —— 这轮算废, 靠产物校验兜底"
    fi
  }

  if [ "$MODE" = "policy" ] && [ -n "${PROMPT_FETCH_TPL:-}" ]; then
    # ---- 取数幂等锁 + 预算刹车(2026-10-24 token 爆量事故后引入) ----
    # 10-24 现场: 6 条存档 09:39 已全部落盘, 之后 12:50/13:54/14:55 三轮重复取数
    # 零新增, ~126 万输入 token + 3200 万 cache 读白烧, 当日 Token Plan 打穿(429)。
    # 两道闸: ①.fetch-done 标记 —— 当日取数已交付(rc=0 或已有存档)就不再重跑,
    # 强制重取必须显式 --refetch; ②token_budget.py —— 东八区当日 Hermes 消耗
    # 达到预算就不再启动新取数, 本轮降级为"只加工已有存档"(数据不丢, 损失止于增量)。
    FETCH_DIR="$DATA_DIR/raw/$SCAN_DATE"
    FETCH_DONE="$FETCH_DIR/.fetch-done"
    FETCH_SKIP=""
    FETCH_RAN=0
    FRC=0
    if [ "$STAGE" != "process" ]; then
      echo "[$(date '+%F %T')] 预算检查(东八区当日 Hermes 消耗):"
      if ! "$PY" "$REPO/scripts/token_budget.py" --date "$SCAN_DATE"; then
        FETCH_SKIP="budget"
        mkdir -p "$FETCH_DIR" 2>/dev/null || true
        printf -- '- 预算刹车: 东八区当日 Hermes 消耗已达上限, 本轮跳过取数(%s)\n' \
          "$(date '+%F %T')" >> "$FETCH_DIR/search-log.md" 2>/dev/null || true
      fi
      if [ -z "$FETCH_SKIP" ] && [ "$REFETCH" = "1" ]; then
        rm -f "$FETCH_DONE"
        echo "[$(date '+%F %T')] --refetch: 已清除当日取数标记, 本轮强制重取"
      fi
      if [ -z "$FETCH_SKIP" ] && [ -f "$FETCH_DONE" ]; then
        # 标记里带 fetch_rc: 上一轮取数**失败**时不能按「已完成」跳过 ——
        # 否则当天后续轮次全部只加工旧存档, 国别源静默失明一整天(2026-11-20
        # 巡检实证: 标记只被写、从不被读, 失败轮照样留下"已完成"标记)。
        DONE_RC="$(sed -n 's/^fetch_rc=//p' "$FETCH_DONE" 2>/dev/null | head -1 | tr -d '[:space:]')"
        if [ -n "$DONE_RC" ] && [ "$DONE_RC" != "0" ]; then
          echo "[严重] 当日取数标记显示上一轮取数失败(fetch_rc=$DONE_RC) —— 不按「已完成」跳过, 本轮重取"
          rm -f "$FETCH_DONE" 2>/dev/null || true
        else
          FETCH_SKIP="fetched"
          echo "[INFO] 当日取数已完成, 标记内容:"
          sed 's/^/       /' "$FETCH_DONE" 2>/dev/null || true
        fi
      fi
      if [ -n "$FETCH_SKIP" ]; then
        echo "[WARN] 跳过取数段(原因: $FETCH_SKIP), 直接用 data/raw/$SCAN_DATE/ 已有存档加工。"
        echo "       如确需重取: scripts/run_scan.sh policy --refetch"
      elif [ "$AGENT_MODE" != "1" ]; then
      # ---- P4 确定性取数(2026-10-25 起默认): 零 LLM ----
      # 设计目标(用户约束: 全链路 ≤10 分钟)与依据: Agent 取数对「轮次上限」与
      # 「Token Plan 耗尽(429)」任一死法都是整轮全损(10-25 三连败实证: 50/50
      # 打满 0 落盘 / 空输入抢跑 / 429 切断), 确定性取数把这两种风险从取数段
      # 整体移除 —— 预探复用 + curl 并行抓入口页 + 日期窗口过滤 + collect 存档,
      # 全程零 token, 失败只影响单源(逐源留痕 search-log)。
      if [ -n "$ONLY_GROUP" ]; then
        echo "[WARN] --only-group 仅 --agent 模式有意义(确定性取数无分块), 已忽略。"
      fi
      # ---- 取数内核(2026-10-29 引入 urlwatch 内核) ----
      # 新内核(policy_fetch.py): 条件请求(ETag/304) + 关注面指纹判定 —— 未变的
      # 页面不再重复下载, 也不进 LLM 抽取(直击 10-24 token 爆量与 10-28 大 head
      # 页面全军覆没两条老账)。产出与旧取数器同构: 落盘契约(*.meta.json 成对
      # 落盘)与配额口径(collect.count_archives)完全一致, 下游一行不改。
      # POLICY_FETCH_ENGINE=legacy 可一键回退旧取数器取基线/排障, 逐日对照无
      # 差异后再删旧分支。
      case "${POLICY_FETCH_ENGINE:-new}" in
        legacy) FETCH_ENGINE=legacy ;;
        *)      FETCH_ENGINE=new ;;
      esac
      echo "[$(date '+%F %T')] 阶段 1/2 确定性取数(内核=$FETCH_ENGINE, 零 LLM)"
      FETCH_RAN=1
      # 清掉上一轮遗留的状态汇总: 本轮没跑出新的 fetch-status.json 时, 绝不能拿
      # 陈旧文件判本轮成败(2026-10-29 修复 P2)。否则两种误判都会发生:
      #   ① legacy 回退取基线时读到上一轮的「全挂」结论 → 本轮被误伤中止;
      #   ② 本轮取数崩了(没写状态文件)时沿用上一轮结论 → 闸门放行。
      rm -f "$FETCH_DIR/fetch-status.json" 2>/dev/null || true
      # ---- 国别取数**本轮自己的**存档数(2026-11-20 巡检闭环, 高危) ----
      # 闸门里的「0 存档」原先数的是整个 data/raw/<日期>/ 目录里的 *.meta.json ——
      # 而 ePing / EUR-Lex 的存档落在**同一个目录**。于是国别取数崩溃(rc≠0)时,
      # 只要 ePing 存了 ≥1 条, 计数就 >0 → 失败闸门不触发 → 照常出报并推送一份
      # 只有 ePing 通报的残缺日报; 同一时刻还会写下"已完成"标记(标记里的 fetch_rc
      # 无人读)→ 当天后续轮次全部跳过取数 → **47 个国别源当天静默失明**。
      # 修法: 取数前后各数一次, 差值 = 国别取数自己这一轮的产出(与 ePing/EUR-Lex
      # 无关); ePing/EUR-Lex 在其后运行, 它们的存档不计入这个差值。
      FETCH_ARCH_BEFORE="$(find "$FETCH_DIR" -maxdepth 1 -type f -name '*.meta.json' 2>/dev/null | wc -l | tr -d ' ')"
      case "$FETCH_ARCH_BEFORE" in ''|*[!0-9]*) FETCH_ARCH_BEFORE=0 ;; esac
      if [ "$FETCH_ENGINE" = "legacy" ]; then
        "$PY" "$REPO/scripts/fetch_pages.py" --date "$SCAN_DATE"
      else
        "$PY" "$REPO/scripts/policy_fetch.py" --date "$SCAN_DATE"
      fi
      FRC=$?
      FETCH_ARCH_AFTER="$(find "$FETCH_DIR" -maxdepth 1 -type f -name '*.meta.json' 2>/dev/null | wc -l | tr -d ' ')"
      case "$FETCH_ARCH_AFTER" in ''|*[!0-9]*) FETCH_ARCH_AFTER=0 ;; esac
      FETCH_ARCHIVES_N=$((FETCH_ARCH_AFTER - FETCH_ARCH_BEFORE))
      [ "$FETCH_ARCHIVES_N" -lt 0 ] && FETCH_ARCHIVES_N=0
      echo "[$(date '+%F %T')] 确定性取数结束 rc=$FRC 国别本轮存档=$FETCH_ARCHIVES_N"
      # 取数状态终检输入: 区分「全挂」与「安静日」(known-issues H20)。
      # 判定依据是**本轮**取数的成败, 不是状态文件存不存在(2026-10-29 修复 P0):
      #   ① 取数段非零退出 → 取数失败(崩了/被 kill/参数错), 0 存档不是安静日;
      #   ② 本轮跑完但存活源 0 → 基础设施故障。
      # 原实现只认「fetch-status.json 存不存在」, 取数器崩在写状态文件之前时
      # 闸门放行 → 空输入短接把「取数失败」当成「今日没有新政策」出了 0 条日报
      # 还按范围锁推送出去 —— 正是 H20 要消灭的形态, 只是换了触发原因。
      FETCH_INFRA=0
      FETCH_FAILED=0
      if [ "$FRC" -ne 0 ]; then
        FETCH_FAILED=1
        echo "[严重] 取数段失败(rc=$FRC) —— 不是安静日, 不得推送「今日无新增」"
      fi
      if [ "$FETCH_ENGINE" = "new" ] && [ -f "$FETCH_DIR/fetch-status.json" ]; then
        if ! "$PY" "$REPO/scripts/policy_fetch.py" --status-only --date "$SCAN_DATE" >/dev/null 2>&1; then
          FETCH_INFRA=1
          echo "[严重] 取数全挂(存活源 0) —— 判基础设施故障(不是安静日), 不得推送「今日无新增」"
        fi
      fi
      # ---- 骨干源成败登记(2026-12-19, 闭环 known-issues M54) ----
      # 两个骨干都是 fail-open: 失败只打一行 WARN。M53 那种每轮必挂的故障因此在
      # 生产连跑 7 天没人发现。现在每轮把成败交给 backbone_health.py 登记, 文末终检
      # 打印台账: 连续失败 ≥2 轮 → 本轮标红(报告照常出, 但不再静默)。
      # 注意 rc 的取法: 不能写 `cmd || echo ...` 再取 $? —— 那是 echo 的退出码。
      BB_EPING_RC=skipped
      # ---- ePing 通报骨干(2026-10-31 挂接, 确定性零 LLM, fail-open) ----
      # WTO 官方 API 按 watch 成员拉 SPS/TBT 通报 —— 政策法规变化的官方载体,
      # 与国别源主取数互补(国别站点是主干, ePing 是骨干增强)。未配
      # EPING_API_KEY(~/.hermes/.env)或拉取失败都不阻塞主取数, 只留痕下轮重试。
      if [ -n "${EPING_API_KEY:-}" ]; then
        echo "[$(date '+%F %T')] ePing 通报拉取(WTO API)..."
        "$PY" "$REPO/scripts/fetch_eping.py" --date "$SCAN_DATE" --archive
        BB_EPING_RC=$?
        if [ "$BB_EPING_RC" -ne 0 ]; then
          echo "[WARN] ePing 拉取失败(不阻塞主取数, 下轮重试)"
        fi
      fi
      "$PY" "$REPO/scripts/backbone_health.py" --record --date "$SCAN_DATE" \
        --source eping --rc "$BB_EPING_RC" >/dev/null 2>&1 || true
      # ---- EUR-Lex 通报源(2026-11-17 Web Services 版, fail-open) ----
      # 发现层=SOAP doQuery(PD>=日期, 凭据 EURLEX_WS_USER/PASSWORD 在
      # ~/.hermes/.env); 获取层=CELLAR 内容协商; 过滤=食品黑名单优先。
      # 凭据缺失或拉取失败都不阻塞主取数, 只留痕下轮重试。
      echo "[$(date '+%F %T')] EUR-Lex 通报拉取(CELLAR)..."
      "$PY" "$REPO/scripts/fetch_eurlex.py" --date "$SCAN_DATE" --archive
      BB_EURLEX_RC=$?
      case "$BB_EURLEX_RC" in
        0) ;;
        # 3 = 凭据未配置: 既不是成功也不是失败, 台账记「未跑」。不能记成成功 ——
        # 没配凭据的机器会在台账上天天显示 ○。
        3) echo "[提示] EUR-Lex 凭据未配置(EURLEX_WS_USER/PASSWORD), 本轮跳过"
           BB_EURLEX_RC=skipped ;;
        *) echo "[WARN] EUR-Lex 拉取失败(不阻塞主取数, 下轮重试)" ;;
      esac
      "$PY" "$REPO/scripts/backbone_health.py" --record --date "$SCAN_DATE" \
        --source eurlex --rc "$BB_EURLEX_RC" >/dev/null 2>&1 || true
      else
      # ---- 死通道跳过名单(2026-10-23 引入, 确定性) ----
      # 10-22/10-23 实测: 约 20 个通道连续两日一字不差地不可用(403/连接失败/
      # 占位页), 取数段每天仍要花 30-50 轮重新发现它们。channel_health.py 从近
      # 几日 search-log.md 提取名单注入 prompt(只读、不联网、失败不阻塞跑批)。
      HEALTH_BLOCK="$("$PY" "$REPO/scripts/channel_health.py" --date "$SCAN_DATE" 2>/dev/null || true)"
      if [ -n "$HEALTH_BLOCK" ]; then
        # 名单内容摘自 search-log 原文, 可能含 ASCII 双引号/反引号/$(如 返回"관리모드"
        # 占位页)。prompt 最终要经 eval 拼进 hermes -z "...", 这些字符会切断引号把
        # 命令拆烂(实测 10-23 复查: 体检名单带引号 → -z 参数被截断)。一律替换/剔除。
        HEALTH_BLOCK="$(printf '%s' "$HEALTH_BLOCK" | sed -e 's/"/」/g' -e 's/`//g' -e 's/\$//g')"
        echo "[$(date '+%F %T')] 已注入通道体检名单($(echo "$HEALTH_BLOCK" | grep -c '^-' ) 条)"
      fi
      # ---- 国别分块取数(2026-10-24 P1 引入, 10-25 晨跑再修) ----
      # 实证: 10-24 两轮 90/90、两轮 50/50 打满; 10-25 必扫 21 源对单组仍
      # 50/50 打满且 Agent 把候选囤在对话里 0 交付 —— 改为按 6 源对/块切成
      # K 块逐块发起(约 4-5 轮/源, 6 对/块 ≈ 30 轮内收敛)。单块打满只废单块
      # (存档边存边写不受牵连); 超时按各块源对数加权(保底 360s)。
      GROUPS_INFO="$("$PY" "$REPO/scripts/scan_targets.py" --date "$SCAN_DATE" --groups 2>/dev/null || true)"
      # 解析 "n1=6 n2=6 ... nK=3"(块数随当日源对数浮动)
      GROUP_LIST=""
      N_TOTAL=0
      for _kv in $GROUPS_INFO; do
        case "$_kv" in
          n[0-9]*=[0-9]*)
            _g="${_kv%%=*}"; _g="${_g#n}"; _v="${_kv##*=}"
            case "${_g}${_v}" in *[!0-9]*|'') continue ;; esac
            [ "$_v" -gt 0 ] || continue
            N_TOTAL=$((N_TOTAL + _v))
            GROUP_LIST="$GROUP_LIST $_g"
            ;;
        esac
      done
      if [ -z "$GROUP_LIST" ]; then
        # 分块解析失败(格式漂移) → 退回单组全量旧口径, 不阻塞跑批
        GROUP_LIST="x"
        echo "[WARN] 当日分块解析失败(收到: $GROUPS_INFO), 本轮退回单组全量取数"
      fi
      # --only-group N(小token测试/补单块): 只发起指定块, 其余块不跑 ——
      # 测试语义**不写 .fetch-done**(单块跑完 ≠ 当日取数已交付, 不能挡正式取数)
      if [ -n "$ONLY_GROUP" ]; then
        case " $GROUP_LIST " in
          *" $ONLY_GROUP "*)
            GROUP_LIST="$ONLY_GROUP"
            echo "[INFO] --only-group $ONLY_GROUP: 本轮只取该块, 不写取数完成标记" ;;
          *)
            echo "[WARN] --only-group $ONLY_GROUP: 当日无此块($GROUPS_INFO), 本轮不取数"
            GROUP_LIST="" ;;
        esac
      fi
      GROUP_TOTAL="$(echo $GROUP_LIST | wc -w | tr -d ' ')"
      FRC=0
      for G in $GROUP_LIST; do
        # 块间预算复查(小token测试与生产双重保险): 前一块烧完若已达预算, 剩余块
        # 不再发起 —— 半途而废比全烧完强, 已存档数据不受影响(边存边写)
        if ! "$PY" "$REPO/scripts/token_budget.py" --date "$SCAN_DATE" >/dev/null 2>&1; then
          echo "[WARN] 块间预算复查已达上限, 剩余块(含块$G)本轮不发起, 直接进加工"
          break
        fi
        if [ "$G" = "x" ]; then
          GROUP_BLOCK="$COUNTRY_BLOCK"
          PROBE_BLOCK="$("$PY" "$REPO/scripts/probe_channels.py" --date "$SCAN_DATE" 2>/dev/null || true)"
          G_N="$N_TOTAL"
        else
          GROUP_BLOCK="$("$PY" "$REPO/scripts/scan_targets.py" --date "$SCAN_DATE" --group "$G" 2>/dev/null || true)"
          PROBE_BLOCK="$("$PY" "$REPO/scripts/probe_channels.py" --date "$SCAN_DATE" --group "$G" 2>/dev/null || true)"
          G_N="$(printf '%s' "$GROUPS_INFO" | tr ' ' '\n' | sed -n "s/^n$G=//p")"
          case "$G_N" in ''|*[!0-9]*) G_N=0 ;; esac
        fi
        # 两道清洗同 COUNTRY_BLOCK: 注入内容不得含 ASCII 双引号/反引号/$
        GROUP_BLOCK="$(printf '%s' "$GROUP_BLOCK" | sed -e 's/"/」/g' -e 's/`//g' -e 's/\$//g')"
        PROBE_BLOCK="$(printf '%s' "$PROBE_BLOCK" | sed -e 's/"/」/g' -e 's/`//g' -e 's/\$//g')"
        if [ -z "$GROUP_BLOCK" ]; then
          echo "[WARN] 组$G 清单渲染为空, 跳过该组"
          continue
        fi
        if [ "$GROUP_TOTAL" -le 1 ] || [ "${G_N:-0}" -le 0 ] || [ "$N_TOTAL" -le 0 ]; then
          G_TIMEOUT="$FETCH_TIMEOUT"
        else
          G_TIMEOUT=$(( FETCH_TIMEOUT * G_N / N_TOTAL ))
          [ "$G_TIMEOUT" -lt 360 ] && G_TIMEOUT=360
        fi
        PROMPT_FETCH="${PROMPT_FETCH_TPL/@@COUNTRY_BLOCK@@/$GROUP_BLOCK}"
        [ -n "$PROBE_BLOCK" ] && PROMPT_FETCH="$PROMPT_FETCH
$PROBE_BLOCK"
        [ -n "$HEALTH_BLOCK" ] && PROMPT_FETCH="$PROMPT_FETCH
$HEALTH_BLOCK"
        echo "[$(date '+%F %T')] 阶段 1/2 取数存档 · 块$G/$GROUP_TOTAL(源对 ${G_N:-?}, 上限 ${G_TIMEOUT}s)"
        FETCH_RAN=1
        eval "timeout -k 30 ${G_TIMEOUT} ${HERMES_RUN_CMD/\{PROMPT\}/$PROMPT_FETCH}"
        GRC=$?
        [ "$GRC" -gt "$FRC" ] && FRC="$GRC"
        if [ "$GRC" -eq 124 ] || [ "$GRC" -eq 137 ]; then
          echo "[失败] 块$G 取数超时(${G_TIMEOUT}s), 已终止"
          _abort_gateway_orphans
        else
          echo "[$(date '+%F %T')] 块$G 取数结束 rc=$GRC"
        fi
      done
      if [ "$FRC" -eq 0 ]; then
        echo "[$(date '+%F %T')] 阶段 1/2 全部块结束 rc=0, 继续加工出报"
      fi
      fi
    else
      echo "[$(date '+%F %T')] 指定 --stage process: 跳过取数, 直接用 data/raw/$SCAN_DATE/ 已有存档加工"
    fi
    # 确定性兜底(2026-10-22): 取数段 Agent 每轮都在写 candidates.json 前耗尽工具
    # 预算, 加工段按"文件不存在就跳过"直接空转 —— 6 条已存档原文一条没进库。
    # 现在取数段结束后(无论成败, --stage process 补跑同样)从 meta.json 无损合成
    # 最小版候选清单, 保证加工段永远拿得到存档 url/title; 语义字段由加工段照
    # 抽取规则从原文补齐。脚本幂等、不联网、不编造(见 synth_candidates.py)。
    "$PY" "$REPO/scripts/synth_candidates.py" --date "$SCAN_DATE" || \
      echo "[WARN] synth_candidates 失败(不影响继续, 加工段将看不到候选清单兜底)"
    # ---- 产物统一计数(幂等标记与空输入短接共用; 2026-10-25 修: 文件缺失时 ----
    # 不再让 wc 的重定向抛 bash 报错行)
    RAW_N_NOW="$(find "$FETCH_DIR" -maxdepth 1 -type f -name '*.meta.json' 2>/dev/null | wc -l | tr -d ' ')"
    CAND_N=0
    if [ -f "$FETCH_DIR/candidates.jsonl" ]; then
      CAND_N="$(wc -l < "$FETCH_DIR/candidates.jsonl" | tr -d ' ')"
    fi
    case "$CAND_N" in ''|*[!0-9]*) CAND_N=0 ;; esac
    EXTRACT_N=0
    if [ -f "$FETCH_DIR/extracted-policy.jsonl" ]; then
      EXTRACT_N="$(wc -l < "$FETCH_DIR/extracted-policy.jsonl" | tr -d ' ')"
    fi
    case "$EXTRACT_N" in ''|*[!0-9]*) EXTRACT_N=0 ;; esac
    # ---- 取数完成标记: 只有本轮真的跑了取数才写(跳过的不改写原标记的完成时刻) ----
    # rc=0(正常收尾, 哪怕 0 条的安静日)或已有存档(取到了东西, 值得保留断点)才写;
    # 超时且 0 存档 → 不写, 下一轮允许重取。--only-group 是测试/补单块语义, 不写。
    if [ "$FETCH_RAN" = "1" ] && [ -z "$ONLY_GROUP" ]; then
      # 用**国别取数本轮自己**的存档数(不是目录总数): 目录总数含 ePing/EUR-Lex 的
      # 存档, 拿它当"取到了东西"会在国别取数崩掉时仍写下"已完成"标记 → 当天
      # 后续轮次全部跳过取数 → 国别源静默失明(2026-11-20 巡检实证)。
      if [ "$FRC" -eq 0 ] || [ "${FETCH_ARCHIVES_N:-0}" -gt 0 ]; then
        mkdir -p "$FETCH_DIR" 2>/dev/null || true
        { echo "done_at=$(date '+%F %T')"; echo "fetch_rc=$FRC";
          echo "archives=${FETCH_ARCHIVES_N:-0}"; echo "candidates=$CAND_N"; } > "$FETCH_DONE"
        echo "[$(date '+%F %T')] 取数标记已写($FETCH_DONE): rc=$FRC 国别存档=${FETCH_ARCHIVES_N:-0} 候选=$CAND_N"
      else
        echo "[WARN] 本轮取数 rc=$FRC 且 0 存档, 不写完成标记(下一轮可重取)"
      fi
    fi
    # --stage fetch 到此为止: 不加工不推送, 不做日报产物校验(那两样是全流程的判据)。
    if [ "$STAGE" = "fetch" ]; then
      if [ -f "$FETCH_DONE" ]; then
        echo "[$(date '+%F %T')] run_scan --stage fetch 完成(未加工未推送); 加工请跑: scripts/run_scan.sh policy --stage process"
        _BROADCAST_ARMED=0
        exit 0
      fi
      if [ -n "$ONLY_GROUP" ] && [ "$FETCH_RAN" = "1" ] && [ "$FRC" -eq 0 ]; then
        echo "[$(date '+%F %T')] run_scan --only-group $ONLY_GROUP 测试完成(不写标记, 不挡正式取数)"
        _BROADCAST_ARMED=0
        exit 0
      fi
      echo "[失败] --stage fetch 未正常结束且无存档(未写取数标记)"
      exit 1
    fi
    # ---- 空输入短接(2026-10-25 晨跑事故后引入) ----
    # 实测: 取数 0 交付(空清单)时, 加工 Agent 无视「不联网检索」红线自发重做
    # 取数 —— 194 万折合、50 轮打满、入库/出报一步没跑到。0 存档且无候选/抽取
    # 记录时, 出报是纯确定性工作, 直接 report.py 完成, 不给 Agent 即兴舞台;
    # 推送同样按范围锁确定性执行(broadcast/review 才推, none 不推)。
    # ---- 取数全挂/取数失败: 不是安静日, 不得出报/推送「今日无新增」(known-issues H20) ----
    # 旧形态: 47 个源全部预探 dead 时 fetch_pages 的返回码**恰恰是 0**(逐源记
    # search-log 后正常收尾), 于是"0 存档 → 空输入短接 → 出报 → 按范围锁推送
    # → 产物校验全过 → exit 0", 推送出去的是"今日无新增 0 条", 而真实原因是
    # 网络/网关/证书全线故障。新内核按 per-source 状态汇总, 存活源为 0 时
    # 明确判基础设施故障并中止本轮。
    #
    # 2026-10-29 修复 P0: 再加一条「取数段非零退出且 0 存档」—— 取数器崩在写
    # fetch-status.json 之前时没有状态文件可读, 闸门无据可判, 放行则空输入短接
    # 会把「取数失败」当成「今日没有新政策」出了 0 条日报还推送出去(换个触发
    # 原因的老毛病)。注意「取数失败但已经存到东西」不在此列: 有存档就继续加工
    # (保留断点), 与上面写 .fetch-done 的既有语义一致。
    FETCH_ABORT=0
    if [ "${FETCH_INFRA:-0}" = "1" ]; then
      FETCH_ABORT=1
    fi
    if [ "${FETCH_FAILED:-0}" = "1" ] && [ "${FETCH_ARCHIVES_N:-0}" -eq 0 ]; then
      # 用国别取数本轮自己的存档数(2026-11-20 巡检闭环): 原来用目录总数, 而
      # ePing/EUR-Lex 的存档在同一个目录 → 国别取数崩了(ePing 存了东西)时闸门
      # 不触发 → 照常推送一份只有 ePing 通报的残缺日报。
      FETCH_ABORT=1
    fi
    if [ "$FETCH_ABORT" = "1" ]; then
      echo "[失败] 取数未正常完成(基础设施故障或取数段失败) —— 不是安静日, 本轮不推送「今日无新增」"
      if [ "$SCOPE" = "broadcast" ]; then
        "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --clear >/dev/null 2>&1 \
          && echo "[$(date '+%F %T')] run_scan: 本轮未推送, 已撤销全量声明(不留残锁)"
      fi
      exit 1
    fi
    if [ "${RAW_N_NOW:-0}" -eq 0 ] && [ "${EXTRACT_N:-0}" -eq 0 ] && [ "${CAND_N:-0}" -eq 0 ]; then
      echo "[WARN] 当日 0 存档且无候选/抽取记录 —— 加工段不派 Agent, 直接确定性出报"
      mkdir -p "$FETCH_DIR" 2>/dev/null || true
      if [ ! -f "$FETCH_DIR/policy-findings.md" ]; then
        printf '# 政策变化发现 · %s(东八区)\n\n- 本轮自动生成: 取数段交付 0 条存档(原因见 search-log.md 与调度日志), 加工段按空输入确定性出报, 未派 Agent。\n' \
          "$SCAN_DATE" > "$FETCH_DIR/policy-findings.md" 2>/dev/null || true
      fi
      "$PY" "$REPO/scripts/report.py" --date "$SCAN_DATE"
      RC=$?
      PR_RC=0
      # 广播锁有效期 75 分钟(SCOPE_MAX_AGE_MINUTES): 跑得慢的日子可能在推送**之前**
      # 就被判过期 → --broadcast 被拒 → 当天日报静默推不出去(11-18 实测: 整轮 45 分钟
      # 已吃掉窗口的 60%)。日报已生成 = 这一轮还活着 → 刷新声明时刻;
      # 日报没生成 = 那一轮没跑完 → 不刷新, 锁继续按过期处理(10-20/10-22 的防线不拆)。
      "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --refresh || true
      case "$SCOPE" in
        broadcast) "$PY" "$REPO/scripts/push_report.py" --date "$SCAN_DATE" --broadcast; PR_RC=$? ;;
        review)    "$PY" "$REPO/scripts/push_report.py" --date "$SCAN_DATE" --review-channel "$SCOPE_CHANNEL"; PR_RC=$? ;;
      esac
      if [ "$RC" -ne 0 ] || [ "$PR_RC" -ne 0 ]; then
        echo "[失败] 空输入确定性出报/推送异常(出报 rc=$RC, 推送 rc=$PR_RC)"
        RC=1
      else
        echo "[$(date '+%F %T')] 空输入确定性出报完成(未派加工 Agent)"
      fi
    elif [ "$AGENT_MODE" != "1" ]; then
      # ---- P4 确定性加工(默认): 单轮微调用抽取 → 入库 → 研判写回 → 出报 → 推送 ----
      # 每份存档一次 hermes -z 单轮调用(约 20-40 秒/份), 429/超时/坏输出只废那一份
      # (重试 1 次后跳过并留痕), 不存在"整轮作废"; 研判字段并入同一次调用, 写回由
      # extract_records --stage risk 在 normalize 之后确定性完成。
      echo "[$(date '+%F %T')] 阶段 2/2 确定性加工(单轮微调用抽取)"
      RC=0
      "$PY" "$REPO/scripts/extract_records.py" --date "$SCAN_DATE" || RC=$?
      # ---- 抽取段全挂判失败(2026-11-20 巡检闭环, 抽取线高危) ----
      # extract_records.py 现在在"成功 0 且有失败"时返回 1(端点 500 / key 过期 /
      # 套餐打满 → 每一份都失败)。原来它恒返回 0 → RC 恒为 0 → 照常
      # normalize→report→push → 推出去的是"今日无新增 0 条" —— H20 的事故形态
      # 在抽取段原样复现。这里中止本轮: 不是安静日, 不推「今日无新增」;
      # EXIT trap 会撤销本轮的全量声明, 不留残锁。
      if [ "$RC" -eq 1 ]; then
        echo "[失败] 抽取段全挂(成功 0 / 失败 >0) —— 不是安静日, 本轮不推送「今日无新增」"
        exit 1
      fi
      # 跨天补抽(2026-11-18): 把前几天「已存档但抽失败、内容又不在台账里」的存档补一遍。
      # 洞: 抽取失败只在当天 search-log.md 留痕, done_urls 只认两个 jsonl —— 跨天后
      # 没有任何机制会再抽它(实测 11-11~11-18 真正从未入账的 1 份)。
      # 独立一步, 放在主抽取之后、入库之前: 补到的记录今天就入库; 失败也不影响主链路。
      "$PY" "$REPO/scripts/extract_records.py" --date "$SCAN_DATE" --stage carry || \
        echo "[WARN] 跨天补抽失败(不阻塞主链路)"
      if [ "$RC" -eq 0 ] && [ -f "$FETCH_DIR/extracted-policy.jsonl" ]; then
        "$PY" "$REPO/scripts/normalize.py" --input "$FETCH_DIR/extracted-policy.jsonl" \
          --out "$DATA_DIR/events/$SCAN_DATE/" --db --max-age-days 7 || RC=$?
        # 入库段跑完(0=全成功 / 2=有拒收但流程完成): 当日「已抽取」的存档就都有了
        # 去向(新入库 / 合并更新 / 入库闸门拒收), 终检可按「有定论」计(见文末)。
        if [ "$RC" -eq 0 ] || [ "$RC" -eq 2 ]; then NORM_OK=1; fi
      fi
      # rc=2 = 部分成功(有校验失败/旧闻拒收, 但该入的都入了) —— 继续研判与出报,
      # 不得当作整轮失败(2026-11-06 实锤: 1 条缺 country_en → 旧口径 rc=1 →
      # report 被短路 → 当日日报 md 没生成 → 整轮被判失败, 见 known-issues B6)。
      if [ "$RC" -eq 0 ] || [ "$RC" -eq 2 ]; then
        # 研判写回失败不阻塞出报(记录留待 --list-pending)
        "$PY" "$REPO/scripts/extract_records.py" --date "$SCAN_DATE" --stage risk || true
      fi
      if [ "$RC" -eq 0 ] || [ "$RC" -eq 2 ]; then
        "$PY" "$REPO/scripts/report.py" --date "$SCAN_DATE" || RC=$?
      fi
      PR_RC=0
      # 广播锁有效期 75 分钟(SCOPE_MAX_AGE_MINUTES): 跑得慢的日子可能在推送**之前**
      # 就被判过期 → --broadcast 被拒 → 当天日报静默推不出去(11-18 实测: 整轮 45 分钟
      # 已吃掉窗口的 60%)。日报已生成 = 这一轮还活着 → 刷新声明时刻;
      # 日报没生成 = 那一轮没跑完 → 不刷新, 锁继续按过期处理(10-20/10-22 的防线不拆)。
      "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --refresh || true
      case "$SCOPE" in
        broadcast) "$PY" "$REPO/scripts/push_report.py" --date "$SCAN_DATE" --broadcast; PR_RC=$? ;;
        review)    "$PY" "$REPO/scripts/push_report.py" --date "$SCAN_DATE" --review-channel "$SCOPE_CHANNEL"; PR_RC=$? ;;
      esac
      if [ "$RC" -eq 2 ]; then
        echo "[提示] 入库部分完成(有校验失败/旧闻拒收, rc=2) —— 非整轮失败, 已照常出报"
      fi
      if { [ "$RC" -ne 0 ] && [ "$RC" -ne 2 ]; } || [ "$PR_RC" -ne 0 ]; then
        echo "[失败] 确定性加工/推送异常(加工 rc=$RC, 推送 rc=$PR_RC)"
        RC=1
      else
        # 入库段的 rc=2(部分成功: 有校验失败/旧闻拒收)走到这里已经消化完 —— 报出了、
        # 推成了。**必须归零**: 文末终检只认 RC=0, 不归零就会被当成「Agent 退出码 2」
        # 判整轮失败(2026-12 生产实测: 近一个月 11 天假失败 —— 日报其实 07:33 就推出
        # 去了, cron 却天天记失败、天天"撤销全量声明", 真失败混在里面看不出来)。
        RC=0
        echo "[$(date '+%F %T')] 确定性加工完成(单轮微调用, 无 Agent 会话)"
      fi
    else
    echo "[$(date '+%F %T')] 阶段 2/2 加工出报(上限 ${PROCESS_TIMEOUT}s)"
    _run_agent "$PROCESS_TIMEOUT" "$PROMPT_PROCESS"
    RC=$?
    if [ "$RC" -eq 124 ] || [ "$RC" -eq 137 ]; then
      echo "[失败] 加工阶段超时(${PROCESS_TIMEOUT}s), 已终止"
      RC=1
      _abort_gateway_orphans
    fi
    fi
  else
    echo "[$(date '+%F %T')] 开始扫描(上限 ${SCAN_TIMEOUT}s)"
    eval "timeout -k 30 ${SCAN_TIMEOUT} ${HERMES_RUN_CMD/\{PROMPT\}/$PROMPT}"
    RC=$?
    if [ "$RC" -eq 124 ] || [ "$RC" -eq 137 ]; then
      echo "[失败] 扫描超时(${SCAN_TIMEOUT}s), 已终止"
      RC=1
      _abort_gateway_orphans
    fi
  fi

  # ---- 产物校验(2026-10-22 加固): 退出码不能信, 只能信产物 ----
  # Agent 放弃时退出码仍是 0(10-22 实测: 检索卡死 44 分钟, Agent 自行放弃, rc=0),
  # run_scan.sh 直接透传 → cron 记成功 → **没有任何告警**, 故障静默一整天。
  # 所以跑完必须核对这一轮到底产出了什么, 且产物必须是"这一轮新生成"的。
  REPORT_MD="$DATA_DIR/reports/$SCAN_DATE-policy-report.md"
  PUSH_FLAG="$DATA_DIR/reports/.pushed/$SCAN_DATE.flag"
  PENDING_FLAG="$DATA_DIR/reports/.review-pending/$SCAN_DATE.flag"
  MISSING=""
  NORM_OK="${NORM_OK:-0}"
  _fresh "$REPORT_MD" || MISSING="$MISSING 日报Markdown"
  case "$SCOPE" in
    broadcast) _fresh "$PUSH_FLAG" || MISSING="$MISSING 推送标记(.pushed)" ;;
    review)    _fresh "$PENDING_FLAG" || MISSING="$MISSING 审阅待审标记(.review-pending)" ;;
    none)      : ;;   # 本轮不扩散, 只要求日报产物
  esac
  # 存档量异常终检(2026-10-22 引入, 2026-10-28 改口径): 正常一轮由 fetch_pages
  # 开车, 单源 ≤2 条、47 源理论天花板 ~94 条/日 —— 超过 200 只可能是**绕过
  # fetch_pages/collect.py 直接往 raw 目录倾倒**或穷举下载(10-22 Agent 逐条下
  # WTO 通报 PDF 就是这么跑的, 40 分钟没完)。日上限 12 已于 2026-10-28 放开
  # (取数零 LLM 后不再是覆盖瓶颈), 这道终检只保留防穷举的宽松红线。
  # 2026-10-24 修正: 只数 *.meta.json(collect.py 每条存档恰写一个), 计数即
  # 真实存档条数, 交付文件天然排除。
  RAW_N="$(find "$DATA_DIR/raw/$SCAN_DATE" -maxdepth 1 -type f -name '*.meta.json' 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${RAW_N:-0}" -gt 200 ]; then
    MISSING="$MISSING 存档量异常(当轮 ${RAW_N} 条存档 > 200, 疑似穷举下载或绕过取数器直写)"
  fi
  # ---- 取数全挂终检(2026-10-29, urlwatch 内核) ----
  # 存活源 0 = 基础设施故障, 不是「今天确实没有新政策」。安静日(存活源 > 0 且
  # 0 存档)仍走正常出报推送 —— 两者必须可区分(H20)。
  if [ "${FETCH_INFRA:-0}" = "1" ]; then
    MISSING="$MISSING 取数全挂(存活源 0, 基础设施故障而非安静日)"
  fi
  # ---- 骨干源连续失败终检(2026-12-19, 闭环 known-issues M54) ----
  # ePing / EUR-Lex 是 fail-open 的骨干增强, 单日失败只打 WARN。台账按天累计:
  # 任一骨干连续失败 ≥2 轮 → 计入 MISSING(报告照常出并推送, 但这一轮明确标红,
  # 不再"静默断流 7 天没人知道")。台账读不到(新部署首日)按无记录处理, 不误报。
  if ! BB_REPORT="$("$PY" "$REPO/scripts/backbone_health.py" --check --date "$SCAN_DATE" 2>&1)"; then
    printf '%s\n' "$BB_REPORT"
    MISSING="$MISSING 骨干源连续失败达断流阈值(见上方骨干源台账)"
  else
    printf '%s\n' "$BB_REPORT"
  fi
  # ---- 当日入库条数终检(2026-10-22, 假成功的最后一道口子) ----
  # 实机复现: 阶段 2 加工超时被杀, 但 Agent 在被杀前一刻跑完了 report.py, 于是
  # 日报 md/xlsx/docx 三件套齐全且新鲜 -> 产物校验通过 -> rc=0「跑批成功」,
  # 而库里当日入库是 **0 条**。cron 记成功、监控看不出来, 正是 10-22 那次的形态。
  # 只查文件存在性永远抓不到这种情况, 必须查**有没有真的入库**。
  # 判定规则(区分"安静的一天"与"流程断了"):
  #   当日有存档 但入库 0 条 -> 判失败(取到了东西却没走完入库, 流程中断)
  #   当日无存档 且入库 0 条 -> 允许成功(确实没有新政策)
  if [ "${RAW_N:-0}" -gt 0 ]; then
    NEW_N="$("$PY" "$REPO/scripts/normalize.py" --count-first-seen "$SCAN_DATE" 2>/dev/null | tail -1)"
    case "$NEW_N" in
      ''|*[!0-9]*) NEW_N=0 ;;
    esac
    if [ "$NEW_N" -eq 0 ]; then
      # 安静日放行口径(2026-11-25 known-issues M49 引入; 2026-12-19 扩):
      # ePing 骨干回看 7 天窗口, 同一通报逐日重存档; 抽取段对内容已在台账的存档
      # 全部跳过后, 库里没有 first_seen=当天 —— 这是**合法的安静日**, 不是"取到了
      # 东西却没入库"。抽取段把当日每份存档的去向写进 extract-skip.json, 四类
      # "已有定论、按构造不会产生当日新增"的存档都算定论:
      #   ledger_skip   内容已在台账(重存档不重抽)
      #   recent_reject 近 7 天已有 ≥2 天判非政策/超口径(跨天已拒记忆, 不重判)
      #   rejected      当天模型/闸门拒收 —— "今天取到的全是非政策"同样是安静日
      #     (旧口径只认台账跳过: 12-06、12-14 存档 25/29 条全被拒收, 被判
      #      「取到了东西却没入库」记失败, 其实日报照常出、照常推)。
      #   extracted     当天抽取成功且**入库段本轮跑完**(NORM_OK): 新入库 / 合并更新
      #     (不产生当日新增) / 入库闸门拒收, 三种都不产生当日新增。入库段没跑完时
      #     不计 —— 「抽取成功但入库没跑」正是 10-22 假成功的形状, 不能放行。
      # 全部存档都有定论才放行; 文件缺失或字段解析失败按 0 处理(走保守方向判
      # 失败, 不静默放行)。
      SKIP_PARTS="$("$PY" -c 'import json,sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    d = {}
g = lambda k: max(int(d.get(k) or 0), 0)
print(g("ledger_skip"), g("recent_reject"), g("rejected"), g("extracted"))' "$DATA_DIR/raw/$SCAN_DATE/extract-skip.json" 2>/dev/null)"
      SKIP_LEDGER=0; SKIP_RECENT=0; SKIP_REJECTED=0; SKIP_EXTRACTED=0
      case "$SKIP_PARTS" in
        *[!0-9\ ]*) ;;
        *) read -r SKIP_LEDGER SKIP_RECENT SKIP_REJECTED SKIP_EXTRACTED <<< "$SKIP_PARTS" ;;
      esac
      for _v in "$SKIP_LEDGER" "$SKIP_RECENT" "$SKIP_REJECTED" "$SKIP_EXTRACTED"; do
        case "$_v" in ''|*[!0-9]*) SKIP_LEDGER=0; SKIP_RECENT=0; SKIP_REJECTED=0; SKIP_EXTRACTED=0 ;; esac
      done
      SKIP_DONE_EXTRACTED=0
      if [ "$NORM_OK" = "1" ]; then SKIP_DONE_EXTRACTED="$SKIP_EXTRACTED"; fi
      SKIP_N=$((SKIP_LEDGER + SKIP_RECENT + SKIP_REJECTED + SKIP_DONE_EXTRACTED))
      if [ "$SKIP_N" -ge "${RAW_N}" ]; then
        echo "[$(date '+%F %T')] 当日存档 ${RAW_N} 条全部已有定论(台账跳过 ${SKIP_LEDGER} / 近期已拒 ${SKIP_RECENT} / 本轮拒收 ${SKIP_REJECTED} / 已抽取入库 ${SKIP_DONE_EXTRACTED}) —— 判安静日, 允许「今日无新增」"
      else
        MISSING="$MISSING 当日入库 0 条(本轮存档 ${RAW_N} 条, 有定论的仅 ${SKIP_N} 条)"
      fi
    else
      echo "[$(date '+%F %T')] 当日入库计数: $NEW_N 条"
    fi
  fi
  if [ -n "$MISSING" ]; then
    echo "[失败] 本轮扫描未完成, 缺少:$MISSING"
    echo "       (Agent 放弃时退出码仍是 0, 不能只看 rc; 产物必须是这一轮新生成的)"
    # 失败即撤销声明: 这一轮没推成, 全量声明就不能留着放行之后的人工全量推送
    # (10-22 实测: cron 07:30 写下 broadcast 锁, 那一轮检索卡死后没推成, 锁却
    #  留在盘上, 当天任何时候 push_report.py --broadcast 都会被它放行 → 群发
    #  到钉钉, 正是 10-20 事故的重演路径)。
    if [ "$SCOPE" = "broadcast" ]; then
      "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --clear \
        && echo "[$(date '+%F %T')] run_scan: 本轮未推送, 已撤销全量声明(不留残锁)"
    fi
    exit 1
  fi

  # ---- Agent 退出码同样不能被产物覆盖(2026-10-22) ----
  # 实机复现: 阶段 2 加工阶段超时被杀, 日志已打 [失败] 加工阶段超时(900s), 但紧接着
  # 又输出 done rc=0 —— 因为成功路径无条件 exit 0, 把 RC=1 吞了。结果是"超时失败"
  # 被记成"跑批成功"。产物齐全只说明 report.py 跑过, 不代表 Agent 跑完了。
  if [ "$RC" -ne 0 ]; then
    echo "[失败] Agent 退出码 $RC, 本轮判定失败(即便产物齐全也不放过)"
    if [ "$SCOPE" = "broadcast" ]; then
      "$PY" "$REPO/scripts/push_scope.py" --date "$SCAN_DATE" --clear >/dev/null 2>&1 \
        && echo "[$(date '+%F %T')] run_scan: 已撤销全量声明(不留残锁)"
    fi
    exit 1
  fi

  # Excel/Word 按需生成(2026-10-25 调整): 跑批只产出 Markdown 日报, 不再自动
  # 生成 xlsx/docx, 也不再跑批后补 Word —— 人工需要时执行
  # `report.py --date X --excel --docx` 或面板一键生成; 推送侧有 Word 才带附件,
  # 没有就在正文如实标注"无 Word 附件"。10-20 的教训(漏 --docx + 静默跳过附件)
  # 由推送侧的如实标注兜住; report.ensure_docx 保留为人工按需入口(幂等)。
  # 产物校验通过 = 本轮真的跑完了, 广播声明可以保留给之后的推送/补跑。
  _BROADCAST_ARMED=0
  echo "[$(date '+%F %T')] run_scan mode=$MODE date=$SCAN_DATE done rc=0 (产物校验通过)"
  exit 0
fi

echo "[$(date '+%F %T')] HERMES_RUN_CMD 未配置, 发送待执行提醒"
# 提醒的范围与本轮声明一致: 渠道会话只提醒审阅渠道, 定时任务才群发。
# 未声明范围(none)时不发提醒 —— 推送范围没声明, 就不往任何渠道发东西。
case "$SCOPE" in
  broadcast)
    "$PY" "$REPO/scripts/push_report.py" --broadcast --message "⏰ 疫见全球·$MODE 扫描待执行($STAMP, 运行日期 $SCAN_DATE)
请对 Hermes 说: $PROMPT" || true
    ;;
  review)
    "$PY" "$REPO/scripts/push_report.py" --review-channel "$SCOPE_CHANNEL" --message "⏰ 疫见全球·$MODE 扫描待执行($STAMP, 运行日期 $SCAN_DATE)
请对 Hermes 说: $PROMPT" || true
    ;;
  *)
    echo "[$(date '+%F %T')] 未声明推送范围, 跳过待执行提醒(见上方 WARN)"
    ;;
esac
echo "[$(date '+%F %T')] run_scan mode=$MODE fallback-notify done"
