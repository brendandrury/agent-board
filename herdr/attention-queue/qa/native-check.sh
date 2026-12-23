#!/bin/sh
# macOS: the installed version's real checker, not a real window/layout.
# Intentionally fail closed if isolation is unavailable. No installs or daemons.
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd -P)
src=${1:-$here/../mod}
bundle="$HOME/Applications/Herdr.app"
tmp=$(mktemp -d)
tmp=$(cd "$tmp" && pwd -P)
trap 'rm -r "$tmp"' EXIT
mkdir "$tmp/mod" "$tmp/home" "$tmp/app"
cp "$src"/*.js "$src/mod.json" "$tmp/mod/"
profile='(version 1)
(allow default)
(deny process-fork)
(deny network*)
(deny file-write*)
(allow file-write* (subpath (param "QA")))
(deny file-read* (subpath (param "REAL_HOME")))
(allow file-read* (subpath (param "BUNDLE")) (subpath (param "QA")))'
cd "$tmp"
check(){
  env -i HOME="$tmp/home" HERDR_APP_HOME="$tmp/app" TMPDIR="$tmp" PATH=/usr/bin:/bin \
    /usr/bin/sandbox-exec -DQA="$tmp" -DREAL_HOME="$HOME" -DBUNDLE="$bundle" -p "$profile" \
    "$bundle/Contents/MacOS/Herdr" check "$tmp/mod"
}
echo 'Checking original staged pane (no edits).'
check
# The original fixture eagerly builds list/detail/response. Cover a second
# native input class, stacked width branch and held-delivery history too.
# Change only the disposable copy, and keep the real init() + render().
mv "$tmp/mod/main.js" "$tmp/mod/real.js"
cat > "$tmp/mod/main.js" <<'EOF'
import Pane from "./real.js";
export default class Sample extends Pane {
  init(p,cx) {
    super.init(p,cx);
    this.width = 386;
    const s = this.doc.streams[0];
    s.events.push({id:9, at:s.checked, ask:"-", kind:"reply", text:"Synthetic check",
      origin:"qa", delivery:"held"});
    this.pick(s,null,"schedule");
  }
}
EOF
echo 'Checking temporary synthetic narrow/scheduling/held-history branch.'
check
