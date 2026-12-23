"""openai-review.shが起動して、まだ終わっていないレビューの進み具合を、Codexのセッションの記録から表示する。標準ライブラリだけを使う。

    python -I -B -X utf8 review-status.py <識別子>

openai-review.shは実行中、RUNSに識別子で始まる名前の標準エラーの一時ファイルを置き、終了時に消す。その中の
`session id:` の行で、Codexのセッションの記録（sessions/*/*/*/rollout-*-<id>.jsonl）を特定する。
指定した識別子のレビューの記録だけを読み、他のレビューや別の用途の `codex exec` の記録は読まない。
強制終了されてtrapが動かないと、一時ファイルが残ったまま完了の記録も書かれないので、最後の動きの時刻で見分ける。
記録の形式はCodexの内部のもので、変わりうる。
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_id import REVIEW_ID  # noqa: E402

CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
SESSIONS = CODEX_HOME / "sessions"
RUNS = CODEX_HOME / "openai-review-runs"
SESSION_ID = re.compile(r"^session id: (?P<id>[0-9a-f-]+)\s*$", re.MULTILINE)
RECENT_MESSAGES = 3
RECENT_ACTIONS = 3
TEXT_LIMIT = 300
# openai-review.shが前置きと依頼文の間に置く行。その後の1行目は識別子
REQUEST_MARKER = "以下が依頼文です。"


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def shorten(text: str, limit: int = TEXT_LIMIT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def text_of(content: list) -> str:
    return "".join(part.get("text", "") for part in content if isinstance(part, dict))


def describe_action(item: dict) -> str | None:
    if item.get("type") == "CommandExecution":
        command = item.get("command") or []
        return "コマンド: " + shorten(command[-1] if command else "", 120)
    if item.get("type") == "Extension" and item.get("kind") == "web.search":
        return "Web検索: " + shorten(str(item.get("query") or ""), 120)
    return None


def read_session(path: Path) -> dict | None:
    session = {"path": path, "commands": 0, "searches": 0, "messages": [], "actions": [], "complete": False}
    with path.open("rb") as file:
        for line in file:
            if not line.endswith(b"\n"):  # 書き込み途中の最終行。複数バイトの文字の途中で切れていることもある
                break
            try:
                record = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            payload = record.get("payload") or {}
            if "timestamp" in record:
                session["last"] = parse_time(record["timestamp"])
            kind = record.get("type")
            if kind == "session_meta":
                session["started"] = parse_time(payload["timestamp"])
                session["cwd"] = payload.get("cwd")
            elif kind == "turn_context":
                session["model"] = payload.get("model")
                session["effort"] = payload.get("effort")
            elif payload.get("type") == "task_complete":
                session["complete"] = True
            elif payload.get("type") == "item_completed":
                item = payload.get("item") or {}
                if item.get("type") == "UserMessage" and "request" not in session:
                    request = text_of(item.get("content") or []).split(REQUEST_MARKER, 1)[-1].strip()
                    session["request"] = shorten(request.split("\n", 1)[-1], 120)
                elif item.get("type") == "AgentMessage" and item.get("phase") == "commentary":
                    session["messages"].append((parse_time(record["timestamp"]), shorten(text_of(item.get("content") or []))))
                elif (action := describe_action(item)) is not None:
                    session["commands"] += item.get("type") == "CommandExecution"
                    session["searches"] += item.get("type") == "Extension"
                    session["actions"].append((parse_time(record["timestamp"]), action))
    return session if "started" in session else None


def local(moment: datetime) -> str:
    return moment.astimezone().strftime("%H:%M:%S")


def elapsed(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}分{seconds}秒" if minutes else f"{seconds}秒"


def report(session: dict, now: datetime) -> list[str]:
    lines = [
        f"■ {session.get('model')}（effort: {session.get('effort')}）作業ディレクトリ: {session.get('cwd')}",
        f"  依頼文の冒頭（識別子の後）: {session.get('request', '（未記録）')}",
        f"  開始: {local(session['started'])}（{elapsed((now - session['started']).total_seconds())}経過）"
        f"、最後の動き: {local(session['last'])}（{elapsed((now - session['last']).total_seconds())}前）",
        f"  実行したコマンド: {session['commands']}件、Web検索: {session['searches']}件",
    ]
    if session["messages"]:
        lines.append("  レビューする側の途中の報告（新しい順）:")
        lines += [f"    [{local(moment)}] {text}" for moment, text in reversed(session["messages"][-RECENT_MESSAGES:])]
    if session["actions"]:
        lines.append("  直近の操作（新しい順）:")
        lines += [f"    [{local(moment)}] {text}" for moment, text in reversed(session["actions"][-RECENT_ACTIONS:])]
    if session["complete"]:
        lines.append("  Codexの処理は完了し、結果の受け渡しを待っている")
    lines.append(f"  記録: {session['path'].as_posix()}")
    return lines


def main(arguments: list[str]) -> int:
    if len(arguments) != 1 or not REVIEW_ID.fullmatch(arguments[0]):
        print("usage: review-status.py <review_id.pyが出した識別子>", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    not_running = f"{arguments[0]} のレビューは実行中ではない"
    runs = list(RUNS.glob(f"{arguments[0]}.*.log")) if RUNS.is_dir() else []
    if not runs:
        print(not_running)
        return 0
    for run in runs:
        try:
            match = SESSION_ID.search(run.read_text(encoding="utf-8", errors="replace"))
            started = datetime.fromtimestamp(run.stat().st_ctime, timezone.utc)
        except FileNotFoundError:  # 読む間にレビューが終わり、openai-review.shが一時ファイルを消した
            print(not_running)
            continue
        rollouts = list(SESSIONS.glob(f"*/*/*/rollout-*-{match.group('id')}.jsonl")) if match else []
        session = read_session(rollouts[0]) if rollouts else None
        if session is None:
            print(f"■ 起動中（Codexのセッションの記録がまだない）開始: {local(started)}（{elapsed((now - started).total_seconds())}経過）"
                  f" 一時ファイル: {run.as_posix()}")
            continue
        print("\n".join(report(session, now)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
