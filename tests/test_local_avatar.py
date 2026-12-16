"""The optional, owner-supplied PMX is never an intranet static directory."""

from annie_web.local_avatar import avatar_router
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_anna_loopback_only_and_allowlisted_paths(tmp_path):
    model = tmp_path / "sidecars" / "安娜"
    textures = model / "textures"
    textures.mkdir(parents=True)
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 43210))
    listing = "/api/local-avatar/models"
    asset = "/api/local-avatar/asset/"
    assert local.get(listing).json() == []
    for name in ("anna.pmx", "anna_二阶段.pmx", "private.pmx"):
        (model / name).write_bytes(b"sample")
    (textures / "face+.png").write_bytes(b"png")
    assert local.get(listing).json() == ["anna.pmx", "anna_二阶段.pmx"]
    assert local.get(asset + "anna_二阶段.pmx").content == b"sample"
    assert local.get(asset + "face%2B.png").content == b"png"
    for denied in ("private.pmx", "Readme.txt", "..%5Cprivate.png", "x%2Fface.png", ".env"):
        assert local.get(asset + denied).status_code == 404
    for headers in ({"origin": "http://attacker.invalid"}, {"host": "not-local.test"},
                    {"sec-fetch-site": "cross-site"}, {"x-forwarded-for": "192.0.2.1"}):
        assert local.get(listing, headers=headers).json() == []
        assert local.get(asset + "anna.pmx", headers=headers).status_code == 404
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.1", 12345))
    assert remote.get(listing).json() == []
    assert remote.get(asset + "anna.pmx").status_code == 404


def test_anna_linked_file_cannot_leave_user_model_folder(tmp_path):
    model = tmp_path / "sidecars" / "安娜"
    model.mkdir(parents=True)
    private = tmp_path / "private"
    private.write_text("private")
    try:
        (model / "anna.pmx").symlink_to(private)
    except OSError:
        import pytest
        pytest.skip("host cannot create symbolic links")
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost", client=("::1", 4500))
    assert local.get("/api/local-avatar/models").json() == []
    assert local.get("/api/local-avatar/asset/anna.pmx").status_code == 404
