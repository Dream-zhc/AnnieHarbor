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


def test_bluemaid_glb_allowlisted_loopback_and_blocks_blend_or_symlink(tmp_path):
    pack = tmp_path / "sidecars" / "BlueMaid" / "BlueMaid-6.2"
    pack.mkdir(parents=True)
    (pack / "BlueMaid-Lite.glb").write_bytes(b"glTF-sample")
    (pack / "BlueMaid.blend").write_bytes(b"secret-blend")
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 43211))
    assert local.get("/api/local-avatar/models").json() == ["BlueMaid-Lite.glb"]
    res = local.get("/api/local-avatar/asset/BlueMaid-Lite.glb")
    assert res.status_code == 200
    assert res.content == b"glTF-sample"
    assert res.headers["content-type"].startswith("model/gltf-binary")
    assert local.get("/api/local-avatar/asset/BlueMaid.blend").status_code == 404
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.9", 54321))
    assert remote.get("/api/local-avatar/models").json() == []
    assert remote.get("/api/local-avatar/asset/BlueMaid-Lite.glb").status_code == 404


def test_haku_pmx_serves_only_its_diffuse_maps_from_textures_and_spa(tmp_path):
    base = tmp_path / "sidecars" / "现代都市真实弱音拖鞋"
    (base / "textures").mkdir(parents=True)
    (base / "spa").mkdir()
    (base / "现代都市真实弱音拖鞋_1.pmx").write_bytes(b"haku")
    (base / "现代都市真实弱音运动休闲鞋_1.pmx").write_bytes(b"other")
    (base / "textures" / "Eyes Alt.jpg").write_bytes(b"jpg")
    (base / "spa" / "D1.png").write_bytes(b"png")
    (base / "spa" / "s.spa").write_bytes(b"sphere")
    (base / "读我.txt").write_text("readme")
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 43212))
    asset = "/api/local-avatar/asset/"
    haku = "?model=%E7%8E%B0%E4%BB%A3%E9%83%BD%E5%B8%82%E7%9C%9F%E5%AE%9E%E5%BC%B1%E9%9F%B3%E6%8B%96%E9%9E%8B_1.pmx"
    assert local.get("/api/local-avatar/models").json() == ["现代都市真实弱音拖鞋_1.pmx"]
    assert local.get(asset + "现代都市真实弱音拖鞋_1.pmx").content == b"haku"
    assert local.get(asset + "Eyes%20Alt.jpg" + haku).content == b"jpg"
    assert local.get(asset + "D1.png" + haku + "&folder=spa").content == b"png"
    for denied in ("现代都市真实弱音运动休闲鞋_1.pmx", "s.spa" + haku + "&folder=spa", "读我.txt" + haku,
                   "D1.png" + haku + "&folder=..", "D1.png" + haku + "&folder=tex", "Eyes%20Alt.jpg",
                   "Eyes%20Alt.jpg?model=anna.pmx"):
        assert local.get(asset + denied).status_code == 404, denied
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.9", 54322))
    assert remote.get(asset + "Eyes%20Alt.jpg" + haku).status_code == 404


def test_arkit_models_listed_and_vrm_served_as_gltf(tmp_path):
    base = tmp_path / "sidecars" / "ARKit模型"
    base.mkdir(parents=True)
    visible = ["mpfb.glb", "PS_Female.vrm", "Sora05.glb", "Lily-ARKit.glb"]
    hidden = ["Lily.glb", "Lily.humanoit", "Sora05-game.glb", "Sora05-Heather.humanoit"]
    for name in visible + hidden:
        (base / name).write_bytes(b"glTF")
    (base / "来源与许可.txt").write_text("licence")
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 43213))
    assert local.get("/api/local-avatar/models").json() == visible
    assert local.get("/api/local-avatar/asset/Sora05.glb").content == b"glTF"
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.9", 54322))
    assert remote.get("/api/local-avatar/asset/Sora05.glb").status_code == 404
    assert local.get("/api/local-avatar/asset/Lily-ARKit.glb").content == b"glTF"
    for name in hidden:
        assert local.get("/api/local-avatar/asset/" + name).status_code == 404
    res = local.get("/api/local-avatar/asset/PS_Female.vrm")
    assert res.content == b"glTF" and res.headers["content-type"].startswith("model/gltf-binary")
    assert local.get("/api/local-avatar/asset/brunette.glb").status_code == 404
    assert local.get("/api/local-avatar/asset/%E6%9D%A5%E6%BA%90%E4%B8%8E%E8%AE%B8%E5%8F%AF.txt").status_code == 404


