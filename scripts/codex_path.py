"""hybrid-reviewが使うCodex CLIの実行ファイルを選び、そのパスを出す。標準ライブラリだけを使う。

    python -I -B -X utf8 codex_path.py

候補は、Codexのデスクトップ版に同梱のCLIと、PATHの単体版のCLIである。両方あればバージョンが新しい方、片方だけなら
それを使う。デスクトップ版はパッケージ OpenAI.Codex で、インストール先の名前にバージョンが入り自動更新で変わるので、毎回
`Get-AppxPackage` でInstallLocationを求め、その下の app/resources/codex.exe を使う。
どちらも使えなければ、見つからなかった理由と、Claudeが次にすべきことを標準エラーに書き、終了コード1で止める。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

PACKAGE = "OpenAI.Codex"
EXECUTABLE = Path("app", "resources", "codex.exe")
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
NEXT_STEP = ("Codex CLIを使えないので、このレビューを中断する。Codexのデスクトップ版か単体版のCodex CLIのインストール手順を、"
             "OpenAIの公式の資料で調べてユーザーに示し、インストールされたら頼み直すよう伝える。"
             "単体版のCLIをインストールしてもPATHから見つからない場合は、PATHの設定も確認するよう添える。")


class CodexNotFound(Exception):
    pass


class Candidate(NamedTuple):
    kind: str
    path: Path
    version: tuple[int, int, int]


def desktop_codex(package: str = PACKAGE) -> Path:
    powershell = shutil.which("powershell")
    if powershell is None:
        raise CodexNotFound("powershell が見つからないので、デスクトップ版のインストール先を調べられない")
    script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
              f"Get-AppxPackage -Name '{package}' | ForEach-Object {{ $_.InstallLocation }}")
    result = subprocess.run([powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    if result.returncode:
        raise CodexNotFound(f"Get-AppxPackage -Name {package} が失敗した（終了コード {result.returncode}）：{result.stderr.strip()}")
    locations = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not locations:
        raise CodexNotFound(f"デスクトップ版（パッケージ {package}）がこのユーザーにインストールされていない")
    if len(locations) > 1:
        raise CodexNotFound(f"パッケージ {package} が複数あり、どれを使うか決められない：{', '.join(locations)}")
    codex = Path(locations[0]) / EXECUTABLE
    if not codex.is_file():
        raise CodexNotFound(f"デスクトップ版のインストール先に {EXECUTABLE.as_posix()} がない：{codex}")
    return codex


def standalone_codex() -> Path:
    found = shutil.which("codex")
    if found is None:
        raise CodexNotFound("単体版の codex がPATHにない")
    return Path(found)


def version_of(codex: Path) -> tuple[int, int, int]:
    result = subprocess.run([str(codex), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            stdin=subprocess.DEVNULL)
    match = VERSION.search(result.stdout)
    if result.returncode or not match:
        raise CodexNotFound(f"{codex} --version でバージョンを取得できない（終了コード {result.returncode}）：{result.stdout.strip()}"
                            f"{result.stderr.strip()}")
    return tuple(int(part) for part in match.groups())


def candidates(desktop_package: str = PACKAGE) -> tuple[list[Candidate], list[str]]:
    """使える候補と、使えなかった理由。"""
    found: list[Candidate] = []
    reasons: list[str] = []
    for kind, locate in (("デスクトップ版", lambda: desktop_codex(desktop_package)),
                         ("単体版", standalone_codex)):
        try:
            path = locate()
            found.append(Candidate(kind, path, version_of(path)))
        except CodexNotFound as error:
            reasons.append(f"{kind}：{error}")
    return found, reasons


def find_codex(desktop_package: str = PACKAGE) -> Path:
    found, reasons = candidates(desktop_package)
    if not found:
        raise CodexNotFound("Codex CLIが見つからない。\n" + "\n".join(f"- {reason}" for reason in reasons) + "\n" + NEXT_STEP)
    return max(found, key=lambda candidate: candidate.version).path


def main() -> int:
    try:
        codex = find_codex()
    except CodexNotFound as error:
        print(error, file=sys.stderr)
        return 1
    sys.stdout.reconfigure(newline="\n")
    print(codex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
