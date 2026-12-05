#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_daemon.py —— 常驻守护：让自动化按计划自己跑

它做四件事：
  1. 到点才跑任务（任务表来自 profile，状态落盘，重启不重复跑）
  2. 每次跑任务前检查浏览器是否还活着，断了就重连（game_agent.Runner.ensure_alive）
  3. 出现 STOP 文件就暂停，删掉自动继续（急停不需要杀进程）
  4. 全程写日志：outputs/daemon.log

用法：
    python run_daemon.py --profile profiles/7li.json --real            # 常驻
    python run_daemon.py --profile profiles/7li.json --real --once     # 只跑一轮（测试用）
    python run_daemon.py --profile profiles/7li.json --real --force    # 不管到没到点，全跑一遍
    python run_daemon.py --profile profiles/mock.json --once           # 本地假游戏自检

⚠️ 它不会自动开始游戏、不会点付费按钮 —— 那些由 profile 的白名单/黑名单和 guard.py 控制。
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from game_agent import OUT_DIR, Runner, load_profile  # noqa: E402
from scheduler import Scheduler                        # noqa: E402

LOG_PATH = OUT_DIR / "daemon.log"


def log(msg: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="网页游戏自动化 · 常驻调度")
    ap.add_argument("--profile", required=True, help="配置文件，如 profiles/7li.json")
    ap.add_argument("--real", action="store_true", help="用真实大模型（对真实页面必须加）")
    ap.add_argument("--once", action="store_true", help="只跑一轮到期任务就退出")
    ap.add_argument("--force", action="store_true", help="忽略到期时间，全部任务跑一遍")
    ap.add_argument("--tick", type=int, default=30, help="轮询间隔秒数，默认 30")
    ap.add_argument("--max-hours", type=float, default=0, help="最多运行几小时后退出；0=不限")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--visible", action="store_true", help="强制有界面（推荐）")
    args = ap.parse_args()

    profile = load_profile(args.profile)
    sched = Scheduler.from_profile(profile, state_path=OUT_DIR / "scheduler-state.json")
    if not sched.tasks:
        raise SystemExit("配置里没有 tasks，先往 profile 里加任务")

    headless = None
    if args.headless:
        headless = True
    if args.visible:
        headless = False

    log("=" * 60)
    log(f"启动守护 | 配置={profile['name']} | mode={'llm' if args.real else profile.get('mode')} | 头模式={headless}")
    log("任务表：\n" + sched.describe())

    runner = Runner(profile, headless=headless, port=args.port, real=args.real)
    started = time.time()
    try:
        if not runner.ensure_alive():
            raise SystemExit("浏览器无法启动")
        runner.open()
        log(f"页面已打开：{runner.browser.current_url()}")

        while True:
            # 1) 急停
            if runner.guard.should_stop():
                log("检测到 STOP 文件，暂停。删掉 STOP 后自动继续…")
                if not runner.guard.wait_if_stopped(max_wait=3600):
                    log("等待超时，退出")
                    return
                log("STOP 已移除，继续")

            # 2) 断线重连
            if not runner.ensure_alive():
                log("重连失败，30 秒后重试…")
                time.sleep(30)
                continue

            # 3) 到期任务
            due = sched.tasks if args.force else sched.due_tasks()
            if due:
                args.force = False   # --force 只生效一轮
                for task in due:
                    if runner.guard.should_stop():
                        break
                    log(f"▶ 开始任务「{task.name}」，目标：{task.goal[:60]}")
                    t0 = time.time()
                    try:
                        answer, agent = runner.run_goal(task.goal, task.max_steps)
                        elapsed = time.time() - t0
                        ok = not answer.strip().startswith("[")
                        sched.mark(task, "ok" if ok else "failed")
                        runner.save_trace(task["goal"] if isinstance(task, dict) else task.goal, answer, agent, elapsed)
                        log(f"✔ 任务「{task.name}」结束 {len(agent.trace)} 步 / {elapsed:.1f}s ｜ {answer.strip()[:120]}")
                    except Exception as e:  # noqa: BLE001
                        log(f"✘ 任务「{task.name}」异常：{type(e).__name__}: {e}")
                        traceback.print_exc()
                        sched.mark(task, "error")
                        runner.ensure_alive()
            else:
                nxt = min((t.next_run() for t in sched.tasks if t.enabled), default=None)
                if nxt:
                    left = max(0, int(nxt - time.time()))
                    log(f"空闲，{left}s 后下一个任务到期（浏览器状态：{'在线' if runner.browser.is_connected() else '离线'}）")

            if args.once:
                log("--once：跑完一轮，退出")
                return
            if args.max_hours and (time.time() - started) > args.max_hours * 3600:
                log(f"已达 --max-hours={args.max_hours}，退出")
                return
            time.sleep(max(5, args.tick))
    except KeyboardInterrupt:
        log("收到 Ctrl+C，退出")
    except Exception:
        traceback.print_exc()
        log("守护异常退出")
    finally:
        runner.close()
        log("守护已停止")


if __name__ == "__main__":
    main()
