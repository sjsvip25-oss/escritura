# Optional; run on the server as Administrator only. No public profile rule.
$ErrorActionPreference = 'Stop'
$p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Abra PowerShell como administrador.' }
$ip = Read-Host 'IPv4 privado fixo/reservado do computador servidor'
$a = $null
if ($ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or -not [Net.IPAddress]::TryParse($ip,[ref]$a) -or $a.AddressFamily -ne 'InterNetwork') { throw 'IPv4 invalido.' }
$b=$a.GetAddressBytes()
if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) { throw 'Use IPv4 privado RFC1918.' }
if (-not (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $ip -ErrorAction SilentlyContinue)) { throw 'O endereco nao pertence a este computador.' }
$rule='EscrituraInteligente-LAN-8765'
if (Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue) { Write-Host 'Regra ja existe; revise-a manualmente antes de alterar.'; return }
if ((Read-Host "Liberar TCP 8765 somente na rede Privada, sub-rede local, IP $ip? Digite SIM") -ne 'SIM') { return }
New-NetFirewallRule -Name $rule -DisplayName 'Escritura Inteligente - LAN 8765' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -LocalAddress $ip -RemoteAddress LocalSubnet -Profile Private
Write-Host 'Regra criada. Para remover: Remove-NetFirewallRule -Name EscrituraInteligente-LAN-8765'
