"""只在 --run 下连接模型。累计每次生成的用量，不保存密钥和私有推理字段。"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def estimate(text):
    """跨模型的粗略水位，独立于服务端报告的实际 token。"""
    return len(re.findall(r"[A-Za-z0-9_]{1,4}|[^\sA-Za-z0-9_]", text))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class BudgetExceeded(RuntimeError):
    pass


def configuration(settings=None):
    settings = settings or {}
    # 界面换地址时不把服务器环境中的密钥转发给新地址。
    default_base = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
    base = (settings.get("base_url") or default_base).strip().rstrip("/")
    model = (settings.get("model") or os.getenv("LLM_MODEL_ID") or os.getenv("LLM_MODEL", "")).strip()
    secret = settings.get("api_key") or (os.getenv("LLM_API_KEY") if base == default_base else None)
    if not (base and model and secret):
        raise ValueError("实时运行请配置 LLM_BASE_URL、LLM_MODEL_ID 和 LLM_API_KEY。")
    url = urlsplit(base)
    local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not url.hostname or not (local or url.scheme == "https") or url.username is not None
            or url.password is not None or url.query or url.fragment or base.endswith("/chat/completions")):
        raise ValueError("请填写 HTTPS 接口根地址，本机服务可用 HTTP。")
    return base, model, secret


class ModelClient:
    def __init__(self, live=False, settings=None, *, seconds=240, token_cap=48000):
        self.live = live
        self.usage = dict(calls=0, simulated_calls=0, input_tokens=0, output_tokens=0, unknown=0)
        self.events = []
        self.deadline = time.monotonic() + seconds
        self.remaining = token_cap
        if live:
            self.base, self.model, self._key = configuration(settings)

    def simulate(self, stage):
        self.usage["simulated_calls"] += 1
        self.events.append({"stage": stage, "simulated": True})

    def complete(self, stage, messages, *, tools=None, structured=False):
        if not self.live:
            raise RuntimeError("本地演示不允许请求模型。")
        body = dict(model=self.model, messages=messages, temperature=0, stream=False)
        if tools:
            body.update(tools=tools, tool_choice="auto")
        if structured:
            body["response_format"] = {"type": "json_object"}
        size = estimate(compact(body))
        timeout = min(90, self.deadline - time.monotonic())
        if self.usage["calls"] >= 18 or self.remaining - size < 128 or timeout <= 0:
            raise BudgetExceeded("模型请求预算已用尽")
        body["max_tokens"] = min(2048, self.remaining - size)
        request = urllib.request.Request(self.base + "/chat/completions", compact(body).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "CampusPilot/1.0",
                     "Authorization": "Bearer " + self._key})
        self.usage["calls"] += 1
        start = time.perf_counter()
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=timeout) as response:
                data = json.loads(response.read(4 * 1024 * 1024))
        except urllib.error.HTTPError as exc:
            exc.close()
            raise RuntimeError(f"模型请求失败，HTTP {exc.code}。请检查模型、权限与接口协议。") from None
        except (OSError, ValueError, TimeoutError):
            raise RuntimeError("模型连接超时或响应无效，未将这次失败计作零增量。") from None
        if (not isinstance(data, dict) or data.get("error") or not isinstance(data.get("choices"), list)
                or not data["choices"] or not isinstance(data["choices"][0], dict)):
            raise ValueError("模型未返回可用结果。")
        choice = data["choices"][0]
        raw = choice.get("message") or {}
        if not isinstance(raw, dict) or not isinstance(raw.get("content") or "", str):
            raise ValueError("模型响应中缺少有效的文本消息。")
        message = {"role": "assistant", "content": raw.get("content") or ""}
        if raw.get("tool_calls"):
            if not tools or not isinstance(raw["tool_calls"], list) or len(raw["tool_calls"]) > 12:
                raise ValueError("模型返回了超出当前工具权限的请求。")
            for call in raw["tool_calls"]:
                if (not isinstance(call, dict) or not isinstance(call.get("id"), str)
                        or not isinstance(call.get("function"), dict)
                        or not isinstance(call["function"].get("name"), str)
                        or not isinstance(call["function"].get("arguments"), str)):
                    raise ValueError("工具调用必须包含编号、函数名与 JSON 参数字符串。")
            message["tool_calls"] = [
                {"type": "function", "id": call["id"], "function": {
                    "name": call["function"]["name"], "arguments": call["function"]["arguments"]}}
                for call in raw["tool_calls"]]
        if (choice.get("finish_reason") not in ("stop", "tool_calls")
                or not (message.get("tool_calls") or message["content"].strip())):
            raise ValueError("模型回答为空或未正常完成。")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        counts = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
        if all(type(n) is int and n >= 0 for n in counts):
            self.usage["input_tokens"] += counts[0]
            self.usage["output_tokens"] += counts[1]
            self.remaining -= sum(counts)
        else:
            self.usage["unknown"] += 1
            self.remaining -= size + estimate(compact(message))
        self.events.append(dict(stage=stage, elapsed_ms=round((time.perf_counter()-start)*1000, 2),
                                input_tokens=counts[0], output_tokens=counts[1]))
        return message
