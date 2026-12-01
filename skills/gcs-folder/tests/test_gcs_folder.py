"""Correctness tests for gcs-folder, on an in-memory bucket."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import load_skill, run_skill
from weather_skills_core import DataError, UsageError


class ApiError(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


class Listing(list):
    """A list that can carry the ``pages`` / ``prefixes`` of a GCS listing."""


@pytest.fixture
def fails(capsys):
    """Expect a skill to exit with an error's code and a message on stderr."""

    @contextmanager
    def expect(error, match):
        with pytest.raises(SystemExit) as exit_info:
            yield
        assert exit_info.value.code == error.exit_code
        assert match in capsys.readouterr().err

    return expect


class FakeClient:
    """The part of storage.Client the skill uses, over a ``{name: bytes}`` dict."""

    def __init__(self, objects=(), fail=None):
        self.objects = {name: b"x" * 10 for name in objects}
        self.fail = fail  # key whose upload raises
        self.order = []

    def _blob(self, name):
        return SimpleNamespace(
            name=name, size=len(self.objects[name]), updated=datetime(2026, 11, 1, tzinfo=UTC)
        )

    def list_blobs(self, bucket, prefix="", delimiter=None):
        if bucket == "missing":
            raise ApiError(404)
        if bucket == "private":
            raise ApiError(403)
        names, prefixes = [], set()
        for name in sorted(self.objects):
            if not name.startswith(prefix):
                continue
            rest = name[len(prefix) :]
            if delimiter and delimiter in rest:
                prefixes.add(prefix + rest.split(delimiter)[0] + delimiter)
            else:
                names.append(name)

        page = Listing(self._blob(n) for n in names)
        page.prefixes = prefixes
        result = Listing(page)
        result.pages = [page]
        return result

    def bucket(self, name):
        def upload_from_filename(key, path, checksum, if_generation_match):
            if key == self.fail:
                raise ApiError(503)
            if if_generation_match == 0 and key in self.objects:
                raise ApiError(412)
            self.objects[key] = Path(path).read_bytes()
            self.order.append(key)

        return SimpleNamespace(
            get_blob=lambda key: self._blob(key) if key in self.objects else None,
            blob=lambda key: SimpleNamespace(
                upload_from_filename=lambda path, **kw: upload_from_filename(key, path, **kw)
            ),
        )


@pytest.fixture
def lister(monkeypatch):
    mod = load_skill("gcs-folder", "list")

    def run(client, *argv):
        monkeypatch.setattr(mod, "_client", lambda: client)
        run_skill(mod.list_folder, *argv)

    return run


@pytest.fixture
def uploader(monkeypatch):
    mod = load_skill("gcs-folder", "upload")

    def run(client, *argv):
        monkeypatch.setattr(mod, "_client", lambda: client)
        run_skill(mod.upload, *[str(a) for a in argv])

    return run


@pytest.fixture
def store(tmp_path):
    """A folder shaped like a Zarr store."""
    root = tmp_path / "fc.zarr"
    (root / "tp" / "c").mkdir(parents=True)
    (root / "zarr.json").write_text("{}")
    (root / "tp" / "zarr.json").write_text("{}")
    (root / "tp" / "c" / "0").write_bytes(b"chunk")
    return root


OBJECTS = ("top.txt", "a/b/deep.txt", "a/one.png", "a/x.zarr/zarr.json", "a/x.zarr/tp/c/0", "ab/z")


def test_list_direct_contents(lister, capsys):
    lister(FakeClient(OBJECTS), "gs://bkt")
    assert capsys.readouterr().out.splitlines() == [
        "gs://bkt/",
        "  a/",
        "  ab/",
        "  top.txt  (10 B, 2026-11-01)",
    ]


def test_list_depth_keeps_zarr_as_one_entry(lister, capsys):
    lister(FakeClient(OBJECTS), "gs://bkt/a/", "--depth", "5", "--format", "json")
    entries = json.loads(capsys.readouterr().out)
    assert [(e["type"], e["uri"], e["level"]) for e in entries] == [
        ("folder", "gs://bkt/a/b", 1),
        ("file", "gs://bkt/a/b/deep.txt", 2),
        ("zarr", "gs://bkt/a/x.zarr", 1),
        ("file", "gs://bkt/a/one.png", 1),
    ]
    assert entries[1]["size"] == 10 and entries[1]["updated"] == "2026-11-01T00:00:00Z"


