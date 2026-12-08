# Start the HMS Finance backend (:8010) and frontend (:3010) in separate windows.
$root = $PSScriptRoot
$be = Join-Path $root "backend"
$py = Join-Path $be ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
Start-Process powershell -WorkingDirectory $be -ArgumentList "-NoExit", "-Command",
    "`$host.UI.RawUI.WindowTitle='hms-finance-api'; & '$py' -m uvicorn app.main:app --reload --port 8010"
Start-Process powershell -WorkingDirectory (Join-Path $root "frontend") -ArgumentList "-NoExit", "-Command",
    "`$host.UI.RawUI.WindowTitle='hms-finance-web'; npm run dev"
