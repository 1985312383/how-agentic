"""轻量 Chat Completions 客户端：兼容主流 OpenAI 协议接口、本地网关、推理模型与离线模拟。"""
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv():
    """按需读取项目目录或仓库根目录下的 .env，不覆盖显式设置的环境变量。"""
    for folder in (ROOT, ROOT.parent, ROOT.parents[1]):
        env_file = folder / ".env"
        if not env_file.is_file():
            continue
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip().removeprefix("export ").strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = val.strip().strip("'\"")


_load_dotenv()


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def estimate(text):
    """跨模型的粗略 Token 水位估算，独立于服务端返回的实际账单。"""
    return len(re.findall(r"[A-Za-z0-9_]{1,4}|[^\sA-Za-z0-9_]", text or ""))


def strip_thinking(text):
    """剥离部分推理模型在正文中内联输出的 <think>...</think> 思考块。"""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    cleaned = re.sub(r"^<think>.*$", "", cleaned, flags=re.S | re.I)
    return cleaned.strip()


def parse_json_object(text):
    """从模型输出中稳健提取单个 JSON 对象，兼容思考块、代码块围栏与前后说明文字。"""
    cleaned = strip_thinking(text)
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S | re.I)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[match.start():])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    raise ValueError("模型未返回合法的 JSON 对象。")


class BudgetExceeded(RuntimeError):
    pass


