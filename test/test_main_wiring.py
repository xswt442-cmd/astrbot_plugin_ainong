"""main.py 里几处顺序与接线约束。

这些规则本地跑不了——main.py 顶层 import astrbot，而开发环境没这个包，
装上又会把整个插件的依赖拖进测试环境。所以按源码检查。

**`_通知` 必须在 `_清理会话` 之前。** 通知依赖 `_事件` 与 `_会话标识`，
清理会把两者丢掉，顺序一反通知就发不出去。这个坑已经踩过一次：
`_扫码失败` 里先清理再通知，事件已被 pop，只能靠日志才发现。

`main.py` 的导入与指令注册也一并检查，避免同类问题再次溜过去。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

entry = Path(__file__).resolve().parent.parent / "main.py"
source = entry.read_text(encoding="utf-8")
tree = ast.parse(source)


def _method_node(class_name: str, method_name: str):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if (
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and item.name == method_name
                ):
                    return item
    raise AssertionError(f"main.py 里找不到 {class_name}.{method_name}")


def _method_body(class_name: str, method_name: str) -> list[ast.stmt]:
    return _method_node(class_name, method_name).body


def _method_source(class_name: str, method_name: str) -> str:
    """整个方法的**代码**（含装饰器、含嵌套函数），注释不带。

    走 `ast.unparse` 而不是 `ast.get_source_segment`：后者会把注释一起带进来，
    于是注释里写个 `self._完成` 就能让 `"... not in 片段"` 这类断言误报——
    这条已经踩过一次（bug 修好了，测试反而红）。
    """
    node = _method_node(class_name, method_name)
    return ast.unparse(node)


def _called_methods(method_name: str) -> list[ast.Call]:
    """在某个方法体里找到对指定方法的调用，按顺序返回行号。"""
    lineno = []
    for node in _method_body("Main", method_name):
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                if child.func.attr == method_name:
                    lineno.append(child.lineno)
    return lineno


def test_entry_parses():
    assert source, "main.py 读出来是空的"


def test_notify_before_cleanup():
    """_通知 依赖 _事件 与 _会话标识，清理会 pop 掉它们。"""
    segment = _method_source("Main", "_on_auth_code")
    last_notify = segment.rfind("_notify(")
    cleanup_pos = segment.rfind("_cleanup_session(")
    assert last_notify != -1, "_收到授权码 里没有 _通知 调用"
    assert cleanup_pos != -1, "_收到授权码 里没有 _清理会话 调用"
    assert last_notify < cleanup_pos, (
        "_收到授权码 里 _清理会话 出现在 _通知 之前，通知会被清掉的事件与标识"
    )


def test_scan_failure_notifies_before_cleanup():
    """_扫码失败 里的顺序同样关键，这里最容易写反。"""
    segment = _method_source("Main", "_on_scan_failed")
    notify = segment.rfind("_notify(")
    cleanup = segment.rfind("_cleanup_session(")
    assert notify != -1, "_扫码失败 里没有 _通知 调用"
    assert cleanup != -1, "_扫码失败 里没有 _清理会话 调用"
    assert notify < cleanup, "_扫码失败 里先清理再通知，事件已被 pop，通知发不出去"


def test_cleanup_clears_three_things():
    """事件、会话标识、会话，三样都归它管。漏一样就会漏通知或泄漏对象。"""
    for line in _method_body("Main", "_cleanup_session"):
        if isinstance(line, ast.Expr) and isinstance(line.value, ast.Await):
            line = line.value.value
        if isinstance(line, ast.Call) and isinstance(line.func, ast.Attribute):
            if line.func.attr == "pop" and isinstance(line.func.value, ast.Attribute):
                assert line.func.value.attr in {"_events", "_origins"}, (
                    f"_清理会话 里 pop 了 {line.func.value.attr}，只该清 _事件 与 _会话标识"
                )


def test_callback_is_single_arg_coroutine():
    """等授权码 按单参调用回调，传双参进去就是 TypeError。"""
    segment = _method_source("Main", "_bind")
    assert "def _done(" in segment, "绑定 里的回调应是只收一个参数的协程"
    assert "self._on_auth_code(user_id," in segment, "回调里要把用户标识传下去"
    # 不能直接把双参方法当回调传出去
    assert "start_waiting(self._on_auth_code" not in segment, (
        "别把 _收到授权码 直接当回调传，等授权码 只传一个参数"
    )


def test_qq_callback_awaits_exchange():
    """QQ 那条的回调必须是协程，且 `换取平台凭据` 要 await。

    v0.1.8 线上这行写的是 `lambda code: self._完成(换取平台凭据(code))`，两个
    错叠在一起：

    - `_完成` 是 `_绑定` 里的**局部函数**，`self._完成` 直接 AttributeError；
    - `换取平台凭据` 是协程函数，不 await 只会构造出一个没被 await 的协程对象
      当参数传下去，营地登录那层拿到的是 coroutine 而不是凭据字典。

    两者都发生在**扫码成功之后**，表现是"扫完了却报错、绑不上"，日志里只有
    一行 `扫码等待失败`。
    """
    segment = _method_source("Main", "_bind")
    assert "self._完成" not in segment, "`_完成` 是局部函数，写 self._完成 会 AttributeError"
    assert "await exchange_platform_credentials(" in segment, (
        "换票必须 await，否则传下去的是协程对象"
    )


def test_has_status_command():
    """扫码过程用户看不到结果，需要能自己查。"""
    command = _command_set()
    assert {"绑定微信", "绑定QQ", "解绑", "战绩", "状态", "帮助"} <= command, (
        f"指令不全：{sorted(command)}"
    )


def _command_set() -> set[str]:
    command: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "command" and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    command.add(first.value)
    return command


def test_pk_finds_opponent_from_message():
    """PK 的对手要从消息里捡。

    群里 @ 一个人，多数平台把它放进消息组件而不是命令参数，参数常常是空的；
    QQ 官方平台更极端——@别人根本不生成组件，只有正文里一段 `<@!id>`。
    所以对手必须用 `找对手` 从组件+正文里捡，不能只读 `目标`。
    """
    segment = _method_source("Main", "PK")
    assert "find_opponent(event.get_messages()" in segment.replace("\n", ""), (
        "对手要用 find_opponent 从消息里捡，别只读命令参数"
    )
    assert "get_self_id" in _method_source("Main", "_bot_id"), (
        "要把机器人自己的标识排掉，否则「@机器人 PK @某人」会拿机器人当对手"
    )


def test_pk_supports_nickname_lookup():
    """昵称是 QQ 官方平台上的主路径。

    实测：群里 @ 别人时，事件里的组件是 `['qq_official', None]`、正文是
    `'爱农 PK'` —— 被 @ 的人的标识**完全不出现**。所以只靠 @ 的话这个平台上
    根本点不到人，必须能按昵称找，而且找到后只有记录没有标识，得能按记录查。
    """
    segment = _method_source("Main", "PK")
    assert "find_by_nickname" in segment, "只靠 @ 定位对手，在 QQ 官方平台用不了"
    assert "_fetch_battles_with_stats" in segment, "对手只有凭据记录，没有用户标识"
    assert "contrast_points" in segment, "逐项对比要由代码算，交给模型它会端水"


def test_bind_has_wechat_and_qq():
    """两条授权路径是分开的：微信纯 HTTP，QQ 要浏览器侧车。

    别合成一个「绑定」再靠参数选——QQ 那条在侧车不可用时要给明确错误，
    合成一条就只能说「绑定失败」。
    """
    command = _command_set()
    assert "绑定微信" in command
    assert "绑定QQ" in command
    assert "绑定" not in command, "绑定应该拆成两条，别用一个入口混着选"


def test_bind_keeps_old_command_as_alias():
    """老用户发 /爱农 绑定 不该突然失效——它是 绑定微信 的别名。"""
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        if node.name not in ("绑定微信", "绑定QQ"):
            continue
        alias: set[str] = set()
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                if decorator.func.attr != "command":
                    continue
                for keyword in decorator.keywords:
                    if keyword.arg == "alias" and isinstance(keyword.value, ast.Set):
                        alias = {
                            e.value
                            for e in keyword.value.elts
                            if isinstance(e, ast.Constant) and isinstance(e.value, str)
                        }
        assert "绑定" in alias or "绑定qq" in alias, (
            f"{node.name} 没有保留旧指令名作别名，会让老用户的 /爱农 绑定 失效"
        )


def test_sidecar_url_from_config():
    """QQ 要连侧车，地址不能硬编码——部署时容器名可能不同。"""
    segment = _method_source("Main", "_sidecar_url")
    assert "self.config.get" in segment, "侧车地址应从配置读，不要写死"


def test_has_nickname_command():
    """绑定时自动记的平台名不可靠。

    QQ 官方接口回的是 QQ 昵称而不是群昵称，实测服务器上有人是「……」——
    照那个名字 PK 根本点不到人。所以要有自己设的出口。
    """
    assert "昵称" in _command_set(), "缺 /爱农 昵称，PK 名字没法自己定"


def test_nickname_written_into_credential():
    """PK 按昵称找人走的是凭据仓库，名字要落在同一份记录里。"""
    segment = _method_source("Main", "nickname")
    assert "_store.write" in segment, "名字要写进凭据记录，否则 PK 找不到"
    assert "昵称" in segment


def test_has_play_match_command():
    assert "开一局" in _command_set(), "缺 /爱农 开一局"


def test_match_outcome_drawn_in_code():
    """胜负不交给模型定：模型没有随机性，连开十局都是「超神带飞」。"""
    segment = _method_source("Main", "play_match_cmd")
    assert "draw_outcome" in segment, "胜负要按真实胜率抽好再交给模型"
    assert "match_prompt" in segment


class TestLoggerSource:
    """插件规范：logger 必须且只能从 `astrbot.api` 取，不许用内置 `logging`。

    上架审核第一次就是被这一条驳回的——`ainong/auth/` 下两个模块用了内置
    `logging`，而 main.py 与 camp/ 都是干净的，只看 main.py 查不出来，
    所以这里扫整个包。
    """

    def test_package_avoids_builtin_logging(self):
        violation = [
            path.name
            for path in sorted(entry.parent.joinpath("ainong").rglob("*.py"))
            if re.search(r"^\s*(?:import logging|from logging)\b", path.read_text("utf-8"), re.M)
        ]
        assert not violation, f"这些文件用了内置 logging，要改成从 astrbot.api 取：{violation}"

    def test_logger_from_astrbot(self):
        assert re.search(r"^from astrbot\.api import .*\blogger\b", source, re.M)

    def test_log_module_takes_logger_from_astrbot(self):
        """auth/ 与 camp/ 不 import astrbot，日志出口必须自己从框架取。

        审核规则是「logger 必须且只能从 astrbot.api 导入」。钩子只在本地单测
        里接管，运行期由 `log.py` 直接拿框架 logger。
        """
        exit = (entry.parent / "ainong" / "log.py").read_text(encoding="utf-8")
        assert re.search(r"^\s*from astrbot\.api import logger", exit, re.M)
        assert not re.search(r"^\s*(?:import|from)\s+logging\b", exit, re.M)


class TestDataAvailabilityByReturnValue:
    """不能靠文本前缀判断数据可用性。

    这个角色没有可查的近期战绩时，`汇总文本` 返回的是一句「这个角色还没有可查的
    近期战绩。」，它既不以「还没绑定」也不以「读取战绩失败」开头。靠前缀判断的话
    锐评会把这句当成数据喂给模型，而锐评提示要求写够 3 个具体数字，模型只能编。
    """

    def test_fetch_battles_returns_text_and_stats(self):
        segment = _method_source("Main", "_fetch_battles")
        assert "tuple[str, dict[str, Any] | None]" in segment
        assert "'还没绑定，先发 /爱农 绑定微信 或 绑定QQ。', None" in segment

    def test_no_matches_stats_is_none(self):
        segment = _method_source("Main", "_fetch_battles_with_stats")
        assert "return (text, None)" in segment
        assert "return (f'读取战绩失败：{exc}', None)" in segment

    def test_review_reads_stats_dict(self):
        assert "if stats is None:" in _method_source("Main", "review_cmd")

    def test_play_match_reads_stats_dict(self):
        assert "if stats is None:" in _method_source("Main", "play_match_cmd")

    def test_pk_reads_both_stats_dicts(self):
        segment = _method_source("Main", "PK")
        assert "if my_stats is None:" in segment
        assert "if opponent_stats is None:" in segment

    def test_prefix_check_removed(self):
        """那个判断被统计字典取代了，留着会有人以为还能用。"""
        assert "_战绩不可用" not in source


def _alias_set() -> set[str]:
    """类体里 `@爱农.command("x", alias={...})` 声明的全部名字与别名。"""
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "command" or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            out.add(first.value)
        for keyword in node.keywords:
            if keyword.arg == "alias" and isinstance(keyword.value, ast.Set):
                out.update(
                    e.value
                    for e in keyword.value.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                )
    return out


def _help_block() -> str:
    start = source.index('_HELP_TEXT = """') + len('_HELP_TEXT = """')
    return source[start : source.index('"""', start)]


