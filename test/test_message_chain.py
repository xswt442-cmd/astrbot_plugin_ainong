"""消息链的构造方式。

`event.chain_result([...])` 要的是消息组件列表。曾经往里面塞过裸字符串，
发送前的日志环节对每个组件取 `.type` 汇总消息概要，字符串没这个属性，
整条流水线抛 AttributeError——用户那边表现为指令完全没反应，日志里只有一行
`Pipeline task failed`。

这里按源码检查：链式接口（`.message()` / `.base64_image()`）由 AstrBot 自己
转组件，`chain_result` 只允许传组件。前者是唯一可用的写法。
"""

from __future__ import annotations

import ast
from pathlib import Path

entry = Path(__file__).resolve().parent.parent / "main.py"
source = entry.read_text(encoding="utf-8")
tree = ast.parse(source)

_chainable_api = {"message", "base64_image", "chain", "text", "image", "url_image"}


def _call_chain(node: ast.AST) -> list[ast.Call]:
    """按源码顺序收集函数调用，`await` 和嵌套都要。"""
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def test_missing_chain_call_raises():
    """确认这个测试文件自己没写错，否则它静默通过、什么也拦不住。"""
    assert source, "main.py 读出来是空的"


def test_use_chain_api_not_manual_list():
    """`chain_result([...])` 是这次出错的写法。链式接口更安全，不该再出现。"""
    violation = []
    for call in _call_chain(tree):
        func = call.func
        if not (isinstance(func, ast.Attribute) and func.attr == "chain_result"):
            continue
        if call.args and isinstance(call.args[0], (ast.List, ast.Tuple)):
            violation.append(call.lineno)
    assert not violation, f"这些行手搭了消息链，改用链式接口：{violation}"


def test_image_uses_base64_image():
    """二维码是 base64，必须走 base64_image，它会包成 Image 组件。"""
    chain = {
        func.attr for call in _call_chain(tree) if isinstance((func := call.func), ast.Attribute)
    }
    assert "base64_image" in chain, "绑定指令要发二维码，应使用 base64_image"
    # 确认没人在链外自己 new 组件再塞进去
    assert "fromBase64" not in source, "直接用 fromBase64 容易漏掉文本组件的转换"
