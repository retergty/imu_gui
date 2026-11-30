"""Opt-in, same-user Qt local IPC. One newline-delimited JSON request per connection."""

import hashlib
import json
import os
import stat
from pathlib import Path
from tempfile import gettempdir
from time import monotonic

from PySide6.QtCore import QCoreApplication, QLockFile, QStandardPaths, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def endpoint():
    user_session = f"{Path.home()}:{os.getenv('IMU_AI_SESSION', 'default')}"
    name = "imu-analysis-" + hashlib.sha256(user_session.encode()).hexdigest()[:20]
    if os.name == "nt":
        return name, Path(gettempdir()) / (name + ".lock")
    directory = Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    )
    if not directory.is_absolute() or len(os.fsencode(directory / name)) >= 100:
        # AF_UNIX limits the encoded socket path, not the number of characters.
        directory = Path(gettempdir()) / f"imu-ipc-{os.getuid()}"
        directory.mkdir(mode=0o700, exist_ok=True)
    attrs = directory.lstat()
    if (
        not stat.S_ISDIR(attrs.st_mode)
        or attrs.st_uid != os.getuid()
        or attrs.st_mode & 0o077
    ):
        raise ValueError("无法使用私有本地套接字目录。")
    return str(directory / name), directory / (name + ".lock")


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n").encode()


class AnalysisBridge(QLocalServer):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        name, lock_path = endpoint()
        self.lock = QLockFile(str(lock_path))
        if not self.lock.tryLock(0):
            raise ValueError("此 AI 会话已有窗口或无法取得本地锁。")
        # Only the per-session lock holder may remove an abandoned socket.
        QLocalServer.removeServer(name)
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.listen(name):
            self.lock.unlock()
            raise ValueError(self.errorString())
        self.newConnection.connect(self.accept_clients)

    def accept_clients(self):
        while self.hasPendingConnections():
            sock = self.nextPendingConnection()
            sock.setReadBufferSize(16385)
            sock.readyRead.connect(lambda s=sock: self.handle(s))
            timer = QTimer(sock)
            timer.setSingleShot(True)
            timer.timeout.connect(sock.abort)
            timer.start(5000)
            sock.disconnected.connect(sock.deleteLater)
            self.handle(sock)

    def handle(self, sock):
        if not sock.canReadLine() and sock.bytesAvailable() <= 16384:
            return
        from imu_gui_context import get_context, show_analysis

        try:
            if sock.bytesAvailable() > 16384:
                raise ValueError("请求过长。")
            msg = json.loads(bytes(sock.readLine()))
            if not isinstance(msg, dict):
                raise TypeError("请求必须是对象。")
            action = msg.pop("action", None)
            if action == "get_context" and not msg:
                result = get_context(self.window)
            elif action == "show_analysis" and set(msg) == {
                "file",
                "sensor",
                "point",
                "axis",
                "view",
            }:
                result = show_analysis(self.window, **msg)
            else:
                raise ValueError("不支持此分析操作或参数。")
            reply = dict(ok=True, **result)
        except (TypeError, ValueError, OSError, RecursionError) as exc:
            reply = {"ok": False, "error": str(exc)}
        sock.write(encode(reply))
        sock.disconnectFromServer()


def request_gui(action, **fields):
    app = QCoreApplication.instance() or QCoreApplication(
        []
    )  # Keep alive until the socket is finished.
    sock = QLocalSocket(app)
    sock.connectToServer(endpoint()[0])
    if not sock.waitForConnected(1000):
        raise ValueError("APP_NOT_RUNNING")
    sock.write(encode(dict(action=action, **fields)))
    sock.flush()
    deadline = monotonic() + 5
    while not sock.canReadLine():
        ms = int((deadline - monotonic()) * 1000)
        if (ms <= 0 or not sock.waitForReadyRead(ms)) and not sock.canReadLine():
            raise ValueError("GUI_RESPONSE_TIMEOUT_OR_DISCONNECTED")
    result = json.loads(bytes(sock.readLine()))
    if not result.pop("ok"):
        raise ValueError(result["error"])
    return result
