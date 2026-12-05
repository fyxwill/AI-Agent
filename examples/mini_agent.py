#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mini_agent.py —— 一个最小可用的智能体（AI Agent），零第三方依赖。

它用 200 行左右展示智能体的全部核心机制：
    ① 系统提示词（角色 / 规则）
    ② 工具注册与工具的 JSON Schema 描述
    ③ ReAct 式运行时循环：思考 → 调用工具 → 观察结果 → 再思考
    ④ 最大步数保护
    ⑤ 工具报错回灌（让模型知道失败并改策略）
    ⑥ 全量轨迹打印（可观测性）

运行方式：
    python mini_agent.py              # 离线模式：用"模拟模型"跑完整循环，不需要 API Key
    python mini_agent.py --real       # 真实模式：接任意 OpenAI 兼容接口

真实模式需要的环境变量（三选一，或用 OPENAI_* 通用形式）：
    DEEPSEEK_API_KEY        -> 默认 https://api.deepseek.com/v1 , 模型 deepseek-chat
    OPENAI_API_KEY          -> 默认 https://api.openai.com/v1  , 模型 gpt-4o-mini
    或自定义：OPENAI_API_KEY + OPENAI_BASE_URL + OPENAI_MODEL
             （通义千问、智谱、Kimi、Ollama 等都有 OpenAI 兼容端点）

学习建议（按下面顺序读代码）：
    1. Tool / ToolRegistry      —— 工具怎么定义、怎么交给模型
    2. LLMResponse / ToolCall   —— 模型返回的"动作"长什么样
    3. Agent.run                —— 整个循环，这是全书最重要的一段
    4. MockLLM                  —— 只是把"模型的决策"换成剧本，用来离线看循环
    5. OpenAIChatLLM            —— 换成真模型时，只替换这一个类
    6. 底部 main + 工具函数      —— 具体任务是什么
"""
from __future__ import annotations

import ast
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# Windows 管道/重定向下也能正常输出中文
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

WORKDIR = Path(__file__).resolve().parent / "outputs"
WORKDIR.mkdir(exist_ok=True)


# ============================================================================
# 1. 工具（Tools）：智能体的"手脚"
# ============================================================================
@dataclass
class Tool:
    """一个工具 = 一个函数 + 一段给模型看的说明书。"""

    name: str
    description: str          # 给模型看，不是给同事看：何时用、何时不用、返回什么、出错长什么样
    parameters: dict           # JSON Schema
    func: Callable[..., Any]

    def schema(self) -> dict:
        """转换成 OpenAI / DeepSeek / Qwen 等通用 function calling 格式。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def run(self, **kwargs) -> Any:
        return self.func(**kwargs)


class ToolRegistry:
    """工具注册表：保持所有工具都可被列出、可被说明、可被统一执行。"""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, tool: Tool) -> "ToolRegistry":
        self._tools[tool.name] = tool
        return self

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self._tools.values()]

    def describe(self) -> str:
        return "\n".join(f"  - {t.name}: {t.description.splitlines()[0]}" for t in self._tools.values())


# ============================================================================
# 2. 模型返回什么：ToolCall 与 LLMResponse
# ============================================================================
@dataclass
class ToolCall:
    name: str
    args: dict
    id: str = ""


@dataclass
class LLMResponse:
    """模型这一次的回答：要么是一段文本，要么是若干个工具调用（也可以两者都有）。"""

    content: str | None
    tool_calls: list[ToolCall]

    def as_message(self) -> dict:
        """把"模型这一轮的输出"追加回对话历史（OpenAI 消息格式）。"""
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {
                        "name": c.name,
                        "arguments": json.dumps(c.args, ensure_ascii=False),
                    },
                }
                for c in self.tool_calls
            ]
        return msg


