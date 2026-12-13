<#
Builds release\DHW Music Extractor <version>.zip

  powershell -ExecutionPolicy Bypass -File package\make_release.ps1 [-Version 0.1.0] [-OggEnc <path to dhw_oggenc.exe>]

Downloads python.org's embeddable Python and vgmstream-cli into package\cache\ (gitignored), checks their sha256
against the values pinned below, and takes bin\dhw_oggenc.exe from native\oggenc\build\ (build it first:
native\oggenc\build.ps1). Nothing downloaded or built is committed.
#>
param(
    [string]$Version = '0.1.0',
    [string]$OggEnc
)
$ErrorActionPreference = 'Stop'

# ---- pinned downloads (verified 2026-12-14) ----
$PythonVersion = '3.14.11'
$Downloads = @(
    @{ Name = "python-$PythonVersion-embed-amd64.zip"
       Url  = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
       Sha256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964' },
    @{ Name = 'vgmstream-win64-r2168.zip'
       Url  = 'https://github.com/vgmstream/vgmstream/releases/download/r2168/vgmstream-win64.zip'
       Sha256 = '692d45070852a35c1fa42726aa3c9de528e44eec925d37d99b1074256b99a229' }
)

$Repo = Split-Path -Parent $PSScriptRoot
$Cache = Join-Path $PSScriptRoot 'cache'
$Release = Join-Path $Repo 'release'
$Stage = Join-Path $Release 'stage'
$Root = Join-Path $Stage 'DHW Music Extractor'
$Zip = Join-Path $Release "DHW Music Extractor $Version.zip"
if (-not $OggEnc) { $OggEnc = Join-Path $Repo 'native\oggenc\build\dhw_oggenc.exe' }

if (-not (Test-Path -LiteralPath $OggEnc)) {
    throw "dhw_oggenc.exe not found at $OggEnc. Build it first (native\oggenc\build.ps1), or pass -OggEnc."
}

New-Item -ItemType Directory -Force -Path $Cache | Out-Null
foreach ($d in $Downloads) {
    $f = Join-Path $Cache $d.Name
    if (-not (Test-Path -LiteralPath $f)) {
        Write-Host "Downloading $($d.Url)"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $d.Url -OutFile $f -UseBasicParsing
    }
    $h = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash.ToLower()
    if ($h -ne $d.Sha256) {
        Remove-Item -LiteralPath $f -Force
        throw "sha256 mismatch for $($d.Name): got $h, expected $($d.Sha256). The bad file was deleted."
    }
    Write-Host "ok  $($d.Name)  $h"
}

if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Root | Out-Null

# launcher, extractor scripts (no caches, no dev-only tools beyond what the front end loads)
Copy-Item -LiteralPath (Join-Path $Repo 'Extract DMC5 Music.bat') -Destination $Root
$ex = Join-Path $Root 'extractor'
New-Item -ItemType Directory -Force -Path $ex | Out-Null
Get-ChildItem -LiteralPath (Join-Path $Repo 'extractor') -Filter *.py | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $ex }

# python (embeddable)
Expand-Archive -LiteralPath (Join-Path $Cache $Downloads[0].Name) -DestinationPath (Join-Path $Root 'python')

# vgmstream-cli + DLLs + COPYING (+ its README / USAGE)
Expand-Archive -LiteralPath (Join-Path $Cache $Downloads[1].Name) -DestinationPath (Join-Path $Root 'bin\vgmstream')

# our encoder
Copy-Item -LiteralPath $OggEnc -Destination (Join-Path $Root 'bin\dhw_oggenc.exe')

# texts
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.txt') -Destination (Join-Path $Root 'README.txt')
Copy-Item -LiteralPath (Join-Path $Repo 'LICENSE') -Destination (Join-Path $Root 'LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $Repo 'THIRD_PARTY.md') -Destination (Join-Path $Root 'THIRD_PARTY.txt')

# sanity: required files, and no dev-PC paths in what we wrote
$need = 'Extract DMC5 Music.bat','README.txt','LICENSE.txt','THIRD_PARTY.txt','extractor\dhw_music.py',
        'extractor\locate.py','extractor\extract_dmc5_music.py','extractor\wwise_bnk.py','python\python.exe',
        'bin\vgmstream\vgmstream-cli.exe','bin\vgmstream\COPYING','bin\dhw_oggenc.exe'
foreach ($n in $need) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root $n))) { throw "release is missing $n" }
}

New-Item -ItemType Directory -Force -Path $Release | Out-Null
if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($Stage, $Zip, [IO.Compression.CompressionLevel]::Optimal, $false)
Remove-Item -LiteralPath $Stage -Recurse -Force
$mb = [math]::Round((Get-Item -LiteralPath $Zip).Length / 1MB, 1)
Write-Host "Built $Zip ($mb MB)"
