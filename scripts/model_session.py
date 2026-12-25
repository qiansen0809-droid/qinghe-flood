"""Run an isolated HTTP endpoint for local tests and evidence scripts."""
from contextlib import contextmanager
import os
import socket
from threading import Thread
import time

import uvicorn


@contextmanager
def model_session():
    if os.environ.get("QINGHE_MODEL_URL"):
        yield
        return
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config("app.model_api:app", log_level="warning"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not worker.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("测试用模型服务启动失败")
                time.sleep(0.02)
            os.environ["QINGHE_MODEL_URL"] = f"http://127.0.0.1:{port}"
            yield
        finally:
            os.environ.pop("QINGHE_MODEL_URL", None)
            server.should_exit = True
            worker.join(timeout=10)
