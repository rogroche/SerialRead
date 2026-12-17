# Push the app to the Pi over SSH from Windows PowerShell (needs the built-in OpenSSH client).
#   .\deploy.ps1                         copy files + restart the service
#   .\deploy.ps1 -Setup                  first time: copy files + run setup_pi.sh on the Pi
#   .\deploy.ps1 -PiHost 192.168.50.2 -PiUser robin
param(
  [string]$PiHost = "raspberrypi.local",
  [string]$PiUser = "pi",
  [string]$AppDir = "impedance-gui",
  [switch]$Setup,
  [switch]$Wifi,                 # turn the Pi into a Wi-Fi hotspot: -Wifi -ApSsid MyDevice -ApPass secret123
  [string]$ApSsid = "",
  [string]$ApPass = "",
  [string]$ApCountry = "DE"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$target = "$PiUser@$PiHost"

Write-Host "==> Uploading to ${target}:~/$AppDir"
ssh $target "mkdir -p $AppDir"
# static is replaced as a whole so deleted files disappear on the Pi
ssh $target "rm -rf $AppDir/static"
scp -r server.py requirements.txt kiosk.sh setup_pi.sh setup_wifi.sh static "${target}:$AppDir/"
# Windows line endings would break the shell scripts
ssh $target "sed -i 's/\r$//' $AppDir/kiosk.sh $AppDir/setup_pi.sh $AppDir/setup_wifi.sh"

if ($Setup) {
  ssh -t $target "bash ~/$AppDir/setup_pi.sh"
} elseif ($Wifi) {
  if (-not $ApSsid -or $ApPass.Length -lt 8) { throw "Use -ApSsid <name> and -ApPass <8-63 characters>" }
  $q = { param($s) "'" + ($s -replace "'", "'\''") + "'" }
  ssh -t $target ("bash ~/$AppDir/setup_wifi.sh " + (& $q $ApSsid) + " " + (& $q $ApPass) + " " + (& $q $ApCountry))
} else {
  Write-Host "==> Restarting service"
  ssh $target "sudo systemctl restart impedance-gui.service && systemctl is-active impedance-gui.service"
  Write-Host "==> Reloading kiosk browser"
  ssh $target "pkill -f 'user-data-dir=.*impedance-kiosk' || true; (nohup ~/$AppDir/kiosk.sh >/dev/null 2>&1 &)"
}
Write-Host "==> Done"
