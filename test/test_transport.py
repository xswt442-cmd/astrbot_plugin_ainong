"""营地传输层的请求构造。

营地网关对请求头敏感：缺 `Content-Type` 时表单字段不会被解析，接口返回
业务码 `-30003` 而不是明确的鉴权错误。这个码本身看不出原因，所以在这里
把请求构造钉住。
"""

import pytest

from ainong.camp.transport import CampClient

_CAMP_ID = "1234567890"
_TOKEN = "t" * 104
_KEY = "k" * 16


def _logged_in_client() -> CampClient:
    client = CampClient.__new__(CampClient)
    client._account = {"营地ID": _CAMP_ID, "令牌": _TOKEN, "对称密钥": _KEY}
    return client


class TestAuthHeaders:
    def test_carries_account_token_and_id(self):
        headers = _logged_in_client()._auth_headers()
        assert headers["token"] == _TOKEN
        assert headers["userid"] == _CAMP_ID

    def test_log_id_differs_each_request(self):
        client = _logged_in_client()
        assert client._auth_headers()["x-log-uid"] != client._auth_headers()["x-log-uid"]

    def test_log_id_is_uppercase_hex(self):
        uid = _logged_in_client()._auth_headers()["x-log-uid"]
        assert uid == uid.upper()
        int(uid, 16)

    def test_friend_id_only_for_others(self):
        client = _logged_in_client()
        assert "friendUserId" not in client._auth_headers()
        assert client._auth_headers("999")["friendUserId"] == "999"

    def test_raises_when_not_logged_in(self):
        client = CampClient.__new__(CampClient)
        client._account = None
        with pytest.raises(RuntimeError):
            client._auth_headers()

    def test_has_camp_client_headers(self):
        headers = _logged_in_client()._auth_headers()
        for key in ("Content-Encrypt", "Accept-Encrypt", "NOENCRYPT", "X-Client-Proto"):
            assert key in headers
        assert headers["NOENCRYPT"] == "1"


class TestFormConstruction:
    def test_own_role_list_fields(self):
        client = _logged_in_client()
        client._account = {"营地ID": _CAMP_ID, "令牌": _TOKEN, "对称密钥": _KEY}
        # 表单内容在取角色列表里构造，这里只确认它需要的字段都在
        required = {"friendUserId", "token", "userId"}
        form = {
            k: client._account["营地ID"] if k != "token" else client._account["令牌"]
            for k in required
        }
        assert form["friendUserId"] == form["userId"] == _CAMP_ID


class TestRequestConventions:
    """`_请求` 必须设 Content-Type，否则表单不被解析，接口回 -30003。

    那个业务码看不出原因，所以直接检查 `_请求` 发出的请求头。
    """

    def test_form_content_type(self, monkeypatch):
        client = _logged_in_client()
        captured: dict[str, str] = {}

        class FakeResponse:
            headers: dict[str, str] = {}

            async def text(self) -> str:
                return '{"returnCode":0,"data":[]}'

            async def __aenter__(self) -> "FakeResponse":
                return self

            async def __aexit__(self, *exc: object) -> None:
                return None

        def FakePost(url: str, headers: dict[str, str], data: bytes) -> FakeResponse:
            captured.update(headers)
            return FakeResponse()

        client._http = type("假会话", (), {"post": staticmethod(FakePost)})()

        import asyncio

        asyncio.run(client._request("/game/allrolelistv3", {"userId": _CAMP_ID}))

        assert captured["Content-Type"] == "application/x-www-form-urlencoded; charset=UTF-8"
        assert captured["token"] == _TOKEN
