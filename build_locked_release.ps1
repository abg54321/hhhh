<#
.SYNOPSIS
    Builds a locked, standalone Windows release of the Exam Proctor Scheduler
    so end-users at the college cannot read or modify the Python source code (.py).

.DESCRIPTION
    1. Installs PyInstaller into the local venv (if not already installed).
    2. Bundles app.py, database.py, scheduler.py, templates/, and static/ into a
       single compiled binary folder (release_locked\ExamScheduler.exe) with NO raw .py files.
    3. Restricts NTFS permissions on .secret_key and exam_scheduler.db to the current owner.
#>

$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $proj

Write-Host "=== [1/3] Locking local sensitive files (.secret_key, .vapid_keys.json & exam_scheduler.db) ===" -ForegroundColor Cyan
foreach ($f in @(".secret_key", ".vapid_keys.json", "exam_scheduler.db")) {
    if (Test-Path $f) {
        icacls $f /inheritance:r /grant:r "$($env:USERNAME):(F)" | Out-Null
        Write-Host "  Locked NTFS permissions on $f (owner-only access)" -ForegroundColor Green
    }
}

Write-Host "=== [2/3] Checking PyInstaller in venv ===" -ForegroundColor Cyan
$pyinstaller = ".\venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $pyinstaller)) {
    Write-Host "  Installing PyInstaller..." -ForegroundColor Yellow
    .\venv\Scripts\pip.exe install pyinstaller
}

Write-Host "=== [3/3] Compiling locked standalone EXE (no .py source files exposed) ===" -ForegroundColor Cyan
& $pyinstaller --noconfirm --clean --onefile `
    --name "ExamProctorScheduler" `
    --add-data "templates;templates" `
    --add-data "static;static" `
    --distpath "release_locked" `
    --workpath "build_tmp" `
    app.py

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build_tmp", "ExamProctorScheduler.spec"

Write-Host ""
Write-Host "DONE! Locked executable created at: $proj\release_locked\ExamProctorScheduler.exe" -ForegroundColor Green
Write-Host "You can copy ONLY release_locked\ExamProctorScheduler.exe to the college PC — zero .py source files are included!" -ForegroundColor Yellow
