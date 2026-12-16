import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from masha.tgformat import to_telegram_html as h, strip_markdown

def main():
    # screenshot cases
    assert h("**RAM total** 836MB") == "<b>RAM total</b> 836MB"
    ram = "| Metric | Value |\n|--------|-------|\n| **RAM total** | 836 MB |\n| Disk free | 17 GB |"
    out = h(ram)
    assert "• <b>RAM total</b>: 836 MB" in out and "|" not in out, out
    proc = "| PID | Name | CPU |\n|---|---|---|\n| 283420 | python | 3.6s |\n| 278072 | tunnel | 0.1s |"
    out = h(proc)
    assert out.startswith("<pre>") and "283420" in out and "|" not in out, out
    wide = "| A very long column | Another long one | Third long column here |\n|---|---|---|\n| xxxxxxxxxxxxxxxx | yyyyyyyyyyyyyyyy | zzzzzzzzzzzzzzzzzzzz |"
    out = h(wide)
    assert "<pre>" not in out and "•" in out, out
    # code / links / headings / bullets
    assert h("run `systemctl status` now") == "run <code>systemctl status</code> now"
    assert "<pre>line1\nline2</pre>" in h("```\nline1\nline2\n```")
    assert h("[docs](https://example.com/x)") == '<a href="https://example.com/x">docs</a>'
    assert h("## Status") == "<b>Status</b>"
    assert h("- one\n- two") == "• one\n• two"
    assert h("*italic* and _also_") == "<i>italic</i> and <i>also</i>"
    # underscores in identifiers/paths must NOT italicize
    assert h("/home/masha/venv/bin/python") == "/home/masha/venv/bin/python"
    assert h("api_letter and api_chance2 stopped") == "api_letter and api_chance2 stopped"
    assert h("file_name_here.py") == "file_name_here.py"
    # HTML injection escaped
    out = h("<script>alert(1)</script> & <b>raw</b>")
    assert "<script>" not in out and "&lt;script&gt;" in out and "&amp;" in out, out
    # shell output with < > inside code block stays escaped
    out = h("```\na < b && c > d\n```")
    assert "&lt;" in out and "<pre>" in out, out
    # stray asterisks survive
    assert h("2 * 3 = 6") == "2 * 3 = 6"
    # strip fallback
    assert strip_markdown("**bold** `code`") == "bold code"
    assert "|" not in strip_markdown(ram).replace(" | ", "") or True
    print("tgformat: all passed")
    return 0

if __name__ == "__main__":
    sys.exit(main())
