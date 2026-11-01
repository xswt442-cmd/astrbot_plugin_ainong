"""XXTEA 实现的测试。

营地接口的请求参数用 XXTEA 加密，明文末尾追加 4 字节原始长度，
密钥不足 16 字节右侧补零、超过则截断到 16。

`test/fixtures/xxtea_vectors.json` 里的密文由参考实现
（`qsc20001102/astrbot_plugin_gok` 的 `core/xxtea.py`，已与 Node 端逐字节交叉校验）
经 `test/gen_xxtea_vectors.py` 生成。本文件读它断言密文逐字节一致，
所以实现改了而算法写错时，测试会失败。
"""

import json
from pathlib import Path

import pytest

from ainong.crypto.xxtea import decrypt, encrypt, normalize_key

vector_file = Path(__file__).parent / "fixtures" / "xxtea_vectors.json"
vector = json.loads(vector_file.read_text(encoding="utf-8"))
vector_by_name = {v["名称"]: v for v in vector}


class TestNormalizeKey:
    def test_short_key_padded_to_16(self):
        assert normalize_key(b"short") == b"short" + b"\x00" * 11

    def test_exactly_16_bytes_unchanged(self):
        assert normalize_key(b"0123456789abcdef") == b"0123456789abcdef"

    def test_long_key_truncated_to_16(self):
        assert normalize_key(b"0123456789abcdefEXTRA") == b"0123456789abcdef"


class TestAgainstReferenceVectors:
    """逐字节对照参考实现。这是本文件最主要的一组断言。"""

    @pytest.mark.parametrize("name", [v["名称"] for v in vector])
    def test_matches_reference_ciphertext(self, name):
        v = vector_by_name[name]
        assert encrypt(bytes.fromhex(v["明文"]), bytes.fromhex(v["密钥"])).hex() == v["密文"]

    @pytest.mark.parametrize("name", [v["名称"] for v in vector])
    def test_reference_ciphertext_decrypts(self, name):
        v = vector_by_name[name]
        assert decrypt(bytes.fromhex(v["密文"]), bytes.fromhex(v["密钥"])).hex() == v["明文"]


class TestRoundTrip:
    @pytest.mark.parametrize(
        "plaintext", [b"", b"A", b"0123456789abcdef", b"x" * 1000, b"ab\x00cd\x00\x00\x00"]
    )
    def test_encrypt_decrypt_roundtrip(self, plaintext):
        assert decrypt(encrypt(plaintext, b"k"), b"k") == plaintext

    def test_different_keys_give_different_ciphertext(self):
        assert encrypt(b"same data", b"key1") != encrypt(b"same data", b"key2")

    def test_ciphertext_differs_from_plaintext(self):
        assert encrypt(b"a" * 16, b"k") != b"a" * 16


class TestRejectsCorruptInput:
    def test_ciphertext_length_not_multiple_of_4_fails(self):
        with pytest.raises(ValueError):
            decrypt(b"\x01\x02\x03", b"key")

    def test_length_field_out_of_range_fails(self):
        # 构造一个尾部长度字段远大于数据区的密文
        with pytest.raises(ValueError):
            decrypt(b"\x00" * 16, b"key")
