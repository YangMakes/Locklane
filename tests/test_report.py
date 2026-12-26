import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from locklane.audit import read_trace
from locklane.model import Failure
from locklane.report import encode, export, render

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


@pytest.mark.parametrize("name", ["mixed", "convoy"])
def test_export_contains_the_verified_observations(name):
    source = read_trace(EXAMPLES / f"{name}.jsonl")
    html = render(source)
    data = re.search(r'<script id="data" type="application/json">(.*?)</script>', html)
    payload = json.loads(data.group(1))
    assert payload["rows"] == source
    assert payload["summary"]["run"] == source[0]["run"]
    assert payload["summary"]["events"] == len(source)
    assert "connect-src 'none'" in html and "<script src" not in html
    assert all("/* " + k + " */" not in html for k in ("DATA", "VIEW", "PLOT", "STYLE"))


def test_data_cannot_close_a_script_or_start_markup():
    hostile = "</ScRiPt><script>alert(1)</script>\u2028\u2029&#65308;"
    blob = encode({"text": hostile})
    assert all(c not in blob for c in "<>&\u2028\u2029")
    assert json.loads(blob) == {"text": hostile}


def test_bad_input_creates_no_report(tmp_path):
    source = tmp_path / "trace.jsonl"
    output = tmp_path / "broken.html"
    source.write_text('{"event":"fake"}')
    with pytest.raises(Failure):
        export(source, output)
    assert not output.exists()


def test_reports_never_overwrite_and_need_no_sdk(tmp_path):
    source = EXAMPLES / "convoy.jsonl"
    dest = tmp_path / "new" / "report.html"
    subprocess.run(
        [sys.executable, "-S", "-m", "locklane", "report", str(source), "-o", str(dest)],
        cwd=ROOT,
        check=True,
    )
    expected = render(read_trace(source)).encode()
    assert dest.read_bytes() == expected
    with pytest.raises(FileExistsError):
        export(source, dest)
    assert dest.read_bytes() == expected


def test_download_matches_released_trace():
    source = EXAMPLES / "all.jsonl"
    published = ROOT / "docs" / "index.html"
    assert published.read_bytes() == render(read_trace(source)).encode()
