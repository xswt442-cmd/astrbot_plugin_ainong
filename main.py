"""爱农：王者营地战绩查询。

用户绑定自己的营地账号后，指令与模型都能读到他自己的战绩数据。
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.event.filter import command_group, custom_filter, llm_tool
from astrbot.api.star import Context, Star
from astrbot.core.message.message_event_result import MessageEventResult
from astrbot.core.star.filter.command import GreedyStr
from astrbot.core.star.filter.custom_filter import CustomFilter

# 全部在模块顶层导入。插件加载时就把整个包摸清：少文件、依赖缺失都在启动
# 阶段报错，而不是等用户发了指令才在懒加载里抛模块不存在。
from .ainong.auth.qq_login import QQScanSession, exchange_platform_credentials
from .ainong.auth.scan_session import ScanSession
from .ainong.camp.battles import fetch_battle_data
from .ainong.camp.transport import CampClient
from .ainong.fallback import (
    is_bare_command,
    is_command_miss,
    leftover_arg,
    miss_hint,
    starts_with_group,
)
from .ainong.pk import find_opponent
from .ainong.prompts import match_prompt, pk_prompt, review_prompt
from .ainong.stats import advantage_count, contrast_points, contrast_text, draw_outcome
from .ainong.storage import CredentialStore, clean_nickname

# 指令组名。改这里要同时改 `_帮助文本` 的开头与 `ainong/fallback.py` 的取参函数。
_GROUP = "爱农"

# 组名别名。QQ 官方适配器在「@机器人 + 指令」这条路径上走的是 At 唤醒分支，
# 那条分支只置 `wake_prefix = ""`，**不剥掉 message_str 里的 `/`**——只有
# startswith 分支才剥。于是 message_str 仍是 `/爱农 战绩`，组名 `爱农` 匹配
# 不上，整条指令静默失败。加一个带斜杠的别名，两种写法都能进。
_GROUP_ALIASES = {f"/{_GROUP}"}

# 数据目录必须用插件名。市场审核要求 `data/plugin_data/<plugin_name>`，
# 而 `<plugin_name>` 指插件目录名，不是自造的简称。
_PLUGIN_NAME = "astrbot_plugin_ainong"
# 0.1.16 及以前用的是这个简称目录，升级时把凭据搬过来。
_LEGACY_DATA_DIR = "ainong"


def _migrate_legacy_credentials(new_dir: Path) -> None:
    """把 `plugin_data/ainong` 里的凭据搬到 `plugin_data/astrbot_plugin_ainong`。

    只搬不覆盖：新目录已有同名文件就保留新的。搬完把空掉的旧目录删掉。
    """
    legacy_dir = new_dir.parent / _LEGACY_DATA_DIR
    if not legacy_dir.is_dir() or legacy_dir.resolve() == new_dir.resolve():
        return

    for file in sorted(legacy_dir.glob("*.json")):
        target = new_dir / file.name
        if target.exists():
            continue
        try:
            shutil.move(str(file), str(target))
            target.chmod(0o600)
        except OSError as exc:
            logger.warning(f"[ainong] 迁移旧凭据失败 {file.name}：{exc}")

    try:
        legacy_dir.rmdir()
    except OSError:
        pass


_HELP_TEXT = """爱农 · 王者营地战绩
/爱农 绑定微信
微信扫码绑定你的王者营地账号。
/爱农 绑定QQ
QQ 扫码绑定你的王者营地账号。
/爱农 角色 [角色ID]
查看你账号下的角色列表或切换至指定角色。
/爱农 战绩
查询当前角色的近期战绩。
/爱农 锐评
让 bot 基于你的近期战绩进行锐评。
/爱农 昵称 <名字>
设置自己的昵称，不设则默认使用你的 QQ 昵称。
/爱农 PK <名字>
与另一个已绑定者就近期战绩发起 PK。
/爱农 开一局
让 bot 预测你开的下一局游戏会发生什么。
/爱农 解绑
解除绑定并立即删除个人数据。
/爱农 状态
查看自己的数据状态。
/爱农 帮助
就是这条。
直接用自然语言问也可以，例如「我王者近期战绩如何？」"""

_PK_USAGE = """要跟谁 PK？写对方的 PK 名字，例如 /爱农 PK 老王。

