# Setup-VM.ps1
# Execute como Administrador

$VMName = "Trabalho_SO_Tema2"
$RAM = 4GB
$VCPUs = 4
$VHDSize = 8GB
$ScriptPath = $PSScriptRoot
$VHDPath = "$ScriptPath\$VMName.vhdx"

# ATENÇÃO: Altere para o local da sua ISO do Ubuntu Server
$ISOPath = "$ScriptPath\ubuntu-24.04.4-live-server-amd64.iso"

Write-Host "Criando disco virtual no diretório atual: $ScriptPath" -ForegroundColor Cyan

# Cria a VM na mesma pasta do script
New-VM -Name $VMName -MemoryStartupBytes $RAM -Generation 2 -NewVHDPath $VHDPath -NewVHDSizeBytes $VHDSize -SwitchName "Default Switch"
Set-VMProcessor -VMName $VMName -Count $VCPUs
Set-VMFirmware -VMName $VMName -EnableSecureBoot Off
Add-VMDvdDrive -VMName $VMName -Path $ISOPath

$DVDDrive = Get-VMDvdDrive -VMName $VMName
Set-VMFirmware -VMName $VMName -FirstBootDevice $DVDDrive

Write-Host "VM $VMName criada com sucesso. Inicie no Gerenciador do Hyper-V para instalar o SO." -ForegroundColor Green