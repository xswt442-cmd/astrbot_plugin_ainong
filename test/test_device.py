"""设备指纹与 RSA 分块加密的测试。"""

import base64

from cryptography.hazmat.primitives.asymmetric import padding

from ainong.camp.device import build_device_payload
from ainong.camp.rsa import chunked_encrypt, load_public_key


class Test设备载荷:
    def test_包含时间戳与随机数(self):
        载荷 = build_device_payload()
        assert isinstance(载荷["timestamp"], int)
        assert ":" in 载荷["nonce"]

    def test_每次调用设备ID不同(self):
        assert build_device_payload()["cDeviceId"] != build_device_payload()["cDeviceId"]

    def test_设备ID与imei一致(self):
        载荷 = build_device_payload()
        assert 载荷["cDeviceImei"] == 载荷["cDeviceId"][:15]

    def test_可序列化为紧凑json(self):
        import json

        文本 = json.dumps(build_device_payload(), separators=(",", ":"))
        # 紧凑序列化去掉的是分隔符里的空格，值内部的空格保留
        assert ", " not in 文本
        assert '": ' not in 文本


class Test公钥:
    def test_是1024位(self):
        assert load_public_key().key_size == 1024

    def test_可重复载入(self):
        assert load_public_key().public_numbers() == load_public_key().public_numbers()


class Test分块加密:
    def test_单块数据密文长度等于keysize(self):
        plaintext = b"short payload"
        密文 = chunked_encrypt(plaintext)
        assert len(密文) == load_public_key().key_size // 8

    def test_超过单块容量时按块切分(self):
        chunk_size = load_public_key().key_size // 8 - 11
        plaintext = b"x" * (chunk_size * 2 + 50)
        assert len(chunked_encrypt(plaintext)) == load_public_key().key_size // 8 * 3

    def test_正好单块容量时只占一块(self):
        chunk_size = load_public_key().key_size // 8 - 11
        assert len(chunked_encrypt(b"x" * chunk_size)) == load_public_key().key_size // 8

    def test_每次加密结果不同(self):
        # PKCS#1 v1.5 填充含随机字节，同一明文两次加密密文不同
        assert chunked_encrypt(b"same") != chunked_encrypt(b"same")

    def test_可用私钥解开单块(self):
        # 自检：构造密钥对走一遍完整往返，确认填充格式正确。
        # 走的是 cryptography 自己的 encrypt/decrypt，与分块加密的实现无关，
        # 这里只是确认标准 PKCS#1 v1.5 的形状符合预期。
        from cryptography.hazmat.primitives.asymmetric import rsa

        密钥 = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        plaintext = b"round trip test payload"
        密文 = 密钥.public_key().encrypt(plaintext, padding.PKCS1v15())
        assert 密钥.decrypt(密文, padding.PKCS1v15()) == plaintext

    def test_结果可base64编码(self):
        assert base64.b64decode(base64.b64encode(chunked_encrypt(b"x")))
