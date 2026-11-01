"""从营地登录响应的 `encodeRes` 中取对称密钥。

`encodeRes` 有两种实际出现的形态，这里按内容分派：

- 明文形态：base64 编码的 JSON，解出来直接就是含`userKey` 的对象
- 密文形态：base64 编码的 RSA 运算结果。服务端持有私钥，对填充后的明文做
  一次幂运算；客户端方向相反，用营地内置公钥做逆运算取出明文

注意密文形态不能用 `cryptography` 的 `recover_data_from_signature`：
那个接口要求输入是对某个哈希的签名，还原出的是摘要结构。而营地做的是
raw private-key op（PKCS#1 v1.5 type 1 填充），传进去会抛 `InvalidSignature`。
"""

from __future__ import annotations

import base64
import binascii
import json

from ..crypto.pkcs1 import strip_pkcs1_padding
from .rsa import load_public_key

__all__ = ["extract_symmetric_key"]

_FIELD = "userKey"


def extract_symmetric_key(encodeRes: str) -> str:
    """从 `encodeRes` 取出对称密钥。"""
    if not encodeRes:
        raise ValueError("encodeRes 为空")

    try:
        raw = base64.b64decode(encodeRes, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"encodeRes 不是合法的 base64：{exc}") from exc

    plaintext = _decode_by_shape(raw)
    return _key_from_json(plaintext)


def _decode_by_shape(raw: bytes) -> bytes:
    """明文形态直接解，密文形态做一次 RSA 逆运算。"""
    candidate = raw.lstrip()
    if candidate[:1] == b"{":
        return raw

    public_key = load_public_key()
    expected_len = public_key.key_size // 8
    if len(raw) != expected_len:
        raise ValueError(f"既不是明文 JSON，长度 {len(raw)} 也不是 RSA 块长度 {expected_len}")

    numbers = public_key.public_numbers()
    plain_block = pow(int.from_bytes(raw, "big"), numbers.e, numbers.n).to_bytes(
        expected_len, "big"
    )
    return strip_pkcs1_padding(plain_block)


def _key_from_json(plaintext: bytes) -> str:
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"还原出的内容不是 JSON：{exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"还原出的内容不是对象：{type(payload).__name__}")

    key = payload.get(_FIELD)
    if not key:
        raise ValueError(f"还原出的 JSON 缺少 {_FIELD} 字段")

    return str(key)
