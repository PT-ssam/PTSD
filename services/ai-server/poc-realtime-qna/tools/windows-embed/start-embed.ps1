# PT쌤 원격 BGE-M3 임베딩 서버 (Windows + NVIDIA GPU + Tailscale serve: tailnet 안에서만 열림)
# 사용법: poc-realtime-qna 폴더에서  powershell -ExecutionPolicy Bypass -File tools\windows-embed\start-embed.ps1
#   -Setup   처음 한 번: 의존성 설치 + CUDA torch 설치 + 토큰 파일 생성
#   (없음)   서버 실행 + tailscale serve (인터넷에는 열지 않는다)
param([switch]$Setup, [int]$Port = 8011)
$ErrorActionPreference = 'Continue'   # 네이티브 명령(uv, tailscale)의 stderr 로 멈추지 않게; 종료 코드는 직접 본다
$Root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
Set-Location $Root
$TokenFile = Join-Path $PSScriptRoot '.embed-token'
$TorchVersion = '2.15.0'   # uv.lock 과 같은 버전

if ($Setup) {
    nvidia-smi | Select-Object -First 12
    uv sync --frozen --no-dev --extra bge
    if ($LASTEXITCODE -ne 0) { throw 'uv sync 실패' }
    $ok = $false
    foreach ($cu in 'cu130', 'cu129', 'cu128', 'cu126') {
        Write-Host "CUDA torch 설치 시도: $cu"
        uv pip install --reinstall "torch==$TorchVersion" --index-url "https://download.pytorch.org/whl/$cu"
        if ($LASTEXITCODE -ne 0) { continue }
        $cuda = uv run --no-sync python -c "import torch;print(torch.cuda.is_available())"
        if ($cuda -match 'True') { $ok = $true; Write-Host "CUDA 사용 가능 ($cu)"; break }
    }
    if (-not $ok) { Write-Warning 'CUDA torch 를 못 깔았습니다. CPU 로 돕니다(느림). https://pytorch.org 에서 맞는 명령을 확인하세요.' }
    if (-not (Test-Path $TokenFile)) {
        uv run --no-sync python -c "import secrets;print(secrets.token_hex(32))" | Out-File -Encoding ascii -NoNewline $TokenFile
        Write-Host "토큰을 만들었습니다: $TokenFile  (서버 시크릿 PTSSAM_EMBED_TOKEN 에 같은 값을 넣으세요)"
    }
    Write-Host '설치 끝. 이제 옵션 없이 다시 실행하세요.'
    exit 0
}

if (-not (Test-Path $TokenFile)) { throw "토큰 파일이 없습니다. 먼저 -Setup 으로 실행하세요." }
$env:PTSSAM_INFERENCE_TOKEN = (Get-Content $TokenFile -Raw).Trim()
$env:PTSSAM_BGE_WARM = '1'      # 시작할 때 모델을 올린다
$env:PTSSAM_BGE_FP16 = '1'      # GPU 메모리 절반
$env:PYTHONUNBUFFERED = '1'

# serve: https://<기기>.<tailnet>.ts.net -> 127.0.0.1:$Port, 내 tailnet 기기(서버 파드의 Tailscale 사이드카 포함)만 접근.
# 예전에 Funnel(공개)을 켰다면 끈다.
tailscale funnel reset 2>$null
tailscale serve --bg $Port
tailscale serve status
Write-Host '위 https 주소가 서버 시크릿 PTSSAM_EMBED_URL 값입니다. 끝내려면 Ctrl+C 후  tailscale serve reset'
uv run --no-sync uvicorn src.ai_eval.inference_service:app --host 127.0.0.1 --port $Port
