$env:DJANGO_DEBUG = "True"

$pythonPath = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonPath = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Python sanal ortamı bulunamadı (.venv veya venv)."
}

$managePath = Join-Path $PSScriptRoot "manage.py"
$cleanupService = Start-Process `
    -FilePath $pythonPath `
    -ArgumentList ('"{0}" cleanup_found_listings --loop' -f $managePath) `
    -WorkingDirectory $PSScriptRoot `
    -PassThru `
    -WindowStyle Hidden

try {
    & $pythonPath -m flask --app campuslost.flask_app run @args
}
finally {
    if ($cleanupService -and -not $cleanupService.HasExited) {
        Stop-Process -Id $cleanupService.Id -Force
    }
}