# ============================================================================
# 3. 智能体主循环（整个智能体的心脏）
# ============================================================================
class Agent:
    def __init__(
        self,
        llm,
        tools: ToolRegistry,
        system_prompt: str,
        max_steps: int = 12,
        verbose: bool = True,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.verbose = verbose
        self.messages: list[dict] = []
        self.trace: list[dict] = []

    # ------------------------------------------------------------------
    def run(self, goal: str) -> str:
        self.messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": goal},
        ]
        self.trace = []
        self._log(f"目标：{goal}")

        for step in range(1, self.max_steps + 1):
            # ① 询问模型：下一步做什么？（模型看到完整上下文 + 全部工具说明书）
            resp = self.llm.chat(self.messages, self.tools.schemas())

            # ② 没有工具调用 = 模型认为可以收尾了
            if not resp.tool_calls:
                self._log(f"[第{step}步] 结束，返回最终答案")
                return resp.content or ""

            # ③ 有工具调用 = 逐条执行，把结果作为"观察"回灌到上下文
            self.messages.append(resp.as_message())
            for call in resp.tool_calls:
                self._log(f"[第{step}步] 调用工具 {call.name}({json.dumps(call.args, ensure_ascii=False)})")
                result = self._execute(call)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id or "call_0",
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
                self._log(f"        观察 ← {json.dumps(result, ensure_ascii=False)}")
                self.trace.append({"step": step, "call": call.name, "args": call.args, "result": result})

        # ④ 兜底：超过步数上限，宁可报错也不要无限烧钱
        raise RuntimeError(
            f"超过最大步数 {self.max_steps}，任务未完成，需人工介入。\n"
            f"最近一次工具调用：{self.trace[-1] if self.trace else '无'}"
        )

    # ------------------------------------------------------------------
    def _execute(self, call: ToolCall) -> Any:
        """执行工具。关键点：任何异常都要变成"可读的观察结果"回灌给模型。"""
        tool = self.tools.get(call.name)
        if tool is None:
            return {"error": f"未知工具 {call.name}。可用工具：{self.tools.names()}"}
        try:
            return tool.run(**call.args)
        except TypeError as e:
            # 参数不对，是最常见的失败之一：告诉模型正确的参数长什么样
            return {"error": f"参数不匹配：{e}。该工具的参数 schema：{tool.parameters}"}
        except Exception as e:  # noqa: BLE001 —— 故意兜底
            return {"error": f"{type(e).__name__}: {e}"}

    # ------------------------------------------------------------------
    def _log(self, text: str) -> None:
        if self.verbose:
            print("  " + text)


# ============================================================================
# 4. 离线模式：用剧本模拟模型（只为了让你看清循环）
# ============================================================================
class MockLLM:
    """模拟模型：读上下文，按剧本返回"下一步动作"。

    真实模型是"看上下文自己决定"，这里是"看工具调用次数按剧本走"。
    它存在的唯一目的：不花 API 的钱，也能完整看到智能体的运行时行为。
    """

    def __init__(self) -> None:
        self.notes: dict[str, Any] = {}
        self.calls = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls += 1
        observations = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        n = len(observations)

        # 第 1 轮：先算数（模型判断"这一步要精确计算，不能自己猜"）
        if n == 0:
            return LLMResponse(
                content=None,
                tool_calls=[ToolCall(name="calculator", args={"expression": "(23*17+45)/2"}, id=uuid.uuid4().hex[:8])],
            )

        # 第 2 轮：拿到计算结果，写入文件（模型判断"结论要落盘，不能只放在对话里"）
        if n == 1:
            self.notes["value"] = observations[0].get("result")
            report = (
                "【结论】样例任务的计算结果是 "
                f"{(23 * 17 + 45) / 2}。\n"
                "【说明】该结果由 calculator 工具精确计算得出，不是模型心算。\n"
                "【下一步】已写入 report.txt，可交付。\n"
            )
            self.notes["report"] = report
            return LLMResponse(
                content=None,
                tool_calls=[ToolCall(name="write_file", args={"path": "report.txt", "content": report}, id=uuid.uuid4().hex[:8])],
            )

        # 第 3 轮：文件写成功了，再核一下字数（模型判断"需要校验交付物格式"）
        if n == 2:
            if observations[-1].get("error"):
                return LLMResponse(content=f"写入文件失败：{observations[-1]['error']}", tool_calls=[])
            return LLMResponse(
                content=None,
                tool_calls=[
                    ToolCall(name="word_count", args={"text": self.notes["report"]}, id=uuid.uuid4().hex[:8])
                ],
            )

        # 第 4 轮：信息齐了，输出最终答案
        words = observations[-1].get("result", {})
        return LLMResponse(
            content=(
                "任务完成：\n"
                f"- 计算结果：{(23 * 17 + 45) / 2}\n"
                "- 报告已写入 outputs/report.txt\n"
                f"- 报告字数：{words.get('total', '未知')}\n"
                f"- 本次共 {self.calls} 轮模型调用、{n} 次工具调用"
            ),
            tool_calls=[],
        )


