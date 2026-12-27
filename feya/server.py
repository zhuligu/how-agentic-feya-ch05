"""第 5 章 Feya 本地 Web 服务：仅标准库，密钥只留在服务端内存。"""

import json
import os
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import model_client
from .engine import Engine, usage
from .experiments import EXPERIMENTS, run_experiment
from .history_reading import CASE_5_1, reading_compare, readback_recover
from .store import Store
from .temporal import day

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DEFAULT_DB = ROOT / "workspace" / "feya.sqlite"
DEFAULT_PORT = 8768


def _db_path():
    custom = os.getenv("FEYA_DB", "").strip()
    return Path(custom) if custom else DEFAULT_DB


class State:
    def __init__(self, db_path=None, complete_fn=None):
        self.store = Store(db_path or _db_path())
        self.lock = threading.Lock()
        self.config = self._load_config()
        self.key = self.config.get("BOOK_API_KEY", "")
        self.complete_fn = complete_fn
        self.settings = {
            "mode": "readback",
            "optimization_rule": True,
            "auto_save": False,
            "max_memory_items": 12,
        }
        self.settings.update(self.store.settings())

    def _load_config(self):
        try:
            return model_client.load_config()
        except ValueError:
            return {name: "" for name in model_client.REQUIRED_ENV + model_client.OPTIONAL_ENV}

    def model_ready(self):
        return bool(self.config.get("BOOK_BASE_URL") and self.config.get("BOOK_MODEL")
                    and self.key) and self.complete_fn is not None

    def engine(self):
        cfg = dict(self.config)
        cfg.update(self.settings)
        return Engine(self.store, cfg, self.complete_fn if self.model_ready() else None)

    def public_settings(self):
        return {
            "base_url": self.config.get("BOOK_BASE_URL", ""),
            "model": self.config.get("BOOK_MODEL", ""),
            "key_configured": bool(self.key),
            "model_ready": self.model_ready(),
            **self.settings,
        }

    def seed_demo(self):
        """写入一组构造对话与五条时间事件，便于逐项核查跨会话读取。"""
        store = self.store
        existing = {s["title"] for s in store.sessions()}
        # 先建时间事件，使日常记忆整理器能识别该字段已由时间事件管理
        if "读书计划 · 当前安排" not in existing:
            store.temporal.record({
                "id": "general", "key": "daily_reading_minutes", "scope": "global",
                "valid_from": "2026-06-01", "received_on": "2026-06-01",
                "operation": "set", "value": "20", "quote": "一般每天读书二十分钟。",
                "source_text": "一般每天读书二十分钟。",
            })
            for ident, scope, start, received, op, value, text in (
                ("initial", "读书计划", "2026-06-05", "2026-06-05", "set", "10",
                 "这项读书计划从六月五日起每天十分钟。"),
                ("new", "读书计划", "2026-06-18", "2026-06-16", "set", "25",
                 "六月十八日起每天改成二十五分钟。"),
                ("late", "读书计划", "2026-06-10", "2026-06-19", "set", "12",
                 "补充：六月十日起曾改成每天十二分钟。"),
                ("release", "读书计划", "2026-06-25", "2026-06-24", "release", "",
                 "六月二十五日起撤销专属安排，恢复一般偏好。"),
            ):
                store.temporal.record({
                    "id": ident, "key": "daily_reading_minutes", "scope": scope,
                    "valid_from": start, "received_on": received, "operation": op,
                    "value": value, "quote": text, "source_text": text,
                })
        if "日常 · 回答风格" not in existing:
            s = store.new_session("日常 · 回答风格", "global")
            src = store.add_message(s["id"], "user", "回答尽量简短，先说重点。")
            self.engine().extract("demo-reply-style", src, "global", auto_save=True, use_model=False)
        if "读书计划 · 当前安排" not in existing:
            s = store.new_session("读书计划 · 当前安排", "读书计划")
            store.add_message(s["id"], "user", "我打算每天读书二十分钟。")
            store.add_message(s["id"], "user", "最近忙，改成每天十分钟。")
        if "运动计划 · 当前安排" not in existing:
            s = store.new_session("运动计划 · 当前安排", "运动计划")
            src = store.add_message(s["id"], "user", "我打算每天运动三十分钟。")
            self.engine().extract("demo-exercise", src, "运动计划", auto_save=True, use_model=False)
        return {
            "sessions": len(store.sessions()),
            "active_memories": len(store.memories()),
            "temporal_events": len(store.rows("SELECT id FROM temporal_events")),
        }


