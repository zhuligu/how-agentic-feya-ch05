"""记忆检索与组装：词项 / BM25 / 三维归一化排序 / 关联扩展 / 预算打包。

所有排序都明确标注为可解释的参考实现，不宣称向量嵌入或训练过的重排权重。
"""
import math
import re

KINDS_IMPORTANCE = {"preference": 3, "fact": 2, "pending": 2, "note": 1}


def terms(text):
    result = set(re.findall(r"[a-z0-9_]+", (text or "").lower()))
    for phrase in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        result.update(phrase[i:i + 2] for i in range(max(1, len(phrase) - 1)))
    return result


def bm25_scores(corpus, query_terms, k1=1.5, b=0.75):
    """标准 BM25 参考实现，corpus 为 [{'id':..., 'text':...}]。"""
    docs = [list(terms(item["text"])) for item in corpus]
    n = len(docs)
    if not n:
        return {}
    avgdl = sum(len(d) for d in docs) / n
    df = {}
    for d in docs:
        for term in set(d):
            df[term] = df.get(term, 0) + 1
    scores = {}
    for item, tokens in zip(corpus, docs):
        dl = len(tokens) or 1
        score = 0.0
        for term in query_terms:
            freq = tokens.count(term)
            if not freq:
                continue
            idf = math.log(1 + (n - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            score += idf * freq * (k1 + 1) / (freq + k1 * (1 - b + b * dl / avgdl))
        scores[item["id"]] = score
    return scores


def normalize(values):
    """把一列分数缩放到 [0, 1]，避免不同尺度互相掩盖。"""
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi == lo:
        return [1.0] * len(values)
    return [(v - lo) / (hi - lo) for v in values]


def recency_decay(days, half_life=14.0):
    return 1.0 / (1.0 + days / half_life)


def rank_memories(query, records, now_days, limit=12):
    """Generative Agents 式三维归一化排序：相关性 + 重要程度 + 近期程度。"""
    if not records:
        return []
    q = terms(query)
    relevance = [len(q & terms(r.get("title", "") + " " + r.get("value", ""))) for r in records]
    importance = [r.get("importance", KINDS_IMPORTANCE.get(r.get("kind"), 1)) for r in records]
    recency = [recency_decay(max(0, now_days - r.get("last_accessed", now_days))) for r in records]
    nr, ni, nc = normalize(relevance), normalize(importance), normalize(recency)
    scored = []
    for r, a, b, c in zip(records, nr, ni, nc):
        scored.append((a + b + c, r))
    scored.sort(key=lambda pair: (-pair[0], pair[1].get("event_time", "")))
    return [r for _, r in scored[:limit]]


def select_memories(records, query, scope, limit=12):
    """Feya 基础读取：词项命中 + 范围优先 + 偏好加权 + 事件时间。"""
    q = terms(query)
    ranked = sorted(
        records,
        key=lambda r: (
            len(q & terms(r["title"] + " " + r["value"])) * 4
            + (3 if r["scope"] == scope and scope != "global" else 0)
            + (2 if r["kind"] == "preference" else 0),
            r.get("event_time", ""),
        ),
        reverse=True,
    )
    return ranked[:limit]


def select_messages(records, query, budget_chars, mode="bm25"):
    """固定预算下比较三种历史读取：recent / bm25 / full。"""
    if mode == "full":
        selected = list(records)
    elif mode == "recent":
        selected = list(records)
    else:
        corpus = [{"id": r["id"], "text": r["text"]} for r in records]
        scores = bm25_scores(corpus, terms(query))
        selected = sorted(records, key=lambda r: (scores.get(r["id"], 0), r.get("date") or r.get("event_time", "")), reverse=True)
    if mode == "recent":
        selected = list(reversed(records))
    packed, dropped = [], []
    used = 0
    for r in selected:
        size = len(r["text"])
        if used + size <= budget_chars:
            packed.append(r)
            used += size
        else:
            dropped.append(r["id"])
    return {"mode": mode, "selected": packed, "selected_ids": [r["id"] for r in packed],
            "dropped_ids": dropped, "used_chars": used, "budget_chars": budget_chars}


def relation_expand(seed_ids, records, links, budget_chars):
    """按关联扩展示例：只补齐缺失前提，预算固定时记录被挤出的材料。"""
    by_id = {r["id"]: r for r in records}
    base = [by_id[i] for i in seed_ids if i in by_id]
    expanded_ids = list(seed_ids)
    for sid in seed_ids:
        for neighbor in links.get(sid, []):
            if neighbor not in expanded_ids and neighbor in by_id:
                expanded_ids.append(neighbor)
    selected, dropped, used = [], [], 0
    for rid in expanded_ids:
        r = by_id[rid]
        if used + len(r["text"]) <= budget_chars:
            selected.append(r)
            used += len(r["text"])
        else:
            dropped.append(rid)
    return {"selected": selected, "selected_ids": [r["id"] for r in selected],
            "dropped_ids": dropped, "used_chars": used, "budget_chars": budget_chars}


def pack_with_metadata(records, budget_chars):
    """按预算装入记忆，同时保留来源、范围与时间；超预算整条跳过并报告。"""
    packed, dropped, used = [], [], 0
    for r in records:
        piece = json_size(r)
        if used + piece <= budget_chars:
            packed.append(r)
            used += piece
        else:
            dropped.append(r.get("id"))
    return {"records": packed, "dropped_ids": dropped, "used_chars": used, "budget_chars": budget_chars}


def json_size(record):
    import json
    return len(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
