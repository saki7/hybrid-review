"""hybrid-reviewのレビューを会話ログの中で見分ける識別子を、現在の時刻、乱数、短い名前から作る。標準ライブラリだけを使う。

    python -I -B -X utf8 review_id.py <短い名前>

短い名前は英小文字、数字、ハイフンだけにする。`hybrid-review-<YYYYMMDD-HHMMSS>-<乱数4桁>-<短い名前>` の1行を出す。
そのままファイル名にも使える。乱数を短い名前の前に置くので、ある識別子が別の識別子の接頭辞になるのは、同じ秒に
同じ乱数が出た場合（1組あたり65536分の1）に限られる。
"""

from __future__ import annotations

import re
import secrets
import sys
from datetime import datetime

SHORT_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TIME_FORMAT = "%Y%m%d-%H%M%S"
# openai-review.shも同じ形を検査する
REVIEW_ID = re.compile(rf"hybrid-review-(?P<time>\d{{8}}-\d{{6}})-[0-9a-f]{{4}}-{SHORT_NAME.pattern}")


def created_at(review_id: str) -> datetime:
    """識別子を作った時刻（ローカル時刻）。"""
    match = REVIEW_ID.fullmatch(review_id)
    if match is None:
        raise ValueError(f"識別子の形ではない：{review_id}")
    return datetime.strptime(match.group("time"), TIME_FORMAT)


def main(arguments: list[str]) -> int:
    if len(arguments) != 1 or not SHORT_NAME.fullmatch(arguments[0]):
        print("usage: review_id.py <短い名前（英小文字、数字、ハイフン）>", file=sys.stderr)
        return 2
    sys.stdout.reconfigure(newline="\n")
    print(f"hybrid-review-{datetime.now():{TIME_FORMAT}}-{secrets.token_hex(2)}-{arguments[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
