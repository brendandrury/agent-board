// The one shell script the Library runs, twice: `list` prints "mtime<TAB>size<TAB>kind<TAB>path"
// for every markdown file in the places below, `heads` prints each file's first 12 lines
// after a "\x1e<path>" line. Both only read: find, stat and awk. Nothing is written,
// nothing leaves the Mac. Places, as kind -> where:
//   reports   ~/wt/*.out/** (to depth 6), and ~/wt/*.md
//   notes     ~/wt/<worktree>/*.md except the boilerplate a repo carries
//   memory    ~/.claude*/memory, ~/.claude*/projects/*/memory (Claude Code's auto-memory, for
//             the default and any other config dir) and ~/.codex*/memories
// Links are not followed: not inside a root, and not on the way to a memory root either.
// stat -f is BSD stat: this is for macOS.
export const SCAN = String.raw`
mode=$1
TAB=$(printf '\t')
# Empty, or -H to read a root that is itself a link (only ~/wt, below).
FOLLOW=
emit() {
  kind=$1; dir=$2; depth=$3; shift 3
  [ -d "$dir" ] || return 0
  if [ "$mode" = list ]; then
    find $FOLLOW "$dir" -maxdepth "$depth" \( -name node_modules -o -name .git -o -name .venv -o -name __pycache__ \) -prune -o -type f -name '*.md' "$@" -exec stat -f "%m$TAB%z$TAB$kind$TAB%N" {} + 2>/dev/null
  else
    find $FOLLOW "$dir" -maxdepth "$depth" \( -name node_modules -o -name .git -o -name .venv -o -name __pycache__ \) -prune -o -type f -name '*.md' "$@" -exec awk 'FNR==1{printf "\036%s\n", FILENAME} FNR<=12{print substr($0,1,300)} FNR>12{nextfile}' {} + 2>/dev/null
  fi
}
for d in "$HOME"/wt/*.out; do emit reports "$d" 6 ! -path '*/repos/*' ! -path '*/.claude/*'; done
# ~/wt may be a link to a work folder elsewhere. The *.out glob above already goes through it,
# so read the top of ~/wt and its worktrees through it too (-H follows only the root itself).
FOLLOW=-H
emit reports "$HOME/wt" 1
emit notes "$HOME/wt" 2 -mindepth 2 ! -path '*.out/*' ! -name README.md ! -name AGENTS.md ! -name CLAUDE.md ! -name CHANGELOG.md ! -name CONTRIBUTING.md ! -name LICENSE.md ! -name SECURITY.md
FOLLOW=
# A memory root counts only if no folder on the way to it is a link: a linked profile or
# project would list the same notes twice, or notes from outside these folders.
for p in "$HOME"/.claude* "$HOME"/.codex*; do
  [ -d "$p" ] && [ ! -L "$p" ] || continue
  case "$p" in
    "$HOME"/.codex*) emit memory "$p/memories" 3 ;;
    *) emit memory "$p/memory" 3
       [ -d "$p/projects" ] && [ ! -L "$p/projects" ] || continue
       for q in "$p"/projects/*; do [ -d "$q" ] && [ ! -L "$q" ] && emit memory "$q/memory" 3; done ;;
  esac
done
true
`;
