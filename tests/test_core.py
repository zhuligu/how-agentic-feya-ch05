"""第 5 章 Feya 记忆系统核心自测（仅标准库）。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from feya import writer
from feya.engine import Engine
from feya.evaluation import (answer_accuracy, candidate_precision, evidence_recall,
                             layered_diagnose, reference_recall)
from feya.experiments import run_experiment
from feya.history_reading import CASE_5_1, reading_compare, readback_recover, summary_without_detail
from feya.retrieval import (bm25_scores, normalize, pack_with_metadata, rank_memories,
                            relation_expand, select_memories, select_messages, terms)
from feya.store import Store
from feya.temporal import applicable_version, day


def make_store():
    tmp = tempfile.TemporaryDirectory(prefix="feya-test-")
    store = Store(Path(tmp.name) / "feya.sqlite")
    return tmp, store


def propose_and_confirm(store, session, text, scope="global", accept=True):
    source = store.add_message(session["id"], "user", text)
    items = writer.deterministic_extract(text, scope, rule_enabled=True)
    data = {**items[0], "source_id": source["id"], "event_time": source["event_time"]}
    p = store.propose(data)
    return store.decide(p["id"], accept), source


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.store = make_store()

    def tearDown(self):
        self.tmp.cleanup()

    def test_session_and_message_source_scope(self):
        s = self.store.new_session("读书计划", "读书计划")
        src = self.store.add_message(s["id"], "user", "我打算每天读书二十分钟。")
        self.assertEqual(self.store.source(src["id"], "读书计划")["text"], src["text"])
        with self.assertRaises(ValueError):
            self.store.source(src["id"], "运动计划")

    def test_decide_accept_writes_active_memory(self):
        s = self.store.new_session("日常", "global")
        mem, src = propose_and_confirm(self.store, s, "回答尽量简短，先说重点。")
        self.assertEqual(mem["status"], "active")
        self.assertEqual(mem["source_id"], src["id"])
        self.assertIn("简短", mem["quote"])

    def test_decide_reject_keeps_no_active_memory(self):
        s = self.store.new_session("日常", "global")
        mem, _ = propose_and_confirm(self.store, s, "回答尽量简短。", accept=False)
        self.assertIsNone(mem)
        self.assertEqual(len(self.store.memories()), 0)
        self.assertEqual(self.store.rows("SELECT status FROM proposals")[0]["status"], "rejected")

    def test_version_supersede_and_history(self):
        s = self.store.new_session("日常", "global")
        mem1, _ = propose_and_confirm(self.store, s, "回答尽量简短，先说重点。")
        src2 = self.store.add_message(s["id"], "user", "回答尽量简短，先说重点。")
        items = writer.deterministic_extract("回答尽量简短，先说重点。", "global")
        p = self.store.propose({**items[0], "source_id": src2["id"],
                                "event_time": "2099-01-01T00:00:00+00:00"})
        mem2 = self.store.decide(p["id"], True)
        self.assertEqual(mem2["previous_id"], mem1["id"])
        self.assertEqual(mem2["status"], "active")
        self.assertEqual(self.store.rows("SELECT status FROM memories WHERE id=?", (mem1["id"],))[0]["status"],
                         "superseded")
        self.assertEqual(len(self.store.memories(history=True)), 2)

    def test_earlier_event_time_saved_as_historical(self):
        s = self.store.new_session("日常", "global")
        mem1, _ = propose_and_confirm(self.store, s, "回答尽量简短。")
        src2 = self.store.add_message(s["id"], "user", "回答尽量简短。")
        items = writer.deterministic_extract("回答尽量简短。", "global")
        p = self.store.propose({**items[0], "source_id": src2["id"],
                                "event_time": "2000-01-01T00:00:00+00:00"})
        mem2 = self.store.decide(p["id"], True)
        self.assertEqual(mem2["status"], "historical")
        self.assertEqual(self.store.rows("SELECT status FROM memories WHERE id=?", (mem1["id"],))[0]["status"],
                         "active")

    def test_withdraw_and_edit(self):
        s = self.store.new_session("日常", "global")
        mem, _ = propose_and_confirm(self.store, s, "回答尽量简短，先说重点。")
        edited = self.store.edit(mem["id"], "回答简洁，先给结论。")
        self.assertEqual(edited["value"], "回答简洁，先给结论。")
        self.store.withdraw(edited["id"])
        self.assertEqual(len(self.store.memories()), 0)
        self.assertEqual(self.store.rows("SELECT status FROM memories WHERE id=?",
                                         (edited["id"],))[0]["status"], "withdrawn")

    def test_active_prefers_scope_over_global(self):
        sg = self.store.new_session("日常", "global")
        propose_and_confirm(self.store, sg, "回答尽量简短，先说重点。")
        sr = self.store.new_session("读书计划", "读书计划")
        src = self.store.add_message(sr["id"], "user", "回答尽量详细，先说重点。")
        items = writer.deterministic_extract("回答尽量详细，先说重点。", "读书计划")
        self.store.decide(self.store.propose({**items[0], "source_id": src["id"],
                                              "event_time": src["event_time"]})["id"], True)
        active = {m["scope"]: m["value"] for m in self.store.active("读书计划")}
        self.assertIn("详细", active["读书计划"])

    def test_export_excludes_settings_and_keys(self):
        exported = self.store.export()
        self.assertNotIn("settings", exported)
        self.assertIn("messages", exported)
        self.assertIn("temporal_events", exported)


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.store = make_store()

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        data = [
            ("g", "global", "2026-06-01", "2026-06-01", "set", "20", "一般每天读书二十分钟。"),
            ("a", "读书计划", "2026-06-05", "2026-06-05", "set", "10", "六月五日起每天十分钟。"),
            ("b", "读书计划", "2026-06-18", "2026-06-16", "set", "25", "六月十八日起改成二十五分钟。"),
            ("c", "读书计划", "2026-06-10", "2026-06-19", "set", "12", "六月十日起曾改成十二分钟。"),
            ("r", "读书计划", "2026-06-25", "2026-06-24", "release", "", "六月二十五日起恢复一般偏好。"),
        ]
        for ident, scope, vf, ro, op, val, text in data:
            self.store.temporal.record({"id": ident, "key": "daily_reading_minutes", "scope": scope,
                                        "valid_from": vf, "received_on": ro, "operation": op,
                                        "value": val, "quote": text, "source_text": text})

    def test_day_validation(self):
        self.assertEqual(day("2026-06-20"), "2026-06-20")
        with self.assertRaises(ValueError):
            day("2026/06/20")

    def test_applicable_version_formula(self):
        events = [{"valid_from": "2026-06-05", "received_on": "2026-06-05", "id": "a"},
                  {"valid_from": "2026-06-18", "received_on": "2026-06-16", "id": "b"},
                  {"valid_from": "2026-06-10", "received_on": "2026-06-19", "id": "c"}]
        self.assertEqual(applicable_version(events, "2026-06-20", "2026-06-20")["id"], "b")
        self.assertEqual(applicable_version(events, "2026-06-12", "2026-06-20")["id"], "c")
        self.assertEqual(applicable_version(events, "2026-06-12", "2026-06-12")["id"], "a")

    def test_resolve_two_dates_and_release(self):
        self._seed()
        r = self.store.temporal.resolve
        self.assertEqual(r("daily_reading_minutes", "读书计划", "2026-06-20", "2026-06-20")["value"], "25")
        self.assertEqual(r("daily_reading_minutes", "读书计划", "2026-06-12", "2026-06-20")["value"], "12")
        self.assertEqual(r("daily_reading_minutes", "读书计划", "2026-06-12", "2026-06-12")["value"], "10")
        self.assertEqual(r("daily_reading_minutes", "读书计划", "2026-06-26", "2026-06-26")["value"], "20")
        self.assertEqual(r("daily_reading_minutes", "读书计划", "2026-06-02", "2026-06-02")["value"], "20")
        self.assertIsNone(r("daily_reading_minutes", "读书计划", "2026-05-31", "2026-05-31")["value"])

    def test_compare_order_exposes_late_supplement(self):
        self._seed()
        c = self.store.temporal.compare_order("daily_reading_minutes", "读书计划",
                                              "2026-06-20", "2026-06-20")
        self.assertEqual(c["by_received"], "12")
        self.assertEqual(c["by_effective"], "25")

    def test_record_idempotent_and_quote_checked(self):
        self._seed()
        before = len(self.store.rows("SELECT id FROM temporal_events"))
        self.assertFalse(self.store.temporal.record({
            "id": "a", "key": "daily_reading_minutes", "scope": "读书计划",
            "valid_from": "2026-06-05", "received_on": "2026-06-05", "operation": "set",
            "value": "10", "quote": "六月五日起每天十分钟。", "source_text": "六月五日起每天十分钟。"}))
        self.assertEqual(len(self.store.rows("SELECT id FROM temporal_events")), before)
        with self.assertRaises(ValueError):
            self.store.temporal.record({
                "id": "bad", "key": "k", "scope": "读书计划",
                "valid_from": "2026-06-05", "received_on": "2026-06-05", "operation": "set",
                "value": "10", "quote": "不存在的原话", "source_text": "六月五日起每天十分钟。"})


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.store = make_store()
        self.session = self.store.new_session("阅读安排", "阅读安排")
        self.source = self.store.add_message(self.session["id"], "user", "我打算每天读书二十分钟。")

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_accepts_exact_quote(self):
        item = {"key": "k", "title": "t", "value": "计划每天读书二十分钟",
                "kind": "preference", "scope": "阅读安排", "quote": "我打算每天读书二十分钟。"}
        accepted, rejected = writer.validate(json.dumps({"items": [item]}), self.source, "阅读安排")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(rejected, [])

    def test_validate_rejects_wrong_scope_and_bad_quote(self):
        item = {"key": "k", "title": "t", "value": "v", "kind": "preference",
                "scope": "global", "quote": "编造的一句话"}
        accepted, rejected = writer.validate(json.dumps({"items": [item]}), self.source, "阅读安排")
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 1)

    def test_validate_rejects_duplicate_keys(self):
        base = {"key": "same", "title": "t", "value": "v", "kind": "preference",
                "scope": "阅读安排", "quote": "我打算每天读书二十分钟。"}
        accepted, rejected = writer.validate(json.dumps({"items": [base, base]}),
                                             self.source, "阅读安排")
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 2)

    def test_deterministic_rule_preserves_plan_semantics(self):
        items = writer.deterministic_extract("我打算每天读书二十分钟。", "阅读安排", rule_enabled=True)
        self.assertEqual(items[0]["kind"], "preference")
        self.assertIn("计划", items[0]["value"])
        self.assertNotIn("已经", items[0]["value"])

    def test_rule_disabled_reproduces_bug(self):
        items = writer.deterministic_extract("我打算每天读书二十分钟。", "阅读安排", rule_enabled=False)
        self.assertIn("已经", items[0]["value"])

    def test_pending_and_fact_classification(self):
        a = writer.deterministic_extract("是否参加周末读书会还没决定。", "阅读安排")
        b = writer.deterministic_extract("我昨天读了二十分钟书。", "阅读安排")
        self.assertEqual(a[0]["kind"], "pending")
        self.assertEqual(b[0]["kind"], "fact")

    def test_writer_messages_include_optimization_rule(self):
        p = {"current_message": {"text": "x"}, "scope": "global",
             "existing_memory": [], "recent_user_messages": []}
        self.assertIn(writer.OPTIMIZATION_RULE, writer.messages(p, True)[0]["content"])
        self.assertNotIn(writer.OPTIMIZATION_RULE, writer.messages(p, False)[0]["content"])


class RetrievalTests(unittest.TestCase):
    def test_terms_bigram_and_ascii(self):
        self.assertIn("读书", terms("我打算每天读书二十分钟"))
        self.assertIn("mcgee", terms("McGee's"))

    def test_bm25_prefers_relevant(self):
        corpus = [{"id": "a", "text": "McGee's 酒吧点了一杯 IPA"},
                  {"id": "b", "text": "周末整理书架和旧杂志"}]
        scores = bm25_scores(corpus, terms("McGee's 酒吧"))
        self.assertGreater(scores["a"], scores["b"])

    def test_normalize_range(self):
        self.assertEqual(normalize([1, 2, 3]), [0.0, 0.5, 1.0])
        self.assertEqual(normalize([5, 5]), [1.0, 1.0])

    def test_select_memories_priority(self):
        records = [
            {"title": "回答风格", "value": "简短", "scope": "global", "kind": "preference", "event_time": "1"},
            {"title": "每日阅读时长", "value": "计划每天读书二十分钟", "scope": "读书计划",
             "kind": "preference", "event_time": "2"},
        ]
        top = select_memories(records, "我计划每天读多久？", "读书计划", 1)[0]
        self.assertEqual(top["key"] if "key" in top else top["title"], "每日阅读时长")

    def test_rank_memories_normalized_three_signals(self):
        records = [{"title": "回答风格", "value": "简短", "kind": "preference",
                    "importance": 3, "last_accessed": 1},
                   {"title": "每日阅读时长", "value": "计划每天读书二十分钟", "kind": "preference",
                    "importance": 3, "last_accessed": 10}]
        top = rank_memories("每天读书多久", records, 10, 1)[0]
        self.assertIn("读书", top["value"])

    def test_select_messages_never_exceeds_budget(self):
        r = select_messages(CASE_5_1["messages"], "McGee's 酒吧", 160, mode="bm25")
        self.assertLessEqual(r["used_chars"], 160)
        self.assertIn("m04", r["dropped_ids"])

    def test_relation_expand_and_budget(self):
        case = CASE_5_1
        r = relation_expand(["m01"], case["messages"], {"m01": ["m03", "m04"]}, 100)
        self.assertLessEqual(r["used_chars"], 100)
        self.assertIn("m01", r["selected_ids"])

    def test_pack_with_metadata_drops_whole_record(self):
        recs = [{"id": "a", "value": "x" * 30}, {"id": "b", "value": "y" * 200}]
        packed = pack_with_metadata(recs, 80)
        self.assertEqual([r["id"] for r in packed["records"]], ["a"])
        self.assertEqual(packed["dropped_ids"], ["b"])


class EvaluationTests(unittest.TestCase):
    def test_candidate_precision_and_reference_recall(self):
        ref = ["a", "b", "c"]
        pred = ["a", "b", "d"]
        self.assertEqual(candidate_precision(pred, ref), 2 / 3)
        self.assertEqual(reference_recall(pred, ref), 2 / 3)

    def test_evidence_recall(self):
        self.assertEqual(evidence_recall(["m01", "m03", "m04"], ["m01", "m04"]), 2 / 3)
        self.assertIsNone(evidence_recall([], ["m01"]))

    def test_answer_accuracy_counts_missing(self):
        items = [{"status": "scored", "correct": True},
                 {"status": "scored", "correct": False},
                 {"status": "missing", "correct": False}]
        self.assertEqual(answer_accuracy(items), 1 / 2)

    def test_layered_diagnose(self):
        d1 = layered_diagnose(["计划每天读书二十分钟"], ["计划每天读书二十分钟"], "计划每天读书二十分钟", ["读书", "二十分钟"])
        self.assertEqual(d1["layer"], "无失误")
        d2 = layered_diagnose(["计划每天读书"], ["计划每天读书"], "每天读书", ["二十分钟"])
        self.assertEqual(d2["layer"], "记忆表示与保存")
        d3 = layered_diagnose(["计划每天读书二十分钟"], ["计划每天读书"], "每天读书", ["二十分钟"])
        self.assertEqual(d3["layer"], "记忆读取与选择")


class EngineAndExperimentTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.store = make_store()

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_reads_active_and_recent(self):
        s = self.store.new_session("日常", "global")
        propose_and_confirm(self.store, s, "回答尽量简短，先说重点。")
        snap = Engine(self.store).snapshot("global", "我希望你怎么回答？")
        self.assertEqual(len(snap["memories"]), 1)
        self.assertEqual(len(snap["history"]), 1)
        self.assertEqual(len(snap["sha256"]), 64)

    def test_local_answer_refuses_without_evidence(self):
        s = self.store.new_session("读书计划", "读书计划")
        self.store.add_message(s["id"], "user", "随便聊两句。")
        snap = Engine(self.store).snapshot("读书计划", "我计划每天读多久？")
        ans = Engine(self.store).local_answer("我计划每天读多久？", snap, "readback", [])
        self.assertIn("未找到可用依据", ans["text"])
        self.assertTrue(ans["local"])

    def test_run_chat_local_extracts_candidate_without_writing(self):
        s = self.store.new_session("日常", "global")
        out = Engine(self.store).run_chat(s["id"], "回答尽量简短，先说重点。", use_model=False)
        self.assertEqual(len(out["memory_update"]["proposals"]), 1)
        self.assertEqual(len(self.store.memories()), 0)
        self.assertIn("缺少依据", out["answer"]["text"])

    def test_temporal_query_isolates_later_history(self):
        self.store.temporal.record({
            "id": "a", "key": "daily_reading_minutes", "scope": "读书计划",
            "valid_from": "2026-06-05", "received_on": "2026-06-05",
            "operation": "set", "value": "10", "quote": "六月五日起每天十分钟。",
            "source_text": "六月五日起每天十分钟。",
        })
        s = self.store.new_session("读书计划", "读书计划")
        self.store.add_message(s["id"], "user", "后来又改成了每天三十分钟。")
        snap = Engine(self.store).snapshot("读书计划", "当时每天读多久？",
                                           {"key": "daily_reading_minutes",
                                            "effective_at": "2026-06-12", "known_at": "2026-06-12"})
        self.assertEqual(len(snap["history"]), 1)
        self.assertEqual(snap["memories"][0]["value"], "10")

    def test_managed_temporal_key_not_proposed_as_plain_memory(self):
        self.store.temporal.record({
            "id": "a", "key": "daily_reading_minutes", "scope": "读书计划",
            "valid_from": "2026-06-05", "received_on": "2026-06-05",
            "operation": "set", "value": "10", "quote": "六月五日起每天十分钟。",
            "source_text": "六月五日起每天十分钟。",
        })
        s = self.store.new_session("读书计划", "读书计划")
        out = Engine(self.store).run_chat(s["id"], "我打算每天读书二十分钟。", use_model=False)
        self.assertEqual(out["memory_update"]["proposals"], [])
        self.assertEqual(len(out["memory_update"]["rejected"]), 1)

    def test_all_six_experiments_pass(self):
        for k in ("5-1", "5-2", "5-3", "5-4", "5-5", "5-6"):
            r = run_experiment(k)
            self.assertTrue(r["passed"], k + ": " + str(r["checks"]))

    def test_history_reading_case_and_summary(self):
        r = reading_compare()
        self.assertIn("bm25", r["results"])
        self.assertNotIn("淡啤酒", summary_without_detail()["summary"])
        self.assertIn("淡啤酒", summary_without_detail()["required_detail"]["text"])
        self.assertTrue(readback_recover(source_id="m04")["ok"])
        self.assertFalse(readback_recover(source_id="none")["ok"])


if __name__ == "__main__":
    unittest.main()
