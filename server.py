# -*- coding: utf-8 -*-
"""
H5 + API 服务（零第三方依赖，只跑标准库）
=========================================
启动： python -m app.server            (默认 http://127.0.0.1:8765)
接口：
  POST /api/chat            {session_id, text}            → 一轮对话（绿/黄/红）
  POST /api/tickets/claim   {id, by}                      → 客服接单（人工确认节点）
  POST /api/tickets/reply   {id, text}                    → 客服回复并结单
  GET  /api/tickets                                        → 工单列表
  GET  /api/stats                                          → 看板（实时读日志聚合）
  GET  /api/kb | /api/guides | /api/report                 → 知识库 / 指南 / 最近一次离线评测
  POST /api/feedback        {turn_id, rating}             → 满意度
"""

import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from app.core import load_default  # noqa: E402

WEB = BASE / "web"
AGENT = load_default()
STATIC = {"index.html", "app.js", "style.css", "captions.js"}


class Handler(BaseHTTPRequestHandler):
    server_version = "CampusAgent/1.0"

    def log_message(self, fmt, *args):  # 静音默认访问日志
        pass

    # ---------------- 基础工具
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    # ---------------- GET
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._file("index.html")
        if path in ("/flow", "/flow.html"):
            return self._serve(BASE / "视频素材" / "动画流程图.html")
        if path in ("/flow2", "/flow2.html"):
            return self._serve(BASE / "视频素材" / "动画流程图_暗色分层版.html")
        if path in ("/demo", "/demo.html"):
            return self._serve(BASE / "视频素材" / "演示动画_自动播放.html")
        if path in ("/intro", "/intro.html"):
            return self._serve(BASE / "视频素材" / "片头_10秒.html")
        if path in ("/show", "/show.html"):
            return self._serve(BASE / "视频素材" / "演示动画_自动播放.html")
        if path.startswith("/web/"):
            return self._file(path[5:])
        if path == "/api/health":
            return self._json({"ok": True, "engine": "offline", "kb": len(AGENT.kb.entries)})
        if path == "/api/kb":
            return self._json({"meta": AGENT.kb.meta, "entries": AGENT.kb.entries})
        if path == "/api/guides":
            p = BASE / "data" / "guides.json"
            return self._json(json.loads(p.read_text(encoding="utf-8")))
        if path == "/api/tickets":
            return self._json({"tickets": AGENT.store.list_tickets()})
        if path == "/api/stats":
            return self._json(AGENT.store.stats())
        if path == "/api/report":
            p = BASE / "reports" / "eval_report.json"
            if p.exists():
                rep = json.loads(p.read_text(encoding="utf-8"))
                return self._json({k: rep.get(k) for k in ("generated_at", "engine", "testset")} |
                                  {"splits": {n: v["metrics"] for n, v in rep["splits"].items()}})
            return self._json({"error": "尚未运行 tools/run_eval.py"}, 404)
        return self._json({"error": "not found"}, 404)

    def _file(self, name):
        p = WEB / name
        if not p.exists() or p.name not in STATIC:
            return self._json({"error": "not found"}, 404)
        return self._serve(p)

    def _serve(self, p: Path):
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        self._send(200, p.read_bytes(), ctype)

    # ---------------- POST
    def do_POST(self):
        path = urlparse(self.path).path
        data = self._body()
        if path == "/api/chat":
            text = (data.get("text") or "").strip()
            if not text:
                return self._json({"error": "text 不能为空"}, 400)
            sid = data.get("session_id") or "web-anon"
            return self._json(AGENT.chat(sid, text))
        if path == "/api/tickets/claim":
            t = AGENT.store.update_ticket(data.get("id"), status="已接单", claimed_by=data.get("by") or "值班客服")
            return self._json({"ok": bool(t), "ticket": t})
        if path == "/api/tickets/reply":
            t = AGENT.store.update_ticket(data.get("id"), status="已回复", reply=data.get("text") or "")
            return self._json({"ok": bool(t), "ticket": t})
        if path == "/api/feedback":
            AGENT.store.log_feedback({"turn_id": data.get("turn_id"), "rating": data.get("rating")})
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)


def main():
    port = int(os.environ.get("PORT", "8765"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"校园服务智能体已启动： http://127.0.0.1:{port}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()





