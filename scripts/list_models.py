"""`codex debug models` のカタログから、一覧に表示される（visibilityがlistの）モデルのIDと表示名をタブ区切りで出す。

    python -I -B -X utf8 list_models.py

codexは、codex_path.pyが選ぶものを使う。
出力の順序はカタログの順序（Codexが付けた優先度の順）のまま。カタログの形が想定と違えば、推測で補わずに終了コード1で止める。
`codex debug models` はCLIリファレンスで実験的な機能とされているので、形が変わりうる。標準ライブラリだけを使う。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_path import CodexNotFound, find_codex  # noqa: E402


def main() -> int:
    try:
        codex = find_codex()
    except CodexNotFound as error:
        print(error, file=sys.stderr)
        return 1
    result = subprocess.run([codex, "debug", "models"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            stdin=subprocess.DEVNULL)
    if result.returncode:
        sys.stderr.write(result.stderr)
        return result.returncode
    try:
        models = json.loads(result.stdout)["models"]
        if not isinstance(models, list):
            raise TypeError("models が配列ではない")
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        print(f"カタログの形が想定と違う：{error}", file=sys.stderr)
        return 1

    rows = []
    for model in models:
        slug, name, visibility = (model.get(key) if isinstance(model, dict) else None for key in ("slug", "display_name", "visibility"))
        required = (slug, visibility, name) if visibility == "list" else (slug, visibility)
        if not all(isinstance(value, str) and value for value in required):
            print(f"カタログの項目の形が想定と違う：{json.dumps(model, ensure_ascii=False)[:200]}", file=sys.stderr)
            return 1
        if visibility == "list":
            rows.append(f"{slug}\t{name}")
    if not rows:
        print("一覧に表示されるモデルがない", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(newline="\n")
    print("\n".join(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
