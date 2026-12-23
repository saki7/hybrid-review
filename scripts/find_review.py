"""Claude Codeの会話ログから、hybrid-reviewの識別子を含む記録を探して全文を出す。標準ライブラリだけを使う。

    python -I -B -X utf8 find_review.py <識別子>

`<設定のディレクトリ>/projects/*/*.jsonl` のうち、識別子を作った時刻より後に更新されたものを古い順に読み、
識別子を含む記録ごとに、ファイル、行、時刻、
発言者と本文を出す。本文は、文章、ツールの呼び出しの入力、ツールの結果である。サブエージェントの報告もここに含まれる。
このスクリプト自身の呼び出しとその結果は、出すたびに入れ子で増えるので除く。同じ本文の記録は最初の1つだけを出す。
会話ログの形式はClaude Codeの内部のもので、変わりうる。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_id import REVIEW_ID, created_at  # noqa: E402

SCRIPT_NAME = Path(__file__).name


def texts_of(content: object, own_calls: set[str]) -> list[str]:
    """記録の本文。このスクリプトの呼び出しを見つけたら、そのidをown_callsに足し、その結果は本文から除く。"""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    texts = []
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "text":
            texts.append(part.get("text", ""))
        elif kind == "tool_use":
            tool_input = part.get("input")
            if SCRIPT_NAME in str((tool_input or {}).get("command", "")):
                own_calls.add(part.get("id", ""))
                continue
            texts.append(json.dumps(tool_input, ensure_ascii=False, indent=2))
        elif kind == "tool_result":
            if part.get("tool_use_id") in own_calls:
                continue
            texts += texts_of(part.get("content"), own_calls)
    return texts


def main(arguments: list[str]) -> int:
    if len(arguments) != 1 or not REVIEW_ID.fullmatch(arguments[0]):
        print("usage: find_review.py <review_id.pyが出した識別子>", file=sys.stderr)
        return 2
    review_id = arguments[0]
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    since = created_at(review_id).timestamp()
    logs = sorted((log for log in projects.glob("*/*.jsonl") if log.stat().st_mtime >= since), key=lambda path: path.stat().st_mtime)
    sys.stdout.reconfigure(newline="\n")
    seen: set[str] = set()
    for log in logs:
        own_calls: set[str] = set()
        with log.open(encoding="utf-8", errors="replace") as handle:
            for line_number, line in enumerate(handle, 1):
                if review_id not in line and SCRIPT_NAME not in line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                message = entry.get("message")
                if not isinstance(message, dict):
                    continue
                text = "\n".join(texts_of(message.get("content"), own_calls))
                if review_id not in text or text in seen:
                    continue
                seen.add(text)
                print(f"===== {log.as_posix()}:{line_number} {entry.get('timestamp', '')} [{message.get('role')}]")
                print(text)
                print()
    if not seen:
        print(f"{review_id} を含む記録はない", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
