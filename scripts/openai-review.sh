#!/usr/bin/env bash
if [ "$#" -lt 4 ] || [ "$#" -gt 5 ] || [ ! -d "$2" ] || [ ! -d "$3" ] || [ ! -f "$4" ]; then
  echo "usage: openai-review.sh <model-id> <working-directory> <project-directory> <request-file> [reasoning-effort]" >&2
  exit 2
fi

model=$1
working_directory=$(cygpath -w "$2")
project_directory=$(cygpath -w "$3")
reasoning_effort=${5:-high}

# 依頼文はCodexの権限の外でこのスクリプトが読むので、取り違えたパスの資料が送られないよう、置き場所を限る
request_root=$(realpath -e "$(cygpath -u "$TEMP")/claude") || exit 1
request_file=$(realpath -e "$(cygpath -u "$4")") || exit 2
case "$request_file" in
  "$request_root"/*) ;;
  *) echo "依頼文は $request_root の下に置く：$request_file" >&2; exit 2 ;;
esac

request_text=$(<"$request_file") || exit 2
review_id=${request_text%%$'\n'*}
review_id=${review_id%$'\r'}
# review_id.pyのREVIEW_IDと同じ形
if [[ ! "$review_id" =~ ^hybrid-review-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}-[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
  echo "依頼文の1行目は、review_id.pyが作った識別子にする：$review_id" >&2
  exit 2
fi
# 結果のファイルも1行目が識別子なので、ファイル名で依頼文と見分け、前の担当の報告を送らないようにする
if [ "$(basename "$request_file")" != "$review_id.md" ]; then
  echo "依頼文のファイル名は、1行目の識別子に .md を付けたものにする：$request_file" >&2
  exit 2
fi

codex_text=$(python -I -B -X utf8 "$(dirname "$0")/codex_path.py" </dev/null) || exit 1
codex=$(cygpath -u "$codex_text")

permission_text=$(python -I -B -X utf8 "$(dirname "$0")/codex_permissions.py" "$working_directory" "$project_directory" </dev/null) || exit $?
mapfile -t permission_arguments <<<"$permission_text"
readable_text=$(python -I -B -X utf8 "$(dirname "$0")/codex_permissions.py" --readable-roots "$working_directory" "$project_directory" </dev/null) || exit $?

# TODO: MXCで読み取りだけを許可したディレクトリへの移動が拒否され、`git status` や `git diff` が
# "this operation must be run in a work tree" で失敗する不具合（https://github.com/openai/codex/issues/53765）が
# 直ったらMXCに戻す。そのときはcodex_permissions.pyで、blockReadsOutsideWorkingDirectoriesを `:root` の禁止に変換し直す
# （rgとgitの設定の読み取りの許可も必要）。
sandbox_arguments=(-c features.prefer_mxc=false -c 'windows.sandbox="elevated"')

preamble=$(<"$(dirname "$0")/../reviewer/preamble.md") || exit 1
scope="- 依頼文に、Claudeの専用ツール（Read、Grepなど）を前提にした規約があっても、あなたはシェルのコマンドで読んでよい。読んではならない場所は、その場合も読まない。"
if [ -n "$readable_text" ]; then
  scope+=$'\n'"- サンドボックスが禁じるのは個別の場所だけで、次の場所の外の読み取りは一律には禁じていない。読んでよいのは、次の場所の中だけである。個別の禁止も守る。"
  while IFS= read -r root; do
    scope+=$'\n'"  - $root"
  done <<<"$readable_text"
fi

# elevatedのコマンドは別のユーザーで動くので、所有者の違うリポジトリをgitが拒否しないようにする
safe_directories=()
for directory in "$working_directory" "$project_directory"; do
  if repository_root=$(git -C "$directory" rev-parse --show-toplevel 2>/dev/null) && [[ ! " ${safe_directories[*]} " =~ " $repository_root " ]]; then
    safe_directories+=("$repository_root")
  fi
done
environment_arguments=()
if [ "${#safe_directories[@]}" -gt 0 ]; then
  git_config="GIT_CONFIG_COUNT=\"${#safe_directories[@]}\""
  for index in "${!safe_directories[@]}"; do
    git_config+=", GIT_CONFIG_KEY_$index=\"safe.directory\", GIT_CONFIG_VALUE_$index=\"${safe_directories[$index]}\""
  done
  environment_arguments=(-c "shell_environment_policy.set={$git_config}")
fi

# review-status.pyは、識別子で始まる名前の一時ファイルの `session id:` の行で、そのレビューを見つける
run_directory="${CODEX_HOME:-$HOME/.codex}/openai-review-runs"
mkdir -p "$run_directory" || exit 1
log=$(mktemp "$run_directory/$review_id.XXXXXX.log") || exit 1
trap 'rm -f "$log"' EXIT

result_directory="$(cygpath -u "$TEMP")/claude/openai-review"
mkdir -p "$result_directory" || exit 1
result=$(mktemp --suffix=.md "$result_directory/$review_id-${model//[^A-Za-z0-9._-]/_}-XXXXXX") || exit 1

# MSYS2_ARG_CONV_EXCL: Git Bashが "~/.ssh" のような引数をWindowsのパスに書き換えないようにする
if printf '%s\n%s\n\n以下が依頼文です。\n\n%s\n' "$preamble" "$scope" "$request_text" | MSYS2_ARG_CONV_EXCL='*' "$codex" exec -C "$working_directory" -m "$model" \
  "${sandbox_arguments[@]}" "${permission_arguments[@]}" \
  "${environment_arguments[@]}" -c "model_reasoning_effort=$reasoning_effort" --skip-git-repo-check \
  -o "$(cygpath -w "$result")" - >/dev/null 2>"$log"; then
  if [ ! -s "$result" ]; then
    rm -f "$result"
    echo "codexは成功を返したが、レビュー本文が空だった" >&2
    tail -n 40 "$log" >&2
    exit 1
  fi
  result_id=$(head -n 1 "$result" | tr -d '\r')
  if [ "$result_id" != "$review_id" ]; then
    echo "warning: 結果の1行目が識別子と一致しない（$result_id）。依頼文が正しく渡ったか、本文で確認する"
  fi
  echo "result: $(cygpath -w "$result")"
  exit 0
else
  status=$?
  rm -f "$result"
  tail -n 40 "$log" >&2
  exit "$status"
fi
