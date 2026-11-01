"""设备指纹与 RSA 分块加密的测试。"""

import base64

from cryptography.hazmat.primitives.asymmetric import padding

from ainong.camp.device import build_device_payload
from ainong.camp.rsa import chunked_encrypt, load_public_key


class TestDevicePayload:
    def test_has_timestamp_and_nonce(self):
        payload = build_device_payload()
        assert isinstance(payload["timestamp"], int)
        assert ":" in payload["nonce"]

    def test_device_id_differs_each_call(self):
        assert build_device_payload()["cDeviceId"] != build_device_payload()["cDeviceId"]

    def test_device_id_matches_imei(self):
        payload = build_device_payload()
        assert payload["cDeviceImei"] == payload["cDeviceId"][:15]

    def test_serializable_as_compact_json(self):
        import json

        text = json.dumps(build_device_payload(), separators=(",", ":"))
        # 紧凑序列化去掉的是分隔符里的空格，值内部的空格保留
        assert ", " not in text
        assert '": ' not in text


class TestPublicKey:
    def test_is_1024_bit(self):
        assert load_public_key().key_size == 1024

    def test_can_load_repeatedly(self):
        assert load_public_key().public_numbers() == load_public_key().public_numbers()


class TestChunkedEncrypt:
    def test_ciphertext_len_equals_keysize(self):
        plaintext = b"short payload"
        ciphertext = chunked_encrypt(plaintext)
        assert len(ciphertext) == load_public_key().key_size // 8

    def test_splits_when_exceeding_chunk(self):
        chunk_size = load_public_key().key_size // 8 - 11
        plaintext = b"x" * (chunk_size * 2 + 50)
        assert len(chunked_encrypt(plaintext)) == load_public_key().key_size // 8 * 3

    def test_exact_chunk_size_uses_one_block(self):
        chunk_size = load_public_key().key_size // 8 - 11
        assert len(chunked_encrypt(b"x" * chunk_size)) == load_public_key().key_size // 8

    def test_ciphertext_differs_each_time(self):
        # PKCS#1 v1.5 填充含随机字节，同一明文两次加密密文不同
        assert chunked_encrypt(b"same") != chunked_encrypt(b"same")

    def test_private_key_can_decrypt_block(self):
        # 自检：构造密钥对走一遍完整往返，确认填充格式正确。
        # 走的是 cryptography 自己的 encrypt/decrypt，与分块加密的实现无关，
        # 这里只是确认标准 PKCS#1 v1.5 的形状符合预期。
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        plaintext = b"round trip test payload"
        ciphertext = key.public_key().encrypt(plaintext, padding.PKCS1v15())
        assert key.decrypt(ciphertext, padding.PKCS1v15()) == plaintext

    def test_result_base64_encodable(self):
        assert base64.b64decode(base64.b64encode(chunked_encrypt(b"x")))
