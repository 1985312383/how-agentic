"""知禾（CampusPilot）本地 Web 服务：问答工作台、实时轨迹流与模型连通性检测。"""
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
from shared.model_client import ModelClient, env_status

WEB = HERE / "web"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def _clean_settings(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or any(k not in ("model", "base_url", "api_key") or not isinstance(v, str) for k, v in raw.items()):
        raise ValueError("模型配置参数格式无效。")
    settings = {k: v.strip() for k, v in raw.items() if v.strip()}
    if settings.get("base_url") and not settings.get("api_key"):
        default_base = env_status()["default_base_url"]
        if settings["base_url"].rstrip("/") != default_base:
            raise ValueError("自定义 API 地址时，请一并填写该服务对应的 API 密钥。")
    return settings


def run_request(body, data_dir, progress=None):
    if not isinstance(body, dict):
        raise ValueError("请求体须为 JSON 对象。")
    case_id, question = body.get("case_id"), body.get("question")
    if case_id is not None:
        if case_id not in [c["id"] for c in list_cases()]:
            raise ValueError("未知的预置体检题。")
        if question:
            raise ValueError("请勿同时传 case_id 与自定义 question。")
    elif not isinstance(question, str) or not 0 < len(question.strip()) <= 2000:
        raise ValueError("请输入 1 至 2000 字的校园问题。")

    mode = body.get("mode", "full")
    live, hybrid = body.get("live", False), body.get("hybrid", False)
    if type(live) is not bool or type(hybrid) is not bool:
        raise ValueError("运行模式开关须为布尔值。")
    settings = _clean_settings(body.get("settings")) if live else {}
    return execute(
        case_id=case_id,
        question=question,
        mode=mode,
        live=live,
        hybrid=hybrid,
        data_dir=data_dir,
        settings=settings,
        progress=progress,
    )


def ping_model(body):
    if not isinstance(body, dict):
        raise ValueError("请求体须为 JSON 对象。")
    settings = _clean_settings(body.get("settings"))
    client = ModelClient(live=True, settings=settings, seconds=25, token_cap=2048)
    reply = client.complete("连接测试", [{"role": "user", "content": "请仅回复 OK 两个字母。"}], max_output=32)
    return {
        "ok": True,
        "model": client.model,
        "base_url": client.base,
        "reply": (reply.get("content") or "OK")[:60],
        "elapsed_ms": client.events[-1]["elapsed_ms"] if client.events else 0,
    }


def _redact(msg, body):
    settings = body.get("settings") if isinstance(body, dict) and isinstance(body.get("settings"), dict) else {}
    for secret in (os.getenv("LLM_API_KEY"), settings.get("api_key")):
        if isinstance(secret, str) and secret.strip():
            msg = msg.replace(secret.strip(), "[已隐藏]")
    return msg[:420]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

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
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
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
        return (
            host in (f"127.0.0.1:{port}", f"localhost:{port}")
            and self.headers.get("Origin", f"http://{host}") == f"http://{host}"
            and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")
        )

    def do_GET(self):
        if not self.local_request():
            return self.send({"error": "仅允许本机同源访问。"}, 403)
        if self.path == "/api/cases":
            return self.send(list_cases())
        if self.path == "/api/status":
            return self.send(env_status())
        if self.path == "/favicon.ico":
            return self.send(b"", 204, "image/x-icon")
        if self.path not in ASSETS:
            return self.send({"error": "未找到请求的页面资源。"}, 404)
        name, kind = ASSETS[self.path]
        self.send((WEB / name).read_bytes(), kind=kind)

    def do_POST(self):
        if not self.local_request():
            return self.send({"error": "仅允许本机同源访问。"}, 403)
        if self.path not in ("/api/run", "/api/ping"):
            return self.send({"error": "未找到接口。"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.send({"error": "请使用 application/json 提交请求。"}, 415)
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or not 0 < int(size) <= 32768:
            return self.send({"error": "请求体积超出限制。"}, 413)
        try:
            body = json.loads(self.rfile.read(int(size)))
        except (ValueError, RecursionError):
            return self.send({"error": "无法解析请求 JSON。"}, 400)

        if self.path == "/api/ping":
            try:
                return self.send(ping_model(body), 200)
            except Exception as exc:
                return self.send({"error": _redact(str(exc), body)}, 400)

        if not self.server.busy.acquire(blocking=False):
            return self.send({"error": "当前已有一次问答正在执行，请稍候。"}, 409)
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
            result, status = {"error": _redact(str(exc), body)}, 400
        except Exception as exc:
            result, status = {"error": "运行异常中断：" + _redact(str(exc), body)}, 500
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
        print(f"知禾 CampusPilot 已启动：{url} （按 Ctrl+C 停止）", flush=True)
        if args.open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
