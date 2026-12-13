# Builds dhw_oggenc.exe (x64, static CRT) from libogg 1.3.5, libvorbis 1.3.7 and libFLAC 1.4.3 compiled straight into
# the exe. The tarballs live in ..\third_party\*-dl\ (see SOURCES.md) and are extracted to build\src\.
# Usage: powershell -File build.ps1 [-Clean]
param([switch]$Clean)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$tp = Join-Path (Split-Path $here -Parent) 'third_party'
$out = Join-Path $here 'build'
$src = Join-Path $out 'src'
$cfg = Join-Path $here 'cfg'

if ($Clean -and (Test-Path $out)) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force $src | Out-Null

# --- inputs: extract the tarballs ---------------------------------------------------------------------------------
$tars = @(
    @{ File = 'libogg-dl\libogg-1.3.5.tar.gz';       Dir = 'libogg-1.3.5';    Flag = '-xzf' },
    @{ File = 'libvorbis-dl\libvorbis-1.3.7.tar.gz'; Dir = 'libvorbis-1.3.7'; Flag = '-xzf' },
    @{ File = 'flac-dl\flac-1.4.3.tar.xz';           Dir = 'flac-1.4.3';      Flag = '-xJf' }
)
foreach ($t in $tars) {
    if (-not (Test-Path (Join-Path $src $t.Dir))) {
        $f = Join-Path $tp $t.File
        if (-not (Test-Path $f)) { throw "missing source archive: $f (see SOURCES.md)" }
        Write-Host "extracting $f"
        tar $t.Flag $f -C $src
        if ($LASTEXITCODE -ne 0) { throw "tar failed for $f" }
    }
}
$ogg = Join-Path $src 'libogg-1.3.5'
$vorbis = Join-Path $src 'libvorbis-1.3.7'
$flac = Join-Path $src 'flac-1.4.3'

# --- MSVC environment (vswhere -> vcvars64.bat) -------------------------------------------------------------------
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -products * -latest -property installationPath
if (-not $vs) { throw 'Visual Studio / Build Tools not found (vswhere)' }
$vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
Write-Host "vcvars: $vcvars"
cmd /c "`"$vcvars`" >nul && set" | ForEach-Object {
    if ($_ -match '^([^=]+)=(.*)$') { Set-Item -Path "env:$($Matches[1])" -Value $Matches[2] }
}

# --- sources ------------------------------------------------------------------------------------------------------
$oggSrc = @('bitwise.c', 'framing.c') | ForEach-Object { Join-Path $ogg "src\$_" }
$vorbisNames = 'analysis','bitrate','block','codebook','envelope','floor0','floor1','info','lookup','lpc','lsp',
               'mapping0','mdct','psy','registry','res0','sharedbook','smallft','synthesis','vorbisenc','window'
$vorbisSrc = $vorbisNames | ForEach-Object { Join-Path $vorbis "lib\$_.c" }
$flacNames = 'bitmath','bitreader','bitwriter','cpu','crc','fixed','float','format','lpc','md5','memory',
             'metadata_iterators','metadata_object','stream_decoder','stream_encoder','stream_encoder_framing','window'
$flacSrc = $flacNames | ForEach-Object { Join-Path $flac "src\libFLAC\$_.c" }
$flacSrc += Join-Path $flac 'src\share\win_utf8_io\win_utf8_io.c'   # fopen_utf8 etc. used by libFLAC on Windows
$allSrc = @((Join-Path $here 'dhw_oggenc.c')) + $oggSrc + $vorbisSrc + $flacSrc
foreach ($f in $allSrc) { if (-not (Test-Path $f)) { throw "missing source: $f" } }

$inc = @(
    "/I$cfg",                                   # config.h (FLAC), ogg\config_types.h
    "/I$(Join-Path $ogg 'include')",
    "/I$(Join-Path $vorbis 'include')", "/I$(Join-Path $vorbis 'lib')",
    "/I$(Join-Path $flac 'include')", "/I$(Join-Path $flac 'src\libFLAC\include')", "/I$flac"
)
$defs = @('/D_CRT_SECURE_NO_WARNINGS', '/D_CRT_NONSTDC_NO_WARNINGS', '/DNDEBUG', '/DHAVE_CONFIG_H', '/DFLAC__NO_DLL',
          '/DUNICODE', '/D_UNICODE')

$obj = Join-Path $out 'obj'
New-Item -ItemType Directory -Force $obj | Out-Null
$exe = Join-Path $out 'dhw_oggenc.exe'
Push-Location $out
try {
    # one cl call: object files go to obj\ (libFLAC and libvorbis both have window.c, so /Fo needs distinct names:
    # compile in groups instead of a single invocation)
    $common = @('/nologo', '/O2', '/MT', '/TC', '/W3', '/wd4244', '/wd4267', '/wd4996', '/wd4018', '/wd4146', '/c') + $inc + $defs
    $groups = @(
        @{ Name = 'main';   Files = @($allSrc[0]) },
        @{ Name = 'ogg';    Files = $oggSrc },
        @{ Name = 'vorbis'; Files = $vorbisSrc },
        @{ Name = 'flac';   Files = $flacSrc }
    )
    $libs = @()
    foreach ($g in $groups) {
        $d = Join-Path $obj $g.Name
        New-Item -ItemType Directory -Force $d | Out-Null
        Write-Host "compiling $($g.Name) ..."
        & cl @common "/Fo$d\" @($g.Files)
        if ($LASTEXITCODE -ne 0) { throw "cl failed for group $($g.Name) ($LASTEXITCODE)" }
        $libs += Get-ChildItem $d -Filter '*.obj' | ForEach-Object FullName
    }
    Write-Host 'linking ...'
    & link /nologo /OUT:$exe @libs
    if ($LASTEXITCODE -ne 0) { throw "link failed ($LASTEXITCODE)" }
}
finally { Pop-Location }
Write-Host "built $exe ($((Get-Item $exe).Length) bytes)"
