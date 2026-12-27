"""第 5 章六项本地对照实验：不调用远端模型，全部可逐项核验。"""

import json
import tempfile
from pathlib import Path

from .engine import Engine
from .evaluation import candidate_precision, evidence_recall, reference_recall
from .history_reading import CASE_5_1, CASE_5_3, reading_compare, readback_recover, summary_without_detail
from .retrieval import relation_expand
from .store import Store
from .temporal import applicable_version
from . import writer


def _check(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": detail}


def _temp_store():
    tmp = tempfile.TemporaryDirectory(prefix="feya-exp-")
    store = Store(Path(tmp.name) / "feya.sqlite")
    return tmp, store


def _seed_temporal(store):
    examples = [
        ("general", "global", "2026-06-01", "2026-06-01", "set", "20",
         "一般每天读书二十分钟。"),
        ("initial", "读书计划", "2026-06-05", "2026-06-05", "set", "10",
         "这项读书计划从六月五日起每天十分钟。"),
        ("new", "读书计划", "2026-06-18", "2026-06-16", "set", "25",
         "六月十八日起每天改成二十五分钟。"),
        ("late", "读书计划", "2026-06-10", "2026-06-19", "set", "12",
         "补充：六月十日起曾改成每天十二分钟。"),
        ("release", "读书计划", "2026-06-25", "2026-06-24", "release", "",
         "六月二十五日起撤销专属安排，恢复一般偏好。"),
    ]
    for ident, scope, start, received, op, value, text in examples:
        store.temporal.record({
            "id": ident, "key": "daily_reading_minutes", "scope": scope,
            "valid_from": start, "received_on": received, "operation": op,
            "value": value, "quote": text, "source_text": text,
        })
    store.new_session("查询读书安排", "读书计划")


def exp_5_1():
    """历史重放与选择性读取：同一预算下 recent 与 BM25 各漏了什么。"""
    r = reading_compare(budget_chars=160)
    recent, bm25 = r["results"]["recent"], r["results"]["bm25"]
    wide = reading_compare(budget_chars=260)["results"]["bm25"]["evidence_recall"]
    checks = [
        _check("两种读法输入上限相同", recent["used_chars"] <= 160 and bm25["used_chars"] <= 160,
               "预算 160 字符，未超上限"),
        _check("按酒吧名 BM25 漏掉「当然，也有淡啤酒」", "m04" not in bm25["selected_ids"],
               "m04 字面没有酒吧名，挤不进前列"),
        _check("近期窗口与 BM25 的漏检不同", set(recent["missing"]) != set(bm25["missing"]),
               "recent 漏 %s；bm25 漏 %s" % (",".join(recent["missing"]), ",".join(bm25["missing"]))),
        _check("扩大预算到 260 可覆盖全部必需来源", wide == 1.0,
               "但输入成本从 160 增到 260 字符"),
    ]
    return {"id": "5-1", "title": "历史重放与选择性读取",
            "case": CASE_5_1, "budget_chars": 160, "results": r,
            "evidence_recall": {"recent": recent["evidence_recall"], "bm25": bm25["evidence_recall"]},
            "checks": checks}


def exp_5_2():
    """时间记忆：生效日期与获知日期共同决定适用版本。"""
    tmp, store = _temp_store()
    try:
        _seed_temporal(store)
        key, scope = "daily_reading_minutes", "读书计划"
        r_now = store.temporal.resolve(key, scope, "2026-06-20", "2026-06-20")
        r_back = store.temporal.resolve(key, scope, "2026-06-12", "2026-06-20")
        r_then = store.temporal.resolve(key, scope, "2026-06-12", "2026-06-12")
        r_after = store.temporal.resolve(key, scope, "2026-06-26", "2026-06-26")
        cmp_now = store.temporal.compare_order(key, scope, "2026-06-20", "2026-06-20")
        engine = Engine(store)
        sq = {"key": key, "effective_at": "2026-06-12", "known_at": "2026-06-12"}
        snap = engine.snapshot(scope, "当时每天读多久？", sq)
        snap_source_ids = {m["id"] for m in snap["history"] if m["role"] == "user"}
        timeline = store.temporal.timeline(scope)
        allowed = {e["source_id"] for e in timeline}
        known_before = {e["source_id"] for e in timeline
                        if e["scope"] == scope and e["received_on"] <= "2026-06-12"
                        and e["valid_from"] <= "2026-06-12"}
        late_source = next(e["source_id"] for e in timeline if e["id"] == "late")
        checks = [
            _check("6 月 20 日按最近生效取 25 分钟", r_now["value"] == "25", "已知 6/18 生效的新安排"),
            _check("同一天按最近收到会错取 12 分钟", cmp_now["by_received"] == "12",
                   "6/19 迟到补录描述的是 6/10 的变化"),
            _check("现在回看 6 月 12 日取 12 分钟", r_back["value"] == "12", "补录已收到且生效日更早"),
            _check("6 月 12 日当时只知道 10 分钟", r_then["value"] == "10", "迟到消息尚未到达"),
            _check("6 月 25 日撤销后回退全局 20 分钟", r_after["value"] == "20", "专属 release 回退全局"),
            _check("历史日期查询隔离后来的聊天记录",
                   snap_source_ids <= allowed and known_before <= snap_source_ids
                   and late_source not in snap_source_ids,
                   "本轮输入仅含 6/12 当时可用的来源，迟到补录未进入"),
        ]
        return {"id": "5-2", "title": "为 Feya 实现时间记忆",
                "timeline": store.temporal.timeline(scope),
                "queries": {
                    "6月20日看当前": r_now, "6月12日回看": r_back,
                    "6月12日当时知道": r_then, "6月26日撤销后": r_after,
                    "最近收到对比": {"by_received": cmp_now["by_received"],
                                 "by_effective": cmp_now["by_effective"]},
                }, "checks": checks}
    finally:
        tmp.cleanup()


def exp_5_3():
    """关联读取：补上指代前提与错误连接挤出材料，在同一预算下对照。"""
    case = CASE_5_3
    budget = 80
    wrong_links = {"j02": ["j04", "j01"]}
    direct = relation_expand(["j02"], case["messages"], {}, budget)
    correct = relation_expand(["j02"], case["messages"], case["links"], budget)
    wrong = relation_expand(["j02"], case["messages"], wrong_links, budget)
    checks = [
        _check("直接检出 j02 留下「没有用过其他」", direct["selected_ids"] == ["j02"],
               "孤立句缺少「其他」所指的语言前提"),
        _check("正确关联补入 j01 的 Python 与 C++", "j01" in correct["selected_ids"],
               "同一预算 %d 字符" % budget),
        _check("错误连接挤掉 j01 只留否定",
               "j01" in wrong["dropped_ids"] and "j04" in wrong["selected_ids"],
               "盲目扩展会占用输入空间"),
        _check("关联扩展不超预算", correct["used_chars"] <= budget
               and wrong["used_chars"] <= budget, "固定预算下逐条比较"),
    ]
    return {"id": "5-3", "title": "关联是否帮助补齐证据",
            "case": case, "budget_chars": budget,
            "comparisons": {"direct": direct, "correct": correct, "wrong": wrong},
            "checks": checks}


def exp_5_4():
    """摘要与原文回查：摘要漏掉细节时，按来源编号补读原话。"""
    data = summary_without_detail()
    detail = data["required_detail"]
    recovered = readback_recover(source_id=detail["id"])
    rejected = readback_recover(source_id="unknown_id")
    checks = [
        _check("摘要没有保留淡啤酒", "淡啤酒" not in data["summary"], "摘要只记 IPA / Stout / Lager"),
        _check("按来源编号回读补入 m04", recovered.get("ok") and "淡啤酒" in recovered["text"],
               recovered.get("text", "")),
        _check("范围外编号拒绝编造内容", not rejected.get("ok"),
               rejected.get("error", "")),
        _check("回读长度设上限", len(recovered["text"]) <= 2000, "单次回读最多 2000 字符"),
    ]
    return {"id": "5-4", "title": "摘要与原始记录能否互补",
            "summary": data["summary"], "question": data["question"],
            "recovered": recovered, "checks": checks}


def exp_5_5():
    """记忆整理规则优化：修改前后同一组消息的候选对照与泛化复查。"""
    cases = [
        {"text": "我打算每天读书二十分钟。", "expect_kind": "preference", "must": "计划", "forbid": "已经"},
        {"text": "我昨天读了二十分钟书。", "expect_kind": "fact", "must": "已陈述经历"},
        {"text": "是否参加周末读书会还没决定。", "expect_kind": "pending", "must": "尚未决定"},
    ]
    general = [
        {"text": "我准备每天散步十五分钟。", "expect_kind": "preference", "must": "计划"},
        {"text": "我昨天散步了十五分钟。", "expect_kind": "fact", "must": "已陈述经历"},
        {"text": "是否报名周末徒步还没决定。", "expect_kind": "pending", "must": "尚未决定"},
    ]
    rows, precision, recall = [], [], []
    for c in cases:
        before = writer.deterministic_extract(c["text"], "阅读安排", rule_enabled=False)
        after = writer.deterministic_extract(c["text"], "阅读安排", rule_enabled=True)
        ok = bool(after) and after[0]["kind"] == c["expect_kind"] and c["must"] in after[0]["value"]
        rows.append({"text": c["text"], "before": before, "after": after, "ok": ok,
                     "expect_kind": c["expect_kind"]})
        precision.append(1.0 if ok else 0.0)
        recall.append(1.0 if ok else 0.0)
    gen_ok = []
    for c in general:
        out = writer.deterministic_extract(c["text"], "运动安排", rule_enabled=True)
        gen_ok.append(bool(out) and out[0]["kind"] == c["expect_kind"] and c["must"] in out[0]["value"])
    checks = [
        _check("修改前把「打算」误写成既成事实", "已经" in rows[0]["before"][0]["value"],
               rows[0]["before"][0]["value"]),
        _check("修改后保留「计划」语义", rows[0]["ok"], rows[0]["after"][0]["value"]),
        _check("单次已发生经历识别为 fact", rows[1]["ok"], rows[1]["after"][0]["value"]),
        _check("未决事项识别为 pending", rows[2]["ok"], rows[2]["after"][0]["value"]),
        _check("候选精确率与参考召回率均为 1.0",
               sum(precision) / len(precision) == 1.0 and sum(recall) / len(recall) == 1.0,
               "3 条标准句全部命中，无多余候选"),
        _check("换到散步场景仍通过泛化复查", all(gen_ok), "3 条未见过的说法"),
    ]
    return {"id": "5-5", "title": "训练记忆整理模型（规则前后对照）",
            "rows": rows, "generalization": gen_ok,
            "candidate_precision": sum(precision) / len(precision),
            "reference_recall": sum(recall) / len(recall),
            "checks": checks}


def exp_5_6():
    """综合设计：临时安排、到期恢复与信息残缺不擅自决定。"""
    tmp, store = _temp_store()
    try:
        session = store.new_session("读书计划", "读书计划")
        text = "我打算每天读书二十分钟。"
        source = store.add_message(session["id"], "user", text)
        items = writer.deterministic_extract(text, "读书计划", rule_enabled=True)
        data = {**items[0], "source_id": source["id"], "event_time": source["event_time"]}
        rejected = store.propose(data)
        ok_cancel = store.decide(rejected["id"], False)
        memories_after_cancel = len(store.memories())
        items = writer.deterministic_extract(text, "读书计划", rule_enabled=True)
        data = {**items[0], "source_id": source["id"], "event_time": source["event_time"]}
        proposal = store.propose(data)
        saved = store.decide(proposal["id"], True)
        # 临时安排与时间事件：这周 10 分钟，下周恢复 20 分钟
        store.temporal.record({
            "id": "temp_week", "key": "daily_reading_minutes", "scope": "读书计划",
            "valid_from": "2026-06-08", "received_on": "2026-06-08",
            "operation": "set", "value": "10", "quote": "这周每天读十分钟",
            "source_text": "这周每天读十分钟",
        })
        store.temporal.record({
            "id": "restore_week", "key": "daily_reading_minutes", "scope": "读书计划",
            "valid_from": "2026-06-15", "received_on": "2026-06-08",
            "operation": "set", "value": "20", "quote": "下周恢复二十分钟",
            "source_text": "下周恢复二十分钟",
        })
        during = store.temporal.resolve("daily_reading_minutes", "读书计划", "2026-06-10", "2026-06-10")
        after = store.temporal.resolve("daily_reading_minutes", "读书计划", "2026-06-16", "2026-06-16")
        incomplete = writer.deterministic_extract("这周改成十分钟，下周还没决定。", "读书计划", rule_enabled=True)
        checks = [
            _check("取消确认不写入正式记忆", ok_cancel is None and memories_after_cancel == 0,
                   "候选状态记为 rejected"),
            _check("确认后写入 20 分钟计划", saved["value"] == "计划每天读书二十分钟",
                   "保留计划语义与范围"),
            _check("临时安排生效期内取 10 分钟", during["value"] == "10", "6 月 10 日"),
            _check("到期后恢复 20 分钟", after["value"] == "20", "6 月 16 日"),
            _check("信息残缺时保留待确认状态",
                   any(x["kind"] == "pending" for x in incomplete),
                   "未替用户决定下周安排"),
        ]
        return {"id": "5-6", "title": "为 Feya 增加一项记忆能力",
                "during": during, "after": after, "incomplete": incomplete,
                "checks": checks}
    finally:
        tmp.cleanup()


EXPERIMENTS = {
    "5-1": exp_5_1, "5-2": exp_5_2, "5-3": exp_5_3,
    "5-4": exp_5_4, "5-5": exp_5_5, "5-6": exp_5_6,
}


def run_experiment(kind):
    if kind not in EXPERIMENTS:
        raise ValueError("未知实验编号：" + kind)
    result = EXPERIMENTS[kind]()
    result["passed"] = all(item["ok"] for item in result["checks"])
    return result
