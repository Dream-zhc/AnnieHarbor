# NVIDIA Audio2Face-3D engine for the face sidecar (Windows, NVIDIA GPU). Safe to run again.
#   SDK      https://github.com/NVIDIA/Audio2Face-3D-SDK (MIT), built here with its own cmake/ninja
#   model    nvidia/Audio2Face-3D-v2.3.1-Claire (NVIDIA Open Model License, commercial use allowed)
#   emotion  nvidia/Audio2Emotion-v2.2, optional (its license: only for driving Audio2Face; gated)
#   needs    Visual Studio 2022 with C++, TensorRT 10.13+ for CUDA 12 (-TensorRT <dir>), git
# Everything goes under .\a2f (CUDA 12.9 pieces, SDK, a2f-bridge.exe) and .\models; nothing is
# installed system wide. When a download from NVIDIA is slow, put the zips into .\a2f\downloads.
param(
    [string]$TensorRT = $env:TENSORRT_ROOT_DIR,
    [string]$Model = "nvidia/Audio2Face-3D-v2.3.1-Claire"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$A2F = Join-Path $Root "a2f"
$Cuda = Join-Path $A2F "cuda"
$Downloads = Join-Path $A2F "downloads"
$Sdk = Join-Path $A2F "sdk"
$SdkCommit = "1ca0f02535ed774f5dbcd724a31cd486368dc783"
$CudaParts = @(
    "cuda_nvcc/windows-x86_64/cuda_nvcc-windows-x86_64-12.9.86-archive.zip",
    "cuda_cudart/windows-x86_64/cuda_cudart-windows-x86_64-12.9.79-archive.zip",
    "cuda_cccl/windows-x86_64/cuda_cccl-windows-x86_64-12.9.27-archive.zip",
    "cuda_nvtx/windows-x86_64/cuda_nvtx-windows-x86_64-12.9.79-archive.zip",
    "cuda_nvrtc/windows-x86_64/cuda_nvrtc-windows-x86_64-12.9.86-archive.zip",
    "libcurand/windows-x86_64/libcurand-windows-x86_64-10.3.10.19-archive.zip",
    "libcublas/windows-x86_64/libcublas-windows-x86_64-12.9.1.4-archive.zip"
)

function Step([string]$Text) { Write-Host "[a2f] $Text" -ForegroundColor Cyan }
# PowerShell 5.1 turns a native program's stderr into errors, which 'Stop' would abort on: only the
# exit code counts here (same as install_win.ps1).
function Run([string]$Exe, [string[]]$Arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | Out-Host
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) { throw "$Exe 失败（退出码 $code）" }
}

if (-not $TensorRT) {
    $TensorRT = Get-ChildItem "C:\" -Directory -Filter "TensorRT-10.*" -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $TensorRT -or -not (Test-Path (Join-Path $TensorRT "bin\trtexec.exe"))) {
    throw "没找到 TensorRT 10.13+（CUDA 12 版）。下载解压后用 -TensorRT <目录> 指定。"
}
$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
$VS = if (Test-Path $vswhere) {
    & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
}
if (-not $VS) { throw "需要 Visual Studio 2022（勾选「使用 C++ 的桌面开发」）。" }
Step "TensorRT: $TensorRT"
Step "Visual Studio: $VS"

# 1. CUDA 12.9 compiler and libraries, unpacked under a2f\cuda.
New-Item -ItemType Directory -Force $Cuda, $Downloads | Out-Null
foreach ($part in $CudaParts) {
    $name = Split-Path $part -Leaf
    $marker = Join-Path $Cuda ".$name"
    if (Test-Path $marker) { continue }
    $zip = Join-Path $Downloads $name
    if (-not (Test-Path $zip)) {
        Step "下载 $name"
        Run "curl.exe" @("-L", "--fail", "-C", "-", "-o", $zip,
                         "https://developer.download.nvidia.com/compute/cuda/redist/$part")
    }
    Step "解压 $name"
    $tmp = Join-Path $Downloads "unpack"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    New-Item -ItemType Directory $tmp | Out-Null
    Run "tar.exe" @("-xf", $zip, "-C", $tmp)
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    Copy-Item (Join-Path $inner.FullName "*") $Cuda -Recurse -Force
    Remove-Item -Recurse -Force $tmp
    New-Item -ItemType File $marker | Out-Null
}

# 2. SDK source at a fixed commit, plus the build tools it fetches itself (packman).
if (-not (Test-Path (Join-Path $Sdk ".git"))) {
    Step "下载 Audio2Face-3D-SDK"
    $env:GIT_LFS_SKIP_SMUDGE = "1"
    Run "git" @("clone", "https://github.com/NVIDIA/Audio2Face-3D-SDK.git", $Sdk)
}
Run "git" @("-C", $Sdk, "checkout", "-q", $SdkCommit)
if (-not (Test-Path (Join-Path $Sdk "_deps\build-deps\cmake\bin\cmake.exe"))) {
    Step "准备 SDK 的编译工具"
    Run "cmd.exe" @("/c", (Join-Path $Sdk "fetch_deps.bat"), "release")
}

