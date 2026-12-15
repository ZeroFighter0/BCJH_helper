"""在受限环境下运行 pip 的引导脚本。

背景：Windows 沙箱会让 `tempfile.mkdtemp()` 建出的目录（0o700 ACL）对当前
进程不可写，pip 解包 wheel 时会直接 PermissionError。这里把 mkdtemp 换成
普通 makedirs（继承父目录 ACL），其余行为不变。

用法（等价于 pip 命令）：
    python tools/pip_bootstrap.py install --no-clean adbutils
"""
from __future__ import annotations

import os
import random
import string
import sys
import tempfile


def _plain_mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | None = None) -> str:
    base = dir or tempfile.gettempdir()
    os.makedirs(base, exist_ok=True)
    for _ in range(200):
        name = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
        path = os.path.join(base, (prefix or "tmp") + name + (suffix or ""))
        try:
            os.makedirs(path)
            return path
        except FileExistsError:
            continue
    raise FileExistsError(f"无法创建临时目录: {base}")


tempfile.mkdtemp = _plain_mkdtemp  # type: ignore[assignment]

if __name__ == "__main__":
    from pip._internal.cli.main import main

    sys.exit(main(sys.argv[1:]))
