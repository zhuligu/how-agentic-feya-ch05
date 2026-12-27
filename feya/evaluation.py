"""记忆效果评价：候选精确率、参考召回率、证据召回率、交付率与三层错误定位。"""

from .retrieval import terms


def candidate_precision(predicted, reference):
    """M / P：同时核对对象、取值与适用范围；重复候选只计一次。"""
    pred = list(dict.fromkeys(tuple(sorted(x.items())) if isinstance(x, dict) else x for x in predicted))
    if not pred:
        return None
    ref = list(dict.fromkeys(tuple(sorted(x.items())) if isinstance(x, dict) else x for x in reference))
    matched = sum(1 for x in pred if x in ref)
    return matched / len(pred)


def reference_recall(predicted, reference):
    """M / G：标准参考事实有多少被正确提出。"""
    ref = list(dict.fromkeys(tuple(sorted(x.items())) if isinstance(x, dict) else x for x in reference))
    if not ref:
        return None
    pred = list(dict.fromkeys(tuple(sorted(x.items())) if isinstance(x, dict) else x for x in predicted))
    return sum(1 for x in ref if x in pred) / len(ref)


def evidence_recall(required, sent):
    """R_e = |E ∩ S| / |E|：必需来源是否真正进入本轮输入。"""
    if not required:
        return None
    e, s = set(required), set(sent)
    return len(e & s) / len(e)


def answer_accuracy(checked):
    """符合判据的答案数 / 可评分答案数，并单独交代缺失与格式失败。"""
    scorable = [c for c in checked if c.get("status") == "scored"]
    if not scorable:
        return None
    return sum(1 for c in scorable if c.get("correct")) / len(scorable)


def evaluate_case(history, question, labels, system):
    """端到端单题评估；labels 只在评分阶段使用，不进入 build/read/answer。"""
    memory = system.build_memory(history)
    context = system.read(memory, question)
    answer = system.answer(question, context)
    source_ids = context.get("source_ids", [])
    ev = evidence_recall(labels.get("evidence", []), source_ids)
    if answer is None:
        return {"status": "missing", "evidence": ev, "correct": False}
    if labels.get("required_format") and not labels["required_format"](answer):
        return {"status": "format_failure", "evidence": ev, "correct": False}
    correct = bool(labels.get("check") and labels["check"](answer, context))
    return {"status": "scored", "evidence": ev, "correct": correct}


def layered_diagnose(saved_memory, selected_memory, answer, required_evidence):
    """按保存、读取、使用三层定位一次失误的责任环节。"""
    save_ok = _contains_all(saved_memory, required_evidence)
    read_ok = _contains_all(selected_memory, required_evidence)
    if not save_ok:
        layer = "记忆表示与保存"
    elif not read_ok:
        layer = "记忆读取与选择"
    elif answer is None or not _answer_has_evidence(answer, required_evidence):
        layer = "模型使用材料"
    else:
        layer = "无失误"
    return {"layer": layer, "saved_ok": save_ok, "read_ok": read_ok}


def _contains_all(items, needles):
    blob = " ".join(str(x) for x in items)
    return all(str(n) in blob for n in needles)


def _answer_has_evidence(answer, needles):
    q = terms(answer or "")
    for needle in needles:
        if not (terms(str(needle)) & q):
            return False
    return True


def token_f1(pred, ref):
    """词项 F1 仅作辅助参考，不能单凭字面重合判定语义正确。"""
    a, b = terms(pred), terms(ref)
    if not a or not b:
        return 0.0
    overlap = len(a & b)
    precision = overlap / len(a)
    recall = overlap / len(b)
    return 2 * precision * recall / (precision + recall)
