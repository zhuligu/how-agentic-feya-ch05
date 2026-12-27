#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Feya 第 5 章智能体记忆：命令行入口。"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from feya import model_client
from feya.engine import Engine
from feya.experiments import EXPERIMENTS, run_experiment
from feya.history_reading import reading_compare
from feya.server import create_server, DEFAULT_PORT


def _engine(db=None):
    db = Path(db) if db else ROOT / "workspace" / "feya.sqlite"
    store = None
    from feya.store import Store
    store = Store(db)
    config = {}
    try:
        config = model_client.load_config()
    except ValueError:
        pass
    return Engine(store, config, model_client.complete if config.get("BOOK_API_KEY") else None)


def demo(db=None):
    """把构造对话写入独立数据库并演示跨会话记忆的保存与读取。"""
    import tempfile
    tmp = tempfile.TemporaryDirectory(prefix="feya-demo-")
    path = Path(tmp.name) / "feya.sqlite"
    from feya.server import State
    st = State(path)
    st.seed_demo()
    eng = st.engine()
    s = st.store.new_session("新会话 · 读书计划", "读书计划")
    question = "我计划每天读多久？"
    snap = eng.snapshot("读书计划", question)
    print("[demo] 新会话提问：", question)
    print("[demo] 本次记忆入选：", [m["value"] for m in snap["memories"]])
    print("[demo] 完整历史条数：", len(snap["history"]), "| 输入记忆条数：", len(snap["memories"]))
    print("[demo] 当前有效与历史版本：")
    for m in st.store.memories(history=True):
        print("  -", m["status"], m["scope"], m["key"], m["value"], "| 出处", m["quote"])
    print("[demo] 证据链：每条候选都带 source_id 与逐字 quote，可回读原话。")
    tmp.cleanup()
    return 0


def practice(kind, query=None):
    if kind == "reading":
        out = reading_compare()
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif kind in EXPERIMENTS:
        out = run_experiment(kind)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        raise ValueError("未知练习：" + kind)
    return 0


def main():
    ap = argparse.ArgumentParser(description="Feya 第 5 章 智能体记忆")
    ap.add_argument("--server", action="store_true", help="启动本地 Web 服务")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--db", default=None)
    ap.add_argument("--demo", action="store_true", help="在临时目录演示跨会话记忆")
    ap.add_argument("--practice", default=None, help="reading 或 5-1 ~ 5-6")
    ap.add_argument("--experiment", default=None, help="运行本地实验编号或 all")
    ap.add_argument("--selftest", action="store_true", help="运行自测")
    args = ap.parse_args()

    if args.experiment:
        kinds = list(EXPERIMENTS) if args.experiment == "all" else [args.experiment]
        for k in kinds:
            r = run_experiment(k)
            ok = sum(1 for c in r["checks"] if c["ok"])
            print("[%s] %s | %d/%d | %s" %
                  (k, r["title"], ok, len(r["checks"]), "PASS" if r["passed"] else "FAIL"))
            for c in r["checks"]:
                if not c["ok"]:
                    print("   FAIL:", c["name"], c["detail"])
        return 0
    if args.practice:
        return practice(args.practice, None)
    if args.demo:
        return demo(args.db)
    if args.selftest:
        import subprocess
        return subprocess.run([sys.executable, str(ROOT / "tests" / "run_selftest.py")],
                              cwd=str(ROOT)).returncode
    if args.server:
        from feya.model_client import complete
        httpd, _ = create_server(args.db, complete, args.port)
        print("Feya 第 5 章已启动：http://127.0.0.1:%d/" % args.port, flush=True)
        httpd.serve_forever()
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
