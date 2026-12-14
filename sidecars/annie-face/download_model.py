"""Download LAM-A2E (3DAIGC/LAM_audio2exp) into models/LAM_audio2exp: the hf-mirror.com mirror first,
then Hugging Face; the archive is unpacked and removed (about 400 MB stays)."""
import sys
import tarfile
from pathlib import Path

from huggingface_hub import hf_hub_download

TARGET = Path(__file__).resolve().parent / "models" / "LAM_audio2exp"
CHECKPOINT = TARGET / "pretrained_models" / "lam_audio2exp_streaming.tar"
for endpoint in ("https://hf-mirror.com", None):  # the domestic mirror first, then huggingface.co
    try:
        archive = Path(hf_hub_download("3DAIGC/LAM_audio2exp", "LAM_audio2exp_streaming.tar",
                                       local_dir=str(TARGET), endpoint=endpoint))
        with tarfile.open(archive, "r:gz") as tar:
            members = [m for m in tar.getmembers() if m.name == "pretrained_models/lam_audio2exp_streaming.tar"]
            tar.extractall(TARGET, members=members)
        archive.unlink(missing_ok=True)
        if CHECKPOINT.is_file():
            print(f"[FACE] 模型就绪：{CHECKPOINT}")
            sys.exit(0)
    except Exception as exc:  # network: try the next endpoint
        print(f"[FACE] 从 {endpoint or 'huggingface.co'} 下载失败：{type(exc).__name__}: {exc}")
sys.exit(1)
