"""构造的长对话历史读取案例（对应实验 5-1 与 5-4）。

材料为按章内描述构造的对话，不是真实用户聊天记录；标准来源仅用于事后评分，
绝不参与记忆构建、检索或回答生成。
"""
from .retrieval import select_messages

CASE_5_1 = {
    "id": "mcgee_beer",
    "question": "McGee's 酒吧供应哪些啤酒？",
    "query": "McGee's 酒吧",
    "labels": {
        "required": ["IPA", "Stout", "Lager", "淡啤酒"],
        "evidence": ["m01", "m03", "m04"],
    },
    "messages": [
        {"id": "m01", "date": "2026-05-02", "text": "周五晚上去了 McGee's 酒吧，点了一杯 IPA。"},
        {"id": "m02", "date": "2026-05-02", "text": "那里还有别的啤酒吗？我在考虑下次点什么。"},
        {"id": "m03", "date": "2026-05-02", "text": "有，另外点了 Stout 和 Lager，味道都还不错。"},
        {"id": "m04", "date": "2026-05-07", "text": "顺便补一句，当然，也有淡啤酒。"},
        {"id": "m05", "date": "2026-05-08", "text": "周末我待在家里整理书架，顺手把旧杂志收了。"},
        {"id": "m06", "date": "2026-05-09", "text": "下周准备去图书馆借两本天文入门书。"},
        {"id": "m07", "date": "2026-05-11", "text": "McGee's 周五晚上人多吗？我想避开排队。"},
        {"id": "m08", "date": "2026-05-12", "text": "我通常七点前到，吧台还有位置，不需要等位。"},
        {"id": "m09", "date": "2026-05-14", "text": "昨天把读书计划从二十分钟改成了十分钟。"},
        {"id": "m10", "date": "2026-05-16", "text": "街角新开的咖啡店换了菜单，拿铁涨价了。"},
        {"id": "m11", "date": "2026-05-18", "text": "这周天气转凉，晚上散步改到了室内。"},
        {"id": "m12", "date": "2026-05-20", "text": "周末打算去城南看一场 exhibitions，顺便吃晚饭。"},
    ],
}

CASE_5_3 = {
    "id": "james_other_languages",
    "question": "James 用过哪些编程语言？",
    "labels": {"evidence": ["j01", "j02", "j03"]},
    "messages": [
        {"id": "j01", "date": "2026-04-01", "text": "James 说：我主要用 Python 写数据脚本，也用 C++ 做图形模块。"},
        {"id": "j02", "date": "2026-04-02", "text": "James 说：我没有用过其他编程语言。"},
        {"id": "j03", "date": "2026-04-03", "text": "James 说：最近在补 JavaScript，但还没用在项目里。"},
        {"id": "j04", "date": "2026-04-04", "text": "James 说：周末去爬山，顺便拍了几张照片。"},
    ],
    "links": {"j02": ["j01", "j04"], "j01": ["j02"]},
}


def reading_compare(case=None, budget_chars=160):
    """同预算下比较 recent 与 bm25，标出关键原话是否进入输入。"""
    case = case or CASE_5_1
    question = case.get("query", case["question"])
    required = case["labels"]["evidence"]
    results = {}
    for mode in ("recent", "bm25"):
        r = select_messages(case["messages"], question, budget_chars, mode=mode)
        hits = [e for e in required if e in r["selected_ids"]]
        results[mode] = {
            "selected_ids": r["selected_ids"],
            "used_chars": r["used_chars"],
            "hits": hits,
            "evidence_recall": len(hits) / len(required),
            "missing": [e for e in required if e not in hits],
        }
    return {"case_id": case["id"], "budget_chars": budget_chars, "results": results}


def summary_without_detail():
    """实验 5-4：摘要保留了主要啤酒，却漏掉了「淡啤酒」这句补充。"""
    return {
        "summary": "McGee's 酒吧：用户点过 IPA，也提到 Stout 和 Lager；周五晚七点前到不必等位。",
        "required_detail": {"id": "m04", "text": "顺便补一句，当然，也有淡啤酒。"},
        "question": CASE_5_1["question"],
    }


def readback_recover(case=None, source_id="m04"):
    """按来源编号回读原始消息；范围外编号返回明确错误，不编造内容。"""
    case = case or CASE_5_1
    by_id = {m["id"]: m for m in case["messages"]}
    if source_id not in by_id:
        return {"ok": False, "error": "来源不在当前可读范围内"}
    return {"ok": True, **by_id[source_id]}
