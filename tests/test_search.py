import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from masha.search import parse_bing, _host_is_public

SAMPLE = '''
<li class="b_algo"><h2><a href="https://docs.python.org/3/library/asyncio-task.html">asyncio docs</a></h2>
<p>Coroutines and Tasks <strong>timeout</strong> handling.</p></li>
<li class="b_algo"><h2><a href="https://example.com/x">Example</a></h2><p>snippet two</p></li>
'''

def main():
    r = parse_bing(SAMPLE)
    assert len(r) == 2 and r[0]["title"] == "asyncio docs", r
    assert "timeout" in r[0]["snippet"]
    assert not _host_is_public("169.254.169.254")
    assert not _host_is_public("127.0.0.1")
    assert not _host_is_public("10.0.0.4")
    assert not _host_is_public("localhost")
    print("search: all passed")
    return 0

if __name__ == "__main__":
    sys.exit(main())
