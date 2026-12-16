"""Local-only, read-only preview of the owner's optional Anna files."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

_MODELS = ("anna.pmx", "anna_二阶段.pmx")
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
    base = root / "sidecars" / "安娜"

    def exists(path: Path) -> bool:
        return (path.is_file() and not path.is_symlink() and not path.parent.is_symlink()
                and not base.is_symlink() and not base.parent.is_symlink()
                and path.resolve().is_relative_to(base.resolve()))

    @router.get("/models")
    def models(request: Request):
        names = [name for name in _MODELS if _local(request) and exists(base / name)]
        return JSONResponse(names, headers=_HEADERS)

    @router.get("/asset/{name}")
    def asset(request: Request, name: str):
        # Do not mount sidecars or accept a caller-supplied path. PMX files are never in dist.
        if not _local(request) or any(c in name for c in "/\\:\x00"):
            raise HTTPException(404)
        if name in _MODELS:
            path = base / name
        elif name.lower().endswith(".png") and not name.startswith("."):
            path = base / "textures" / name
        else:
            raise HTTPException(404)
        if not exists(path):
            raise HTTPException(404)
        return FileResponse(path, headers=_HEADERS)

    return router