# 3. audio2x.dll and a2f-bridge.exe (first build takes several minutes).
$Cmake = Join-Path $Sdk "_deps\build-deps\cmake\bin\cmake.exe"
$Ninja = Join-Path $Sdk "_deps\build-deps\ninja"
$CudaFwd = $Cuda -replace "\\", "/"
$Script = Join-Path $A2F "build.bat"
@"
@echo off
rem A clean PATH: CMake also looks next to every PATH entry and would take conda's older zlib.
set "PATH=%SystemRoot%\system32;%SystemRoot%;%SystemRoot%\System32\Wbem;%SystemRoot%\System32\WindowsPowerShell\v1.0"
call "$VS\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul || exit /b 1
if exist "$Sdk\_build\release\CMakeCache.txt" del "$Sdk\_build\release\CMakeCache.txt"
set "CUDA_PATH=$Cuda"
set "CUDAToolkit_ROOT=$Cuda"
set "TENSORRT_ROOT_DIR=$TensorRT"
set "PATH=$Cuda\bin;$Ninja;%PATH%"
"$Cmake" -S "$Sdk" -B "$Sdk\_build\release" -G Ninja -DCMAKE_BUILD_TYPE=release -DCMAKE_CUDA_ARCHITECTURES=native -DCUDAToolkit_ROOT="$CudaFwd" -DCMAKE_CUDA_COMPILER="$CudaFwd/bin/nvcc.exe" || exit /b 1
"$Cmake" --build "$Sdk\_build\release" --target audio2x --parallel || exit /b 1
"$Cmake" -S "$Root\a2f_bridge" -B "$A2F\build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DA2X_SDK_DIR="$Sdk\_build\release\audio2x-sdk" || exit /b 1
"$Cmake" --build "$A2F\build" || exit /b 1
"@ | Set-Content -Encoding ASCII $Script
Step "编译 audio2x 和 a2f-bridge"
Run "cmd.exe" @("/c", $Script)
$Bin = Join-Path $A2F "bin"
New-Item -ItemType Directory -Force $Bin | Out-Null
# A running face service keeps these files open: Windows still lets them be renamed out of the way.
Get-ChildItem $Bin -Filter "*.old" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
foreach ($file in @((Join-Path $A2F "build\a2f-bridge.exe"), (Join-Path $Sdk "_build\release\audio2x-sdk\bin\audio2x.dll"))) {
    $target = Join-Path $Bin (Split-Path $file -Leaf)
    if (Test-Path $target) { Rename-Item $target ("{0}.{1}.old" -f (Split-Path $file -Leaf), [DateTime]::Now.Ticks) }
    Copy-Item $file $Bin -Force
}

# 4. The models, and their TensorRT engines for this GPU (a few minutes the first time).
$Python = Join-Path $Root ".venv\Scripts\python.exe"
function Get-Model([string]$Repo, [string]$Dir, [string]$Token) {
    if (Test-Path (Join-Path $Dir "network.onnx")) { return }
    if (-not (Test-Path $Python)) { throw "先运行 install_win.ps1 建好 .venv" }
    Step "下载模型 $Repo"
    $code = "import os; from huggingface_hub import snapshot_download; snapshot_download('$Repo', local_dir=r'$Dir', token=os.environ.get('HF_TOKEN') or None)"
    Run $Python @("-c", $code)
}
function Build-Engine([string]$Dir) {
    $engine = Join-Path $Dir "network.trt"
    if (Test-Path $engine) { return }
    Step "生成 TensorRT 引擎：$(Split-Path $Dir -Leaf)（只在第一次）"
    $info = Get-Content (Join-Path $Dir "trt_info.json") -Raw | ConvertFrom-Json
    $values = @{}
    if ($info.defaults) { $info.defaults.PSObject.Properties | ForEach-Object { $values[$_.Name] = [string]$_.Value } }
    $shapes = foreach ($arg in $info.trt_build_param.batch) {
        $text = [string]$arg
        foreach ($key in $values.Keys) { $text = $text.Replace("{$key}", $values[$key]) }
        $text
    }
    $env:PATH = "$TensorRT\bin;$TensorRT\lib;$Cuda\bin;$env:PATH"
    Run (Join-Path $TensorRT "bin\trtexec.exe") (@("--onnx=$Dir\network.onnx", "--saveEngine=$engine") + $shapes)
}
$ModelDir = Join-Path $Root ("models\" + $Model.Split("/")[-1].ToLower())
Get-Model $Model $ModelDir
Build-Engine $ModelDir
# Audio2Emotion is optional and gated on Hugging Face: accept its license with your account, then run this
# script with $env:HF_TOKEN set (or copy the downloaded folder into models\audio2emotion-v2.2).
$EmotionDir = Join-Path $Root "models\audio2emotion-v2.2"
$Emotion = $null
if ($env:HF_TOKEN -and -not (Test-Path (Join-Path $EmotionDir "network.onnx"))) {
    Get-Model "nvidia/Audio2Emotion-v2.2" $EmotionDir
}
if (Test-Path (Join-Path $EmotionDir "network.onnx")) {
    Build-Engine $EmotionDir
    $Emotion = Join-Path $EmotionDir "model.json"
} else {
    Step "没有 Audio2Emotion（可选）：情绪先用 config.json 的固定值"
}

# 5. Where face_service.py finds all of it.
[ordered]@{
    bridge = Join-Path $Bin "a2f-bridge.exe"
    model = Join-Path $ModelDir "model.json"
    a2e = $Emotion
    path = @($Bin, (Join-Path $Cuda "bin"), (Join-Path $TensorRT "bin"), (Join-Path $TensorRT "lib"))
} | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $A2F "paths.json")
Step "完成：config.json 里 engine 设为 a2f 后重启 start_win.bat"
