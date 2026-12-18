param([Parameter(Mandatory=$true)][string]$IP)
$ErrorActionPreference='Stop'
$a=$null
if (-not [Net.IPAddress]::TryParse($IP,[ref]$a) -or $a.AddressFamily -ne 'InterNetwork') { throw 'IPv4 invalido' }
$b=$a.GetAddressBytes()
if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) { throw 'IPv4 privado obrigatorio' }
if (-not (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $IP -ErrorAction SilentlyContinue)) { throw 'IP nao pertence ao servidor' }
if ((Read-Host 'Liberar TCP 8765 e UDP 5353 somente no perfil privado e sub-rede local? Digite SIM') -ne 'SIM') { exit }
foreach ($item in @(@{Name='Escritura81-TCP';Protocol='TCP';Port=8765;Address=$IP},@{Name='Escritura81-mDNS';Protocol='UDP';Port=5353;Address='Any'})) {
 if (-not (Get-NetFirewallRule -Name $item.Name -ErrorAction SilentlyContinue)) {
 New-NetFirewallRule -Name $item.Name -DisplayName $item.Name -Direction Inbound -Action Allow -Protocol $item.Protocol -LocalPort $item.Port -LocalAddress $item.Address -RemoteAddress LocalSubnet -Profile Private
 } else { Write-Host "Regra existente: $($item.Name). Revise se o IP mudou." }
}
Read-Host 'Concluido. Enter para fechar'