class TestHelpText:
    def test_every_command_in_help(self):
        """帮助漏一条，用户就只能靠猜或问。"""
        missing = sorted(name for name in _command_set() if f"/爱农 {name}" not in _help_block())
        assert not missing, f"帮助文本里没列这些指令：{missing}"

    def test_help_first_line_has_product_and_game(self):
        assert _help_block().lstrip().startswith("爱农 · ")

    def test_title_states_data_source(self):
        """文案收成一行一句后，数据来源只留在标题里。"""
        assert "王者营地" in _help_block().splitlines()[0]

    def test_help_mentions_natural_language(self):
        assert "自然语言" in _help_block()


class TestFallbackFilter:
    def test_command_group_has_fallback_filter(self):
        """指令落空时消息会原样进模型，模型收到普通提问就开始编。"""
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "Main":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        assert any(
                            "custom_filter" in ast.unparse(deco) for deco in item.decorator_list
                        ), "指令组方法上要挂 @custom_filter(_落空兜底)"
                        return
        raise AssertionError("main.py 里没有 Main 类")

    def test_fallback_alias_list_matches_commands(self):
        """`ainong.fallback.子命令名` 是手抄的，main.py 改了别名忘了改它，
        用户打那个别名就会拿到一句「不是子命令」。"""
        from ainong.fallback import SUBCOMMANDS

        actual = _alias_set()
        missing = actual - SUBCOMMANDS
        assert not missing, f"这些指令/别名没写进 兜底.子命令名：{sorted(missing)}"

    def test_group_alias_has_slash(self):
        """QQ 官方的 At 唤醒分支不剥 message_str 里的 `/`。

        那条分支只置 `wake_prefix = ""`，于是 `@机器人 /爱农 战绩` 的
        message_str 仍是 `/爱农 战绩`，组名 `爱农` 匹配不上，整条指令静默
        失败。加一个带斜杠的组别名，两种写法都能进。
        """
        assert "_GROUP_ALIASES" in source
        assert 'f"/{_GROUP}"' in source

    def test_fallback_filter_only_returns_true(self):
        """`CustomFilter.filter` 返回 False 会让整个指令组被跳过。

        返回值语义是「这条消息我管不管」，不是「命中没有」。写成「命中返回
        False」时 `/爱农 战绩` 完全没反应。
        """
        method = _method_node("_MissFallbackFilter", "filter")
        returned = [
            node.value.value
            for node in ast.walk(method)
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant)
        ]
        assert returned and set(returned) == {True}, (
            f"兜底 filter 里出现了 {returned}，必须只 return True"
        )
        # 命中必须掐掉事件，否则消息照样漏给模型
        assert "event.stop_event()" in ast.unparse(method)
        # 必须先判「关不关我事」再动手，否则会掐掉别的插件的指令
        assert "starts_with_group" in ast.unparse(method)


