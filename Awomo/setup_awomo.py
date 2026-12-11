"""Install the Awomo key from an interactive terminal, never from argv."""
import getpass
import os
import sys
import tempfile
from pathlib import Path

if __package__:
    from .config import DEFAULT_TOKEN_FILE
else:  # Standalone invocation over SSH, without the workbench virtualenv.
    from config import DEFAULT_TOKEN_FILE


def main():
    if not sys.stdin.isatty():
        raise SystemExit("请用 ssh -t 连接，确保密钥输入隐藏。")
    key = getpass.getpass("Awomo API Key: ").strip()
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise SystemExit("密钥格式无效，请仅粘贴 API Key。")
    target = DEFAULT_TOKEN_FILE
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w") as tmp:
        try:
            tmp.write(key)
            tmp.flush()
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    print("Awomo Key 已保存，权限 600。")


if __name__ == "__main__":
    main()
