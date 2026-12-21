"""Unit tests for sedna_fetch.main: every VCF is downloaded whole from GET .../genomic-data/{id}/vcf."""

import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sedna_fetch  # noqa: E402

VCF = b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n1\t10\t.\tA\tG\t.\tPASS\t.\tGT\t0/1\n"


class FakeResponse:
    def __init__(self, status=200, body=b"", json=None, disposition=None):
        self.status_code, self.ok, self.body, self._json = status, status < 400, body, json
        self.headers = {"Content-Disposition": disposition} if disposition else {}
        self.text = body.decode(errors="replace")

    def json(self):
        return self._json

    def iter_content(self, size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, routes):
        self.routes, self.headers, self.calls = routes, {}, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        for suffix, response in self.routes.items():
            if url.endswith(suffix):
                return response
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, **kwargs):  # the export task is gone: nothing may start one
        raise AssertionError(f"unexpected POST {url}")


def run(monkeypatch, tmp_path, routes, token=""):
    session = FakeSession(routes)
    monkeypatch.setattr(sedna_fetch.requests, "Session", lambda: session)
    argv = ["sedna_fetch", "--dataset-id", "ds-1", "--samples-out", str(tmp_path / "samples.tsv"), "--vcf-dir", str(tmp_path / "vcfs")]
    monkeypatch.setattr(sys, "argv", argv + (["--token", token] if token else []))
    sedna_fetch.main()
    return session


def routes(vcf_response):
    return {
        "/datasets/ds-1/dataset-samples": FakeResponse(json=[{"id": "S1", "country": "Canada"}]),
        "/datasets/ds-1/genomic-data": FakeResponse(json=[{"id": 7, "name": "CA", "assembly": None}]),
        "/datasets/ds-1/genomic-data/7/vcf": vcf_response,
    }


def test_every_vcf_is_downloaded_whole_and_written_as_plain_text(monkeypatch, tmp_path):
    response = FakeResponse(body=gzip.compress(VCF), disposition='attachment; filename="ds-1_7.vcf.gz"')

    session = run(monkeypatch, tmp_path, routes(response))

    assert (tmp_path / "vcfs" / "CA_7.vcf").read_bytes() == VCF
    assert (tmp_path / "samples.tsv").read_text().splitlines()[0] == "country\tid"
    assert not any("generate-vcf" in c or "/tasks/" in c for c in session.calls)


def test_a_token_goes_in_the_authorization_header(monkeypatch, tmp_path):
    session = run(monkeypatch, tmp_path, routes(FakeResponse(body=VCF)), token="abc")

    assert session.headers["Authorization"] == "Bearer abc"
    assert (tmp_path / "vcfs" / "CA_7.vcf").read_bytes() == VCF


def test_a_private_dataset_is_refused_to_a_user_who_is_not_an_administrator(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="only an administrator"):
        run(monkeypatch, tmp_path, routes(FakeResponse(status=403, body=b"denied")), token="abc")


def test_another_error_names_the_route_and_the_status(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="vcf -> 404"):
        run(monkeypatch, tmp_path, routes(FakeResponse(status=404, body=b"The VCF is not in the bucket")))
