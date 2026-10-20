<#
.SYNOPSIS
  Usuwa zadanie „WebinarRadar” z Harmonogramu zadań Windows (dane i baza zostają).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scheduler\uninstall_windows.ps1
#>
$ErrorActionPreference = "Stop"
$TaskName = "WebinarRadar"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Usunięto zadanie '$TaskName'."
} else {
    Write-Host "Zadanie '$TaskName' nie było zarejestrowane."
}
