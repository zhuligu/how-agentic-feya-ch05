"""记忆表示：候选提取提示、字段与来源校验，以及零模型依赖的确定性整理器。

确定性整理器用于无模型时的演示、自测与实验 5-5 的规则前后对照；
真实模型接入时仍走同一套 validate 契约，保证两条路径的边界一致。
"""
import json
import re

SYSTEM = (
    "你是 Feya 的记忆整理器，只从当前用户消息提出值得后续使用的明确资料，不提取助手自己的回答。"
    '输出 JSON {"items":[{"key":"稳定的字段标识","title":"简短名称","value":"内容",'
    '"kind":"preference|fact|pending|note","scope":"当前范围","quote":"当前消息中的原文片段"}]}。'
    "scope 必须等于当前范围，不将项目资料提升为全局偏好；global 范围且项目指代不清时不要猜。"
    "更新同一属性时复用已有 key；只修改部分条件时，合并已有记录中仍有效的其余条件，不要丢失未改动的要求。"
    "尚未决定的想法用 pending 并另建 key，不能覆盖已确认的要求；同一未决事项后续明确决定时复用它的 key 并改为确定的类型。"
    "第三方的安排不等于用户的安排；提问、闲聊、请求解释不必保存；重复确认可以复用已有 key，不要新建同义属性。"
    "quote 必须逐字出现在当前消息中，可以引用整条消息。禁止推断人格、诊断或无依据补全。最多 6 条，无可保存内容时 items=[]。"
)

OPTIMIZATION_RULE = (
    "区分计划、尚未决定的事项与已经发生的事情。"
    "原话说「打算」或「准备」时，在整理后的内容中保留这一含义，不改写成已经执行。"
)

KINDS = ("preference", "fact", "pending", "note")
FIELDS = {"key", "title", "value", "kind", "scope", "quote"}


def messages(payload, rule_enabled=True):
    system = SYSTEM + (" " + OPTIMIZATION_RULE if rule_enabled else "")
    return [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]


def validate(text, source, scope):
    """校验字段、范围与逐字引文；只守接口与来源边界，不保证语义完全正确。"""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    obj = json.loads(text)
    items = obj.get("items") if isinstance(obj, dict) else None
    if not isinstance(items, list) or len(items) > 6:
        raise ValueError("候选列表格式不符合要求")
    accepted, rejected = [], []
    for item in items:
        if not isinstance(item, dict):
            rejected.append({"reason": "候选不是对象"})
            continue
        valid = (
            set(item) == FIELDS
            and all(isinstance(v, str) for v in item.values())
            and 0 < len(item["key"]) <= 80
            and 0 < len(item["title"]) <= 80
            and 0 < len(item["value"]) <= 800
            and item["kind"] in KINDS
            and item["scope"] == scope
            and 0 < len(item["quote"]) <= 1000
            and item["quote"] in source["text"]
        )
        if valid:
            accepted.append(item)
        else:
            rejected.append({"candidate": item, "reason": "字段、范围或原文依据检查未通过"})
    duplicates = {x["key"] for x in accepted if sum(y["key"] == x["key"] for y in accepted) > 1}
    if duplicates:
        rejected.extend({"candidate": x, "reason": "同一批候选重复使用字段标识，会相互覆盖"}
                        for x in accepted if x["key"] in duplicates)
        accepted = [x for x in accepted if x["key"] not in duplicates]
    return accepted, rejected


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[。！？!?；;\n])", text) if s.strip()]


def _key_and_title(sentence, scope, kind):
    if kind == "pending":
        return "pending_" + re.sub(r"[^a-z0-9]+", "_", scope.lower()).strip("_") or "pending_idea", "待定事项"
    if re.search(r"回答|简短|先说重点|详细|语气|风格", sentence):
        return "reply_style", "回答风格"
    if re.search(r"读书|阅读|看书", sentence) and re.search(r"\d+\s*分钟|二十分钟|十分钟|二十五分钟|十二分钟", sentence):
        return "daily_reading_minutes", "每日阅读时长"
    if re.search(r"运动|散步|跑步|健身", sentence) and re.search(r"\d+\s*分钟|三十分钟|十五分钟", sentence):
        return "daily_exercise_minutes", "每日运动时长"
    if re.search(r"步行|走路", sentence) and re.search(r"\d+\s*公里|公里", sentence):
        return "walk_km_per_day", "每日步行上限"
    if re.search(r"预算|花费|元", sentence):
        return "budget_cny", "预算"
    if re.search(r"导入错误|虚拟环境|依赖|测试失败", sentence):
        return "debug_import_rule", "排错经验"
    return "note_" + str(abs(hash(sentence[:20])) % 100000), "情境记录"


def _classify(sentence):
    if re.search(r"还没决定|尚未决定|未决定|在想|考虑改|待定|是否.*还没", sentence):
        return "pending"
    if re.search(r"打算|准备|计划|将要", sentence):
        return "plan"
    if re.search(r"昨天|前天|刚才|已经读了|读过|读了二十分钟|散步了", sentence):
        return "fact"
    if re.search(r"遇到|先核对|排查|失败|解决|步骤", sentence):
        return "note"
    return "preference"


def deterministic_extract(text, scope, existing=None, rule_enabled=True):
    """本地确定性整理器：返回通过 validate 的候选列表，不写库。

    rule_enabled=False 时复现常见失误：把「打算」误写成既成事实，用于实验 5-5 对照。
    """
    existing = existing or []
    existing_keys = {m["key"]: m for m in existing}
    items = []
    for sentence in _sentences(text):
        label = _classify(sentence)
        if label == "preference" and not re.search(
                r"回答|简短|先说重点|详细|语气|风格|每天|每周|喜欢|偏好|预算|不超过|上限|分钟|公里|元", sentence):
            continue
        kind = "pending" if label == "pending" else ("note" if label == "note" else
               ("fact" if label == "fact" else "preference"))
        key, title = _key_and_title(sentence, scope, kind)
        if kind == "pending" and key in existing_keys:
            key = key + "_alt"
        value = sentence.rstrip("。！？!?；;")
        if label == "plan" and rule_enabled:
            value = value.replace("我打算", "计划").replace("我准备", "计划")
            if not value.startswith("计划"):
                value = "计划" + value
        elif label == "plan" and not rule_enabled:
            # 规则关闭时故意抹去「打算」的计划语义，模拟错误候选
            value = value.replace("我打算", "用户已经").replace("打算", "已经")
            value = value.replace("我准备", "用户已经").replace("准备", "已经")
        elif label == "fact":
            value = "已陈述经历：" + value
        elif kind == "pending":
            value = "尚未决定：" + value
        items.append({
            "key": key, "title": title, "value": value,
            "kind": kind, "scope": scope, "quote": sentence,
        })
    # 同一 key 只保留最后一条，避免本条消息内部相互覆盖
    by_key = {}
    for item in items:
        by_key[item["key"]] = item
    return list(by_key.values())[:6]