def _json(obj, status=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def _html(path):
    return 200, path.read_bytes(), "text/html; charset=utf-8"


class Handler(BaseHTTPRequestHandler):
    state = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _bad(self, exc, status=400):
        self._send(*_json({"error": str(exc)}, status))

    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        st = self.state
        try:
            if p == "/":
                return self._send(*_html(WEB / "index.html"))
            if p in ("/index.html", "/app.js", "/style.css"):
                return self._send(*_html(WEB / p.lstrip("/")))
            if p == "/api/status":
                return self._send(*_json({
                    "settings": st.public_settings(),
                    "config": model_client.config_status(),
                    "counts": {
                        "sessions": len(st.store.sessions()),
                        "active_memories": len(st.store.memories()),
                        "pending_proposals": len(st.store.proposals()),
                        "temporal_events": len(st.store.rows("SELECT id FROM temporal_events")),
                        "runs": len(st.store.runs(100)),
                    },
                    "today": date.today().isoformat(),
                }))
            if p == "/api/state":
                scopes = ["global"] + [r["scope"] for r in st.store.rows(
                    "SELECT DISTINCT scope FROM temporal_events")]
                by_id = {}
                for sc in dict.fromkeys(scopes):
                    for e in st.store.temporal.timeline(sc):
                        by_id[e["id"]] = e
                events = sorted(by_id.values(),
                                key=lambda e: (e["received_on"], e["valid_from"], e["id"]))
                return self._send(*_json({
                    "settings": st.public_settings(),
                    "sessions": st.store.sessions(),
                    "memories": st.store.memories(history=True),
                    "proposals": st.store.proposals(),
                    "runs": st.store.runs(30),
                    "temporal_events": events,
                    "today": date.today().isoformat(),
                }))
            if p.startswith("/api/sessions/"):
                return self._send(*_json({
                    "session": st.store.session(p.rsplit("/", 1)[-1]),
                    "messages": st.store.messages(p.rsplit("/", 1)[-1]),
                }))
            if p.startswith("/api/runs/"):
                run = st.store.run(p.rsplit("/", 1)[-1])
                run["usage"] = usage(run)
                return self._send(*_json(run))
            if p == "/api/memories":
                return self._send(*_json({"memories": st.store.memories(history=True)}))
            if p == "/api/export":
                return self._send(*_json(st.store.export()))
            if p.startswith("/api/source/"):
                return self._send(*_json(
                    st.store.source(p.rsplit("/", 1)[-1], q.get("scope", ["global"])[0])))
            if p.startswith("/api/experiment/"):
                return self._send(*_json(run_experiment(p.rsplit("/", 1)[-1])))
            if p == "/api/experiments":
                return self._send(*_json({"ids": list(EXPERIMENTS)}))
            return self._bad(RuntimeError("未知接口：" + p), 404)
        except (ValueError, KeyError) as exc:
            return self._bad(exc, 404)
        except Exception as exc:
            return self._bad(exc, 500)

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        st = self.state
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            with st.lock:
                if p == "/api/settings":
                    url = (data.get("base_url") or "").strip()
                    if url:
                        parsed = urlparse(url)
                        if parsed.scheme not in ("https", "http") or not parsed.hostname:
                            raise ValueError("模型接口地址无效")
                        if parsed.username or parsed.password or parsed.query:
                            raise ValueError("服务地址不能包含密钥或查询参数")
                        st.config["BOOK_BASE_URL"] = url.rstrip("/")
                    if data.get("model"):
                        st.config["BOOK_MODEL"] = str(data["model"]).strip()
                    if data.get("api_key"):
                        st.key = str(data["api_key"]).strip()
                    if data.get("clear_key"):
                        st.key = ""
                    patch = {k: v for k, v in data.items()
                             if k in ("mode", "optimization_rule", "auto_save", "max_memory_items")}
                    if patch:
                        st.settings.update(patch)
                        st.store.configure(patch)
                    return self._send(*_json({"ok": True, "settings": st.public_settings()}))
                if p == "/api/seed":
                    return self._send(*_json(st.seed_demo()))
                if p == "/api/sessions":
                    row = st.store.new_session(data.get("title", "新的对话"), data.get("scope", "global"))
                    return self._send(*_json(row))
                if p == "/api/chat":
                    use_model = bool(data.get("use_model", st.model_ready()))
                    if use_model and not st.model_ready():
                        raise ValueError("模型未就绪：请先在 .env 或设置中配置接口、模型名与密钥")
                    eng = st.engine()
                    tq = data.get("temporal_query")
                    if tq:
                        tq = {"key": str(tq.get("key", "")).strip(),
                              "effective_at": day(tq.get("effective_at")),
                              "known_at": day(tq.get("known_at"))}
                    out = eng.run_chat(
                        data["session_id"], data["text"],
                        mode=data.get("mode", st.settings["mode"]),
                        remember=bool(data.get("remember", True)),
                        style=data.get("style", "chat"),
                        temporal_query=tq,
                        event_date=data.get("event_date"),
                        use_model=use_model,
                        rule_enabled=bool(data.get("optimization_rule", st.settings["optimization_rule"])),
                    )
                    return self._send(*_json(out))
                if p == "/api/context/preview":
                    eng = st.engine()
                    scope = st.store.session(data["session_id"])["scope"]
                    tq = data.get("temporal_query")
                    if tq:
                        tq = {"key": tq.get("key", ""), "effective_at": day(tq.get("effective_at")),
                              "known_at": day(tq.get("known_at"))}
                    snap = eng.snapshot(scope, data.get("text", ""), tq)
                    return self._send(*_json(snap))
                if p.startswith("/api/proposals/"):
                    pid = p.rsplit("/", 1)[-1]
                    memory = st.store.decide(pid, bool(data.get("accept")))
                    return self._send(*_json({"ok": True, "memory": memory}))
                if p.startswith("/api/memories/") and p.endswith("/withdraw"):
                    mid = p.split("/")[3]
                    st.store.withdraw(mid)
                    return self._send(*_json({"ok": True}))
                if p.startswith("/api/memories/") and p.endswith("/edit"):
                    mid = p.split("/")[3]
                    return self._send(*_json({"memory": st.store.edit(mid, data["value"], data.get("kind"))}))
                if p == "/api/temporal":
                    inserted = st.store.temporal.record(data)
                    return self._send(*_json({"ok": True, "inserted": inserted}))
                if p == "/api/temporal/query":
                    key, scope = data["key"], data["scope"]
                    eff, known = day(data["effective_at"]), day(data["known_at"])
                    eng = st.engine()
                    return self._send(*_json({
                        "resolve": st.store.temporal.resolve(key, scope, eff, known),
                        "compare_order": st.store.temporal.compare_order(key, scope, eff, known),
                        "snapshot": eng.snapshot(scope, data.get("question", ""),
                                                 {"key": key, "effective_at": eff, "known_at": known}),
                    }))
                if p == "/api/readback":
                    return self._send(*_json(readback_recover(CASE_5_1, data.get("source_id", "m04"))))
                if p == "/api/reading/compare":
                    return self._send(*_json(reading_compare(budget_chars=int(data.get("budget_chars", 160)))))
                if p == "/api/compare":
                    from .retrieval import terms
                    eng = st.engine()
                    scope = st.store.session(data["session_id"])["scope"]
                    question = data.get("text", "")
                    snap = eng.snapshot(scope, question)
                    recent = st.store.messages(data["session_id"])
                    check = data.get("required") or [t for t in terms(question) if len(t) >= 2][:6]
                    packed = {"完整历史": snap["history"], "整理记忆": snap["memories"],
                              "最近 6 条": recent[-6:]}
                    evidence = {m: [c for c in check if c in json.dumps(packed[m], ensure_ascii=False)]
                                for m in packed}
                    return self._send(*_json({
                        "snapshot": snap, "required": check,
                        "evidence": evidence,
                        "evidence_recall": {m: (len(v) / len(check) if check else None)
                                            for m, v in evidence.items()},
                        "read_only": True,
                    }))
                return self._bad(RuntimeError("未知接口：" + p), 404)
        except (ValueError, KeyError) as exc:
            return self._bad(exc, 400)
        except Exception as exc:
            return self._bad(exc, 500)


def create_server(db_path=None, complete_fn=None, port=DEFAULT_PORT):
    state = State(db_path, complete_fn)
    Handler.state = state
    return ThreadingHTTPServer(("127.0.0.1", port), Handler), state


def main():
    import argparse
    from .model_client import complete
    ap = argparse.ArgumentParser(description="第 5 章 Feya 个人记忆助手")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--db", default=None)
    ap.add_argument("--no-model", action="store_true", help="只启动本地整理器与实验")
    args = ap.parse_args()
    httpd, _ = create_server(args.db, None if args.no_model else complete, args.port)
    print("Feya 第 5 章已启动：http://%s:%d/" % (args.host, args.port), flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