def test_ema_pmx_serves_only_png_diffuse_maps_from_its_texture_folder(tmp_path):
    base = tmp_path / "sidecars" / "樱羽艾玛"
    (base / "Texture").mkdir(parents=True)
    (base / "Sphere").mkdir()
    (base / "Ema.pmx").write_bytes(b"ema")
    (base / "Texture" / "basecoloremma_head_texture.png").write_bytes(b"png")
    (base / "Sphere" / "hair.png").write_bytes(b"sphere")
    (base / "来源与许可.txt").write_text("licence")
    app = FastAPI()
    app.include_router(avatar_router(tmp_path))
    local = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 43214))
    asset = "/api/local-avatar/asset/"
    assert local.get("/api/local-avatar/models").json() == ["Ema.pmx"]
    assert local.get(asset + "Ema.pmx").content == b"ema"
    assert local.get(asset + "basecoloremma_head_texture.png?model=Ema.pmx&folder=Texture").content == b"png"
    for denied in ("hair.png?model=Ema.pmx&folder=Sphere", "basecoloremma_head_texture.png?model=Ema.pmx",
                   "%E6%9D%A5%E6%BA%90%E4%B8%8E%E8%AE%B8%E5%8F%AF.txt?model=Ema.pmx&folder=Texture",
                   "basecoloremma_head_texture.png?model=anna.pmx&folder=Texture"):
        assert local.get(asset + denied).status_code == 404, denied


def test_private_lan_and_avatar_studio_models_served_while_blocking_public_and_proxies(tmp_path):
    studio = tmp_path / "sidecars" / "ARKit模型" / "AvatarStudio-试用"
    studio.mkdir(parents=True)
    for name in ("Emma.glb", "Mei.glb", "Mia.glb", "Sophia.glb"):
        (studio / name).write_bytes(b"glTF-" + name.encode())
    (studio / "LICENSE").write_text("license")
    (studio / "来源与试用说明.txt").write_text("notes")

    app = FastAPI()
    app.include_router(avatar_router(tmp_path))

    lan = TestClient(app, base_url="http://192.168.1.47:8780", client=("192.168.1.25", 50001))
    assert lan.get("/api/local-avatar/models").json() == ["Emma.glb", "Mei.glb", "Mia.glb", "Sophia.glb"]
    res = lan.get("/api/local-avatar/asset/Emma.glb")
    assert res.status_code == 200
    assert res.content == b"glTF-Emma.glb"
    assert res.headers["content-type"].startswith("model/gltf-binary")
    assert "private" in res.headers["cache-control"] and "max-age=" in res.headers["cache-control"]
    assert lan.get("/api/local-avatar/asset/LICENSE").status_code == 404
    assert lan.get("/api/local-avatar/asset/%E6%9D%A5%E6%BA%90%E4%B8%8E%E8%AF%95%E7%94%A8%E8%AF%B4%E6%98%8E.txt").status_code == 404

    mdns = TestClient(app, base_url="http://annie-mac.local:8780", client=("10.0.0.12", 50002))
    assert mdns.get("/api/local-avatar/models").json() == ["Emma.glb", "Mei.glb", "Mia.glb", "Sophia.glb"]

    mapped = TestClient(app, base_url="http://192.168.1.47:8780", client=("::ffff:192.168.1.99", 50003))
    assert mapped.get("/api/local-avatar/asset/Sophia.glb").status_code == 200

    # Proxied, cross-site, public IP, and non-LAN hostnames remain blocked.
    assert lan.get("/api/local-avatar/asset/Emma.glb", headers={"x-forwarded-for": "192.168.1.25"}).status_code == 404
    assert lan.get("/api/local-avatar/asset/Emma.glb", headers={"sec-fetch-site": "cross-site"}).status_code == 404
    public_client = TestClient(app, base_url="http://192.168.1.47:8780", client=("8.8.8.8", 50004))
    assert public_client.get("/api/local-avatar/models").json() == []
    assert public_client.get("/api/local-avatar/asset/Emma.glb").status_code == 404
    public_host = TestClient(app, base_url="http://public.example.com:8780", client=("192.168.1.25", 50005))
    assert public_host.get("/api/local-avatar/models").json() == []

    # Explicit loopback-only toggle disables LAN clients immediately.
    strict_app = FastAPI()
    strict_app.include_router(avatar_router(tmp_path, allow_lan=False))
    strict_lan = TestClient(strict_app, base_url="http://192.168.1.47:8780", client=("192.168.1.25", 50006))
    assert strict_lan.get("/api/local-avatar/models").json() == []
    assert strict_lan.get("/api/local-avatar/asset/Emma.glb").status_code == 404
    strict_local = TestClient(strict_app, base_url="http://localhost:8780", client=("127.0.0.1", 50007))
    assert strict_local.get("/api/local-avatar/asset/Emma.glb").status_code == 200