def test_list_inside_a_zarr(lister, capsys):
    lister(FakeClient(OBJECTS), "gs://bkt/a/x.zarr")
    assert "zarr.json" in capsys.readouterr().out


@pytest.mark.parametrize("limit,truncated", [(2, True), (3, False)])
def test_list_max_entries(lister, capsys, limit, truncated):
    lister(FakeClient(OBJECTS), "gs://bkt", "--max-entries", str(limit))
    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == 1 + limit
    assert ("Stopped at" in captured.err) is truncated


def test_list_placeholder_folder_is_empty_not_missing(lister, capsys):
    # "new-x" sorts before "new/", so a first-match lookup would miss the folder.
    lister(FakeClient(["new/", "new-x"]), "gs://bkt/new")
    assert capsys.readouterr().out == "gs://bkt/new/\n"


@pytest.mark.parametrize(
    "uri,error,match",
    [
        ("gs://bkt/nope", DataError, "nothing at"),
        ("gs://bkt/top.txt", UsageError, "is a file"),
        ("gs://missing", DataError, "does not exist"),
        ("gs://private", DataError, "access denied"),
        ("s3://bkt", UsageError, "not a gs://"),
        ("gs://bkt/a//b", UsageError, "empty"),
        ("gs://bkt/../b", UsageError, "empty"),
    ],
)
def test_list_errors(fails, lister, uri, error, match):
    with fails(error, match):
        lister(FakeClient(OBJECTS), uri)


def test_upload_file_and_folder(uploader, tmp_path, capsys):
    (tmp_path / "map.png").write_bytes(b"png")
    (tmp_path / "out" / "sub").mkdir(parents=True)
    (tmp_path / "out" / "sub" / ".hidden").write_bytes(b"h")
    client = FakeClient()
    uploader(client, tmp_path / "map.png", tmp_path / "out", "--dest", "gs://bkt/brief/")
    assert client.objects == {"brief/map.png": b"png", "brief/out/sub/.hidden": b"h"}
    assert capsys.readouterr().out.split() == ["gs://bkt/brief/map.png", "gs://bkt/brief/out"]


def test_upload_to_bucket_root(uploader, tmp_path):
    (tmp_path / "a.txt").write_bytes(b"a")
    client = FakeClient()
    uploader(client, tmp_path / "a.txt", "--dest", "gs://bkt")
    assert list(client.objects) == ["a.txt"]


def test_zarr_root_metadata_goes_last(uploader, store):
    client = FakeClient()
    uploader(client, store, "--dest", "gs://bkt/d")
    assert client.order[-1] == "d/fc.zarr/zarr.json"
    assert len(client.order) == 3


def test_existing_object_stops_the_whole_upload(fails, uploader, tmp_path):
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_bytes(b"new")
    client = FakeClient(["d/b.txt", "d/b.txt.bak"])
    args = (tmp_path / "a.txt", tmp_path / "b.txt", "--dest", "gs://bkt/d")
    with fails(DataError, "already there: gs://bkt/d/b.txt"):
        uploader(client, *args)
    assert client.order == []
    uploader(client, *args, "--overwrite")
    assert client.objects["d/b.txt"] == b"new"
    assert client.objects["d/b.txt.bak"] == b"x" * 10


def test_similar_names_do_not_clash(uploader, tmp_path):
    (tmp_path / "b.txt").write_bytes(b"new")
    client = FakeClient(["d/b.txt.bak", "other/b.txt"])
    uploader(client, tmp_path / "b.txt", "--dest", "gs://bkt/d")
    assert client.order == ["d/b.txt"]


def test_zarr_overwrite_refuses_to_mix_stores(fails, uploader, store):
    client = FakeClient(["d/fc.zarr/zarr.json", "d/fc.zarr/old/c/0"])
    with fails(DataError, "already there"):
        uploader(client, store, "--dest", "gs://bkt/d")
    with fails(DataError, "mix two stores"):
        uploader(client, store, "--dest", "gs://bkt/d", "--overwrite")
    assert client.order == []


