"""时间记忆：同时保存生效日期与获知日期，事件不可变，撤销只解除专属覆盖。

日期精度到天；received_on 是知识时间，valid_from 是事实生效时间。
两个日期条件共同过滤候选，再按 valid_from 选最新，避免迟到补录挤掉较新安排。
"""
import json
from datetime import date

from .store import now, uid

REQUIRED = {"id", "key", "scope", "valid_from", "received_on",
            "operation", "value", "source_id", "quote"}


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期须为 YYYY-MM-DD")
    return value


def applicable_version(events, effective_at, known_at):
    """章内单条要求的选择规则：先按两个日期过滤，再按生效日期取最新。"""
    day(effective_at)
    day(known_at)
    eligible = [e for e in events
                if e["received_on"] <= known_at and e["valid_from"] <= effective_at]
    return max(eligible, key=lambda e: e["valid_from"], default=None)


class TemporalMemory:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def validate(event):
        if set(event) != REQUIRED or not all(isinstance(v, str) for v in event.values()):
            raise ValueError("时间事件字段不完整")
        if not all(event[k].strip() for k in ("id", "key", "scope", "source_id", "quote")):
            raise ValueError("标识与来源不能为空")
        day(event["valid_from"])
        day(event["received_on"])
        if event["operation"] not in ("set", "release") or (event["operation"] == "release" and event["scope"] == "global"):
            raise ValueError("撤销只适用于专属范围")
        if event["operation"] == "set" and not event["value"].strip():
            raise ValueError("设置值不能为空")

    @staticmethod
    def insert(db, event):
        payload = json.dumps(event, ensure_ascii=False, sort_keys=True)
        old = db.execute("SELECT payload FROM temporal_events WHERE id=?", (event["id"],)).fetchone()
        if old:
            if old["payload"] != payload:
                raise ValueError("同一事件编号的内容发生冲突")
            return False
        try:
            db.execute("INSERT INTO temporal_events VALUES (?,?,?,?,?,?)",
                       tuple(event[k] for k in ("id", "key", "scope", "valid_from", "received_on"))
                       + (payload,))
        except __import__("sqlite3").IntegrityError:
            raise ValueError("同一范围与生效日存在冲突，请先明确采用哪项要求") from None
        return True

    def put(self, event):
        """写入已落盘的用户原话作为来源，并校验逐字引用。"""
        self.validate(event)
        source = self.store.source(event["source_id"], event["scope"])
        if source["scope"] != event["scope"] or event["quote"] not in source["text"]:
            raise ValueError("来源范围或逐字引用不匹配")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self.insert(db, event)

    def record(self, event):
        """导入已确认的构造来源；重放保留原始 source_id。"""
        event = dict(event)
        text = event.pop("source_text")
        if not isinstance(text, str) or not text or event["quote"] not in text:
            raise ValueError("逐字引用不在原文中")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT payload FROM temporal_events WHERE id=?", (event["id"],)).fetchone()
            if old:
                original = json.loads(old["payload"])
                event["source_id"] = original["source_id"]
                source = db.execute("SELECT text FROM messages WHERE id=?", (event["source_id"],)).fetchone()
                if not source or source["text"] != text:
                    raise ValueError("同编号来源内容冲突")
            else:
                event["source_id"] = uid()
            self.validate(event)
            inserted = self.insert(db, event)
            if inserted:
                session_id = uid()
                created = now()
                db.execute("INSERT INTO sessions VALUES (?,?,?,?)",
                           (session_id, "安排来源", event["scope"], created))
                db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?)",
                           (event["source_id"], session_id, "user", text,
                            event["received_on"] + "T00:00:00+00:00", created))
            return inserted

    def keys(self, scope):
        return [r["key"] for r in self.store.rows(
            "SELECT DISTINCT key FROM temporal_events WHERE scope IN (?,?)", ("global", scope))]

    def timeline(self, scope):
        rows = self.store.rows(
            "SELECT payload FROM temporal_events WHERE scope IN (?,?) "
            "ORDER BY received_on,valid_from,id", ("global", scope))
        return [json.loads(r["payload"]) for r in rows]

    def resolve(self, key, scope, effective_at, known_at):
        """双日期查询：事项专属覆盖全局，专属 release 回退到全局一般偏好。"""
        day(effective_at)
        day(known_at)
        rows = self.store.rows(
            "SELECT payload FROM temporal_events "
            "WHERE key=? AND scope IN ('global',?) AND received_on<=? AND valid_from<=? "
            "ORDER BY valid_from, received_on, id",
            (key, scope, known_at, effective_at))
        latest = {}
        for row in rows:
            event = json.loads(row["payload"])
            latest[event["scope"]] = event
        local = latest.get(scope)
        if local and local["operation"] == "set":
            selected = [local]
        else:
            selected = ([latest["global"]] if "global" in latest else [])
            if local and scope != "global":
                selected.append(local)
        value = next((e["value"] for e in selected if e["operation"] == "set"), None)
        return {
            "key": key, "scope": scope, "effective_at": effective_at, "known_at": known_at,
            "value": value, "events": selected,
            "status": "known" if value is not None else "unknown",
        }

    def memories(self, scope, effective_at, known_at, key=None):
        results = [self.resolve(k, scope, effective_at, known_at)
                   for k in ([key] if key else self.keys(scope))]
        records = []
        for result in results:
            for event in result["events"]:
                records.append({
                    "id": event["id"], "key": event["key"], "scope": event["scope"],
                    "title": event["key"], "kind": "preference",
                    "value": event["value"] if event["operation"] == "set"
                    else "撤销专属要求，恢复一般偏好",
                    "quote": event["quote"], "source_id": event["source_id"],
                    "event_time": event["valid_from"], "received_on": event["received_on"],
                    "operation": event["operation"],
                })
        return records, results

    def compare_order(self, key, scope, effective_at, known_at):
        """对照「最近收到」与「最近生效」两种读法，说明迟到补录造成的分歧。"""
        rows = self.store.rows(
            "SELECT payload FROM temporal_events "
            "WHERE key=? AND scope=? AND received_on<=? AND valid_from<=? ORDER BY valid_from",
            (key, scope, known_at, effective_at))
        events = [json.loads(r["payload"]) for r in rows]
        by_received = max(events, key=lambda e: e["received_on"], default=None)
        by_effective = applicable_version(events, effective_at, known_at)
        return {
            "events": events,
            "by_received": by_received["value"] if by_received else None,
            "by_received_id": by_received["id"] if by_received else None,
            "by_effective": by_effective["value"] if by_effective else None,
            "by_effective_id": by_effective["id"] if by_effective else None,
            "resolved": self.resolve(key, scope, effective_at, known_at),
        }
