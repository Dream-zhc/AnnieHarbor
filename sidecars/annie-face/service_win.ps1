[CmdletBinding()]
param()

# 一键：缺环境就装、缺模型就下载，然后启动表情服务。引擎看 config.json 的 engine（a2f / lam）。
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = $PSScriptRoot
$venvPy = Join-Path $Root '.venv\Scripts\python.exe'
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONUTF8 = '1'

# 见 install_win.ps1：PowerShell 5.1 下“试一下”的调用只看退出码，不让 stderr 中断脚本。
function Invoke-Quiet([string]$Exe, [string[]]$Arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | Out-Null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $previous
    }
}

$imports = @('-c', 'import torch, numpy, scipy, transformers, websockets, huggingface_hub')
if (-not ((Test-Path $venvPy) -and (Invoke-Quiet $venvPy $imports))) {
    Write-Host '[FACE] 第一次运行：准备 Python 环境...'
    & powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'install_win.ps1')
    if ($LASTEXITCODE -ne 0) { throw '环境准备失败，请看上面的提示。' }
}

$engine = (Get-Content (Join-Path $Root 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json).engine
if (-not $engine) { $engine = 'a2f' }
if ($engine -eq 'a2f' -and -not (Test-Path (Join-Path $Root 'a2f\paths.json'))) {
    Write-Host '[FACE] 第一次用 Audio2Face-3D：编译 NVIDIA SDK、下载模型（十几分钟，只需一次）...'
    & powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'install_a2f_win.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Audio2Face-3D 准备失败，请看上面的提示；也可以把 config.json 的 engine 改成 lam。' }
}

$model = Join-Path $Root 'models\LAM_audio2exp\pretrained_models\lam_audio2exp_streaming.tar'
if ($engine -eq 'lam' -and -not (Test-Path $model)) {
    Write-Host '[FACE] 下载 LAM-A2E 表情模型（约 400 MB，只需一次；先走 hf-mirror.com 镜像）...'
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $venvPy (Join-Path $Root 'download_model.py')
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    if ($code -ne 0) { throw '模型下载失败，请检查网络后重试。' }
}

Write-Host '[FACE] 启动表情服务，按 Ctrl+C 停止。'
$ErrorActionPreference = 'Continue'
& $venvPy (Join-Path $Root 'face_service.py')
exit $LASTEXITCODE
