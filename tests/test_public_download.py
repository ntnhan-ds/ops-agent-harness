import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from download_data import prepare, fetch


def test_public_download(tmp_path):
    def handler(request):
        assert request.url.params['dataset'].endswith('smoltrace-incident-management-tasks')
        return httpx.Response(200, json={'num_rows_total': 2, 'rows': [
            {'row_idx': 0, 'row': {'id': 'a', 'prompt': 'Create incident', 'expected_tool': 'create_incident'}},
            {'row_idx': 1, 'row': {'id': 'b', 'prompt': 'Page team', 'expected_tool': 'page_oncall'}}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        manifest = prepare(tmp_path, client)
    assert manifest['selected_rows'] == 1
    assert sum(manifest['counts'].values()) == 502
    assert (tmp_path / 'external/smoltrace_create_incident.jsonl').exists()


def test_incomplete_page():
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={'num_rows_total': 2, 'rows': []}))) as client:
        with pytest.raises(ValueError):
            fetch(client)
