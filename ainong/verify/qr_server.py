"""本地扫码页面的 HTTP 服务。

页面自己按固定间隔拉新的二维码并显示，不依赖聊天工具传递图片——
从生成到显示没有额外延迟。二维码真实寿命比看起来短：扫码后手机端还要经
一次 `txz.qq.com` 跳转才回到授权页，所以刷新间隔要留得比直觉更短。

只用标准库，不引新依赖。
"""

from __future__ import annotations

import http.server
import socketserver
import threading
import time
from pathlib import Path

_POLL_SECONDS = 10


def start_qr_server(qr_path: str, port: int = 8765) -> tuple[socketserver.TCPServer, str]:
    """起一个只提供二维码的服务，返回 (服务实例, 访问地址)。"""
    path = Path(qr_path)

    class handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # 页面用时间戳做查询参数绕缓存，所以只看路径不看查询串。
            path_part = self.path.split("?", 1)[0]
            if path_part == "/qr.png":
                try:
                    data = path.read_bytes()
                except OSError:
                    self.send_error(404, "二维码尚未生成")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            page_html = (
                "<!doctype html><meta charset=utf-8>"
                "<title>爱农 扫码</title>"
                "<style>body{margin:0;background:#111;color:#eee;"
                "font-family:system-ui;display:flex;flex-direction:column;"
                "align-items:center;justify-content:center;height:100vh;gap:14px}"
                "img{width:340px;height:340px;background:#fff;padding:10px;"
                "border-radius:8px}p{margin:0;font-size:14px;opacity:.75}"
                "#t{font-variant-numeric:tabular-nums}</style>"
                "<img id=q src='/qr.png?_=0'>"
                "<p>用手机 QQ 扫描 · 每 5 秒自动换新</p>"
                "<p id=t></p>"
                "<script>let s=0;setInterval(()=>{q.src='/qr.png?_='+(++s)},5000);"
                "setInterval(()=>{t.textContent=new Date().toLocaleTimeString()},1000)"
                "</script>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page_html)))
            self.end_headers()
            self.wfile.write(page_html)

        def log_message(self, *args: object) -> None:
            pass

    server = socketserver.TCPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def open_browser(address: str) -> None:
    import webbrowser

    webbrowser.open(address)


if __name__ == "__main__":
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else "ainong_qq_qr.png"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765

    instance, address = start_qr_server(path, port)
    print(f"扫码页面：{address}")
    print(f"二维码来源：{path}")
    print("Ctrl-C 结束")
    open_browser(address)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        instance.shutdown()
