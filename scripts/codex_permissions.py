"""Claude Codeの読み取りの制限を、`codex exec` に渡す権限プロファイルの `-c` 引数へ変換する。標準ライブラリだけを使う。

    python -I -B -X utf8 codex_permissions.py <working-directory> <project-directory>
    python -I -B -X utf8 codex_permissions.py --readable-roots <working-directory> <project-directory>

Claude Codeの設定から起動のたびに変換し、Codex用の設定ファイルは作らない。引数を1行に1つずつ標準出力に書く。
`--readable-roots` では、代わりに、blockReadsOutsideWorkingDirectoriesが有効なときに読んでよい場所を1行に1つずつ書く。
- managed、ユーザー、作業ディレクトリとセッションのプロジェクトのそれぞれとその上位の各 .claude/settings.json と
  settings.local.json を読み、制限の和集合をとる。作業ディレクトリがプロジェクトの外でも、プロジェクトの制限を失わないため。
- Read(...) の deny と ask を禁止にする。Codexは実行中に確認を求められないので、ask も禁止として扱う。
- プロジェクトの設定の `/path` は、その設定ファイルのプロジェクトのルートを基準にする。
- `**/.env` のような場所を問わないglobは、作業ディレクトリ、プロジェクトのルート、additionalDirectories の中でだけ適用される。
- blockReadsOutsideWorkingDirectoriesは変換しない。openai-review.shが使うelevatedのサンドボックスは、
  `:root` の読み取りの禁止に対応していないため（MXCに戻すときはopenai-review.shのTODOを参照）。代わりに
  openai-review.shが、`--readable-roots` の場所を前置きで担当に伝える。
- 変換できないルールがあれば、黙って捨てずに終了コード1で止める。
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

PROFILE = "openai_review"
MANAGED = [Path(r"C:\Program Files\ClaudeCode\managed-settings.json"), Path(r"C:\ProgramData\ClaudeCode\managed-settings.json")]
GLOB_CHARS = re.compile(r"[*?\[\]{}]")
RULE = re.compile(r"\ARead\((?P<pattern>.+)\)\Z")


class UnsupportedRule(Exception):
    pass


def settings_files(directories: list[Path]) -> list[tuple[Path, Path | None]]:
    """(設定ファイル, プロジェクトの設定ならそのプロジェクトのルート)の一覧。"""
    user_directory = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    files: list[tuple[Path, Path | None]] = [(path, None) for path in [*MANAGED, user_directory / "settings.json"]]
    for start in directories:
        for directory in [start, *start.parents]:
            files += [(directory / ".claude" / name, directory) for name in ("settings.json", "settings.local.json")]
    unique: dict[Path, tuple[Path, Path | None]] = {}
    for path, project_root in files:
        if path.is_file():
            unique.setdefault(path.resolve(), (path, project_root))
    return list(unique.values())


def toml_string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def toml_table(entries: dict) -> str:
    parts = []
    for key, value in entries.items():
        if isinstance(value, dict):
            rendered = toml_table(value)
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        else:
            rendered = toml_string(value)
        parts.append(f"{toml_string(key)}={rendered}")
    return "{" + ", ".join(parts) + "}"


def absolute_key(path: str, rule: str) -> str:
    """絶対パスのルールを、Codexの絶対パスのキー（ファイルかディレクトリ以下全体）にする。"""
    if path.endswith("/**"):
        path = path[:-3]
    if GLOB_CHARS.search(path):
        raise UnsupportedRule(f"{rule}: 絶対パスの途中のglobはCodexの禁止に変換できない")
    return path.rstrip("/") or path


def translate(pattern: str, rule: str, project_root: Path | None) -> tuple[str, str]:
    """('absolute', キー) か ('workspace', 作業ディレクトリからの相対のglob) を返す。"""
    if pattern.startswith("//"):
        match = re.fullmatch(r"//([A-Za-z])(/.*)?", pattern)
        if not match:
            raise UnsupportedRule(f"{rule}: ドライブ名のない絶対パスは解釈できない")
        return "absolute", absolute_key(f"{match.group(1).upper()}:{match.group(2) or '/'}", rule)
    if pattern.startswith("~/"):
        return "absolute", absolute_key(pattern, rule)
    if pattern.startswith("/"):
        if project_root is None:
            raise UnsupportedRule(f"{rule}: managedとユーザーの設定の `/path` の形は、この変換では扱わない")
        return "absolute", absolute_key(project_root.resolve().as_posix() + pattern, rule)
    relative = pattern.removeprefix("./")
    if not relative or relative.startswith("../"):
        raise UnsupportedRule(f"{rule}: 作業ディレクトリの外を指す相対パスは変換できない")
    return "workspace", relative


class Settings(NamedTuple):
    patterns: list[tuple[str, Path, Path | None]]
    extra_roots: list[str]
    granted_roots: list[str]
    blocks_outside_reads: bool


def read_settings(working_directory: Path, project_directory: Path) -> Settings:
    settings = Settings([], [project_directory.as_posix()], [project_directory.as_posix()], False)
    blocks_outside_reads = False
    session_local_settings = {(directory / ".claude" / "settings.local.json").resolve()
                              for directory in [project_directory, *project_directory.parents]}
    for path, project_root in settings_files([working_directory, project_directory]):
        permissions = json.loads(path.read_text(encoding="utf-8")).get("permissions") or {}
        blocks_outside_reads |= permissions.get("blockReadsOutsideWorkingDirectories") is True
        for rule in [*(permissions.get("deny") or []), *(permissions.get("ask") or [])]:
            if rule == "Read":
                raise UnsupportedRule(f"{path}: Read全体の禁止は、レビューそのものができなくなるので変換しない")
            if match := RULE.match(rule):
                settings.patterns.append((match.group("pattern"), path, project_root))
        # 読んでよい場所は、セッションに適用される設定（managed、ユーザー、セッションのプロジェクトの `settings.local.json`）
        # だけから求める。プロジェクトの共有の `settings.json` の `additionalDirectories` はClaude Codeでは読み取りの範囲の
        # 外の拒否の例外にならず、作業ディレクトリ側のリポジトリの設定はセッションに適用されない。禁止の適用先には含める
        grants_reads = project_root is None or path.resolve() in session_local_settings
        for directory in permissions.get("additionalDirectories") or []:
            root = Path(directory).expanduser()
            if not root.is_absolute():
                root = path.parent.parent / root
            settings.extra_roots.append(root.resolve().as_posix())
            if grants_reads:
                settings.granted_roots.append(root.resolve().as_posix())
    return settings._replace(blocks_outside_reads=blocks_outside_reads)


def readable_roots(working_directory: Path, project_directory: Path) -> list[str]:
    """blockReadsOutsideWorkingDirectoriesが有効なら、読んでよい場所（Codexでは強制できず、前置きで伝える）。無効なら空。"""
    settings = read_settings(working_directory, project_directory)
    if not settings.blocks_outside_reads:
        return []
    return list(dict.fromkeys([working_directory.as_posix(), *settings.granted_roots]))


def build(working_directory: Path, project_directory: Path) -> list[str]:
    settings = read_settings(working_directory, project_directory)
    absolute: dict[str, str] = {}
    workspace: dict[str, str] = {}
    for pattern, path, project_root in settings.patterns:
        kind, key = translate(pattern, f"{path}: Read({pattern})", project_root)
        if kind == "absolute":
            absolute[key] = "deny"
            continue
        workspace[key] = "deny"
        if not key.startswith("**/"):  # Claude Codeでどの階層にも一致するのは一部の形だけだが、すべて広く禁じる側に倒す
            workspace[f"**/{key}"] = "deny"
    extra_roots = settings.extra_roots

    profile: dict = {"extends": ":read-only"}
    if extra_roots:
        profile["workspace_roots"] = dict.fromkeys(extra_roots, True)
    filesystem: dict = dict(absolute)
    if workspace:
        filesystem[":workspace_roots"] = workspace
    profile["filesystem"] = filesystem
    return ["-c", f"default_permissions={toml_string(PROFILE)}", "-c", f"permissions.{PROFILE}={toml_table(profile)}"]


def main(arguments: list[str]) -> int:
    roots_only = arguments[:1] == ["--readable-roots"]
    directories = arguments[1:] if roots_only else arguments
    if len(directories) != 2 or not all(Path(argument).is_dir() for argument in directories):
        print("usage: codex_permissions.py [--readable-roots] <working-directory> <project-directory>", file=sys.stderr)
        return 2
    working_directory, project_directory = (Path(argument).resolve() for argument in directories)
    try:
        output = (readable_roots if roots_only else build)(working_directory, project_directory)
    except UnsupportedRule as error:
        print(f"Claude Codeの読み取りの制限をCodexに変換できない：{error}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(newline="\n")
    print("\n".join(output))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
