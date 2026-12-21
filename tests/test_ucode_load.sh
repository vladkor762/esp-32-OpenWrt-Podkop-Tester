#!/bin/sh
# Requires ucode with its fs extension. Does not read credentials or call the handler.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
"${UCODE_BIN:-ucode}" -L "$root/router/luci-root/usr/share/ucode" -e '
const handler = require("luci.testertool_secrets");
assert(type(handler.reveal) == "function", "LuCI action does not export reveal");
'
printf '%s\n' 'TesterTool native LuCI module load: OK'
