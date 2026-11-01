"""PKCS#1 v1.5 块解析的测试。

营地登录响应里的 `encodeRes` 是服务端用私钥做的一次 PKCS#1 v1.5 运算结果，
客户端要用内置公钥还原明文 JSON。还原出来是标准块结构：

    0x00 || 0x01 || 0xFF 重复若干 || 0x00 || 明文

测试用自生成的密钥对做真实 RSA 运算，构造出与营地同构的块。
"""

import json

import pytest

from ainong.crypto.pkcs1 import (
    build_encoded_block,
    parse_encoded_block,
    strip_pkcs1_padding,
)


class TestParseEncodedBlock:
    def test_standard_block_decodes(self):
        plaintext = b'{"userKey":"abc123"}'
        assert parse_encoded_block(build_encoded_block(plaintext)) == plaintext

    def test_plaintext_with_zero_bytes_kept(self):
        plaintext = b'{"a":"\x00\x00","userKey":"k"}'
        assert parse_encoded_block(build_encoded_block(plaintext)) == plaintext

    def test_empty_plaintext(self):
        assert parse_encoded_block(build_encoded_block(b"")) == b""

    def test_plaintext_filling_block_ok(self):
        # 1024 位密钥的块是 128 字节，2 字节头 + 至少 8 填充 + 1 分隔 = 11 字节开销
        plaintext = b"y" * (128 - 11)
        assert parse_encoded_block(build_encoded_block(plaintext)) == plaintext

    def test_nonzero_header_raises(self):
        with pytest.raises(ValueError):
            parse_encoded_block(b"\x01\x02\x03")

    def test_short_block_raises(self):
        with pytest.raises(ValueError):
            parse_encoded_block(b"\x00\x01\xff")

    def test_non_ff_padding_raises(self):
        bad_block = b"\x00\x01" + b"\xff" * 3 + b"\x01\x02" + b"\x00" + b"data"
        with pytest.raises(ValueError):
            parse_encoded_block(bad_block)

    def test_missing_separator_raises(self):
        # 全是 0xFF 没有 0x00 收尾
        block = b"\x00\x01" + b"\xff" * 10
        with pytest.raises(ValueError):
            parse_encoded_block(block)


class TestStripPkcs1Padding:
    def test_strips_padding_and_separator(self):
        assert strip_pkcs1_padding(build_encoded_block(b"payload")) == b"payload"

    def test_padding_under_8_raises(self):
        # PKCS#1 v1.5 规范要求 0xFF 填充至少 8 字节
        block = b"\x00\x01" + b"\xff" * 3 + b"\x00payload"
        with pytest.raises(ValueError):
            strip_pkcs1_padding(block)

    def test_exactly_8_padding_ok(self):
        block = b"\x00\x01" + b"\xff" * 8 + b"\x00payload"
        assert strip_pkcs1_padding(block) == b"payload"

    def test_too_short_input_raises(self):
        with pytest.raises(ValueError):
            strip_pkcs1_padding(b"\x00\x01")


class TestDecodeUserKey:
    def test_extract_user_key_from_json(self):
        from ainong.crypto.encode_res import extract_user_key

        block = build_encoded_block(json.dumps({"userKey": "the-key"}).encode())
        assert extract_user_key(block) == "the-key"

    def test_missing_user_key_raises(self):
        from ainong.crypto.encode_res import extract_user_key

        block = build_encoded_block(json.dumps({"other": "x"}).encode())
        with pytest.raises(ValueError):
            extract_user_key(block)

    def test_non_object_json_raises(self):
        from ainong.crypto.encode_res import extract_user_key

        block = build_encoded_block(b"[1,2,3]")
        with pytest.raises(ValueError):
            extract_user_key(block)

    def test_invalid_json_raises(self):
        from ainong.crypto.encode_res import extract_user_key

        block = build_encoded_block(b"not json")
        with pytest.raises(ValueError):
            extract_user_key(block)
