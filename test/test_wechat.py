"""微信扫码出码与轮询的测试。

微信扫码与 QQ 扫码是两套机制：微信出码走官方 HTTP 接口直接返回图片，
全程不需要浏览器；QQ 要开真实授权页截取页面元素。二者只有最后的营地
登录共用部分逻辑。

签名串的拼接顺序与 query 参数的顺序不同，这是对的，不要统一。
"""

import hashlib
import time

import pytest

from ainong.auth.wechat import (
    WECHAT_APPID,
    build_poll_query,
    build_qr_query,
    build_qr_sign_text,
    detect_image_type,
    parse_poll_status,
    parse_qr_response,
    sign,
)


class TestSign:
    def test_matches_independent_computation(self):
        text = build_qr_sign_text("appid=x", "12345678", "TICKET", "1700000000")
        expected = hashlib.sha1(text.encode("utf-8")).hexdigest()
        assert sign(text) == expected

    def test_is_lowercase_hex(self):
        summary = sign("whatever")
        assert summary == summary.lower()
        assert len(summary) == 40

    def test_not_base64(self):
        # base64 会含 + / = 这类字符，hex 不会
        for i in range(20):
            summary = sign(f"value-{i}")
            assert not set(summary) & set("+/=")

    def test_signature_differs_with_content(self):
        assert sign("a") != sign("b")


class TestSignTextOrder:
    def test_ticket_before_timestamp(self):
        text = build_qr_sign_text("A", "12345678", "TICK", "999")
        assert text == "appid=A&noncestr=12345678&sdk_ticket=TICK&timestamp=999"

    def test_field_order_fixed(self):
        text = build_qr_sign_text("A", "N", "T", "S")
        position = [text.index(k) for k in ("appid=", "noncestr=", "sdk_ticket=", "timestamp=")]
        assert position == sorted(position)


class TestQrQuery:
    def test_has_five_params(self):
        query = build_qr_query("TICKET", str(int(time.time())))
        assert set(query) == {"appid", "noncestr", "timestamp", "scope", "signature"}

    def test_appid_is_fixed(self):
        query = build_qr_query("TICKET", "1")
        assert query["appid"] == WECHAT_APPID
        assert query["appid"] == "wxf4b1e8a3e9aaf978"

    def test_scope_is_userinfo(self):
        query = build_qr_query("TICKET", "1")
        assert query["scope"] == "snsapi_userinfo"

    def test_nonce_is_eight_digits(self):
        for _ in range(10):
            query = build_qr_query("TICKET", "1")
            assert len(query["noncestr"]) == 8
            assert query["noncestr"].isdigit()

    def test_signature_matches_params(self):
        query = build_qr_query("TICKET", "1700000000")
        assert query["signature"] == sign(
            build_qr_sign_text(query["appid"], query["noncestr"], "TICKET", query["timestamp"])
        )

    def test_signature_bound_to_ticket(self):
        a = build_qr_query("TICKET-A", "1700000000")
        b = build_qr_query("TICKET-B", "1700000000")
        assert a["signature"] != b["signature"]

    def test_timestamp_defaults_to_now(self):
        query = build_qr_query("TICKET")
        assert int(query["timestamp"]) <= int(time.time()) + 2


class TestPollQuery:
    def test_has_format_and_uuid(self):
        query = build_poll_query("UUID-1234")
        assert query == {"f": "json", "uuid": "UUID-1234"}


class TestPollStatus:
    def test_confirmed_returns_code(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 405, "wx_code": "THE-CODE"})
        assert state["状态"] == "已确认"
        assert state["授权码"] == "THE-CODE"

    def test_confirmed_without_code_is_error(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 405})
        assert state["状态"] == "异常"
        assert state["终态"] is False

    def test_scanned_waiting(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 404})
        assert state["状态"] == "已扫码"
        assert state["终态"] is False

    def test_waiting(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 408})
        assert state["状态"] == "等待"
        assert state["终态"] is False

    def test_expired_is_terminal(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 402})
        assert state["状态"] == "过期"
        assert state["终态"] is True

    def test_cancel_is_terminal(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 403})
        assert state["状态"] == "已取消"
        assert state["终态"] is True

    def test_unknown_code_not_terminal(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": 500})
        assert state["状态"] == "异常"
        assert state["终态"] is False

    def test_missing_code_not_terminal(self):
        state = parse_poll_status({})
        assert state["状态"] == "异常"
        assert state["终态"] is False

    def test_string_code_parsed(self):
        state = parse_poll_status({"errcode": 0, "wx_errcode": "405", "wx_code": "X"})
        assert state["状态"] == "已确认"


class TestQrPayload:
    def test_extracts_qr_and_uuid(self):
        image = base64_b64(b"\x89PNG\r\n\x1a\n")
        result = parse_qr_response({"errcode": 0, "uuid": "U-1", "qrcode": {"qrcodebase64": image}})
        assert result["uuid"] == "U-1"
        assert result["二维码"] == image

    def test_wechat_returns_jpeg(self):
        image = base64_b64(b"\xff\xd8\xff\xe0" + b"\x00" * 20)
        assert (
            parse_qr_response({"errcode": 0, "uuid": "U", "qrcode": {"qrcodebase64": image}})[
                "图片类型"
            ]
            == "image/jpeg"
        )

    def test_jpeg_magic_detected(self):
        assert detect_image_type(base64_b64(b"\xff\xd8\xff")) == "image/jpeg"

    def test_png_magic_detected(self):
        assert detect_image_type(base64_b64(b"\x89PNG\r\n\x1a\n")) == "image/png"

    def test_gif_magic_detected(self):
        assert detect_image_type(base64_b64(b"GIF89a")) == "image/gif"

    def test_webp_magic_detected(self):
        assert detect_image_type(base64_b64(b"RIFF\x00\x00\x00\x00WEBP")) == "image/webp"

    def test_unknown_magic_falls_back_to_jpeg(self):
        assert detect_image_type(base64_b64(b"garbage")) == "image/jpeg"

    def test_missing_qr_raises(self):
        with pytest.raises(RuntimeError):
            parse_qr_response({"errcode": 0, "uuid": "U", "qrcode": {}})

    def test_missing_uuid_raises(self):
        with pytest.raises(RuntimeError):
            parse_qr_response({"errcode": 0, "qrcode": {"qrcodebase64": "AAAA"}})

    def test_qr_error_raises(self):
        with pytest.raises(RuntimeError):
            parse_qr_response({"errcode": 40029, "errmsg": "invalid"})


def base64_b64(raw: bytes) -> str:
    import base64 as b64

    return b64.b64encode(raw).decode("ascii")


class TestAppId:
    def test_is_public_appid(self):
        # 这是营地公开客户端的 AppID，不是 AppSecret
        assert WECHAT_APPID == "wxf4b1e8a3e9aaf978"


@pytest.mark.parametrize("count", [1, 2, 3])
def test_nonce_differs(count):
    query = build_qr_query("TICKET", "1")
    assert query["noncestr"] != "12345678"
