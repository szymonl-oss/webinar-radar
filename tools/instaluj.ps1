<#
.SYNOPSIS
  Instalacja Webinar Radar na Windows: znajduje Pythona 3.11+ (także poza PATH), w razie potrzeby
  instaluje go przez winget, uruchamia install.py, a na końcu dashboard. Wywoływany przez INSTALUJ.bat.
#>
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Get-PythonVersion([string]$Exe) {
    # Zwraca wersję (np. 3.13) albo $null, jeśli to nie jest działający Python 3.11+.
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe)) { return $null }
    if ($Exe -like "*\WindowsApps\*") { return $null }   # alias Microsoft Store — otwiera sklep
    $out = & $Exe -c "import sys; print('%d.%d' % sys.version_info[:2]) if sys.version_info >= (3, 11) else sys.exit(1)" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
    return [version]("$out".Trim())
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    $dirs = @(
        @{ Root = "$env:LOCALAPPDATA\Programs\Python"; Filter = "Python3*" },    # python.org, dla użytkownika
        @{ Root = "$env:LOCALAPPDATA\Python"; Filter = "pythoncore-3*" },        # Python install manager
        @{ Root = "$env:ProgramFiles"; Filter = "Python3*" },                     # python.org, dla wszystkich
        @{ Root = "C:\"; Filter = "Python3*" }
    )
    foreach ($d in $dirs) {
        if ($d.Root -and (Test-Path -LiteralPath $d.Root)) {
            Get-ChildItem -LiteralPath $d.Root -Directory -Filter $d.Filter -ErrorAction SilentlyContinue |
                ForEach-Object { $candidates.Add((Join-Path $_.FullName "python.exe")) }
        }
    }
    Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object { $candidates.Add($_.Source) }

    $best = $null; $bestVer = $null
    foreach ($c in ($candidates | Select-Object -Unique)) {
        $v = Get-PythonVersion $c
        if ($v -and (-not $bestVer -or $v -gt $bestVer)) { $best = $c; $bestVer = $v }
    }
    if (-not $best) {
        # launcher „py” (może być w WindowsApps przy install managerze) — pytamy go o prawdziwą ścieżkę
        $py = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($py) {
            $exe = & $py.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and (Get-PythonVersion "$exe".Trim())) { $best = "$exe".Trim() }
        }
    }
    return $best
}

Write-Host "Szukam Pythona 3.11+..."
$Python = Find-Python

if (-not $Python) {
    Write-Host ""
    Write-Host "Nie znaleziono Pythona 3.11+ (sam plik instalatora z python.org nie wystarczy - trzeba go uruchomić)." -ForegroundColor Yellow
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) {
        $answer = Read-Host "Zainstalować Pythona 3.13 automatycznie (ok. 1-2 min, bez uprawnień administratora)? [T/n]"
        if ($answer -eq "" -or $answer -match "^[tTyY]") {
            & $winget.Source install -e --id Python.Python.3.13 --scope user --accept-package-agreements --accept-source-agreements | Out-Host
            $Python = Find-Python
        }
    }
}

if (-not $Python) {
    Write-Host ""
    Write-Host "Nadal brak Pythona. Zrób tak:" -ForegroundColor Red
    Write-Host "  1. Na otwartej stronie pobierz 'Windows installer (64-bit)' i URUCHOM pobrany plik."
    Write-Host "  2. W pierwszym oknie zaznacz na dole 'Add python.exe to PATH' i kliknij 'Install Now'."
    Write-Host "  3. Po komunikacie 'Setup was successful' uruchom ponownie INSTALUJ.bat."
    Start-Process "https://www.python.org/downloads/windows/"
    exit 1
}

Write-Host "Używam: $Python" -ForegroundColor Green
& $Python (Join-Path $Root "install.py")
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Instalacja nie powiodła się. Pełny zapis: logs\install.log - wklej go Claude'owi." -ForegroundColor Red
    exit 1
}
Start-Process -FilePath (Join-Path $Root "start_dashboard.bat") -WorkingDirectory $Root
exit 0
