#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm_client.py —— 模型客户端（只用标准库）

支持任何 OpenAI 兼容接口：
  OpenAI / DeepSeek / 通义千问(DashScope 兼容模式) / 智谱 GLM / Kimi / 豆包 /
  vLLM / Ollama / LM Studio / 你自己的本地"聊天机器人服务器"

只要它暴露 /v1/chat/completions，把 base_url 指过去就能用。

用法：
    from llm_client import build_llm
    llm = build_llm()                      # 从环境变量读配置
    llm = build_llm(base_url="http://127.0.0.1:8000/v1", model="qwen2.5-7b", api_key="EMPTY")
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass


# ============================================================================
# 数据结构：模型这一次返回了什么
# ============================================================================
@dataclass
class ToolCall:
    name: str
    args: dict
    id: str = ""


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall]

    def as_message(self) -> dict:
        """转成 OpenAI 消息格式，方便追加回对话历史。"""
        msg: dict = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id or f"call_{i}",
                    "type": "function",
                    "function": {"name": c.name, "arguments": json.dumps(c.args, ensure_ascii=False)},
                }
                for i, c in enumerate(self.tool_calls)
            ]
        return msg


# ============================================================================
# 客户端
# ============================================================================
class OpenAIChatLLM:
    def __init__(
        self,
        model: str,
        api_key: str = "EMPTY",
        base_url: str = "https://api.openai.com/v1",
        temperature: float = 0.2,
        timeout: float = 180.0,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.timeout = timeout
        self.total_tokens = 0
        self.calls = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        payload: dict = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:400]
            raise RuntimeError(
                f"模型接口 HTTP {e.code}。请检查 base_url={self.base_url}、模型名={self.model}、API Key。\n{body}"
            ) from e
        except urllib.error.URLError as e:
            raise RuntimeError(
                f"连不上模型接口 {self.base_url}：{e.reason}\n"
                "如果模型在另一台机器/另一个端口，请用 --api-base 指定，例如 http://127.0.0.1:8000/v1"
            ) from e

        usage = data.get("usage") or {}
        self.total_tokens += int(usage.get("total_tokens") or 0)
        msg = data["choices"][0]["message"]
        calls = [
            ToolCall(
                name=c["function"]["name"],
                args=json.loads(c["function"].get("arguments") or "{}"),
                id=c.get("id", ""),
            )
            for c in (msg.get("tool_calls") or [])
        ]
        return LLMResponse(content=msg.get("content"), tool_calls=calls)


def build_llm(api_key: str | None = None, base_url: str | None = None, model: str | None = None) -> OpenAIChatLLM:
    """优先级：命令行参数 > 环境变量 > 默认值。"""
    api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or "EMPTY"
    if base_url is None:
        if os.environ.get("OPENAI_BASE_URL"):
            base_url = os.environ["OPENAI_BASE_URL"]
        elif os.environ.get("DEEPSEEK_API_KEY") and not os.environ.get("OPENAI_API_KEY"):
            base_url = "https://api.deepseek.com/v1"
        else:
            base_url = "https://api.openai.com/v1"
    if model is None:
        if os.environ.get("OPENAI_MODEL"):
            model = os.environ["OPENAI_MODEL"]
        elif "deepseek" in base_url:
            model = "deepseek-chat"
        else:
            model = "gpt-4o-mini"

    if api_key == "EMPTY" and "127.0.0.1" not in base_url and "localhost" not in base_url:
        raise SystemExit(
            "缺少 API Key。三种做法任选其一：\n"
            "  1) PowerShell:  $env:OPENAI_API_KEY='sk-...'; python game_agent.py --real\n"
            "  2) PowerShell:  $env:DEEPSEEK_API_KEY='sk-...'; python game_agent.py --real\n"
            "  3) 本地模型服务器: python game_agent.py --real --api-base http://127.0.0.1:8000/v1 --model 模型名\n"
            "先用离线模式看循环：python game_agent.py          （不需要任何 Key）"
        )
    return OpenAIChatLLM(model=model, api_key=api_key, base_url=base_url)
