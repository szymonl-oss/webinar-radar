<#
.SYNOPSIS
  Rejestruje zadanie „WebinarRadar” w Harmonogramie zadań Windows.

.DESCRIPTION
  Wyzwalacze (tylko sprawdzanie, czy szukanie jest należne): codziennie o 9:00 (z ponowieniem co
  godzinę do 21:00), przy logowaniu oraz przy odblokowaniu komputera. Zadanie wywołuje
  `run_agent.py --if-needed`, które samo decyduje, czy szukać: domyślnie co tydzień w poniedziałek
  o 9:00 (częstotliwość i dzień zmienisz w dashboardzie), a jeśli komputer był wtedy wyłączony lub
  uśpiony — po zalogowaniu lub wybudzeniu, najwyżej raz na cykl. Działa tylko, gdy jesteś zalogowany (bez podawania hasła), także na baterii.

.PARAMETER WakeToRun
  Wybudzaj komputer z uśpienia o 9:00 (domyślnie wyłączone).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scheduler\install_windows.ps1
  powershell -ExecutionPolicy Bypass -File scheduler\install_windows.ps1 -WakeToRun
#>
param([switch]$WakeToRun)

$ErrorActionPreference = "Stop"
$TaskName = "WebinarRadar"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\pythonw.exe"   # pythonw = bez okna konsoli
$Script = Join-Path $Root "run_agent.py"
$User = "$env:USERDOMAIN\$env:USERNAME"

if (-not (Test-Path $Python)) { throw "Nie znaleziono $Python. Najpierw uruchom: python install.py" }

$Action = New-ScheduledTaskAction -Execute $Python -Argument "`"$Script`" --if-needed" -WorkingDirectory $Root

# 1) Codziennie o 9:00, ponawiane co godzinę przez 12 h (np. gdy o 9:00 nie było internetu).
#    --if-needed kończy się od razu, jeśli w bieżącym cyklu (tydzień/dzień) był już udany przebieg.
$Daily = New-ScheduledTaskTrigger -Daily -At 9:00am
$Daily.Repetition = (New-ScheduledTaskTrigger -Once -At 9:00am `
    -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Hours 12)).Repetition

# 2) Przy logowaniu (z opóźnieniem 2 min, żeby zdążyła wstać sieć).
$Logon = New-ScheduledTaskTrigger -AtLogOn -User $User
$Logon.Delay = "PT2M"

# 3) Przy odblokowaniu sesji — po uśpieniu zwykle odblokowujemy komputer, a nie logujemy się.
$UnlockClass = Get-CimClass -Namespace Root/Microsoft/Windows/TaskScheduler -ClassName MSFT_TaskSessionStateChangeTrigger
$Unlock = New-CimInstance -CimClass $UnlockClass -ClientOnly -Property @{
    StateChange = 8   # TASK_SESSION_UNLOCK
    UserId      = $User
    Delay       = "PT1M"
    Enabled     = $true
}

$SettingsArgs = @{
    StartWhenAvailable         = $true   # uruchom jak najszybciej po pominiętym starcie
    AllowStartIfOnBatteries    = $true
    DontStopIfGoingOnBatteries = $true
    ExecutionTimeLimit         = (New-TimeSpan -Hours 2)
    MultipleInstances          = "IgnoreNew"
}
if ($WakeToRun) { $SettingsArgs["WakeToRun"] = $true }
$Settings = New-ScheduledTaskSettingsSet @SettingsArgs

# Interactive = tylko gdy użytkownik jest zalogowany, bez zapisywania hasła.
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger @($Daily, $Logon, $Unlock) `
    -Settings $Settings -Principal $Principal -Force `
    -Description "New Business Webinar Radar: cykliczne szukanie (domyślnie poniedziałek 9:00), run_agent.py --if-needed" | Out-Null

$Info = Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo
Write-Host "Zarejestrowano zadanie '$TaskName'. Następne uruchomienie: $($Info.NextRunTime)"
Write-Host "Podgląd: taskschd.msc -> Biblioteka Harmonogramu zadań -> $TaskName"