def test_dry_run_sends_nothing(uploader, store, capsys):
    client = FakeClient()
    uploader(client, store, "--dest", "gs://bkt/d", "--dry-run")
    captured = capsys.readouterr()
    assert client.order == []
    assert "Would upload 3 files" in captured.err


def test_failed_upload_leaves_store_without_root_metadata(fails, uploader, store):
    client = FakeClient(fail="d/fc.zarr/tp/c/0")
    with fails(DataError, "--overwrite to complete"):
        uploader(client, store, "--dest", "gs://bkt/d")
    assert "d/fc.zarr/zarr.json" not in client.objects
    client.fail = None
    uploader(client, store, "--dest", "gs://bkt/d", "--overwrite")
    assert "d/fc.zarr/zarr.json" in client.objects


def test_object_created_during_upload_is_kept(fails, uploader, tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_bytes(b"new")
    client = FakeClient(["d/a.txt"])
    monkeypatch.setattr(client, "list_blobs", lambda *a, **k: [])
    with fails(DataError, "not replaced"):
        uploader(client, tmp_path / "a.txt", "--dest", "gs://bkt/d")
    assert client.objects["d/a.txt"] == b"x" * 10


def test_upload_usage_errors(fails, uploader, tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "x").mkdir()
    for folder in (tmp_path, tmp_path / "x"):
        (folder / "a.txt").write_bytes(b"a")
    client = FakeClient()
    with fails(UsageError, "does not exist"):
        uploader(client, tmp_path / "nope", "--dest", "gs://bkt")
    with fails(UsageError, "no files"):
        uploader(client, tmp_path / "empty", "--dest", "gs://bkt")
    with fails(UsageError, "same name"):
        uploader(client, tmp_path / "a.txt", tmp_path / "x" / "a.txt", "--dest", "gs://bkt")
    with fails(UsageError, "not a gs://"):
        uploader(client, tmp_path / "a.txt", "--dest", "bkt/d")


def test_symlink_inside_a_folder_is_refused(fails, uploader, tmp_path):
    (tmp_path / "secret.txt").write_bytes(b"s")
    (tmp_path / "out").mkdir()
    try:
        (tmp_path / "out" / "link.txt").symlink_to(tmp_path / "secret.txt")
    except OSError:
        pytest.skip("cannot create symlinks here")
    with fails(UsageError, "symbolic link"):
        uploader(FakeClient(), tmp_path / "out", "--dest", "gs://bkt")


@pytest.mark.parametrize("bucket,match", [("missing", "does not exist"), ("private", "denied")])
def test_upload_bucket_errors(fails, uploader, tmp_path, bucket, match):
    (tmp_path / "a.txt").write_bytes(b"a")
    with fails(DataError, match):
        uploader(FakeClient(), tmp_path / "a.txt", "--dest", f"gs://{bucket}/d")


_USER_KEY = {
    "type": "authorized_user",
    "client_id": "id",
    "client_secret": "SECRET",
    "refresh_token": "SECRET",
}


@pytest.mark.parametrize("script", ["list", "upload"])
def test_authorized_user_secret(monkeypatch, script):
    monkeypatch.setenv("GCLOUD_SERVICE_CREDENTIALS", json.dumps(_USER_KEY))
    creds = load_skill("gcs-folder", script)._credentials()
    assert creds.refresh_token == "SECRET"
    assert creds.scopes is None


@pytest.mark.parametrize("script", ["list", "upload"])
@pytest.mark.parametrize(
    "raw",
    [
        "not json SECRET",
        "[]",
        '{"type": "service_account", "private_key": "SECRET"}',
        json.dumps({k: v for k, v in _USER_KEY.items() if k != "client_id"}),
        '{"type": "external_account", "credential_source": {"url": "http://SECRET"}}',
    ],
)
def test_unusable_secret_is_refused_and_not_shown(monkeypatch, script, raw):
    monkeypatch.setenv("GCLOUD_SERVICE_CREDENTIALS", raw)
    with pytest.raises(DataError, match="does not hold a valid") as exc_info:
        load_skill("gcs-folder", script)._credentials()
    assert "SECRET" not in str(exc_info.value)
