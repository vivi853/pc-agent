# collect_diag.ps1 - read-only diagnostic collector for the PC-agent project.
# ASCII-only on purpose: Windows PowerShell 5.1 reads .ps1 as ANSI/CP1251 unless UTF-8 BOM.
# NOTE: this copy was restored from a screenshot on 2026-11-08; diff it against your
# working copy (fix_package\collect_diag.ps1) before overwriting anything on the PC.
# Usage:   powershell -ExecutionPolicy Bypass -File .\collect_diag.ps1
# Result: diag_packet.txt in the same folder - attach it to your message.
chcp 65001 | Out-Null
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
Set-Location $PSScriptRoot

$out = @()
function L($s) { $script:out += $s }

L "===== 1. OS ====="
$o = Get-CimInstance Win32_OperatingSystem
L ($o.Caption + " | ver " + $o.Version + " | build " + $o.BuildNumber)
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue
L ("ProductName: " + $cv.ProductName + " | DisplayVersion: " + $cv.DisplayVersion + " | InstallDate(epoch): " + $cv.InstallDate)
L ("Computer: " + $env:COMPUTERNAME + " | user: " + $env:USERNAME)

L ""
L "===== 2. Python and packages ====="
foreach ($py in @("python", "py")) {
  $v = & $py --version 2>&1 | Out-String
  L ($py + " -> " + $v.Trim())
}
try {
  $pk = & python -m pip list --format=json 2>$null | ConvertFrom-Json
  $hit = $pk | Where-Object { $_.name -match 'openai|pywinauto|pillow|mss|httpx|numpy' }
  if ($hit) { $hit | ForEach-Object { L ("  " + $_.name + " " + $_.version) } } else { L "  (none of openai/pywinauto/pillow/mss/httpx installed)" }
} catch { L ("  pip list failed: " + $_.Exception.Message) }
L "--- import check ---"
$chk = & python -c "import importlib.util as u; print({m: bool(u.find_spec(m)) for m in ['openai','pywinauto','PIL','mss','httpx']})" 2>&1 | Out-String
L $chk.Trim()

L ""
L "===== 3. LM Studio server /v1/models ====="
try {
  $r = Invoke-RestMethod -Uri "http://localhost:1234/v1/models" -TimeoutSec 20
  $r.data | ForEach-Object { L ("  id=" + $_.id) }
} catch { L ("  ERROR: " + $_.Exception.Message) }

L ""
L "===== 4. GPU memory now ====="
$nv = & nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv 2>&1 | Out-String
L $nv.Trim()

L ""
L "===== 5. agent_log.md (tail 80) ====="
if (Test-Path agent_log.md) {
  Get-Content agent_log.md -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -Last 80 | ForEach-Object { L $_ }
} else { L "  (no agent_log.md in this folder)" }

L ""
L "===== 6. test_out.txt (if present) ====="
if (Test-Path test_out.txt) {
  Get-Content test_out.txt -Encoding UTF8 -ErrorAction SilentlyContinue | ForEach-Object { L $_ }
} else { L "  (no test_out.txt)" }

L ""
L "===== 7. Folder contents ====="
Get-ChildItem -File | ForEach-Object { L ("  " + $_.Name + " | " + $_.Length + " B | " + $_.LastWriteTime) }

$out | Set-Content diag_packet.txt -Encoding UTF8
Write-Host "DONE. Attach this file:" -ForegroundColor Green
Write-Host ("  " + (Join-Path $PSScriptRoot "diag_packet.txt")) -ForegroundColor Green
