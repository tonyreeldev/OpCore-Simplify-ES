# Builds dist\OpCoreSimplify.exe: one file with the Avalonia GUI, an embedded Python and the OpCore Simplify code.
# Run from any folder: powershell -ExecutionPolicy Bypass -File gui\build.ps1
$ErrorActionPreference = 'Stop'
$gui = $PSScriptRoot
$repo = Split-Path $gui -Parent

$pyVersion = '3.14.10'
# SHA-256 of python-3.14.10-embed-amd64.zip as downloaded from python.org on 2026-12-19.
$pySha = '90905E64A840557D8C1BC4F5B74DB3D7EE85E3FFB217611CAC1C7813ACEA4159'
$certifi = 'certifi==2026.11.20'  # the only third-party module the code imports

$obj = Join-Path $gui 'obj'
$work = Join-Path $obj 'payload'
$pyZip = Join-Path $obj "python-$pyVersion-embed-amd64.zip"
New-Item -ItemType Directory -Force $obj | Out-Null
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory $work | Out-Null

if (-not (Test-Path $pyZip) -or (Get-FileHash $pyZip).Hash -ne $pySha) {
    Invoke-WebRequest "https://www.python.org/ftp/python/$pyVersion/python-$pyVersion-embed-amd64.zip" -OutFile $pyZip
}
if ((Get-FileHash $pyZip).Hash -ne $pySha) { throw "El Python descargado no coincide con el hash fijado." }
Expand-Archive $pyZip (Join-Path $work 'python')

# The code root goes on sys.path (gui_bridge.py adds it), so certifi is installed there too.
python -m pip install --quiet --disable-pip-version-check --no-deps --target $work $certifi
if ($LASTEXITCODE -ne 0) { throw "pip no pudo instalar $certifi." }

Copy-Item (Join-Path $repo 'OpCore-Simplify.py'), (Join-Path $repo 'updater.py') $work
# Only the Python code and datasets: the tools (iasl, acpidump, macserial, Hardware Sniffer) are downloaded when needed.
robocopy (Join-Path $repo 'Scripts') (Join-Path $work 'Scripts') /E /XD __pycache__ /XF *.exe macserial macserial.linux /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy falló ($LASTEXITCODE)." }

$payload = Join-Path $obj 'payload.zip'
if (Test-Path $payload) { Remove-Item $payload }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($work, $payload)

dotnet publish (Join-Path $gui 'OpCoreSimplify.Gui.csproj') -c Release -r win-x64 --self-contained `
    "-p:PayloadZip=$payload" -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true `
    -o (Join-Path $repo 'dist')
if ($LASTEXITCODE -ne 0) { throw "dotnet publish falló." }
Get-Item (Join-Path $repo 'dist\OpCoreSimplify.exe') | Select-Object FullName, @{n='MB';e={[math]::Round($_.Length / 1MB, 1)}}
