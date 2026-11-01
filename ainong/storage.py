"""凭据与绑定的本地存储。

一个 Bot 用户绑一个营地账号，账号下有多个游戏角色，用户可以切换当前
用哪个。凭据属于营地账号，所以按 Bot 用户分文件存——Bot 用户之间互不
可见。

文件内容不进日志、不进异常消息。解绑时删文件，不保留。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

# 昵称会拼进 PK 提示词。带换行就等于在提示词里凭空多出一行指令；零宽字符
# 还能让两个名字看起来一模一样。存之前就洗掉，读出来用之前再洗一次。
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202f\u2060\ufeff]")


def clean_nickname(name: str) -> str:
    """去掉控制字符与零宽字符，再压掉首尾空白。"""
    return _CONTROL_CHARS.sub("", str(name or "")).strip()


__all__ = ["CredentialStore", "clean_nickname"]

_REQUIRED_FIELDS = ("营地ID", "令牌", "对称密钥")
_FILE_SUFFIX = ".json"


class CredentialStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    def path_for(self, user_id: str) -> Path:
        """用户标识不直接当文件名——QQ 号可能带@和斜杠。取摘要即可。"""
        digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]
        return self.data_dir / f"{digest}{_FILE_SUFFIX}"

    def read(self, user_id: str) -> dict[str, Any] | None:
        path = self.path_for(user_id)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        if not isinstance(payload, dict):
            return None
        if not all(payload.get(field) for field in _REQUIRED_FIELDS):
            return None
        return payload

    def write(self, user_id: str, account: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(user_id)
        # 顺手把用户标识与昵称一起存下来。文件名是标识的哈希，反推不回去，
        # 而 PK 要按昵称找人、再拿标识去查战绩，两样都得在文件里。
        payload = {**account, "用户": user_id}
        if "昵称" in payload:
            payload["昵称"] = clean_nickname(payload["昵称"])
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        if os.name == "posix":
            path.chmod(0o600)

    def iter_all(self) -> list[dict[str, Any]]:
        """所有已绑定的记录。损坏或字段不全的文件直接跳过。"""
        try:
            files = sorted(self.data_dir.glob(f"*{_FILE_SUFFIX}"))
        except OSError:
            return []

        records = []
        for path in files:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and all(payload.get(field) for field in _REQUIRED_FIELDS):
                records.append(payload)
        return records

    def find_by_nickname(self, nickname: str) -> list[dict[str, Any]]:
        """按平台显示名找人。完全命中优先，其次是不区分大小写的子串。

        走这条路是因为 QQ 官方平台拿不到被 @ 的人的标识：适配器只把「@机器人」
        转成组件，@别人在事件里连痕迹都没有（实测组件与正文都为空）。所以群里
        PK 只能靠名字点人。
        """
        target = (nickname or "").strip().lower()
        if not target:
            return []
        records = self.iter_all()
        exact = [
            record for record in records if str(record.get("昵称", "")).strip().lower() == target
        ]
        if exact:
            return exact
        return [
            record for record in records if target in str(record.get("昵称", "")).strip().lower()
        ]

    def delete(self, user_id: str) -> dict[str, Any] | None:
        record = self.read(user_id)
        if record is None:
            return None
        try:
            self.path_for(user_id).unlink()
        except OSError:
            return None
        return record

    def current_role(self, user_id: str) -> str:
        record = self.read(user_id)
        return str(record.get("角色ID", "")) if record else ""

    def select_role(self, user_id: str, role_id: str) -> bool:
        record = self.read(user_id)
        if record is None:
            return False
        record["角色ID"] = role_id
        self.write(user_id, record)
        return True
