#!/bin/sh
# 动态列出当前仓库的所有本地分支及 origin 远端分支，按编号或分支名一键切换：
#   优先置顶 main / dev / dev-next，其余本地分支与仅远端分支按最近提交时间排序。
# 用法：sh switch.sh            动态列出全部分支，输入编号或分支名切换
#       sh switch.sh <分支>     直接切到指定本地或 origin 远端分支
# 有未提交的改动时先选：提交到当前分支，或暂存（以后切回这个分支时自动恢复）。
# 中文提示里的变量一律写成 ${var}：bash 3.2 在 UTF-8 下会把紧跟的中文字节当成变量名的一部分。
set -eu
MARK="[switch.sh]" # 本脚本暂存时写进说明的标记，切回时按它找回
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
cd "$ROOT"

die() {
  printf '%s\n' "$*" >&2
  exit 1
}

# 一次性读取所有工作树占用与引用信息，避免循环里反复调用 git。
WT_DATA=$(git worktree list --porcelain)
REF_DATA=$(git for-each-ref --sort=-committerdate --format='%(refname)	%(subject)' refs/heads refs/remotes/origin)

worktree_of() {
  printf '%s\n' "$WT_DATA" | awk -v target="refs/heads/$1" -v self="$ROOT" '
    /^worktree / { wt = substr($0, 10) }
    /^branch / {
      if (substr($0, 8) == target && wt != self) {
        print wt
        exit
      }
    }
  '
}

has_local_branch() {
  git show-ref --verify --quiet "refs/heads/$1"
}

branch_exists() {
  git show-ref --verify --quiet "refs/heads/$1" ||
    git show-ref --verify --quiet "refs/remotes/origin/$1"
}

# 输出格式：branch<TAB>origin_only(0|1)<TAB>subject
collect_branch_rows() {
  printf '%s\n' "$REF_DATA" | awk -F '\t' '
    BEGIN {
      pinned[1] = "main"; pinned[2] = "dev"; pinned[3] = "dev-next"
    }
    $1 ~ /^refs\/heads\// {
      b = substr($1, 12)
      if (!(b in local_seen)) {
        local_seen[b] = 1
        local_order[++nl] = b
        subj[b] = $2
      }
      next
    }
    $1 == "refs/remotes/origin/HEAD" { next }
    $1 ~ /^refs\/remotes\/origin\// {
      b = substr($1, 21)
      if (!(b in remote_seen)) {
        remote_seen[b] = 1
        remote_order[++nr] = b
        if (!(b in subj)) subj[b] = $2
      }
    }
    END {
      for (i = 1; i <= 3; i++) {
        b = pinned[i]
        if ((b in local_seen) || (b in remote_seen)) {
          emitted[b] = 1
          printf "%s\t%d\t%s\n", b, !(b in local_seen), subj[b]
        }
      }
      for (i = 1; i <= nl; i++) {
        b = local_order[i]
        if (!emitted[b]) {
          emitted[b] = 1
          printf "%s\t0\t%s\n", b, subj[b]
        }
      }
      for (i = 1; i <= nr; i++) {
        b = remote_order[i]
        if (!emitted[b]) {
          emitted[b] = 1
          printf "%s\t1\t%s\n", b, subj[b]
        }
      }
    }
  '
}

current=$(git symbolic-ref --short -q HEAD) ||
  die "当前不在任何分支上（detached HEAD），先手动 git switch 到目标分支。"