对方得先绑定，再发 /爱农 昵称 <名字> 设一个。
@ 别人不认——QQ 官方不给被 @ 的人的标识。"""

# PK 名字的长度上限。只是个称呼，太长在比分那行会挤爆。
_NICKNAME_LIMIT = 16

# 配置读不到时的兜底值。见 `__init__` 里 config 为什么可省。
_DEFAULT_SCAN_TIMEOUT = 180
_DEFAULT_SIDECAR_URL = "http://playwright:3000"


class _MissFallbackFilter(CustomFilter):
    """`/爱农 <不是子命令>` 时自己接住，别让消息流到模型手里。

    没有它的话这条消息会被 AstrBot 跳过指令、**原样进模型**——模型收到的是
    一句普通提问，于是自己编。

    只在真落空时 `set_result` + `stop_event`：前者把提示词放进结果链让适配器
    发出去，后者终止事件传播，免得消息继续走到模型。

    `filter` 的返回值语义是「这条消息我管不管」，**不是**「我有没有命中」——
    `CommandGroupFilter.filter` 里 `if not self.custom_filter_ok(...): return False`，
    返回 False 会把整个指令组毙掉。所以所有出口都 return True：不归我管就
    立刻放行（这一步不能省，见 `ainong.fallback.以组名开头`），命中就自己给结果。
    """

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        text = getattr(event, "message_str", "") or ""
        # 这条过滤器对**每一条消息**都会跑（CommandGroupFilter 先跑
        # custom_filter_ok 再检查组名），所以第一件事是判断关不关我事。
        if not starts_with_group(text, _GROUP):
            return True
        if is_bare_command(text, _GROUP):
            # 只发了「/爱农」：回帮助。交给框架会甩一串「参数不足」加各指令的
            # docstring，用户看到的是内部说明，不是能发什么。
            event.set_result(MessageEventResult().message(_HELP_TEXT))
            event.stop_event()
            return True
        if is_command_miss(text, _GROUP):
            event.set_result(MessageEventResult().message(miss_hint(leftover_arg(text, _GROUP))))
            event.stop_event()
        return True


class Main(Star):
    # 别写成 `self.爱农.add_custom_filter(...)`——`self.爱农` 是
    # `RegisteringCommandable`，没有那个方法，加载时会 AttributeError。
    @custom_filter(_MissFallbackFilter)
    @command_group(_GROUP, alias=_GROUP_ALIASES)
    def ainong_group(self):
        """王者营地战绩查询。指令都在这个组下，不占用通用名字。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        """`config` 必须可省。

        AstrBot 的 `star_manager` 只在 `if plugin_config and ...:` 分支里才传配置；
        仓库没有 `_conf_schema.json` 时那个分支不走，于是只传 context。声明成
        必需参数会 `TypeError: missing 1 required positional argument: 'config'`，
        插件整个加载不起来。
        """
        super().__init__(context)
        self.config = config
        self._store = CredentialStore(self._data_dir())
        # 两种授权的会话都放这儿：微信的纯 HTTP，QQ 的要浏览器。用基线类型标注，
        # 两者都实现出码/开始等待/关闭。
        self._scan_sessions: dict[str, ScanSession | QQScanSession] = {}
        # 留着原始事件，扫码完成后用它回复。QQ 官方 bot 的主动消息要群授权、
        # 每条还消耗额度（日志里是「主动消息失败, 无权限」），而带 msg_id 的
        # 被动回复不需要。两者用时不同，所以事件和会话标识都留着。
        self._events: dict[str, AstrMessageEvent] = {}
        self._origins: dict[str, str] = {}

    def _data_dir(self) -> Path:
        from astrbot.core.star.star_tools import StarTools

        directory = StarTools.get_data_dir(_PLUGIN_NAME)
        _migrate_legacy_credentials(directory)
        return directory

    def _scan_timeout(self) -> int:
        if self.config is None:
            return _DEFAULT_SCAN_TIMEOUT
        return int(
            self.config.get("browser_timeout_seconds", _DEFAULT_SCAN_TIMEOUT)
            or _DEFAULT_SCAN_TIMEOUT
        )

    async def terminate(self) -> None:
        for session in list(self._scan_sessions.values()):
            await session.close()
        self._scan_sessions.clear()
        self._events.clear()
        self._origins.clear()

    # ---------------------------------------------------------------- 绑定

    @ainong_group.command("帮助", alias={"help", "菜单"})
    async def help_cmd(self, event: AstrMessageEvent):
        """列出所有指令。"""
        yield event.plain_result(_HELP_TEXT)

    @ainong_group.command("绑定微信", alias={"绑定"})
    async def bind_wechat_cmd(self, event: AstrMessageEvent):
        """扫码绑定王者营地账号，走微信授权。"""
        async for outcome in self._bind(event, platform="微信"):
            yield outcome

    @ainong_group.command("绑定QQ", alias={"绑定qq"})
    async def bind_qq_cmd(self, event: AstrMessageEvent):
        """扫码绑定王者营地账号，走 QQ 授权。需要浏览器侧车。"""
        async for outcome in self._bind(event, platform="QQ"):
            yield outcome

    async def _bind(self, event: AstrMessageEvent, platform: str):
        """两种授权的公共流程。差异只在出码与等待，各自在下面分支。"""
        user_id = event.get_sender_id()
        if not user_id:
            yield event.plain_result("拿不到你的用户标识，无法绑定。")
            return

        existing = self._store.read(user_id)
        if existing:
            yield event.plain_result(
                f"已经绑定了营地账号 {existing['营地ID']}，换号先发 /爱农 解绑。"
            )
            return

        if user_id in self._scan_sessions:
            yield event.plain_result(f"{platform}扫码还没结束，看上面那张码。卡住就发 /爱农 解绑。")
            return

        # 两种回话方式要用的东西不一样：event 走被动回复（带 msg_id，不需要
        # 主动消息权限），会话标识走主动消息兜底。
        self._events[user_id] = event
        self._origins[user_id] = event.unified_msg_origin

        if platform == "QQ":
            session = QQScanSession(self._sidecar_url(), self._scan_timeout())
            try:
                image = await session.create_qr()
            except Exception as exc:
                await session.close()
                await self._cleanup_session(user_id, None)
                yield event.plain_result(f"QQ 扫码启动失败：{exc}")
                return

            self._scan_sessions[user_id] = session
            hint = "用手机 QQ 扫码，以最后一张为准。"
        else:
            session = ScanSession(self._scan_timeout())
            try:
                image = await session.create_qr()
            except Exception as exc:
                await session.close()
                await self._cleanup_session(user_id, None)
                yield event.plain_result(f"取二维码失败：{exc}")
                return

            self._scan_sessions[user_id] = session
            hint = "用微信扫码。"

        # `_完成` 是本函数的局部函数，不是方法——写 `self._完成` 会 AttributeError
        # （v0.1.8 线上原话）。它炸在扫码成功之后，用户看到的是「扫完了却报错」。
        async def _done(platform_credentials: dict[str, str] | str) -> None:
            await self._on_auth_code(user_id, platform_credentials)

        if platform == "QQ":

            async def _done_qq(code: str) -> None:
                # 换票必须 await：`换取平台凭据` 是协程函数，不 await 就把一个
                # 从未被 await 的协程对象当凭据传下去。
                await _done(await exchange_platform_credentials(code))

            session.start_waiting(
                _done_qq, self._on_qr_refresh(user_id), self._on_scan_failed(user_id, platform)
            )
        else:
            session.start_waiting(_done, self._on_scan_failed(user_id, platform))

        # 用链式接口而不是 event.chain_result([...])：后者要的是消息组件列表，
        # 塞裸字符串进去，发送前的日志环节会 AttributeError 崩掉整条流水线，
        # 用户那边只看到没反应。组件由这里的接口负责转换。
        yield event.plain_result(hint).base64_image(image)

    def _sidecar_url(self) -> str:
        """浏览器侧车的地址。QQ 扫码要靠它，微信那条不需要。"""
        if self.config is None:
            return _DEFAULT_SIDECAR_URL
        return str(self.config.get("playwright_url", "") or _DEFAULT_SIDECAR_URL)

    def _nickname(self, user_id: str) -> str:
        """发起绑定那个人的平台显示名。取不到就空着，不猜。"""
        event = self._events.get(user_id)
        if event is None:
            return ""
        try:
            return clean_nickname(event.get_sender_name() or "")
        except Exception:
            return ""

    def _on_qr_refresh(self, user_id: str) -> Callable[[str], Any]:
        """二维码换了就再推一张。QQ 的码两分钟就过期，用户手上那张会废掉。"""

        async def _notify(image: str) -> None:
            await self._notify_image(user_id, image, "上一张过期了，用这张。")

        return _notify

    def _on_scan_failed(self, user_id: str, platform: str = "") -> Callable[[BaseException], Any]:
        """后台等待出问题时清场并告知用户。

        原来这类异常只是让 task 静默崩掉：不清理 _扫码会话，用户再发绑定
        只会一直看到"扫码已经在进行中"，而他其实什么都没在扫。
        """

        async def _handle(exc: BaseException) -> None:
            if isinstance(exc, asyncio.CancelledError):
                raise exc
            logger.warning(f"[ainong] 扫码等待失败：{type(exc).__name__}: {exc}")
            # 先通知再清理：_通知 依赖 _事件 与 _会话标识，清理会把它们丢掉。
            await self._notify(user_id, f"{platform}扫码中断：{exc}")
            await self._cleanup_session(user_id, session=self._scan_sessions.pop(user_id, None))

        return _handle

    async def _on_auth_code(self, user_id: str, authorized: dict[str, str] | str) -> None:
        """扫码完成后登录营地并存凭据。

        `授权` 有两种形态：微信给的是授权码字符串，走 `微信授权码` 参数；
        QQ 那条已经换好了平台凭据，走 `平台凭据`。营地按这两条路径用不同的
        客户端版本号，不能混——传错会被服务端拒。
        """
        session = self._scan_sessions.pop(user_id, None)
        if session is None:
            return

        try:
            client = CampClient()
            try:
                if isinstance(authorized, str):
                    account = await client.login(wechat_code=authorized)
                else:
                    account = await client.login(platform_credentials=authorized)
            finally:
                await client.close()

            # 顺手记下平台显示名。PK 时要念出双方的名字，而对手的显示名只能
            # 在对方绑定时留下——事件在 PK 那一刻是拿不到的。
            nickname = self._nickname(user_id)
            self._store.write(user_id, {**account, "昵称": nickname})
            logger.info(f"[ainong] 用户绑定营地账号 {account['营地ID']}")
            # 顺便把 PK 名字报出来：平台给的是 QQ 昵称而不是群昵称，不提示的话
            # 没人知道该去改。
            await self._notify(
                user_id,
                f"绑定成功，营地账号 {account['营地ID']}。\n"
                f"PK 名字是「{nickname or '（没取到）'}」，要改发 /爱农 昵称。",
            )
        except Exception as exc:
            logger.warning(f"[ainong] 绑定失败：{type(exc).__name__}: {exc}")
            await self._notify(user_id, f"绑定失败：{exc}")
        finally:
            await self._cleanup_session(user_id, session)

    async def _cleanup_session(
        self, user_id: str, session: ScanSession | QQScanSession | None
    ) -> None:
        """关掉会话、丢掉事件与会话标识。

        三样都要丢。事件持有平台侧的上下文，留着既可能让通知发到上一轮的
        会话里去，也长期占着平台对象不放。
        """
        self._events.pop(user_id, None)
        self._origins.pop(user_id, None)
        if session is not None:
            await session.close()

    async def _notify(self, user_id: str, text: str) -> None:
        """扫码完成后告诉用户结果。

        两条路，按可靠性排：

        1. 用原始事件回复。带 msg_id 走的是被动回复，不需要主动消息权限。
           QQ 官方 bot 在群里的主动消息要群授权、每条还消耗额度，实测报
           「主动消息失败, 无权限」（40034105），所以这条路必须先试。
           代价是有时效——扫码久了 msg_id 就失效了。
        2. 用会话标识主动发。作为兜底，但在群里同样可能被拒。

        两条都不通时只记日志。用户可以发 /爱农 状态 自己查。
        """
        from astrbot.api.message_components import Plain
        from astrbot.core.message.message_event_result import MessageChain

        await self._send_message(user_id, MessageChain(chain=[Plain(text)]))

    async def _notify_image(self, user_id: str, image: str, text: str) -> None:
        """推一张新二维码。QQ 的码两分钟就过期，换码必须真的发出去。"""
        outcome = MessageEventResult().message(text).base64_image(image)
        await self._send_message(user_id, outcome)

    async def _send_message(self, user_id: str, message: Any) -> None:
        """按可靠性依次尝试被动回复与主动发送，见 `_通知` 的说明。"""
        event = self._events.get(user_id)
        if event is not None:
            try:
                await event.send(message)
                return
            except Exception as exc:
                logger.info(f"[ainong] 被动回复失败，试主动发送：{type(exc).__name__}: {exc}")

        origin = self._origins.get(user_id)
        if not origin:
            return
        try:
            await self.context.send_message(origin, message)
        except Exception as exc:
            logger.warning(f"[ainong] 主动通知用户失败：{type(exc).__name__}: {exc}")

    @ainong_group.command("解绑")
    async def unbind_cmd(self, event: AstrMessageEvent):
        """解除绑定并删除凭据。"""
        user_id = event.get_sender_id()
        await self._cleanup_session(user_id, self._scan_sessions.pop(user_id, None))

        record = self._store.delete(user_id)
        if not record:
            yield event.plain_result("还没绑定。")
            return
        yield event.plain_result(f"已解绑（营地账号 {record['营地ID']}）。")

    @ainong_group.command("状态", alias={"status"})
    async def state(self, event: AstrMessageEvent):
        """看当前绑定与扫码会话的情况。排查用。"""
        user_id = event.get_sender_id()
        record = self._store.read(user_id)

        line = [f"你的标识：{user_id or '（拿不到）'}"]
        if record:
            nickname = str(record.get("昵称") or "").strip()
            current_role = record.get("角色ID") or "未选，发 /爱农 角色 选"
            line.append(
                f"已绑定营地账号 {record['营地ID']}"
                + (f"（{nickname}）" if nickname else "")
                + f"，当前角色 {current_role}"
            )
        else:
            line.append("还没绑定，先发 /爱农 绑定微信 或 绑定QQ。")

        if user_id in self._scan_sessions:
            line.append("扫码进行中，卡住就发 /爱农 解绑。")

        yield event.plain_result("\n".join(line))

    @ainong_group.command("昵称")
    async def nickname(self, event: AstrMessageEvent, name: GreedyStr):
        """设置 PK 用的名字。

        绑定时会自动记下平台给的显示名，但那个值不可靠：QQ 官方接口回的是 QQ
        昵称而不是群昵称，实测有人是「……」。所以留一个自己设的出口。
        """
        user_id = event.get_sender_id()
        record = self._store.read(user_id)
        if not record:
            yield event.plain_result("还没绑定，先发 /爱农 绑定微信 或 绑定QQ。")
            return

        new_name = clean_nickname(name)
        if not new_name:
            yield event.plain_result(
                f"当前 PK 名字：「{clean_nickname(record.get('昵称') or '') or '（没设）'}」。"
            )
            return
        if len(new_name) > _NICKNAME_LIMIT:
            yield event.plain_result(f"名字太长了，最多 {_NICKNAME_LIMIT} 个字。")
            return

        record["昵称"] = new_name
        self._store.write(user_id, record)
        yield event.plain_result(f"PK 名字改成「{new_name}」。")

    # ---------------------------------------------------------------- 查询

    @ainong_group.command("角色")
    async def roles(self, event: AstrMessageEvent, role_id: GreedyStr):
        """列出该营地账号下的游戏角色。不带参数时只列出，带角色ID则切换到它。"""
        user_id = event.get_sender_id()
        record = self._store.read(user_id)
        if not record:
            yield event.plain_result("还没绑定，先发 /爱农 绑定微信 或 绑定QQ。")
            return

        arg = str(role_id).strip()

        async with CampClient() as client:
            client.bind_account(**{k: record[k] for k in ("营地ID", "令牌", "对称密钥")})
            try:
                items = await client.list_roles()
            except Exception as exc:
                yield event.plain_result(f"读角色列表失败：{exc}")
                return

        if not items:
            yield event.plain_result("这个账号下没有游戏角色。")
            return

        if not arg:
            current = self._store.current_role(user_id)
            line = [
                f"{'（当前）' if roles['角色ID'] == current else ''}{roles['名称']}"
                f"｜{roles['区服描述']}｜{roles['角色ID']}"
                for roles in items
            ]
            yield event.plain_result(
                "游戏角色：\n" + "\n".join(line) + "\n发 /爱农 角色 <角色ID> 切换。"
            )
            return

        matched = next((roles for roles in items if roles["角色ID"] == arg), None)
        if matched is None:
            available = "、".join(roles["角色ID"] for roles in items)
            yield event.plain_result(f"没有这个角色。可选：{available}")
            return

        self._store.select_role(user_id, matched["角色ID"])
        yield event.plain_result(f"已切到{matched['名称']}（{matched['区服描述']}）。")

    @ainong_group.command("战绩")
    async def matches_cmd(self, event: AstrMessageEvent):
        """当前角色的近期战绩摘要。"""
        text, _ = await self._fetch_battles(event.get_sender_id())
        yield event.plain_result(text)

    @llm_tool(name="get_king_of_glory_profile")
    async def profile_tool(self, event: AstrMessageEvent) -> str:
        """读取提问者自己绑定的王者荣耀账号战绩，并给出结构化摘要。

        Returns:
            段位、常用英雄与位置、近期胜率与评分等统计结果。玩家关闭了
            战绩展示时返回说明文字。
        """
        text, _ = await self._fetch_battles(event.get_sender_id())
        return text

    @ainong_group.command("锐评")
    async def review_cmd(self, event: AstrMessageEvent):
        """让模型基于近期战绩给一段评价。"""
        data, stats = await self._fetch_battles(event.get_sender_id())
        if stats is None:
            yield event.plain_result(data)
            return

        try:
            provider_id = await self.context.get_current_chat_provider_id(event.unified_msg_origin)
        except Exception as exc:
            yield event.plain_result(f"取不到当前对话用的模型：{exc}")
            return

        try:
            outcome = await self.context.tool_loop_agent(
                event=event,
                chat_provider_id=provider_id,
                prompt=review_prompt(data),
                max_steps=8,
            )
        except Exception as exc:
            logger.warning(f"[ainong] 锐评调用模型失败：{type(exc).__name__}: {exc}")
            yield event.plain_result(f"调用模型失败：{exc}")
            return

        yield event.plain_result(outcome.completion_text or "模型没有返回内容。")

    @ainong_group.command("开一局", alias={"开一局排位"})
    async def play_match_cmd(self, event: AstrMessageEvent):
        """按他近期的数据推演一局排位。

        胜负由 `抽对局结果` 按真实胜率抽好再交给模型——让模型自己定的话，
        它每次都会写「超神带飞」，一个 45% 胜率的号不该这样。
        """
        user_id = event.get_sender_id()
        record = self._store.read(user_id)
        if record is None:
            yield event.plain_result("还没绑定，先发 /爱农 绑定微信 或 绑定QQ。")
            return

        data, stats = await self._fetch_battles_with_stats(record, label=user_id)
        if stats is None:
            yield event.plain_result(data)
            return

        try:
            provider_id = await self.context.get_current_chat_provider_id(event.unified_msg_origin)
        except Exception as exc:
            yield event.plain_result(f"取不到当前对话用的模型：{exc}")
            return

        try:
            outcome = await self.context.tool_loop_agent(
                event=event,
                chat_provider_id=provider_id,
                prompt=match_prompt(data, draw_outcome(stats)),
                max_steps=8,
            )
        except Exception as exc:
            logger.warning(f"[ainong] 开一局调用模型失败：{type(exc).__name__}: {exc}")
            yield event.plain_result(f"调用模型失败：{exc}")
            return

        yield event.plain_result(outcome.completion_text or "模型没有返回内容。")

    @ainong_group.command("PK", alias={"pk", "对战"})
    async def PK(self, event: AstrMessageEvent, target: GreedyStr):
        """和另一个人比近期战绩。

        对手的定位顺序：先看消息里的 @ 或标识，再按群昵称找人。**QQ 官方平台
        拿不到被 @ 的人的标识**——适配器只把「@机器人」转成组件，@别人在事件里
        连痕迹都没有（实测组件是 `['qq_official', None]`、正文是 `'爱农 PK'`），
        所以昵称才是这个平台上的主路径。

        查对手战绩走「记录」而不是「用户标识」：凭据里本来就够用，老的绑定
        记录也没存过标识。
        """
        me = event.get_sender_id()
        my_record = self._store.read(me)
        if my_record is None:
            yield event.plain_result("还没绑定，先发 /爱农 绑定微信 或 绑定QQ。")
            return

        arg = str(target or "").strip()
        opponent = find_opponent(
            event.get_messages(),
            f"{arg} {getattr(event, 'message_str', '') or ''}",
            me=me,
            bot_id=self._bot_id(event),
        )
        opponent_record = self._store.read(opponent) if opponent else None

        # 捡到的标识没绑定过，多半用户其实写的是昵称。按名字再找一遍。
        if opponent_record is None and arg:
            matched = self._store.find_by_nickname(arg)
            if len(matched) > 1:
                candidate = "\n".join(
                    f"· {record.get('昵称') or '（没设名字）'}" for record in matched
                )
                yield event.plain_result(
                    f"有 {len(matched)} 个人叫「{arg}」，写完整一点：\n{candidate}"
                )
                return
            if matched:
                opponent_record = matched[0]
                opponent = str(matched[0].get("用户") or "") or opponent

        my_record = self._store.read(me)
        if opponent_record is not None and self._same_account(my_record, opponent_record):
            yield event.plain_result("跟你是同一个营地账号，比不了。")
            return

        if opponent_record is None:
            # 各平台 @ 人的形态差别极大，QQ 官方平台干脆什么都不给，所以把实际
            # 拿到的东西记下来——否则只能靠猜。
            logger.info(
                "[ainong] PK 找不到对手：参数=%r 组件=%r 正文=%r 自己=%r",
                arg,
                [getattr(component, "qq", None) for component in event.get_messages() or []],
                str(getattr(event, "message_str", "") or ""),
                me,
            )
            yield event.plain_result(_PK_USAGE)
            return

        my_data, my_stats = await self._fetch_battles_with_stats(my_record, label=me)
        if my_stats is None:
            yield event.plain_result(my_data)
            return
        opponent_data, opponent_stats = await self._fetch_battles_with_stats(opponent_record)
        if opponent_stats is None:
            yield event.plain_result("读不到对方的战绩。")
            return

        try:
            provider_id = await self.context.get_current_chat_provider_id(event.unified_msg_origin)
        except Exception as exc:
            yield event.plain_result(f"取不到当前对话用的模型：{exc}")
            return

        # 念名字优先用各人自己设的 PK 名字——那是群里点人时用的称呼，而平台给的
        # 显示名在 QQ 官方上是 QQ 昵称而不是群昵称，常常点不到人。
        my_name = self._display_name(
            str(my_record.get("昵称") or ""), self._display_name(event.get_sender_name(), "你")
        )
        opponent_name = self._display_name(str(opponent_record.get("昵称") or ""), "对手")

        # 逐项对比在这里**算死**再交给模型解说。让模型自己比，它最省事的答案
        # 就是「各有千秋」——线上实测真出过 83 对 87 这种看不出输赢的分。
        points = contrast_points(my_name, my_stats, opponent_name, opponent_stats)
        hint = pk_prompt(
            my_name,
            opponent_name,
            contrast_text(points, my_name, opponent_name),
            advantage_count(points, my_name, opponent_name),
            my_data,
            opponent_data,
        )

        try:
            outcome = await self.context.tool_loop_agent(
                event=event,
                chat_provider_id=provider_id,
                prompt=hint,
                max_steps=8,
            )
        except Exception as exc:
            logger.warning(f"[ainong] PK 调用模型失败：{type(exc).__name__}: {exc}")
            yield event.plain_result(
                f"调用模型失败：{exc}\n\n两人的数据：\n\n{my_data}\n\n{opponent_data}"
            )
            return

        yield event.plain_result(outcome.completion_text or "模型没有返回内容。")

    @staticmethod
    def _display_name(candidate: str, fallback: str) -> str:
        # 老记录可能是净化之前存的，念之前再洗一次。
        return clean_nickname(candidate) or fallback

    @staticmethod
    def _bot_id(event: AstrMessageEvent) -> str:
        """机器人自己的标识。群里 @机器人 会产生 At 组件，得把它排掉。"""
        try:
            return str(event.get_self_id() or "")
        except Exception:
            return ""

    async def _fetch_battles(self, user_id: str) -> tuple[str, dict[str, Any] | None]:
        """读一个用户的战绩，返回 (给用户看的文本, 统计字典)。"""
        record = self._store.read(user_id)
        if not record:
            return "还没绑定，先发 /爱农 绑定微信 或 绑定QQ。", None
        return await self._fetch_battles_with_stats(record, label=user_id)

    async def _fetch_battles_with_stats(
        self, record: dict[str, Any], *, label: str = ""
    ) -> tuple[str, dict[str, Any] | None]:
        """返回 (给模型读的文本, 统计字典)。

        统计字典为 `None` 表示没有可用数据：读失败，或者这个角色没有可查的
        近期战绩。**调用方靠这个 `None` 判断能不能继续，不能靠文本长什么样**：
        「这个角色还没有可查的近期战绩。」与「读取战绩失败：…」都是给人看的
        整句话，当成数据喂给模型，锐评提示会要求它写够 3 个具体数字，
        模型只能编。

        PK 要的是**统计字典**：两个人的逐项对比得由代码算（`stats.对比要点`），
        不能把两份文本丢给模型让它自己比——那样它会端水。
        """
        async with CampClient() as client:
            client.bind_account(**{k: record[k] for k in ("营地ID", "令牌", "对称密钥")})
            try:
                text, stats = await fetch_battle_data(client, record.get("角色ID") or "")
            except Exception as exc:
                who = label or record.get("营地ID")
                logger.warning(f"[ainong] 读战绩失败（{who}）：{type(exc).__name__}: {exc}")
                return f"读取战绩失败：{exc}", None

        if not stats.get("总场次"):
            return text, None
        return text, stats

    @staticmethod
    def _same_account(a_side: dict[str, Any] | None, b_side: dict[str, Any] | None) -> bool:
        """两份绑定指向同一个营地账号。自己没绑定时不算。"""
        if not a_side or not b_side:
            return False
        return str(a_side.get("营地ID")) == str(b_side.get("营地ID"))
