#!/usr/bin/env python3
"""运行自测并生成 test_report.html（仅标准库）。"""

import html
import io
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def static_scan():
    eng = (ROOT / "feya" / "engine.py").read_text(encoding="utf-8")
    store = (ROOT / "feya" / "store.py").read_text(encoding="utf-8")
    writer = (ROOT / "feya" / "writer.py").read_text(encoding="utf-8")
    temporal = (ROOT / "feya" / "temporal.py").read_text(encoding="utf-8")
    web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    server = (ROOT / "feya" / "server.py").read_text(encoding="utf-8")
    return [
        ("模型只提出候选，写入由确认入口执行",
         "self.store.propose(data)" in eng and "def decide(" in store
         and "self.store.decide(" in eng),
        ("候选校验要求逐字引文与范围一致",
         'item["quote"] in source["text"]' in writer and 'item["scope"] == scope' in writer),
        ("双日期过滤后再按生效时间选择",
         "received_on<=? AND valid_from<=?" in temporal and "applicable_version" in temporal),
        ("历史日期查询隔离后来的聊天记录",
         "if temporal_query:" in eng and 'sources = {r["source_id"] for r in timed}' in eng),
        ("前端不接触密钥变量", "BOOK_API_KEY" not in web and "api_key" not in web.lower()),
        ("模型调用上限与回读上限明确", "ANSWER_TURNS = 3" in eng and "READ_CALLS_PER_TURN = 5" in eng),
        ("Web 服务默认仅监听 127.0.0.1", '"127.0.0.1", port' in server),
    ]


class RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.case_ids = []

    def startTest(self, test):
        super().startTest(test)
        self.case_ids.append(test.id())


def main():
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordingResult)
    result = runner.run(suite)
    scan = static_scan()
    passed = result.testsRun - len(result.failures) - len(result.errors)
    all_ok = result.wasSuccessful() and all(ok for _, ok in scan)

    failures = {test.id(): msg for test, msg in result.failures + result.errors}
    rows = []
    for idx, case_id in enumerate(result.case_ids, 1):
        detail = failures.get(case_id)
        status = "FAIL" if detail else "PASS"
        rows.append(f"<tr class='{status.lower()}'><td>{idx}</td><td><code>{html.escape(case_id)}</code></td>"
                    f"<td>{status}</td><td>{html.escape((detail or '').strip()[:600])}</td></tr>")
    scan_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{'PASS' if ok else 'FAIL'}</td></tr>"
        for name, ok in scan
    )
    report = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>自测报告 · Feya 第 5 章智能体记忆</title><style>
body{{font:14px/1.6 -apple-system,"Microsoft YaHei",sans-serif;color:#162033;background:#f4f6fb;margin:0;padding:28px}}
main{{max-width:1100px;margin:auto;background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:24px}}
h1{{margin:0 0 4px;font-size:22px}} .meta{{color:#64748b;font-size:12px}}
.summary{{display:flex;gap:16px;margin:18px 0;flex-wrap:wrap}}
.card{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:12px 18px;min-width:150px}}
.card b{{font-size:24px;display:block}} table{{border-collapse:collapse;width:100%;margin:12px 0;font-size:12.5px}}
th,td{{border:1px solid #e2e8f0;padding:7px 10px;text-align:left;vertical-align:top}}
th{{background:#f8fafc}} .pass{{color:#0f766e;font-weight:600}} .fail{{color:#b91c1c;font-weight:600}}
tr.fail td{{background:#fef2f2}} pre{{background:#f8fafc;padding:10px;border-radius:8px;white-space:pre-wrap}}
</style></head><body><main>
<h1>Feya 第 5 章智能体记忆 · 自测报告</h1>
<div class="meta">生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · 静态扫描只守工程边界，真实模型输出需配置 .env 后人工校准</div>
<div class="summary">
  <div class="card"><b>{result.testsRun}</b>用例总数</div>
  <div class="card"><b style="color:#0f766e">{passed}</b>通过</div>
  <div class="card"><b style="color:#b91c1c">{len(result.failures)+len(result.errors)}</b>失败</div>
  <div class="card"><b>{'PASS' if all_ok else 'FAIL'}</b>总体结论</div>
</div>
<h2>单元测试</h2>
<table><tr><th>#</th><th>用例</th><th>状态</th><th>详情</th></tr>{''.join(rows)}</table>
<h2>静态扫描</h2>
<table><tr><th>检查项</th><th>状态</th></tr>{scan_rows}</table>
<h2>运行输出</h2><pre>{html.escape(stream.getvalue())}</pre>
</main></body></html>"""
    target = ROOT / "test_report.html"
    target.write_text(report, encoding="utf-8")
    print(stream.getvalue())
    print(f"静态扫描：{sum(ok for _, ok in scan)}/{len(scan)} 通过")
    for name, ok in scan:
        if not ok:
            print("  静态失败:", name)
    print(f"报告已生成：{target}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
