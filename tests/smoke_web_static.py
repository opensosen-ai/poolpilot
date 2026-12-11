#!/usr/bin/env python3
"""Static checks on the web console's inline JS and DOM wiring.

The page is one big HTML string, so a broken edit can leave orphaned JS that
only fails in the browser. This catches that without a browser.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import webui  # noqa: E402

html = webui.INDEX_HTML

# 1) every $('id') reference must have a matching element id
ids = set(re.findall(r'id="([^"]+)"', html))
refs = set(re.findall(r"\$\('([^']+)'\)", html))
missing = sorted(refs - ids)
assert not missing, f"missing element ids: {missing}"

# 2) the inline script must be syntactically valid
match = re.search(r"<script>(.*?)</script>", html, re.S)
assert match, "no <script> block found"
js = match.group(1)
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
    handle.write(js)
    js_path = handle.name

try:
    proc = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
    if proc.returncode != 0 and "not recognized" not in proc.stderr and "No such file" not in proc.stderr:
        raise AssertionError(f"inline JS syntax error:\n{proc.stderr}")
    node_checked = proc.returncode == 0
finally:
    Path(js_path).unlink(missing_ok=True)

# 3) braces must balance even without node
assert js.count("{") == js.count("}"), "unbalanced braces in inline JS"

# 4) each id referenced by addEventListener must exist
for target in re.findall(r"\$\('([^']+)'\)\.addEventListener", js):
    assert target in ids, f"addEventListener on missing id: {target}"

print(f"WEB STATIC OK (ids={len(ids)}, refs={len(refs)}, node_checked={node_checked})")
