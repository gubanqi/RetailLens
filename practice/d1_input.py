"""Masked Windows input for the single D1 diagnostic."""
from datetime import datetime, timezone
import json
import tkinter as tk
from tkinter import simpledialog, messagebox

from diagnose_d1 import OUT, diagnose


def ask_key(title, prompt):
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        while True:
            value = simpledialog.askstring(
                title, prompt,
                show="●", parent=root)
            if not value or not value.strip():
                return
            key = value.strip()
            if key.isascii() and key.isprintable() and " " not in key and len(key) > 1:
                return key
            messagebox.showwarning("未发送", "输入过短或含空格、控制字符、非英文字符。请重新粘贴。", parent=root)
    finally:
        root.destroy()


def main():
    key = ask_key("RetailLens · DeepSeek D1",
                  "仅发送 D1 一次，可能计费。请粘贴密钥，确认显示多个圆点后点 OK。\n取消则不发送。")
    if not key:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / datetime.now(timezone.utc).strftime("native_%Y%m%dT%H%M%S%fZ.json")
    with path.open("x", encoding="utf8") as stream:
        json.dump(diagnose(key), stream, indent=2)


if __name__ == "__main__":
    main()
