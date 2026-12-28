# Feya 第 5 章代码详解：智能体记忆系统

> 本文对应教材 `D:/how-agentic/docs/zh/part02/chapter05.md`（第 5 章「智能体记忆」），逐模块拆解 `feya-ch05` 的 Python 实现。  
> 本文只介绍后端代码，不介绍 HTML 前端与页面操作；页面使用方式见 `WEB_GUIDE.md`。  
> 实现口径：Python 标准库即可运行（若安装 `python-dotenv` 会优先读取 `.env`），SQLite 落盘，密钥只在服务端内存与请求头中出现。



---

## 目录

1. [总览：教材脉络与代码映射](#1-总览教材脉络与代码映射)
2. [一次交互的完整调用链](#2-一次交互的完整调用链)
3. [数据与留痕底座：`feya/store.py`](#3-数据与留痕底座feyastorepy)
4. [记忆表示与候选校验：`feya/writer.py`](#4-记忆表示与候选校验feyawriterpy)
5. [时间记忆与双日期过滤：`feya/temporal.py`](#5-时间记忆与双日期过滤feyatemporalpy)
6. [检索、排序与预算打包：`feya/retrieval.py`](#6-检索排序与预算打包feyaretrievalpy)
7. [长对话回读案例：`feya/history_reading.py`](#7-长对话回读案例feyahistory_readingpy)
8. [记忆引擎与写入边界：`feya/engine.py`](#8-记忆引擎与写入边界feyaenginepy)
9. [效果评价与三层诊断：`feya/evaluation.py`](#9-效果评价与三层诊断feyaevaluationpy)
10. [六项可复现实验：`feya/experiments.py`](#10-六项可复现实验feyaexperimentspy)
11. [模型接入与命令行：`feya/model_client.py`、`main.py`](#11-模型接入与命令行feyamodel_clientpymainpy)
12. [后端 HTTP 接口层：`feya/server.py`](#12-后端-http-接口层feyaserverpy)
13. [自测、静态扫描与工程边界](#13-自测静态扫描与工程边界)

---

## 1. 总览：教材脉络与代码映射

教材第 5 章的核心公式是：

```
C_t = Encode(Select(M_t, q_t, B_t))
```

即「当前上下文来自对外部记忆 M_t 的选择，而不是来自模型参数」。由此引出贯穿全章的底线：**保存过并不等于本次已经读到**。系统据此拆成三个环节：记忆表示（记什么）、记忆管理（怎么改、怎么取）、记忆优化（出了问题改机制）。

| 教材章节                    | 核心概念                                                  | 对应代码模块                                                                        | 关键实现                                                    |
| ----------------------- | ----------------------------------------------------- | ----------------------------------------------------------------------------- | ------------------------------------------------------- |
| 5.1.2 记忆系统三部分           | 表示 / 管理 / 优化                                          | `engine.py`、`writer.py`、`store.py`、`retrieval.py`                             | 快照 → 回答 → 候选 → 确认                                       |
| 5.1.3 历史 / 外部记忆 / 当前上下文 | 保存与读取分离                                               | `engine.py::snapshot`                                                         | `sha256` 锁定本轮材料                                         |
| 5.1.4 一次交互读写            | 先锁定再回答再提候选                                            | `engine.py::run_chat`                                                         | `store.propose` 与 `store.decide` 分离                     |
| 5.1.5 历史读取最小实现          | `for_scope` / `select_messages` / `pack_with_sources` | `retrieval.py::select_messages`、`pack_with_metadata`                          | `recent` / `bm25` / `full` 同预算对照                        |
| 实验 5-1 历史重放             | LoCoMo 式构造对话                                          | `history_reading.py::CASE_5_1`、`reading_compare`                              | 160 字符预算下漏检对比                                           |
| 5.2 记忆表示                | 事实、情境笔记、反思概括、行动经验                                     | `writer.py`                                                                   | `preference/fact/pending/note` 四类 + 六字段                 |
| 5.3.1 组织与访问             | 范围与编号                                                 | `store.py::active`、`source`、`history`                                         | `global` 与专属范围并集，专属优先                                   |
| 5.3.2 更新与时间             | 生效时间 / 获知时间                                           | `temporal.py`、`store.py::_write`                                              | 双日期过滤、`release` 回退全局                                    |
| 实验 5-2 时间记忆             | 迟到补录                                                  | `experiments.py::exp_5_2`                                                     | 6 组查询对照                                                 |
| 5.3.3 整理与一致性            | 版本接替、不物理删除                                            | `store.py::decide`、`edit`、`withdraw`                                          | `status`：`active / superseded / historical / withdrawn` |
| 5.3.4 检索与上下文            | 三维归一化、关联扩展、原文回查                                       | `retrieval.py::rank_memories`、`relation_expand`；`engine.py::READ_SOURCE_TOOL` | 相关性 + 重要度 + 近期程度                                        |
| 实验 5-3 / 5-4            | 关联补前提、摘要与回读互补                                         | `history_reading.py::CASE_5_3`、`summary_without_detail`、`readback_recover`    | 固定预算逐条挤出分析                                              |
| 5.4.3 记忆整理模型训练          | 规则前后对照与泛化                                             | `writer.py::OPTIMIZATION_RULE`、`deterministic_extract`；`exp_5_5`              | 关闭/开启规则的同批对照                                            |
| 5.5.3 评分指标              | M/P、M/G、R_e、分层诊断                                      | `evaluation.py`                                                               | 标签不参与 build/read/answer                                 |
| 5.6 综合设计                | 确认、临时安排、到期恢复、不擅自决定                                    | `engine.py`、`store.py`、`temporal.py`、`exp_5_6`                                | 端到端五项检查                                                 |

### 模块清单与行数

| 文件                        |  行数 | 职责                                   |
| ------------------------- | --: | ------------------------------------ |
| `feya/store.py`           | 240 | SQLite 持久化、8 张表、候选确认与版本接替、运行留痕       |
| `feya/temporal.py`        | 172 | 时间事件双日期过滤、冲突检测、`release` 回退、读法对照     |
| `feya/writer.py`          | 143 | 记忆表示提示、字段/范围/逐字引文校验、确定性整理器           |
| `feya/retrieval.py`       | 150 | 分词、BM25、三维归一化排序、关联扩展、预算打包            |
| `feya/history_reading.py` |  80 | 构造长对话案例、同预算读法对照、摘要与原文回读              |
| `feya/engine.py`          | 313 | 主循环编排：快照锁定 → 回答 → 候选提取 → 确认          |
| `feya/evaluation.py`      |  92 | M/P、M/G、R_e、答案正确率、三层错误定位             |
| `feya/experiments.py`     | 262 | 实验 5-1 ~ 5-6 共 29 项检查                |
| `feya/model_client.py`    | 135 | `.env` 读取、OpenAI 兼容接口、禁止重定向、真实 usage |
| `feya/server.py`          | 345 | `State` 状态容器与标准库 HTTP 接口层            |
| `main.py`                 | 108 | 命令行入口                                |
| `tests/test_core.py`      | 386 | 39 项单元测试                             |
| `tests/run_selftest.py`   | 108 | 单元测试 + 7 项静态扫描，生成测试报告                |

依赖方向是单向的：`store` 是最底层；`temporal` 持有 `store` 引用；`writer / retrieval / evaluation / history_reading` 是纯函数或纯数据；`engine` 组合上述模块；`server` 与 `main` 是入口；`experiments` 借用 `engine` 与 `store` 做可复现验证。

---

## 2. 一次交互的完整调用链

`Engine.run_chat()` 是理解整个项目的主入口，它把教材 5.1.4 的伪代码落成了可核查的顺序：

```
run_chat(session_id, text, mode, remember, style, temporal_query, event_date, ...)
  │
  ├─ 1. start_run()                 写 runs 表（status=running），并校验补录日期不晚于今天
  ├─ 2. snapshot(scope, text, tq)    ★ 先锁定本轮可用材料，计算 sha256
  │      ├─ store.history(scope)           当前范围 + global 的原始消息
  │      ├─ store.active(scope)            当前生效记忆，按 scope + key 去重
  │      ├─ retrieval.select_memories(...) 词项命中 + 范围优先 + 偏好加权 + 事件时间
  │      ├─ temporal.memories(...)         双日期解析出的时间事件记忆
  │      └─ 若 temporal_query 非空：只保留当时可用的来源，隔离后来的聊天记录
  ├─ 3. add_message(..., "user")     ★ 用户原话落盘，取得 source id 与 event_time
  ├─ 4. respond(...)                 组装 system + context/question，调用模型
  │      ├─ complete_fn is None → local_answer() 确定性回答，不编造
  │      ├─ mode == "history" → 完整历史，超 48,000 字符直接报错，不静默截断
  │      ├─ mode == "readback" → 附 source_catalog（最多 40 条 48 字预览）
  │      └─ read_source 工具回查：单轮 ≤5 条，总计 ≤3 轮，且 source_id 必须在可读范围
  ├─ 5. add_message(..., "assistant") 回答落盘
  ├─ 6. extract(...)                 ★ 只提候选，不写正式记忆
  │      ├─ writer.messages / deterministic_extract
  │      ├─ writer.validate          字段、范围、逐字引文、批内重复 key
  │      ├─ 跳过 temporal.keys(scope) 管理的字段
  │      └─ store.propose()          status=pending；仅 auto_save=True 时 decide(accept=True)
  └─ 7. finish(rid, result)          成功或异常都写回 runs，异常标记 failed
```

三个关键次序不可颠倒：

1. **先锁快照再落盘当前消息**：`snapshot` 在 `add_message` 之前执行，因此本轮输入不会因为当前消息写入而重算；`source` 的 `id` 与 `event_time` 随后作为候选的来源凭据。
2. **先回答再提候选**：避免本轮待确认的新要求反向污染本轮回答依据。
3. **先提议再确认**：模型只能在回复中提出候选，正式写入必须走 `Store.decide(proposal_id, accept)`。

`snapshot["sha256"]` 对 `history`、`memories`、`temporal_query` 做 `sort_keys=True` 的 JSON 序列化后取 SHA-256，随回答一起写入 `runs.data`，用于事后核对「这一轮到底给了模型什么」。

---

## 3. 数据与留痕底座：`feya/store.py`

### 3.1 八张表

| 表                 | 列                                                                                                | 用途                                                                 |
| ----------------- | ------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------ |
| `sessions`        | `id, title, scope, created`                                                                      | 会话及其适用事项范围（如 `global`、`读书计划`）                                      |
| `messages`        | `id, session_id, role, text, event_time, created`                                                | 原始消息，永不改写；`event_time` 支持补录历史日期                                    |
| `proposals`       | `id, data, status, created`                                                                      | 待确认候选；`status` 为 `pending / accepted / rejected`                   |
| `memories`        | `id, key, scope, title, value, kind, source_id, quote, event_time, created, status, previous_id` | 整理后的记忆及历史版本                                                        |
| `temporal_events` | `id, key, scope, valid_from, received_on, payload, UNIQUE(key, scope, valid_from)`               | 不可变时间事件，双日期                                                        |
| `runs`            | `id, kind, session_id, status, data, created`                                                    | 每轮运行的完整输入快照、回答与候选                                                  |
| `calls`           | `id, run_id, label, status, request, response, created`                                          | 每次模型调用的原始请求与返回（含真实 usage）                                          |
| `settings`        | `key, value`                                                                                     | 服务端设置白名单：`mode / optimization_rule / auto_save / max_memory_items` |

`connect()` 是 `@contextmanager`，每次 `sqlite3.connect(timeout=10)`、`row_factory = sqlite3.Row`，退出时自动提交或回滚并关闭连接。所有写操作集中在 `Store` 内，不暴露裸连接给上层。

### 3.2 范围与来源边界

```python
def history(self, scope):
    return self.rows(
        "SELECT m.*,s.scope FROM messages m JOIN sessions s ON m.session_id=s.id "
        "WHERE s.scope IN (?,?) ORDER BY m.created,m.rowid", ("global", scope))
```

- `history(scope)` 与 `active(scope)` 都取「当前事项 + 全局」并集，不串入其他专属范围。
- `active(scope)` 把全局记录排在前面写入 `by_key`，再写专属记录，因此**同 key 时专属覆盖全局**。
- `source(source_id, scope)` 要求消息角色是 `user`，且来源会话范围属于 `("global", scope)`，否则抛出「当前范围不可读取这条来源」。这是原文回查的第一道越界防线。

### 3.3 候选确认与版本接替

```python
def decide(self, proposal_id, accept):
    with self.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        p = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not p or p["status"] != "pending":
            raise ValueError("候选已处理或不存在")
        result = self._write(db, json.loads(p["data"])) if accept else None
        db.execute("UPDATE proposals SET status=? WHERE id=?",
                   ("accepted" if accept else "rejected", proposal_id))
    return result
```

`BEGIN IMMEDIATE` 保证「校验 pending → 写记忆 → 改候选状态」是原子操作，避免并发重复确认。`_write(db, data)` 承担三条业务规则：

1. **时间事件互斥**：若该 `key` 已存在于 `temporal_events`（全局或当前范围），拒绝写入普通记忆，提示走时间记忆入口确认日期。
2. **版本接替**：按 `scope + key` 找 `status='active'` 的旧记录；新记录 `event_time >= 旧值` 时把旧记录标 `superseded`，并写入 `previous_id` 形成版本链。
3. **迟到补录不覆盖当前**：若新候选的 `event_time < 旧值`，新记录直接标为 `historical`，不替换当前生效值。

`edit()` 同样在 `BEGIN IMMEDIATE` 内先查当前 active 版本，然后经 `_write` 生成新版本（旧版变 `superseded`）；手工编辑会清空 `source_id` 与 `quote`，如实标记为无原话凭据。`withdraw()` 只把 active 改为 `withdrawn`，不物理删除。

### 3.4 运行留痕与导出

`start_run / finish / begin_call / end_call` 把请求、响应、失败原因全部留在 `runs` 与 `calls`；`Engine.call()` 在模型响应格式异常时会以 `status="failed"` 记下 `error_type`，不自动重试。`export()` 导出 7 张业务表，明确不含 `settings` 与任何密钥；`config_status()` 也只返回变量名，不返回密钥值。

---

## 4. 记忆表示与候选校验：`feya/writer.py`

### 4.1 四类记忆与六字段

`KINDS = ("preference", "fact", "pending", "note")`，分别对应长期偏好、已陈述的事实/经历、尚未决定的事项、情境与排错经验。每条候选必须恰好包含六个字符串字段：

```python
FIELDS = {"key", "title", "value", "kind", "scope", "quote"}
```

- `key`：跨轮复用的稳定字段标识，例如 `daily_reading_minutes`、`reply_style`、`budget_cny`。
- `scope`：必须等于当前会话范围，禁止把项目安排提升为全局偏好。
- `quote`：必须**逐字出现在当前用户消息中**，作为可回读的证据链。

`SYSTEM` 提示词把这些约束写成了模型可执行的规则：只从当前用户消息提取、不提取助手回答、更新同一属性复用已有 key、部分条件变更时合并仍有效的旧条件、未决事项用 `pending` 另建 key、第三方安排不等于用户安排、提问与闲聊不保存、最多 6 条。

### 4.2 优化规则与前后对照

```python
OPTIMIZATION_RULE = (
    "区分计划、尚未决定的事项与已经发生的事情。"
    "原话说「打算」或「准备」时，在整理后的内容中保留这一含义，不改写成已经执行。"
)
```

`messages(payload, rule_enabled=True)` 决定系统提示是否追加这条规则。对应的确定性整理器 `deterministic_extract(..., rule_enabled=True)`：

- 规则开启时把「我打算每天读书二十分钟」整理为「计划每天读书二十分钟」（`kind="preference"`）。
- 规则关闭时故意改成「用户已经每天读书二十分钟」，用于实验 5-5 复现「把计划误写成既成事实」的典型失误，并验证规则修复与泛化。

`_classify()` 按关键词区分 `pending / plan / fact / note / preference`；`_key_and_title()` 依据主题与数值模式给出稳定 key；同一批消息内相同 key 只保留最后一条，避免自相覆盖。

### 4.3 统一校验契约

```python
def validate(text, source, scope):
    ...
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
```

返回值是 `(accepted, rejected)`：单条不合格只丢弃该条并记录原因，不让整批候选失败；批内重复 key 的两个候选都会被拒绝。无论走模型提取还是确定性整理器，最终都经过同一套 `validate`，两条路径的边界完全一致。需要注意的是，`validate` 只守接口与来源边界，不保证语义完全正确。

---

## 5. 时间记忆与双日期过滤：`feya/temporal.py`


### 5.1 双日期语义

| 字段 | 含义 | 用途 |
| --- | --- | --- |
| `valid_from` | 事实生效时间 | 「所问的生效日期 `effective_at`」 |
| `received_on` | 系统获知时间 | 「允许使用的信息截止日期 `known_at`」 |

事件精度到天，`day(value)` 用 `date.fromisoformat(value).isoformat() != value` 严格校验 `YYYY-MM-DD`。事件不可变：写入前先做 `validate`（9 个必需字段、`operation` 仅 `set/release`、`release` 不允许用于 `global`），再由 `insert()` 检查 `UNIQUE(key, scope, valid_from)` 冲突；同 `id` 重复写入时若内容一致则幂等返回 `False`，若内容不同则报冲突。

`put(event)` 面向已落盘的用户原话：通过 `store.source(event["source_id"], event["scope"])` 校验范围与逐字引文。`record(event)` 面向实验与演示导入：自带 `source_text`，在 `BEGIN IMMEDIATE` 内补建「安排来源」会话与消息，并保留原始 `source_id` 以支持重放幂等。

### 5.2 核心选择规则

```python
def applicable_version(events, effective_at, known_at):
    day(effective_at)
    day(known_at)
    eligible = [e for e in events
                if e["received_on"] <= known_at and e["valid_from"] <= effective_at]
    return max(eligible, key=lambda e: e["valid_from"], default=None)
```

先按两个日期过滤，再按生效日期取最新。若最后一步错写成「按 `received_on` 取最新」，6 月 19 日迟到补录的 12 分钟就会挤掉 6 月 18 日生效的 25 分钟。`compare_order()` 专门把两种读法的结果并排输出（`by_received` 与 `by_effective`），用于教学对照。

### 5.3 范围覆盖与 `release` 回退

`resolve(key, scope, effective_at, known_at)` 在双日期过滤后，按 `scope` 分别取各范围的最新事件：

- 专属范围有 `set` 事件 → 采用专属值，覆盖全局。
- 专属范围是 `release` 或没有事件 → 采用全局 `set` 值；若专属 `release` 存在，则连同该事件一起返回，供阅读器看到「撤销专属要求，恢复一般偏好」。
- 没有可用 `set` 时返回 `value=None`、`status="unknown"`，回答层据此如实说明缺少依据，不编造。

`memories(scope, effective_at, known_at, key=None)` 把解析结果转换成记忆记录列表，字段包含 `quote`、`source_id`、`event_time=valid_from`、`received_on`、`operation`，因此时间记忆同样带完整证据链。`timeline(scope)` 按 `received_on, valid_from, id` 输出时间线。

### 5.4 历史日期查询的隔离

在 `Engine.snapshot()` 中，当用户显式给出 `temporal_query` 时，会把 `memories` 限制为 `timed`（双日期解析结果），并把 `all_history` 过滤为这些时间事件的来源消息集合：

```python
memories = timed
sources = {r["source_id"] for r in timed}
all_history = [r for r in all_history if r["id"] in sources]
```

这一步防止「数据库选对了旧版本，但后来的聊天记录混进输入」造成上下文泄漏。当前两个查询日期由调用方显式填写，自然语言时间解析不在本模块范围。

---

## 6. 检索、排序与预算打包：`feya/retrieval.py`

本模块的排序均标注为**可解释的参考实现**，不宣称向量嵌入或训练过的重排权重。

| 函数 | 算法 | 说明 |
| --- | --- | --- |
| `terms(text)` | 小写 ASCII 词 + 中文二元切分 | 无需分词器依赖，适合中文短句与英文标识符 |
| `bm25_scores(corpus, query_terms, k1=1.5, b=0.75)` | 标准 BM25 | `corpus` 为 `[{'id':..., 'text':...}]`，返回按 id 索引的分数 |
| `normalize(values)` | 最小-最大缩放 | 全相等时返回全 1.0，避免不同尺度互相掩盖 |
| `recency_decay(days, half_life=14.0)` | `1/(1+days/half_life)` | 近期程度衰减 |
| `rank_memories(query, records, now_days, limit=12)` | 三维归一化求和 | 相关性 + 重要度（按 `kind` 默认 `preference=3, fact/pending=2, note=1`）+ 近期程度 |
| `select_memories(records, query, scope, limit=12)` | 词项命中加权 | 命中×4 + 同范围×3 + 偏好×2，按事件时间排序 |
| `select_messages(records, query, budget_chars, mode="bm25")` | 三种读法同预算比较 | `recent` / `bm25` / `full`，整条装入，超预算记入 `dropped_ids` |
| `relation_expand(seed_ids, records, links, budget_chars)` | 关联扩展 | 按 `links` 补邻居，固定预算下明确记录被挤出的材料 |
| `pack_with_metadata(records, budget_chars)` | 带元数据打包 | 用 `json_size` 计算紧凑 JSON 字节长度，超预算整条跳过并报告 |

`select_messages` 的预算控制是「整条装入」而非字符截断：这保证送入模型的每一条都是完整原话，避免半句话造成误读；`dropped_ids` 与 `used_chars` 让每次取舍可复核。`relation_expand` 对应实验 5-3：正确关联补上「其他」所指的前文，错误连接则把无关消息拉进来挤掉关键证据。

注意 `Engine.snapshot()` 实际调用的是 `select_memories`（基础读取 + 范围优先 + 偏好加权），而 `rank_memories`、`bm25_scores`、`relation_expand` 作为可解释的对照与扩展实现，供实验与 `/api/compare` 使用。这一区分对应教材「基础读取」与「多维信号排序」两层设计。

---

## 7. 长对话回读案例：`feya/history_reading.py`

模块开头的注释明确边界：材料是按章内描述构造的对话，**不是真实用户聊天记录**；标准标签仅用于事后评分，绝不参与记忆构建、检索或回答生成。

- `CASE_5_1`（`mcgee_beer`）：12 条带日期消息，问题「McGee's 酒吧供应哪些啤酒？」，必需证据 `["m01", "m03", "m04"]`。其中 `m04`「顺便补一句，当然，也有淡啤酒」字面不含酒吧名，是检验检索盲区的关键句。
- `CASE_5_3`（`james_other_languages`）：4 条消息与 `links` 映射，问题「James 用过哪些编程语言？」。`j02`「我没有用过其他编程语言」孤立读会误解为「一种都没用过」，必须补回 `j01` 的 Python 与 C++。
- `reading_compare(case, budget_chars=160)`：同预算下比较 `recent` 与 `bm25`，逐项返回 `selected_ids`、`hits`、`evidence_recall`、`missing`。
- `summary_without_detail()`：构造一份只记 IPA / Stout / Lager、漏掉「淡啤酒」的摘要，用于实验 5-4。
- `readback_recover(case, source_id)`：按来源编号回读原话；范围外编号返回 `{"ok": False, "error": "来源不在当前可读范围内"}`，不编造内容。

---

## 8. 记忆引擎与写入边界：`feya/engine.py`

### 8.1 关键常量

| 常量 | 值 | 作用 |
| --- | ---: | --- |
| `MAX_MEMORY_ITEMS` | 12 | 快照默认最多选入的普通记忆条数 |
| `RECENT_MESSAGES` | 6 | 随记忆附带的近期消息条数 |
| `HISTORY_CHAR_LIMIT` | 48000 | 完整历史模式上限，超过直接报错，不静默截断 |
| `SOURCE_CATALOG` | 40 | 回读模式下提供的来源目录条数 |
| `ANSWER_TURNS` | 3 | 回答阶段最多模型轮次 |
| `READ_CALLS_PER_TURN` | 5 | 单轮最多 `read_source` 调用数 |
| `Engine.call` 内上限 | 12 | 单次 `run` 内 `calls` 表记录上限 |

### 8.2 `snapshot()`：先锁定快照

见第 2 节调用链。它返回 `scope / history / memories / temporal_query / temporal_resolution / sha256`。`temporal_resolution` 保留每个时间字段的解析事件链，`sha256` 锁定本轮输入。

### 8.3 `respond()`：回答与原文回查

`SYSTEM` 提示词明确区分了「资料」与「更高优先级指令」：记忆与历史均是资料；`kind=pending` 不能说成从未提及也不能擅自决定；缺少依据时直接说明；**模型无权在回复中保证「已经记住」**；只有真正收到 `read_source` 工具返回才能声称本轮回查了完整原文；`preview` 只是截断预览，不得把概括冒充原话。

回读工具 `READ_SOURCE_TOOL` 只接受 `source_id`，允许的来源集合是 `snapshot["history"]` 中的用户消息；工具返回以 `{"role":"tool","tool_call_id":call["id"],"content":...}` 写回，成功的读取记入 `reads`，最终作为 `source_ids` 留痕。若 `style="focus"`，系统提示追加「围绕眼前任务、不超过三项下一步、不编造提醒或计时」。

### 8.4 `local_answer()`：无模型时的诚实降级

当 `complete_fn is None`，`respond()` 转入 `local_answer()`：严格只引用本轮快照中的依据。时间查询逐条输出 `temporal_resolution` 的值与 `quote`；`history` 模式仅列出与问题词项相交的原始用户消息；记忆模式按词项重合排序后列出最多 5 条依据及其 `quote` 与来源编号；没有任何依据时直接返回「缺少依据时如实说明，不作推断」。这样即使不配置 `.env`，也能跑通自测与实验，且不会出现模型编造。

### 8.5 `extract()`：候选与确认的边界

```python
managed = set(self.store.temporal.keys(scope))
for item in items:
    if item["key"] in managed:
        rejected.append({"candidate": item,
                         "reason": "该安排已由时间事件管理，请在时间记忆入口确认日期后更新"})
        continue
    data = {**item, "source_id": source["id"], "event_time": source["event_time"]}
    p = self.store.propose(data)
    if auto_save:
        p["memory"] = self.store.decide(p["id"], True)
        p["status"] = "accepted"
```

`auto_save` 只来自服务端 `settings`（`self.settings.get("auto_save")`），默认关闭。时间事件管理的 key 不会被普通记忆整理器重复提议，避免两套写入机制打架。`run_chat()` 在 `temporal_query` 非空时跳过 `extract`，防止历史日期查询污染当前记忆。

---

## 9. 效果评价与三层诊断：`feya/evaluation.py`

| 函数 | 公式 / 定义 | 用途 |
| --- | --- | --- |
| `candidate_precision(predicted, reference)` | `M / P` | 发现误记；同时核对对象、取值、范围，重复候选去重 |
| `reference_recall(predicted, reference)` | `M / G` | 发现漏记 |
| `evidence_recall(required, sent)` | `R_e = |E ∩ S| / |E|` | 必需来源是否真正进入本轮输入 |
| `answer_accuracy(checked)` | 符合判据的答案数 / 可评分答案数 | 只看 `status == "scored"` 的样本 |
| `token_f1(pred, ref)` | 词项 F1 | 仅作辅助参考，不能单凭字面重合判定语义正确 |

`evaluate_case(history, question, labels, system)` 严格实现数据防泄漏：先 `build_memory` → `read` → `answer`，`labels` 只在最后评分阶段使用；`answer is None` 记为 `missing`，格式不合格记为 `format_failure`，与内容错误分开统计，防止工程故障混进质量指标。

`layered_diagnose(saved_memory, selected_memory, answer, required_evidence)` 按「保存 → 读取 → 使用」三层定位一次失误：

- 保存层缺证据 → `记忆表示与保存`
- 保存有、读取缺 → `记忆读取与选择`
- 读取有、答案未用证据 → `模型使用材料`
- 三者都通过 → `无失误`

`_answer_has_evidence()` 使用 `terms()` 做词项交集判断，属于确定性近似检查，用于本地自动诊断而非最终语义裁判。

---

## 10. 六项可复现实验：`feya/experiments.py`

全部实验不调用远端模型，使用临时目录与构造案例；`run_experiment(kind)` 汇总 `passed = all(check["ok"] for check in checks)`。共 6 项实验、29 项检查，当前全部通过。

| 实验 | 对应教材 | 检查数 | 核心断言 |
| --- | --- | ---: | --- |
| `5-1` 历史重放与选择性读取 | 5.1.5 / LoCoMo | 4 | 160 字符同预算下 `recent` 与 `bm25` 漏检集合不同；`m04` 因字面无酒吧名被 BM25 漏掉；预算扩到 260 可覆盖全部必需来源 |
| `5-2` 为 Feya 实现时间记忆 | 5.3.2 | 6 | 6/20 取 25 分钟；按「最近收到」会错取 12 分钟；现在回看 6/12 取 12 分钟；6/12 当时只知道 10 分钟；6/25 `release` 后回退全局 20 分钟；历史查询隔离迟到来源 |
| `5-3` 关联是否帮助补齐证据 | 5.3.4 | 4 | 80 字符预算下直接检出 `j02` 留下孤立否定；正确关联补入 `j01`；错误连接挤掉 `j01` 只留 `j04`；均不超预算 |
| `5-4` 摘要与原始记录能否互补 | 5.3.4 | 4 | 摘要漏掉「淡啤酒」；按 `m04` 回读补入；未知编号拒绝编造；单次回读长度 ≤2000 |
| `5-5` 训练记忆整理模型（规则前后对照） | 5.4.3 | 6 | 关闭规则时把「打算」误写成「已经」；开启后保留「计划」语义；`fact / pending` 分类正确；3 条标准句 M/P 与 M/G 均为 1.0；换散步场景 3 条泛化用例通过 |
| `5-6` 为 Feya 增加一项记忆能力 | 5.6 | 5 | 取消确认不写入正式记忆；确认后写入「计划每天读书二十分钟」；临时安排期内取 10 分钟、到期恢复 20 分钟；信息残缺时保留 `pending` 不替用户决定 |

运行方式：`python main.py --experiment all` 或 `python main.py --experiment 5-2`；`--practice reading` 输出实验 5-1 的完整 JSON 对照。

---

## 11. 模型接入与命令行：`feya/model_client.py`、`main.py`

### 11.1 `model_client.py`

- 必需配置：`BOOK_BASE_URL`、`BOOK_API_KEY`、`BOOK_MODEL`；可选 `FEYA_DB`。
- `_load_env(env_path=None)` 优先用 `python-dotenv`，未安装时由 `_parse_env_file()` 解析简单 `KEY=VALUE`，不覆盖已有环境变量；`_find_env_file()` 查找项目根与上一级目录的 `.env`。
- `load_config()` 缺项时抛出明确提示；`config_status()` 只返回变量名与是否存在，不返回密钥值。
- `NoRedirect(HTTPRedirectHandler)` 禁止重定向，避免把 `Authorization` 转发到服务返回的其他地址；`MODEL_TIMEOUT_S = 45`。
- `complete()` 调用 `BOOK_BASE_URL.rstrip("/") + "/chat/completions"`，`tool_choice="auto"`、`stream=False`，检查 `finish_reason` 仅接受 `stop / tool_calls`，返回原始 `message` 与真实 `usage`，不用本地估算替代；`call_model()` 保留向后兼容的只取 message 形式。

### 11.2 `main.py`

| 参数 | 作用 |
| --- | --- |
| `--server` / `--port` | 以 `create_server(db, complete, port)` 启动本地服务（默认 8768） |
| `--db` | 指定 SQLite 路径，默认 `workspace/feya.sqlite` |
| `--demo` | 在临时目录演示跨会话记忆的保存与读取，不污染主库 |
| `--practice` | `reading` 或 `5-1` ~ `5-6`，输出 JSON |
| `--experiment` | 实验编号或 `all`，逐项打印 PASS/FAIL |
| `--selftest` | 调用 `tests/run_selftest.py` |

`_engine()` 会尝试读取配置；没有 `.env` 时 `complete_fn=None`，自动使用 `local_answer()` 与确定性整理器，不会在启动时失败。

---


## 12. 后端 HTTP 接口层：`feya/server.py`

本节只说明后端接口与状态管理，不涉及页面结构与交互。

`State` 是服务端的单一状态容器：持有 `Store`、线程锁 `threading.Lock()`、内存配置 `config` 与 `key`、以及合并数据库设置后的 `settings`。`public_settings()` 只暴露 `base_url`、`model`、`key_configured`、`model_ready` 和四项设置；`model_ready()` 同时要求接口、模型名、密钥与 `complete_fn` 齐备。`seed_demo()` 先建时间事件再建普通记忆，使整理器能识别「已由时间管理」的字段。

`Handler` 继承 `BaseHTTPRequestHandler`，`ThreadingHTTPServer(("127.0.0.1", port), Handler)` 仅绑定本机回环地址；`do_POST` 的所有写操作在 `with st.lock:` 内串行执行，避免并发确认冲突。

| 分组 | GET | POST |
| --- | --- | --- |
| 状态与全量 | `/api/status`、`/api/state`、`/api/export` | `/api/settings`、`/api/seed` |
| 会话与来源 | `/api/sessions/<id>`、`/api/source/<id>` | `/api/sessions`、`/api/chat`、`/api/context/preview` |
| 记忆与候选 | `/api/memories`、`/api/runs/<id>` | `/api/proposals/<id>`、`/api/memories/<id>/withdraw`、`/api/memories/<id>/edit` |
| 时间记忆 | — | `/api/temporal`、`/api/temporal/query` |
| 实验与对照 | `/api/experiments`、`/api/experiment/<id>` | `/api/readback`、`/api/reading/compare`、`/api/compare` |

`/api/settings` 对 `base_url` 做协议、主机与「不得含密钥或查询参数」校验；`api_key` 只留在 `st.key` 内存中，从不写入 `settings` 表与导出内容。`/api/compare` 是只读对照接口：对「完整历史 / 整理记忆 / 最近 6 条」三份材料分别计算检查词的命中与证据召回率，不触发任何写入。

---

## 13. 自测、静态扫描与工程边界

`python main.py --selftest` 运行 `tests/test_core.py` 的 **39 项单元测试**与 `tests/run_selftest.py` 的 **7 项静态扫描**，当前结果 `Ran 39 tests ... OK`、`静态扫描：7/7 通过`。

单元测试按模块分组：`StoreTests`（8 项）、`TemporalTests`（5 项）、`WriterTests`（7 项）、`RetrievalTests`（8 项）、`EvaluationTests`（4 项）、`EngineAndExperimentTests`（7 项）。

7 项静态扫描守住的工程边界：

1. 模型只提出候选，写入由确认入口执行（`store.propose` 与 `store.decide` 分离）。
2. 候选校验要求逐字引文与范围一致。
3. 双日期过滤后再按生效时间选择。
4. 历史日期查询隔离后来的聊天记录。
5. 前端不接触密钥变量。
6. 模型调用上限与回读上限明确（`ANSWER_TURNS = 3`、`READ_CALLS_PER_TURN = 5`）。
7. Web 服务默认仅监听 `127.0.0.1`。

### 设计边界小结

- **模型负责判断，程序负责边界**：范围圈定、逐字引文、时间筛选、正式写入、预算截断全部由确定性代码执行；模型只产出候选与回答。
- **历史版本不物理删除**：`superseded / historical / withdrawn` 保留演变链，便于回溯要求如何变化。
- **保存 ≠ 读到**：每轮 `snapshot` 与 `sha256` 留痕，回答时核对入选记忆，评价时用 `R_e` 单独衡量读取覆盖。
- **不足依据时不编造**：`local_answer()` 与 `SYSTEM` 均要求如实说明缺少依据；历史超 48,000 字符直接报错而非静默截断。
- **不宣称训练过重排模型**：`retrieval.py` 的 BM25 与三维归一化均为可解释参考实现；`exp_5_5` 是规则前后对照，不是真实模型微调。

### 相关文档

- 教材原文：`D:/how-agentic/docs/zh/part02/chapter05.md`
- 实验报告：`EXPERIMENTS_REPORT.md` / `EXPERIMENTS_REPORT.html`
- Web 界面说明与操作指南（本文不涉及）：`WEB_GUIDE.md` / `WEB_GUIDE.html`
- 快速开始与安全边界：`README.md`
- 开源仓库：`https://github.com/zhuligu/how-agentic-feya-ch05`
