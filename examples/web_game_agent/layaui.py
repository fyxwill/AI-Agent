#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
layaui.py —— 直接操作 Laya 场景树（比 OCR 快 20~50 倍）

实测（加速版 7tu7tu 页面，进游戏后）：
    · 游戏是**同源**渲染，没有 iframe
    · 有全局 `Laya`（1.7.19.1beta）和 `$hookTimer`
    · `Laya.stage` 可遍历，节点有 text / x / y / width / height
    · 用 localToGlobal 换算屏幕坐标，再用 CDP 真实点击

用法：
    ui = LayaUI(browser)
    ui.click_text("日常")          # 按文字点控件（内部：找节点→算全局坐标→CDP 点击）
    ui.find_nodes(["前往", "挑战"])   # 批量找
"""
from __future__ import annotations

import json
import time
from pathlib import Path

JS_FIND = r"""
(() => {
  const want = %s;              // JSON 数组
  const exact = %s;             // 是否精确匹配
  const out = [];
  const seen = new Set();
  const walk = (node, depth) => {
    if (!node || depth > 14 || out.length >= 40) return;
    try {
      const t = (node.text && typeof node.text === 'string') ? node.text.trim() : '';
      if (t && !seen.has(node)) {
        const hit = exact ? want.includes(t)
                          : want.some(w => t.includes(w));
        if (hit) {
          const p = node.localToGlobal(new Laya.Point(0, 0));
          out.push({text: t.slice(0, 24),
                    type: (node.constructor && node.constructor.name) || '',
                    x: Math.round(p.x), y: Math.round(p.y),
                    w: Math.round(node.width || 0), h: Math.round(node.height || 0),
                    clickable: !!(node.event || node.on)});
          seen.add(node);
        }
      }
    } catch (e) {}
    const n = node.numChildren || 0;
    for (let i = 0; i < n; i++) { try { walk(node.getChildAt(i), depth + 1); } catch (e) {} }
  };
  try {
    if (typeof Laya === 'undefined' || !Laya.stage) return 'NO_LAYA';
    walk(Laya.stage, 0);
  } catch (e) { return 'ERR ' + e; }
  return JSON.stringify(out);
})()
"""


class LayaUI:
    def __init__(self, browser) -> None:
        self.b = browser

    # ---------- 基础 ----------
    def available(self) -> bool:
        try:
            return self.b.session.eval_js("typeof Laya !== 'undefined' && !!Laya.stage", timeout=6) is True
        except Exception:
            return False

    def find_nodes(self, texts: list[str], exact: bool = False) -> list[dict]:
        """在场景树里找带指定文字的节点，返回屏幕坐标。"""
        try:
            raw = self.b.session.eval_js(
                JS_FIND % (json.dumps(texts, ensure_ascii=False), "true" if exact else "false"),
                timeout=10)
        except Exception:
            return []
        if not raw or raw == "NO_LAYA" or raw.startswith("ERR"):
            return []
        try:
            return json.loads(raw)
        except Exception:
            return []

    def list_texts(self, limit: int = 60) -> list[str]:
        """列出场景里所有文字（调试用）。"""
        try:
            raw = self.b.session.eval_js(r"""
(() => {
  const out = [];
  const walk = (node, d) => {
    if (!node || d > 12 || out.length >= %d) return;
    try { if (node.text && typeof node.text === 'string' && node.text.trim()) out.push(node.text.trim().slice(0,20)); } catch(e){}
    const n = node.numChildren || 0;
    for (let i = 0; i < n; i++) { try { walk(node.getChildAt(i), d+1); } catch(e){} }
  };
  try { walk(Laya.stage, 0); } catch(e) { return 'ERR'; }
  return JSON.stringify(out);
})()
""" % limit, timeout=10)
            return json.loads(raw) if raw and raw != "ERR" else []
        except Exception:
            return []

    # ---------- 点击 ----------
    def click_node(self, node: dict) -> bool:
        """在节点的全局坐标处做真实点击（CDP 鼠标事件）。"""
        x = int(node["x"] + max(node.get("w", 0), 2) / 2)
        y = int(node["y"] + max(node.get("h", 0), 2) / 2)
        try:
            self.b.click_at(x, y)
            return True
        except Exception:
            return False

    def click_text(self, text: str, exact: bool = False, index: int = 0) -> bool:
        """按文字点控件。返回是否点上。"""
        nodes = self.find_nodes([text], exact=exact)
        if not nodes:
            return False
        if index >= len(nodes):
            index = 0
        self.click_node(nodes[index])
        return True

    def click_first(self, texts: list[str], exact: bool = False) -> str | None:
        """按顺序尝试多个文字，点到就返回命中的文字。"""
        for t in texts:
            nodes = self.find_nodes([t], exact=exact)
            if nodes:
                self.click_node(nodes[0])
                return t
        return None

    # ---------- 快捷方法 ----------
    def open_daily(self, timeout: float = 8.0) -> bool:
        """点主城「日常」图标打开日常面板（用 Laya 文字定位，不去 OCR）。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.click_text("日常"):
                return True
            time.sleep(0.5)
        return False

    def wait_text(self, texts: list[str], timeout: float = 10.0) -> str | None:
        """等某个文字出现（比 OCR 轮询快）。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            for t in texts:
                if self.find_nodes([t]):
                    return t
            time.sleep(0.4)
        return None