# ============================================================================
# 5. 真实模式：OpenAI 兼容的 Chat Completions 客户端（只用标准库）
# ============================================================================
class OpenAIChatLLM:
    """任何 OpenAI 兼容接口都能用：OpenAI、DeepSeek、通义、智谱、Kimi、vLLM、Ollama…"""

    def __init__(self, api_key: str, base_url: str, model: str, temperature: float = 0.3) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.total_tokens = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"模型接口返回 HTTP {e.code}：{body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接模型接口 {self.base_url}：{e.reason}") from e

        usage = data.get("usage") or {}
        self.total_tokens += usage.get("total_tokens", 0)

        msg = data["choices"][0]["message"]
        calls = [
            ToolCall(name=c["function"]["name"], args=json.loads(c["function"]["arguments"] or "{}"), id=c.get("id", ""))
            for c in (msg.get("tool_calls") or [])
        ]
        return LLMResponse(content=msg.get("content"), tool_calls=calls)


def build_real_llm() -> OpenAIChatLLM:
    """按环境变量决定接哪家模型。"""
    if os.environ.get("OPENAI_API_KEY"):
        return OpenAIChatLLM(
            api_key=os.environ["OPENAI_API_KEY"],
            base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        )
    if os.environ.get("DEEPSEEK_API_KEY"):
        return OpenAIChatLLM(
            api_key=os.environ["DEEPSEEK_API_KEY"],
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        )
    raise SystemExit(
        "真实模式需要 API Key。请设置下列之一后重试：\n"
        "  set DEEPSEEK_API_KEY=sk-...      （Windows 命令行）\n"
        "  export DEEPSEEK_API_KEY=sk-...   （PowerShell 用 $env:DEEPSEEK_API_KEY='sk-...'）\n"
        "  set OPENAI_API_KEY=... + 可选 OPENAI_BASE_URL / OPENAI_MODEL\n"
        "或者不带参数运行，先用离线模式看循环：python mini_agent.py"
    )


# ============================================================================
# 6. 具体工具的实现
# ============================================================================
_ALLOWED_NODES = {
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.USub, ast.UAdd, ast.Load,
}


def _safe_eval(expression: str) -> float:
    """只允许四则运算的安全求值——绝不要对模型给的字符串直接 eval()。"""
    tree = ast.parse(expression, mode="eval")
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODES:
            raise ValueError(f"表达式包含不允许的语法：{type(node).__name__}")
    return eval(compile(tree, "<calc>", "eval"), {"__builtins__": {}}, {})  # noqa: S307


def _safe_path(path: str) -> Path:
    """把文件操作限制在 outputs/ 目录内，防止模型写到系统目录。"""
    p = (WORKDIR / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
    if WORKDIR.resolve() not in p.parents and p != WORKDIR.resolve():
        raise PermissionError(f"只允许在 {WORKDIR} 下写文件，拒绝写入 {p}")
    return p


def calculator(expression: str) -> dict:
    return {"result": _safe_eval(expression)}


def read_file(path: str) -> dict:
    p = _safe_path(path)
    if not p.exists():
        return {"error": f"文件不存在：{p.name}。可用 write_file 先创建它。"}
    return {"path": str(p.relative_to(WORKDIR)), "content": p.read_text(encoding="utf-8")[:4000]}


def write_file(path: str, content: str) -> dict:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(p.relative_to(WORKDIR)), "bytes": len(content.encode("utf-8"))}


def word_count(text: str) -> dict:
    """中文按字计、英文按词计。"""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin_words = len([w for w in text.replace("\n", " ").split(" ") if w.strip() and not any("\u4e00" <= c <= "\u9fff" for c in w)])
    return {"result": {"total": cjk + latin_words, "cjk_chars": cjk, "latin_words": latin_words}}


def now_time() -> dict:
    return {"result": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())}