def normalize_base_url(url):
    url = (url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[:-len("/chat/completions")].rstrip("/")
    return url


def env_status():
    base = normalize_base_url(os.getenv("LLM_BASE_URL", ""))
    model = (os.getenv("LLM_MODEL_ID") or os.getenv("LLM_MODEL", "")).strip()
    has_key = bool(os.getenv("LLM_API_KEY", "").strip())
    return {
        "env_configured": bool(base and model and has_key),
        "default_base_url": base,
        "default_model": model,
    }


def configuration(settings=None):
    settings = settings or {}
    default_base = normalize_base_url(os.getenv("LLM_BASE_URL", ""))
    base = normalize_base_url(settings.get("base_url") or default_base)
    model = (settings.get("model") or os.getenv("LLM_MODEL_ID") or os.getenv("LLM_MODEL", "")).strip()
    # 浏览器切换了第三方地址时，不把服务端环境变量中的密钥发往新地址
    secret = (settings.get("api_key") or "").strip() or (
        os.getenv("LLM_API_KEY", "").strip() if base == default_base else ""
    )
    if not (base and model and secret):
        raise ValueError("实时运行需配置 API 地址（LLM_BASE_URL）、模型名称（LLM_MODEL_ID）与密钥（LLM_API_KEY）。")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("请填写合法的 HTTP/HTTPS 接口根地址（例如 https://api.openai.com/v1）。")
    return base, model, secret


def _extract_text(content):
    if isinstance(content, str):
        return strip_thinking(content)
    if isinstance(content, list):
        parts = [
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and item.get("type") in (None, "text", "output_text")
        ]
        return strip_thinking("".join(parts))
    return ""


class ModelClient:
    def __init__(self, live=False, settings=None, *, seconds=240, token_cap=180000):
        self.live = live
        self.usage = dict(calls=0, simulated_calls=0, input_tokens=0, output_tokens=0, unknown=0)
        self.events = []
        self.deadline = time.monotonic() + seconds
        self.remaining = token_cap
        self._disable_thinking = True
        if live:
            self.base, self.model, self._key = configuration(settings)

    def simulate(self, stage):
        self.usage["simulated_calls"] += 1
        self.events.append({"stage": stage, "simulated": True})

    def _post(self, body, timeout):
        req = urllib.request.Request(
            self.base + "/chat/completions",
            compact(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "CampusPilot/1.0",
                "Authorization": "Bearer " + self._key,
            },
        )
        with urllib.request.build_opener().open(req, timeout=timeout) as resp:
            return json.loads(resp.read(4 * 1024 * 1024))

    def _thinking_fields(self):
        if not self._disable_thinking:
            return {}
        low = self.model.lower()
        # SiliconFlow / vLLM / SGLang 托管的 DeepSeek、Qwen3、GLM 系列使用 enable_thinking: false
        if "/" in self.model or any(k in low for k in ("qwen", "deepseek", "glm")):
            return {"enable_thinking": False}
        return {"thinking": {"type": "disabled"}}

    def complete(self, stage, messages, *, tools=None, structured=False, max_output=2048, ignore_budget=False):
        if not self.live:
            raise RuntimeError("当前处于离线演示模式，未发起实时模型请求。")
        body = dict(model=self.model, messages=messages, temperature=0, stream=False, **self._thinking_fields())
        if tools:
            body.update(tools=tools, tool_choice="auto")
        if structured:
            body["response_format"] = {"type": "json_object"}
        size = estimate(compact(body))
        timeout = min(90, self.deadline - time.monotonic())
        if not ignore_budget and (self.usage["calls"] >= 16 or self.remaining - size < 128 or timeout <= 0):
            raise BudgetExceeded("单次问答的模型请求预算已达上限。")
        timeout = max(25, timeout) if ignore_budget else timeout
        body["max_tokens"] = min(max_output, max(512, self.remaining - size))

        self.usage["calls"] += 1
        start = time.perf_counter()
        try:
            data = self._post(body, timeout)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw_err = exc.read(2048).decode("utf-8", errors="ignore")
                parsed_err = json.loads(raw_err)
                err_obj = parsed_err.get("error") if isinstance(parsed_err, dict) else None
                detail = err_obj.get("message", "") if isinstance(err_obj, dict) else str(err_obj or raw_err)
            except Exception:
                detail = ""
            finally:
                exc.close()
            # 分级降级重试：先仅剔除思考开关（保留 response_format），仍报 400/422 再剔除 response_format 与 temperature
            data = None
            if exc.code in (400, 422):
                if any(k in body for k in ("enable_thinking", "thinking")):
                    self._disable_thinking = False
                    retry1 = {k: v for k, v in body.items() if k not in ("enable_thinking", "thinking")}
                    try:
                        data = self._post(retry1, timeout)
                    except urllib.error.HTTPError as exc2:
                        exc2.close()
                    except Exception:
                        pass
                if data is None and any(k in body for k in ("response_format", "temperature")):
                    retry2 = {k: v for k, v in body.items() if k not in ("enable_thinking", "thinking", "response_format", "temperature")}
                    try:
                        data = self._post(retry2, timeout)
                    except Exception:
                        data = None
            if data is None:
                if self._key:
                    detail = detail.replace(self._key, "[已隐藏]")
                suffix = f"：{detail[:180]}" if detail else "。请检查模型名称、密钥权限与接口地址。"
                raise RuntimeError(f"模型请求失败（HTTP {exc.code}）{suffix}") from None
        except (OSError, ValueError, TimeoutError):
            raise RuntimeError("模型接口连接超时或响应格式无效，本次失败不会计入零增量停机。") from None

        if not isinstance(data, dict) or data.get("error") or not isinstance(data.get("choices"), list) or not data["choices"]:
            raise ValueError("模型接口未返回有效的 choices 结果。")
        choice = data["choices"][0] if isinstance(data["choices"][0], dict) else {}
        raw = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = _extract_text(raw.get("content"))
        message = {"role": "assistant", "content": text}

        raw_calls = raw.get("tool_calls")
        if raw_calls:
            if not tools or not isinstance(raw_calls, list) or len(raw_calls) > 12:
                raise ValueError("模型返回了超出当前工具权限的工具调用。")
            parsed_calls = []
            for idx, call in enumerate(raw_calls):
                fn = call.get("function") if isinstance(call, dict) else None
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    raise ValueError("工具调用缺少有效的函数名称。")
                args = fn.get("arguments", "{}")
                if isinstance(args, dict):
                    args = compact(args)
                if not isinstance(args, str):
                    raise ValueError("工具调用参数须为 JSON 字符串。")
                call_id = call.get("id") if isinstance(call.get("id"), str) and call.get("id") else f"call_{idx}"
                parsed_calls.append({"type": "function", "id": call_id, "function": {"name": fn["name"], "arguments": args}})
            message["tool_calls"] = parsed_calls

        reason = choice.get("finish_reason")
        if reason not in (None, "stop", "tool_calls", "tool_call", "end_turn", "length") or not (
            message.get("tool_calls") or message["content"]
        ):
            raise ValueError("模型返回内容为空或异常中断。")

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        p_tok, c_tok = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if type(p_tok) is int and p_tok >= 0 and type(c_tok) is int and c_tok >= 0:
            self.usage["input_tokens"] += p_tok
            self.usage["output_tokens"] += c_tok
            self.remaining -= p_tok + c_tok
        else:
            self.usage["unknown"] += 1
            self.remaining -= size + estimate(compact(message))
            p_tok = c_tok = None
        self.events.append({
            "stage": stage,
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
            "input_tokens": p_tok,
            "output_tokens": c_tok,
        })
        return message
