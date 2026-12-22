"""本机问答与诊断面板。Web 与命令行都通过 inspector 执行体检和重放。"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Lock
import webbrowser

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from campus_pilot.inspector import execute, list_cases

WEB = HERE / "web"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def run_request(body, data_dir, progress=None):
    """只接受问答参数。轨迹导入在浏览器内完成，不接收客户端文件路径。"""
    if not isinstance(body, dict):
        raise ValueError("请求须为 JSON 对象。")
    case_id = body.get("case_id")
    question = body.get("question")
    if case_id is not None:
        if case_id not in [case["id"] for case in list_cases()]:
            raise ValueError("请选择已有体检题。")
        if question:
            raise ValueError("一次只能运行一道题。")
    elif not isinstance(question, str) or not 0 < len(question.strip()) <= 2000:
        raise ValueError("请输入 1 至 2000 字的问题。")

    mode = body.get("mode", "full")
    if mode not in ("full", "single", "minimal", "compare", "replay"):
        raise ValueError("请选择有效的检索方案。")
    if mode == "replay" and case_id is None:
        raise ValueError("只有体检题附带标准证据。")
    live, hybrid = body.get("live", False), body.get("hybrid", False)
    if type(live) is not bool or type(hybrid) is not bool:
        raise ValueError("运行模式无效。")
    if not live and case_id is None:
        raise ValueError("请在设置中启用实时模型后再提交自定义问题。")

    settings = body.get("settings", {}) if live else {}
    if not isinstance(settings, dict) or any(
        k not in ("model", "base_url", "api_key") or not isinstance(v, str)
        for k, v in settings.items()
    ):
        raise ValueError("模型参数无效。")
    settings = {k: v.strip() for k, v in settings.items() if v.strip()}
    # 不将服务进程的密钥发送到浏览器指定的第三方站点。
    if settings.get("base_url") and not settings.get("api_key"):
        raise ValueError("更改 API 地址后请同时填写该地址对应的密钥。")
    return execute(case_id=case_id, question=question, mode=mode, live=live,
                   hybrid=hybrid, data_dir=data_dir, settings=settings, progress=progress)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 不在终端记录请求路径、问答内容或密钥

    def begin(self, status, kind, size=None):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        if size is not None:
            self.send_header("Content-Length", str(size))
        else:
            self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; object-src 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()

    def send(self, data, status=200, kind="application/json"):
        if kind == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.begin(status, kind, len(data))
        self.wfile.write(data)

    def send_line(self, data):
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8") + b"\n")
        self.wfile.flush()

    def local_request(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        return (host in (f"127.0.0.1:{port}", f"localhost:{port}")
                and self.headers.get("Origin", f"http://{host}") == f"http://{host}"
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"))

    def do_GET(self):
        if not self.local_request():
            return self.send({"error": "仅限本机同源访问。"}, 403)
        if self.path == "/api/cases":
            return self.send(list_cases())
        if self.path == "/favicon.ico":
            return self.send(b"", 204, "image/x-icon")
        if self.path not in ASSETS:
            return self.send({"error": "未找到资源。"}, 404)
        name, kind = ASSETS[self.path]
        self.send((WEB / name).read_bytes(), kind=kind)

    def do_POST(self):
        if not self.local_request():
            return self.send({"error": "仅限本机同源访问。"}, 403)
        if self.path != "/api/run":
            return self.send({"error": "未找到接口。"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.send({"error": "请提交 JSON。"}, 415)
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or len(size) > 5 or not 0 < int(size) <= 32768:
            return self.send({"error": "请求大小无效。"}, 413)
        try:
            body = json.loads(self.rfile.read(int(size)))
        except (ValueError, RecursionError):
            return self.send({"error": "无法解析请求。"}, 400)
        if not self.server.busy.acquire(blocking=False):
            return self.send({"error": "另一次问答正在运行，请稍候。"}, 409)
        # 浏览器可逐轮读取独立的 JSON 行。未执行检索时仍返回普通 JSON。
        streaming = False

        def progress(partial):
            nonlocal streaming
            if not streaming:
                self.begin(200, "application/x-ndjson")
                streaming = True
            self.send_line({"progress": partial})

        callback = progress if self.headers.get("Accept") == "application/x-ndjson" else None
        status = 200
        try:
            result = run_request(body, self.server.data_dir, callback)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            message = str(exc)
            settings = body.get("settings") if isinstance(body, dict) else None
            for key in (os.getenv("LLM_API_KEY"), (settings or {}).get("api_key")
                        if isinstance(settings, dict) else None):
                if isinstance(key, str) and key.strip():
                    message = message.replace(key.strip(), "[已隐藏]")
            result, status = {"error": message[:400]}, 400
        except Exception:
            result, status = {"error": "运行未完成，请检查模型配置与语料，或在命令行复查。"}, 500
        finally:
            self.server.busy.release()
        if streaming:
            self.send_line(result)
        else:
            self.send(result, status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--data-dir", type=Path, default=HERE / "results" / "web")
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.data_dir = args.data_dir.resolve()
        server.busy = Lock()
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"知禾  {url}  （按 Ctrl+C 停止）", flush=True)
        if args.open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
