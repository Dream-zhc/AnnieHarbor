"""Local-only, read-only preview of the owner's optional local avatar files (PMX, GLB and VRM)."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

_MODELS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    ("anna.pmx", (("安娜", "anna.pmx"),)),
    ("anna_二阶段.pmx", (("安娜", "anna_二阶段.pmx"),)),
    ("现代都市真实弱音拖鞋_1.pmx", (("现代都市真实弱音拖鞋", "现代都市真实弱音拖鞋_1.pmx"),)),
    ("mpfb.glb", (("ARKit模型", "mpfb.glb"),)),
    ("PS_Female.vrm", (("ARKit模型", "PS_Female.vrm"),)),
    ("brunette.glb", (("ARKit模型", "brunette.glb"),)),
    ("avaturn.glb", (("ARKit模型", "avaturn.glb"),)),
    ("Firefly.vrm", (("ARKit模型", "Firefly.vrm"),)),
    ("Sora05.glb", (("ARKit模型", "Sora05.glb"),)),
    ("Lily-ARKit.glb", (("ARKit模型", "Lily-ARKit.glb"),)),
    ("Sherry.vrm", (("ARKit模型", "Sherry.vrm"),)),
    ("Ema.pmx", (("樱羽艾玛", "Ema.pmx"),)),
    (
        "BlueMaid-Lite.glb",
        (
            ("BlueMaid", "BlueMaid-6.2", "BlueMaid-Lite.glb"),
            ("BlueMaid", "BlueMaid-Lite.glb"),
        ),
    ),
)
# PMX diffuse maps each model may reference: folder -> (subfolders, extensions). Never other files.
_TEXTURES = {
    "anna.pmx": ("安娜", ("textures",), (".png",)),
    "anna_二阶段.pmx": ("安娜", ("textures",), (".png",)),
    "现代都市真实弱音拖鞋_1.pmx": ("现代都市真实弱音拖鞋", ("textures", "spa"), (".png", ".jpg", ".jpeg")),
    "Ema.pmx": ("樱羽艾玛", ("Texture", "texture"), (".png",)),
}
_HEADERS = {"Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff"}


def _local(request: Request) -> bool:
    return bool(request.client and request.client.host in {"127.0.0.1", "::1"}
                and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
                and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
                and request.headers.get("origin", str(request.base_url).rstrip("/"))
                == str(request.base_url).rstrip("/")
                and not any(k in request.headers for k in ("forwarded", "x-forwarded-for", "x-real-ip")))


def avatar_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/local-avatar", include_in_schema=False)
    sidecars = root / "sidecars"

    def safe_file(base: Path, path: Path) -> bool:
        if not path.is_file() or path.is_symlink() or base.is_symlink() or sidecars.is_symlink():
            return False
        cur = path.parent
        while cur != base and cur != cur.parent:
            if cur.is_symlink():
                return False
            cur = cur.parent
        return cur == base and path.resolve().is_relative_to(base.resolve())

    def resolve_model(name: str) -> Path | None:
        for model_name, candidates in _MODELS:
            if model_name != name:
                continue
            for rel in candidates:
                base = sidecars / rel[0]
                path = sidecars.joinpath(*rel)
                if safe_file(base, path):
                    return path
        return None

    @router.get("/models")
    def models(request: Request):
        if not _local(request):
            return JSONResponse([], headers=_HEADERS)
        names = [name for name, _ in _MODELS if resolve_model(name) is not None]
        return JSONResponse(names, headers=_HEADERS)

    @router.get("/asset/{name}")
    def asset(request: Request, name: str, model: str = "anna.pmx", folder: str = "textures"):
        # Do not mount sidecars or accept a caller-supplied path. Model files are never in dist.
        if not _local(request) or any(c in name for c in "/\\:\x00"):
            raise HTTPException(404)
        path = resolve_model(name)
        if path is not None:
            media = "model/gltf-binary" if name.lower().endswith((".glb", ".vrm")) else None
            return FileResponse(path, headers=_HEADERS, media_type=media)
        allowed = _TEXTURES.get(model)
        if allowed and resolve_model(model) is not None and not name.startswith("."):
            base_name, folders, suffixes = allowed
            base = sidecars / base_name
            tex = base / folder / name
            if folder in folders and name.lower().endswith(suffixes) and safe_file(base, tex):
                return FileResponse(tex, headers=_HEADERS)
        raise HTTPException(404)

    return router