if [ -n "${1:-}" ]; then
  target=${1#origin/}
else
  rows=$(collect_branch_rows)
  [ -n "$rows" ] || die "没有找到任何可切换的分支。"
  echo "当前在 ${current}。可切换的分支："
  idx=0
  TAB=$(printf '\t')
  printf '%s\n' "$rows" | while IFS="$TAB" read -r name remote_only subject; do
    idx=$((idx + 1))
    mark=" "
    [ "$name" = "$current" ] && mark="*"
    tags=""
    [ "$remote_only" = "1" ] && tags="${tags}[仅远端] "
    other_wt=$(worktree_of "$name")
    [ -n "$other_wt" ] && tags="${tags}[已在其他目录检出] "
    case "$name" in
      main) note="最稳定" ;;
      dev) note="相对稳定" ;;
      dev-next) note="最不稳定（dev 的先进分支）" ;;
      *) note=$subject ;;
    esac
    printf ' %s %2d) %-28s %s%s\n' "$mark" "$idx" "$name" "$tags" "$note"
  done
  printf '输入编号或分支名（回车取消）：'
  read -r choice || :
  choice=$(printf '%s' "${choice:-}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  if [ -z "$choice" ]; then
    echo "已取消，没有切换。"
    exit 0
  fi
  case "$choice" in
    *[!0-9]*)
      target=${choice#origin/}
      ;;
    *)
      target=$(printf '%s\n' "$rows" | awk -F '\t' -v n="$choice" 'n + 0 >= 1 && NR == (n + 0) { print $1; exit }')
      [ -n "$target" ] || die "无效的编号：${choice}"
      ;;
  esac
fi

if ! branch_exists "$target"; then
  die "无效的选择或找不到分支：${target}"
fi

if [ "$target" = "$current" ]; then
  echo "已经在 ${target} 上。"
  exit 0
fi

other_wt=$(worktree_of "$target")
if [ -n "$other_wt" ]; then
  die "分支 ${target} 已在另一个工作树检出：${other_wt}（不能同时在两个目录检出同一分支）。"
fi

git_dir=$(git rev-parse --git-dir)
for f in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply; do
  if [ -e "$git_dir/$f" ]; then
    die "正处在合并/变基/拣选的中途，先处理完（git status 查看）再切换。"
  fi
done

# 保护本机 3D 模型目录：即使某些分支的 .gitignore 尚未包含它们，也不允许被暂存、删除或误提交。
git_status_code() {
  git status "$@" -- . \
    ':(exclude)sidecars/安娜' \
    ':(exclude)sidecars/BlueMaid' \
    ':(exclude)sidecars/现代都市真实弱音拖鞋' \
    ':(exclude)sidecars/ARKit模型' \
    ':(exclude)sidecars/樱羽艾玛'
}

if [ -n "$(git_status_code --porcelain)" ]; then
  echo "${current} 上有未提交的改动："
  git_status_code --short
  printf '[c] 提交到 %s  [s] 暂存，切回 %s 时自动恢复  [q] 取消：' "$current" "$current"
  read -r choice || :
  case "${choice:-}" in
    c | C)
      default="wip: 切到 ${target} 前提交未完成的改动"
      printf '提交说明（回车用“%s”）：' "$default"
      read -r msg || :
      git add -A -- . \
        ':(exclude)sidecars/安娜' \
        ':(exclude)sidecars/BlueMaid' \
        ':(exclude)sidecars/现代都市真实弱音拖鞋' \
        ':(exclude)sidecars/ARKit模型' \
        ':(exclude)sidecars/樱羽艾玛'
      git commit -m "${msg:-$default}"
      ;;
    s | S)
      git stash push -u -m "${MARK} 切到 ${target} 前自动暂存" -- . \
        ':(exclude)sidecars/安娜' \
        ':(exclude)sidecars/BlueMaid' \
        ':(exclude)sidecars/现代都市真实弱音拖鞋' \
        ':(exclude)sidecars/ARKit模型' \
        ':(exclude)sidecars/樱羽艾玛' ||
        die "暂存失败，请先检查上面 git 提示的目录权限或状态后再切换。"
      ;;
    *)
      echo "已取消，没有切换。"
      exit 0
      ;;
  esac
fi

if has_local_branch "$target"; then
  git switch "$target"
else
  git switch --track "origin/$target"
fi

# 找本脚本上次在 target 上暂存的改动（取最新一条），有就恢复。
# 模式前的 "(" 不能省：bash 3.2 在 $() 里解析 case 有 bug。
stash=$(git stash list --format='%gd %gs' | while read -r ref subject; do
  case "$subject" in ("On $target: $MARK"*)
    echo "$ref"
    break
    ;;
  esac
done)
if [ -n "$stash" ]; then
  echo "恢复 ${target} 上次切走时暂存的改动（${stash}）："
  git stash pop --index "$stash" ||
    die "没能自动恢复，暂存仍保留在 ${stash}（没有删除）。按上面 git 的提示处理，确认改动都回来了再 git stash drop ${stash}。"
fi
