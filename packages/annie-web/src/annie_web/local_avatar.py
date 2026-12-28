"""Local and private-LAN read-only preview of the owner's optional local avatar files (PMX, GLB and VRM)."""

import ipaddress
import os
import re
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
    ("Emma.glb", (("ARKit模型", "AvatarStudio-试用", "Emma.glb"),)),
    ("Mei.glb", (("ARKit模型", "AvatarStudio-试用", "Mei.glb"),)),
    ("Mia.glb", (("ARKit模型", "AvatarStudio-试用", "Mia.glb"),)),
    ("Sophia.glb", (("ARKit模型", "AvatarStudio-试用", "Sophia.glb"),)),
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
_LIST_HEADERS = {
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}
_ASSET_HEADERS = {
    "Cache-Control": "private, max-age=3600",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}
_LOOPBACK_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)
# Explicit RFC 1918 / RFC 3927 / RFC 4193 private LAN ranges; excludes RFC 5737 TEST-NET & public IPs.
_LAN_NETS = (
    *_LOOPBACK_NETS,
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
_MDNS_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local$", re.IGNORECASE)


def _ip_in_nets(raw: str | None, nets: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]) -> bool:
    if not raw:
        return False
    cleaned = raw.strip().strip("[]").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return any(ip in net for net in nets)


def _host_allowed(hostname: str | None, allow_lan: bool) -> bool:
    if not hostname:
        return False
    host = hostname.strip().lower()
    if host == "localhost" or _ip_in_nets(host, _LOOPBACK_NETS):
        return True
    if not allow_lan:
        return False
    return _ip_in_nets(host, _LAN_NETS) or bool(_MDNS_HOST_RE.match(host))


def _allowed_client(request: Request, allow_lan: bool) -> bool:
    nets = _LAN_NETS if allow_lan else _LOOPBACK_NETS
    client_host = request.client.host if request.client else None
    return bool(
        _ip_in_nets(client_host, nets)
        and _host_allowed(request.url.hostname, allow_lan)
        and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
        and request.headers.get("origin", str(request.base_url).rstrip("/"))
        == str(request.base_url).rstrip("/")
        and not any(k in request.headers for k in ("forwarded", "x-forwarded-for", "x-real-ip"))
    )


def avatar_router(root: Path, *, allow_lan: bool | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/local-avatar", include_in_schema=False)
    sidecars = root / "sidecars"
    lan_enabled = os.environ.get("ANNIE_LOCAL_AVATAR_LAN", "1") != "0" if allow_lan is None else allow_lan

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
        if not _allowed_client(request, lan_enabled):
            return JSONResponse([], headers=_LIST_HEADERS)
        names = [name for name, _ in _MODELS if resolve_model(name) is not None]
        return JSONResponse(names, headers=_LIST_HEADERS)

    @router.get("/asset/{name}")
    def asset(request: Request, name: str, model: str = "anna.pmx", folder: str = "textures"):
        # Do not mount sidecars or accept a caller-supplied path. Model files are never in dist.
        if not _allowed_client(request, lan_enabled) or any(c in name for c in "/\\:\x00"):
            raise HTTPException(404)
        path = resolve_model(name)
        if path is not None:
            media = "model/gltf-binary" if name.lower().endswith((".glb", ".vrm")) else None
            return FileResponse(path, headers=_ASSET_HEADERS, media_type=media)
        allowed = _TEXTURES.get(model)
        if allowed and resolve_model(model) is not None and not name.startswith("."):
            base_name, folders, suffixes = allowed
            base = sidecars / base_name
            tex = base / folder / name
            if folder in folders and name.lower().endswith(suffixes) and safe_file(base, tex):
                return FileResponse(tex, headers=_ASSET_HEADERS)
        raise HTTPException(404)

    return router
