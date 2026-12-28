# Feya 个人记忆助手 · 第 5 章「智能体记忆」

Datawhale 开源学习手册《How-Agentic：从零开始设计智能体》下篇第 5 章复现，零第三方依赖，Python 标准库后端 + 单文件 HTML 前端。核心命题：`C_t = Encode(Select(M_t, q_t, B_t))`，保存过并不等于本次已经读到；表示、管理与优化分别决定记什么、怎么改与如何取。

## 快速开始

在项目根目录配置 `.env`（`BOOK_BASE_URL`、`BOOK_API_KEY`、`BOOK_MODEL`），然后启动：

```bash
python main.py --server --port 8768
```

浏览器打开 `http://127.0.0.1:8768/`，点「载入构造示例」即可查看 3 个对话会话、2 条日常/事项记忆、5 条时间事件与 6 项实验对照。主要命令：

```bash
python main.py --demo                # 临时目录演示跨会话记忆
python main.py --experiment all      # 运行实验 5-1 ~ 5-6
python main.py --practice reading    # 历史读取策略对照
python main.py --selftest            # 39 项单元测试 + 7 项静态扫描
```

模型接口兼容 OpenAI Chat Completions，仅服务端读取密钥。未配置模型时自动使用本地确定性整理器，回答严格只引用本轮快照内依据，缺少依据时如实说明。

## 本章新增了什么

| 职责 | 实现位置 | 关键设计 |
| --- | --- | --- |
| 原始消息与版本存储 | `feya/store.py` | SQLite 分表保存 sessions / messages / proposals / memories / temporal_events / runs / calls；确认后按 scope + key 接替旧版本，历史版本与停用记录不物理删除 |
| 记忆表示与候选校验 | `feya/writer.py` | `preference / fact / pending / note` 四类；字段、范围与逐字引文校验；确定性整理器支持「计划语义」优化规则前后对照 |
| 时间记忆 | `feya/temporal.py` | `valid_from` 生效时间与 `received_on` 获知时间双日期过滤，按生效日期取最新；事项 `release` 回退全局；显式历史查询隔离后来的聊天记录 |
| 检索与预算打包 | `feya/retrieval.py` | 词项 / BM25 / 三维归一化排序（相关性 + 重要度 + 近期程度）/ 关联扩展 / 按预算整条装入并报告挤出材料 |
| 历史读取与回查 | `feya/history_reading.py` | 构造长对话案例：同预算下 recent 与 BM25 的漏检对照；摘要漏细节时按来源编号回读原话 |
| 引擎与输入快照 | `feya/engine.py` | `snapshot` 先锁定再回答；`history / memory / readback` 三种输入方式；`read_source` 工具按范围校验来源编号；候选默认不写库 |
| 效果评价 | `feya/evaluation.py` | 候选精确率 M/P、参考召回率 M/G、证据召回率 `R_e = |E ∩ S| / |E|`、交付率与保存/读取/使用三层诊断 |
| 本地实验台 | `feya/experiments.py` | 实验 5-1 ~ 5-6 共 29 项检查，全部不调用远端模型 |
| Web 服务与前端 | `feya/server.py`、`web/index.html` | 标准库 HTTP 服务监听 `127.0.0.1:8768`，原生 JS 前端 |

## 运行留痕

数据库 `workspace/feya.sqlite` 中的 `runs`、`calls` 表逐次记录请求、调用标签、请求体、响应与服务端用量；`messages` 保留原始对话，`proposals` 保留接受/拒绝处理记录，`memories` 保留当前值、历史版本与 `source_id` + `quote` 证据链。前端「运行留痕」可直接展开逐次调用与用量，亦可导出全量 JSON（不含连接设置与密钥）。

## 前端能力

页面分为运行配置、对话区、本次记忆、时间记忆、记忆抽屉、观察室、实验台与运行留痕。运行配置可切换三种输入方式、补录事件日期、开关记忆整理与计划语义优化规则；记忆抽屉逐条展示候选原话并决定是否保留，支持编辑与停用；时间记忆面板按生效日期与信息截止日期查询，同时对照「最近生效」与「最近收到」两种读法；观察室在同一快照下比较完整历史、整理记忆与近期消息的证据召回；实验台逐项列出 5-1 ~ 5-6 的核验结果。

## 安全边界

不声称在回复中已完成记忆写入，写入只由用户确认入口落盘；不把「打算」「准备」改写成已发生事实；不把 `pending` 说成从未提及或替用户作决定；不把第三方安排当成用户安排，不推断人格或诊断；不把数据库里保存过当成已进入本轮输入，完整历史超 48,000 字符时拒绝比较而非静默截断；时间事件字段须在日期入口更新，不能绕过；不订票、不预约、不声明完成未执行的外部操作。模型整理候选受提示与规则约束，仍可能出现语义偏差（例如把「准备」误标为 `pending`），因此人工确认是必需环节。

Python 后端代码详解见 [CODE_GUIDE.md](CODE_GUIDE.md)（按教材第 5 章脉络逐模块拆解，不含前端）。Web 界面说明与操作指南见 [WEB_GUIDE.md](WEB_GUIDE.md)（另有 [HTML 版](WEB_GUIDE.html) 便于预览）。规格真相源见 `agent_spec.yaml`。