class TestSourceHygiene:
    """两类只在运行时才炸、本地又跑不到的写法。

    漏 f 前缀的字符串**语法完全合法**，只有用户看到字面量 `{名字}` 时才知道
    出事了；except 里读 try 体内才绑定的变量同样合法，只有异常真发生时才
    `UnboundLocalError`。
    """

    def test_no_missing_f_prefix(self):
        placeholder = re.compile(r"\{[^{}\n]{1,40}\}")
        leaks = [
            (node.lineno, hit.group(0))
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            for hit in placeholder.finditer(node.value)
        ]
        assert not leaks, f"这些字符串里的占位符不会被替换（漏了 f 前缀）：{leaks}"

    def test_except_does_not_read_try_bound_vars(self):
        problems = []
        for func in [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            for func_name, lineno, names in _unbound_reads(func):
                problems.append(f"{func_name} 第{lineno}行 except 里读了 {sorted(names)}")
        assert not problems, "\n".join(problems)


def _bound_names(nodes: list[ast.AST]) -> set[str]:
    out: set[str] = set()
    for node in nodes:
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                out.add(child.id)
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.add(child.name)
            if isinstance(child, ast.ExceptHandler) and child.name:
                out.add(child.name)
    return out


def _unbound_reads(func: ast.AsyncFunctionDef | ast.FunctionDef) -> list[tuple[str, int, set]]:
    """找出 `except` 里读了「同一个 try 体内才绑定」的变量的地方。"""
    report: list[tuple[str, int, set]] = []
    bound = {arg.arg for arg in func.args.args}

    def scan(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.Try):
                in_body = _bound_names(node.body)
                for handler in node.handlers:
                    read = {
                        child.id
                        for child in ast.walk(handler)
                        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
                    }
                    suspect = (read & in_body) - bound
                    if suspect:
                        report.append((func.name, node.lineno, suspect))
                scan(node.body)
                for handler in node.handlers:
                    scan(handler.body)
                    bound.update(_bound_names(handler.body))
                scan(node.orelse)
                scan(node.finalbody)
                bound.update(in_body)
            elif hasattr(node, "body") and isinstance(node.body, list):
                bound.update(_bound_names([node]))
                scan(node.body)

    scan(func.body)
    return report


class TestMarketplaceRules:
    """市场审核的硬要求：数据目录必须是 `plugin_data/<plugin_name>`。"""

    def test_data_dir_uses_plugin_name(self):
        assert "StarTools.get_data_dir(_PLUGIN_NAME)" in source
        assert '_PLUGIN_NAME = "astrbot_plugin_ainong"' in source
        assert '"plugin_data" / "ainong"' not in source

    def test_legacy_dir_migrated(self):
        assert "_migrate_legacy_credentials(directory)" in source
        assert '_LEGACY_DATA_DIR = "ainong"' in source


class TestBareCommandHelp:
    """只发 `/爱农` 时回帮助，别甩框架的「参数不足」。

    2026-10-29 实测（爱瓦）：`/爱瓦 @某人` 落到框架那层，回的是「参数不足」
    加全部子命令和各自的 docstring——一大段内部说明，用户还是不知道能发什么。
    """

    def test_bare_group_is_bare_command(self):
        from ainong.fallback import is_bare_command

        for message in ("/爱农", "爱农", "/爱农   ", "爱农 "):
            assert is_bare_command(message, "爱农"), message

    def test_with_arg_or_foreign_not_bare(self):
        from ainong.fallback import is_bare_command

        for message in ("/爱农 战绩", "爱农战绩", "/爱瓦 状态", "今天天气不错", ""):
            assert not is_bare_command(message, "爱农"), message

    def test_filter_returns_help_not_miss_hint(self):
        body = source[source.index("class _MissFallbackFilter") :]
        body = body[: body.index("class Main(")]
        assert "is_bare_command(" in body
        assert "_HELP_TEXT" in body, "空指令要回帮助，不能只说「不是子命令」"
