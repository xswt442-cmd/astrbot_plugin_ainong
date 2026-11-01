"""分块 RSA 加密。

营地客户端把设备指纹用内置公钥加密后放进登录表单。明文超过单块容量时
按块切开逐块加密再顺序拼接，接收端按同样的顺序还原。
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding

__all__ = ["chunked_encrypt", "load_public_key", "chunked_encrypt_b64"]

_PUBLIC_KEY_B64 = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC0h62mV/zjJtFsNdfFNlxksfUOpjDI2KCcBrPiA8T7"
    "szABT4InLDTrdXAW84QyGNiazB0i7pgPCNGSAYbiJrCRutZ5jQsVS0Wg/RnXfwVQDJcAHJDjP5IXyroe"
    "LX7NUxDai8nPcpfRsvq6sneobyPexZSH0TlVSnecsJZTj5wu/wIDAQAB"
)


def load_public_key():
    """载入营地客户端内置的 RSA 公钥（1024 位）。"""
    lines = [_PUBLIC_KEY_B64[i : i + 64] for i in range(0, len(_PUBLIC_KEY_B64), 64)]
    pem = "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----"
    return serialization.load_pem_public_key(pem.encode("ascii"))


def chunked_encrypt(data: bytes) -> bytes:
    """按单块容量切分后逐块加密，结果顺序拼接。"""
    public_key = load_public_key()
    chunk_size = public_key.key_size // 8 - 11
    out = bytearray()
    for start in range(0, len(data), chunk_size):
        out.extend(public_key.encrypt(data[start : start + chunk_size], padding.PKCS1v15()))
    return bytes(out)


def chunked_encrypt_b64(data: bytes) -> str:
    """加密并直接给出 base64，便于放进表单字段。"""
    return base64.b64encode(chunked_encrypt(data)).decode("ascii")