def build_tools() -> ToolRegistry:
    return (
        ToolRegistry()
        .add(Tool(
            "calculator",
            "计算数学表达式，返回精确数值。涉及任何数字运算时必须调用它，不要自己心算。\n"
            "支持 + - * / // % ** 和括号，例如 \"(23*17+45)/2\"。\n"
            "返回 {\"result\": 数值}；表达式非法时返回 error。",
            {"type": "object", "properties": {"expression": {"type": "string", "description": "要计算的表达式，例如 (23*17+45)/2"}}, "required": ["expression"]},
            calculator,
        ))
        .add(Tool(
            "read_file",
            "读取 outputs 目录下的文本文件。仅在需要查看已存在文件的内容时使用。\n"
            "返回 {path, content}；文件不存在时返回 error 并提示先用 write_file 创建。",
            {"type": "object", "properties": {"path": {"type": "string", "description": "相对 outputs 目录的路径，例如 report.txt"}}, "required": ["path"]},
            read_file,
        ))
        .add(Tool(
            "write_file",
            "把文本写入 outputs 目录下的文件（覆盖同名文件）。用于保存报告、草稿等交付物。\n"
            "返回 {ok, path, bytes}；越界路径会被拒绝（只允许 outputs 目录）。",
            {"type": "object", "properties": {"path": {"type": "string", "description": "相对 outputs 的路径，例如 report.txt"}, "content": {"type": "string", "description": "要写入的完整文本"}}, "required": ["path", "content"]},
            write_file,
        ))
        .add(Tool(
            "word_count",
            "统计文本字数（中文按字、英文按词）。用于检查交付物是否达到字数要求。\n"
            "返回 {result: {total, cjk_chars, latin_words}}。",
            {"type": "object", "properties": {"text": {"type": "string", "description": "要统计的完整文本"}}, "required": ["text"]},
            word_count,
        ))
        .add(Tool(
            "now_time",
            "获取当前本地时间。回答涉及'今天/现在'的问题时使用，不要凭记忆编造日期。\n"
            "返回 {result: \"YYYY-MM-DD HH:MM:SS\"}。",
            {"type": "object", "properties": {}},
            now_time,
        ))
    )


SYSTEM_PROMPT = """# 角色
你是一个严谨的个人助理智能体。

# 目标
完成用户交给你的任务，产出可靠的交付物。

# 工作流程
1. 先判断需要哪些信息，再决定调用哪个工具
2. 工具返回错误时，读懂错误含义后调整策略，不要重复同样的调用
3. 涉及数字计算必须用 calculator，禁止心算
4. 需要交付文件时用 write_file 写入 outputs 目录
5. 交付前用 word_count 等工具自检

# 硬性规则
- 不得编造工具没有返回的数据
- 一次只做一件清楚的事
- 完成后用 3-5 行说明：做了什么、结果是什么、产物在哪
"""


# ============================================================================
# 7. 入口
# ============================================================================
def main() -> None:
    real_mode = "--real" in sys.argv

    if real_mode:
        llm = build_real_llm()
        goal = (
            "帮我做三件事：1) 用计算器算出 (23*17+45)/2 的精确结果；"
            "2) 把结论写成一份简短报告，存到 report.txt；3) 统计报告字数后告诉我。"
        )
        print(f"=== 真实模式 ===\n模型：{llm.model}  接口：{llm.base_url}\n")
    else:
        llm = MockLLM()
        goal = "算一下 (23*17+45)/2 是多少，写成报告存到 report.txt，并告诉我字数。"
        print("=== 离线模式（模拟模型，不联网、不花钱）===\n"
              "提示：加 --real 参数可接入真实模型。\n")

    agent = Agent(llm=llm, tools=build_tools(), system_prompt=SYSTEM_PROMPT, max_steps=12)
    print("【可用工具】")
    print(agent.tools.describe())
    print()

    t0 = time.time()
    try:
        answer = agent.run(goal)
    except RuntimeError as e:
        print(f"\n[任务未完成] {e}")
        raise SystemExit(1)

    print("\n=== 最终答案 ===")
    print(answer)
    print(f"\n耗时 {time.time() - t0:.2f}s ｜ 消息条数 {len(agent.messages)} ｜ 工具调用 {len(agent.trace)} 次")
    print(f"产物目录：{WORKDIR}")


if __name__ == "__main__":
    main()
