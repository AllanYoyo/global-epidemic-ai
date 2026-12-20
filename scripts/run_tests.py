#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键回归: 跑完全部离线测试, 任一失败即退出非 0。

为什么要有它: 仓库没有 pytest 配置也没有 CI, 两个测试文件各自是 unittest 入口
(python scripts/test_xxx.py), 改完代码要记得分别跑 —— 而文档长期写着「无测试套件」,
测试的存在感很低。提交前跑一条命令, 比记住两条命令可靠。

做什么(按顺序; 前一步失败不阻断后一步, 一次看全):
  1. scripts/test_fetchlib.py    取数内核离线测试
  2. scripts/test_smoke.py       全链路冒烟测试
  3. bash -n                    编排脚本 scripts/run_scan.sh 的语法检查
                                (本机没有 bash、或 bash 起不来时跳过并提示)

不做: 不联网(两个测试文件已密封), 不碰 data/ 与 database/(测试在 import 期就把数据
目录指到临时目录), 不跑各脚本的 --selftest(那些在 AGENTS.md 的常用命令里单独列)。

用法:
  python scripts/run_tests.py            # 逐个跑, 子进程输出原样透传
  python scripts/run_tests.py -v         # 详细输出(透传给 unittest)
  python scripts/run_tests.py --no-bash  # 跳过 run_scan.sh 语法检查
退出码: 0=全部通过 / 1=有测试失败、错误或 run_scan.sh 语法检查未过 / 2=用法错误。
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SUITES = ("test_fetchlib.py", "test_smoke.py")
SCAN_SCRIPT = os.path.join(HERE, "run_scan.sh")


def run_suite(name, extra_args):
    """跑一个测试文件(独立子进程, 与手工执行完全同口径)。返回 (是否通过, 耗时秒)。

    子进程的输出不接管、不转发: 两个测试文件都会打印大量中文与符号, 经管道再解码
    在非 UTF-8 的 Windows 上容易出编码问题 —— 让它直接写终端最稳。
    """
    cmd = [sys.executable, os.path.join(HERE, name)] + extra_args
    t0 = time.time()
    rc = subprocess.run(cmd, cwd=REPO).returncode
    return rc == 0, time.time() - t0


def check_bash_syntax():
    """用 bash -n 给 run_scan.sh 做语法检查。返回 ok / syntax / skipped。

    脚本内容走 stdin 而不传路径: 免去 Windows 下 Git Bash 与 WSL 的路径换算。
    只有**确实读到语法错误**才算失败 —— bash 本身起不来(比如 WSL 没装发行版)
    不该冤枉 run_scan.sh, 提示一句后跳过。
    """
    bash = shutil.which("bash")
    if not bash:
        print("[提示] 未找到 bash, 跳过 run_scan.sh 语法检查")
        return "skipped"
    try:
        with open(SCAN_SCRIPT, "rb") as f:
            p = subprocess.run([bash, "-n"], stdin=f, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        print("[提示] bash 无法执行(%s), 跳过 run_scan.sh 语法检查" % exc)
        return "skipped"
    out = ((p.stdout or b"") + (p.stderr or b"")).decode("utf-8", "replace").strip()
    if p.returncode == 0:
        return "ok"
    if "syntax error" in out:
        # 语法错误是真问题: 把 bash 的原话打出来(只留尾部, 报错点在末尾几行)
        print(out[-2000:])
        return "syntax"
    print("[提示] bash -n 未完成(退出码 %d), 跳过 run_scan.sh 语法检查" % p.returncode)
    return "skipped"


def main():
    ap = argparse.ArgumentParser(description="一键回归: 跑完全部离线测试")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="详细输出(透传给 unittest)")
    ap.add_argument("--no-bash", action="store_true", help="跳过 run_scan.sh 的语法检查")
    args = ap.parse_args()
    extra = ["-v"] if args.verbose else []

    print("== 一键回归 · %s · Python %s ==" % (REPO, sys.version.split()[0]))
    results = []
    for name in SUITES:
        print("\n---- %s ----" % name, flush=True)
        results.append((name,) + run_suite(name, extra))
    bash_state = "skipped" if args.no_bash else check_bash_syntax()

    print("\n== 汇总 ==")
    for name, ok, secs in results:
        print("  %-18s %s  %.1fs" % (name, "通过" if ok else "失败", secs))
    print("  %-18s %s" % ("run_scan.sh 语法",
                        {"ok": "通过", "skipped": "跳过", "syntax": "未通过"}[bash_state]))
    failed = [name for name, ok, _secs in results if not ok]
    if bash_state == "syntax":
        failed.append("run_scan.sh 语法检查")
    if failed:
        print("[失败] %d 项未通过: %s" % (len(failed), "、".join(failed)))
        return 1
    print("[OK] 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
