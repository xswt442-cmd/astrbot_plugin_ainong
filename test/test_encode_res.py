"""`encodeRes` 两种形态的解码测试。

营地登录响应里的 `encodeRes` 有两种实际出现的形态：

1. 明文形态：base64 编码的 JSON 字符串，直接解出来就是含 `userKey` 的对象
2. 密文形态：base64 编码的 RSA 运算结果，用营地公钥做逆运算才拿得到明文

测试不假设哪一种"应该"存在：两种都要能解，别的形态要明确报错。
"""

import base64
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from ainong.camp.encode_res import extract_symmetric_key


def _plain_shape(user_key: str = "the-user-key") -> str:
    return base64.b64encode(json.dumps({"userKey": user_key}).encode("utf-8")).decode("ascii")


# 固定密钥，不用随机生成。
#
# 随机生成时这段构造偶尔会造出无效数据：填充块当成整数后可能不小于模数 n，
# 而 pow(m, d, n) 内部先取模，逆运算拿回来的是 m mod n——高位被截掉，剥块
# 从错的位置开始，报「还原出的内容不是 JSON」。概率约千分之一，本地跑十几次
# 碰不到，CI 上稳定复现。固定密钥让测试可重复。
_test_private_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)


def _cipher_shape(user_key: str = "the-user-key", key=None) -> tuple[str, rsa.RSAPrivateKey]:
    """造一份与营地同构的密文。

    营地服务端持有私钥，对填充后的明文做一次幂运算（用私钥指数 d）；
    客户端拿公钥指数 e 做逆运算还原。
    """
    private_key = key or _test_private_key
    plaintext = json.dumps({"userKey": user_key}).encode("utf-8")
    private_key_nums = private_key.private_numbers()
    block_len = private_key.key_size // 8
    padding = b"\xff" * (block_len - len(plaintext) - 3)
    block = b"\x00\x01" + padding + b"\x00" + plaintext

    numbers = int.from_bytes(block, "big")
    if numbers >= private_key_nums.public_numbers.n:
        raise ValueError("填充块不小于模数，构造出的密文无法还原")
    ciphertext = pow(numbers, private_key_nums.d, private_key_nums.public_numbers.n)
    return base64.b64encode(ciphertext.to_bytes(block_len, "big")).decode("ascii"), private_key


class TestPlainShape:
    def test_extracts_user_key(self):
        assert extract_symmetric_key(_plain_shape("abc123")) == "abc123"

    def test_extra_fields_ignored(self):
        raw = json.dumps({"userKey": "k", "其他": 1, "ts": 123})
        encoded = base64.b64encode(raw.encode()).decode()
        assert extract_symmetric_key(encoded) == "k"


class TestCipherShape:
    def test_extracts_user_key(self, monkeypatch):
        ciphertext, private_key = _cipher_shape("from-rsa")
        monkeypatch.setattr(
            "ainong.camp.encode_res.load_public_key", lambda: private_key.public_key()
        )
        assert extract_symmetric_key(ciphertext) == "from-rsa"

    def test_cipher_shape_length_correct(self):
        ciphertext, _ = _cipher_shape()
        assert len(ciphertext) == 172


class TestRejectsInvalidInput:
    def test_empty_string_raises(self):
        with pytest.raises(ValueError):
            extract_symmetric_key("")

    def test_missing_user_key_raises(self):
        no_key = base64.b64encode(json.dumps({"别的": 1}).encode()).decode()
        with pytest.raises(ValueError):
            extract_symmetric_key(no_key)

    def test_non_base64_raises(self):
        with pytest.raises(ValueError):
            extract_symmetric_key("这不是 base64 !!!")

    def test_wrong_length_base64_raises(self):
        with pytest.raises(ValueError):
            extract_symmetric_key(base64.b64encode(b"\x00\x01\x02").decode())
