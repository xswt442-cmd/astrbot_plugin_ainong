"""营地登录用的设备指纹。

这些字段描述一台 Android 设备。营地用它做风控判定，不是账号凭据。
一次登录的指纹要完整：查询接口用的简版（只有时间戳与随机数）与这里的
完整载荷不是一回事，不能混用。
"""

from __future__ import annotations

import secrets
import time
from typing import Any

__all__ = ["build_device_payload"]


def build_device_payload() -> dict[str, Any]:
    """构造一次登录用的设备指纹。

    设备 ID 每次登录新生成：营地不要求同一台设备的 ID 稳定，而复用同一个
    ID 会让多个用户的请求在营地侧看起来来自同一台设备。
    """
    timestamp = int(time.time() * 1000)
    device_id = secrets.token_hex(16)
    return {
        "timestamp": timestamp,
        "nonce": f":{secrets.token_hex(16)}:{timestamp}",
        "cDeviceId": device_id,
        "deviceid": device_id,
        "cDeviceOaid": device_id,
        "cDeviceImei": device_id[:15],
        "cDeviceMac": "02:00:00:00:00:00",
        "wifi_mac": "02:00:00:00:00:00",
        "cDeviceType": "NAN-TG8",
        "cDeviceBrand": "Xiaomi",
        "cDeviceModel": "Xiaomi 13",
        "cDeviceCPU": "SM8650",
        "cDeviceMem": "12884901888",
        "cDeviceSystem": "Android 15,level 35",
        "cDeviceLanguage": "zh_CN",
        "cDeviceCountry": "CN",
        "cScreenResolution": "1080*2400",
        "cScreenWidth": "1080",
        "cScreenHeight": "2400",
        "cDevicePPI": "480",
        "deviceLevel": "3",
        "cNetworkType": "wifi",
        "cDeviceChannel": "10003391",
        "cDeviceVersionName": "10.114.0826",
    }
