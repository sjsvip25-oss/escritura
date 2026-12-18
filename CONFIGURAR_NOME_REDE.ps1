# Execute as Administrator on each Windows client and server, after checking IP.
$ErrorActionPreference = 'Stop'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Abra PowerShell como administrador.' }
$ip = Read-Host 'IPv4 privado do servidor (fixo/reservado)'
$addr = $null
if ($ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or -not [Net.IPAddress]::TryParse($ip,[ref]$addr) -or $addr.AddressFamily -ne 'InterNetwork') { throw 'IPv4 invalido.' }
$b=$addr.GetAddressBytes()
if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) { throw 'Use IPv4 privado RFC1918.' }
$hostsPath = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
$lines = Get-Content -LiteralPath $hostsPath
$existing = @($lines | Where-Object { ($_ -split '#',2)[0] -match '(?i)(^|\s)escritura\.local(\s|$)' })
if ($existing.Count -gt 0) { Write-Host 'Ja existe escritura.local. Confira/ajuste a entrada manualmente (sem duplicar):'; $existing; return }
if ((Read-Host "Adicionar $ip escritura.local ao hosts? Digite SIM") -ne 'SIM') { return }
$backup = "$hostsPath.escritura-$(Get-Date -Format yyyyMMdd-HHmmss).bak"
Copy-Item -LiteralPath $hostsPath -Destination $backup
Add-Content -LiteralPath $hostsPath -Value "`r`n$ip escritura.local # Escritura Inteligente" -Encoding ascii
ipconfig /flushdns
Write-Host "Nome configurado. Backup: $backup"
