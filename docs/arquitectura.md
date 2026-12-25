# Cómo está hecha la aplicación y cómo llevarla a Mac

Referencia para mantener la aplicación de Windows y para hacer la misma en macOS. El diseño de las pantallas está en [gui-avalonia.md](gui-avalonia.md).

## Idea general

```
OpCoreSimplify.exe (Avalonia, C#, .NET 9)      gui/
   │  un JSON por línea, por stdin y stdout
   ▼
Python embebido ── Scripts/gui_bridge.py       traduce órdenes de la ventana a funciones
   ├── OpCore-Simplify.py (clase OCPE)         genera la EFI; es el programa de consola original
   ├── Scripts/usb_installer.py                pendrives, recuperación y mapa USB
   ├── Scripts/offline_installer.py            instalador sin conexión con macOS completo
   └── Scripts/picker_theme.py                 temas del menú de arranque
```

La ventana no sabe nada de OpenCore: pide, muestra y confirma. Toda la lógica está en Python, y por eso la mayor parte sirve igual en Mac.

El `.exe` lleva dentro `payload.zip` (Python y el código). Al abrirse lo extrae en `%LOCALAPPDATA%\OpCoreSimplify`, solo si cambió. Ahí quedan también los datos de trabajo, que sobreviven a las versiones nuevas:

| Carpeta | Contenido |
|---|---|
| `SysReport/` | Reporte de hardware y tablas ACPI |
| `OCK_Files/` | OpenCore, kexts y temas descargados |
| `USBMap/` | Mapa USB del equipo |
| `Results/EFI` | La EFI generada |
| `Instaladores/` | Instaladores completos de macOS (12 a 18 GB cada uno) |

`SysReport/`, `USBMap/` y `Results/` tienen datos del equipo y números de serie: **nunca se suben al repositorio**.

## Archivos

### Ventana (`gui/`)

| Archivo | Qué hace |
|---|---|
| `MainWindow.cs` | El asistente: bienvenida y siete pasos. `Run` bloquea los controles durante una tarea; `Invalidate` anula los pasos posteriores si cambia uno anterior |
| `ThemeGallery.cs` | Galería de temas con vista previa, de 12 en 12 |
| `Backend.cs` | Extrae el contenido, arranca Python y habla con él |
| `Terminal.cs` | Consola dentro de la ventana para USBToolBox (ConPTY, solo Windows) |
| `Ui.cs`, `App.axaml` | Controles, diálogos y colores |
| `build.ps1` | Descarga Python con SHA-256 fijado, arma `payload.zip` y publica el `.exe` |

### Lógica (`Scripts/`)

| Archivo | Qué hace |
|---|---|
| `gui_bridge.py` | Protocolo con la ventana. Las preguntas de consola del programa original se convierten en diálogos |
| `usb_installer.py` | Lista y formatea pendrives, descarga la recuperación, copia la EFI y ejecuta USBToolBox |
| `offline_installer.py` | Busca y descarga `InstallAssistant.pkg`, y escribe el pendrive completo |
| `apple_images.py` | Lee los formatos de Apple: xar, pbzx, cpio, UDIF (`.dmg`), HFS+ y BXDIFF50 |
| `hfs_writer.py` | Escribe un volumen HFS+ de una pasada |
| `picker_theme.py` | Lee la galería, descarga un tema y lo aplica a una EFI nueva o existente |
| `rtw89_awdl.py` | Evita que AirPort_RTW89 bloquee macOS en las tarjetas sin AirDrop |
| `wizard.py` | El asistente en consola |
| Resto | Del proyecto original: compatibilidad, ACPI, kexts, SMBIOS y `config.plist` |

## Protocolo entre la ventana y Python

- Orden: `{"id": 1, "cmd": "select_macos", "args": {"darwin": 25}}`, de una en una.
- Respuesta: `{"event": "result", "id": 1, "data": …}` o `{"event": "error", "id", "message", "detail", "cancelled"}`.
- Durante una orden pueden llegar `{"event": "progress", "title", "steps", "current"}` y `{"event": "prompt", …}`. La ventana contesta con `{"answer": "…"}` o `{"cancel": true}`.
- Lo que Python imprime va a stderr y aparece en «Ver registro».
- Solo se aceptan las órdenes de la lista `COMMANDS`.

## Instalador sin conexión

Reproduce el resultado de `createinstallmedia` sin necesitar un Mac:

1. Busca en el catálogo de Apple el `InstallAssistant.pkg` más nuevo de la versión elegida (Big Sur a Tahoe).
2. Lo descarga por trozos. Cada uno se comprueba con el SHA-256 de `integrityDataV1`, y si se corta, continúa.
3. Prepara el pendrive en GPT: una partición FAT32 de 2 GB con el nombre de la versión («OC TAHOE», «OC SEQUOIA»…) para la EFI y otra HFS+ para el instalador.
4. Escribe la partición HFS+ directamente en el disco y la vuelve a leer entera.
5. Copia la EFI.

Trampas que ya costaron una prueba fallida:

- `Contents/SharedSupport/SharedSupport.dmg` tiene que ser el **`InstallAssistant.pkg` completo**. El instalador comprueba su firma; con solo la imagen interior dice que «está dañado».
- El `Digest` del catálogo es solo el SHA-1 del índice del paquete, no del archivo.
- El archivo de avance del proceso con permisos de administrador no puede estar en una carpeta de `mkdtemp`: la aplicación no podría leerlo.
- `HideAuxiliary` debe ser `False` o el menú de OpenCore oculta el instalador.

## Wi-Fi Realtek RTL8852AE y RTL8851BE

AirPort_RTW89 (hasta la 0.8.5) crea la interfaz de AirDrop, `awdl0`, antes de comprobar si la tarjeta la admite. En estas dos no puede: la quita con el candado del Wi-Fi tomado y macOS se bloquea. Se nota en el arranque o el apagado, que no terminan, y en que no aparecen las memorias USB.

`rtw89_awdl.py` lo evita solo en esas tarjetas:

- Descarga la versión 0.8.0, que es la probada con el cambio.
- Hace que `owlyRequestAWDLCreate` responda «no admitido» al entrar (6 bytes). Busca la función por su nombre y no toca nada si el código no es el esperado: en ese caso no se genera la EFI.
- Deja fuera `OwlyAirLinkBridge`, que solo sirve para AirDrop.

Cuando el autor lo corrija, este módulo se puede quitar.

## Seguridad que hay que conservar

- Antes de formatear, `guard_lines` comprueba otra vez que es el mismo disco, que es USB y que no es el del sistema.
- Hay que escribir BORRAR.
- `HashingDisk` no permite escribir fuera de la partición.
- Solo se piden permisos de administrador para formatear y escribir el pendrive.
- Las herramientas externas se descargan con SHA-256 fijado. Los temas, salvo el predeterminado, no tienen un hash publicado para todos: solo se extraen imágenes, fuentes y etiquetas.

## Versión para Mac

Rama `version-mac`. Ya funciona en macOS: la ventana, generar la EFI, importar el reporte y el mapa USB del PC, preparar el pendrive en una imagen de disco y el paquete `.dmg` (`gui/build-mac.sh`). Falta probar un pendrive real y el paquete en un Apple Silicon.

- `Scripts/disks_windows.py` y `Scripts/disks_mac.py` tienen las mismas funciones; `usb_installer.py` y `offline_installer.py` eligen una según el sistema.
- En Mac se comprueba lo escrito antes de cerrar el disco: al cerrarlo, macOS monta el volumen y lo modifica.
- `diskutil partitionDisk -noEFI` deja la misma distribución que en Windows. Reserva 128 MiB después de HFS+.
- Al actualizar se borra el Python anterior antes de extraer el nuevo: macOS no deja ejecutar un programa sobrescrito en el mismo archivo.

### Sirve sin cambios

`gui_bridge.py`, `apple_images.py`, `hfs_writer.py`, `picker_theme.py`, la descarga de `offline_installer.py`, la generación de la EFI y casi toda la ventana, porque Avalonia funciona en macOS. `smbios.py` y `dsdt.py` ya eligen las herramientas de Mac (`macserial`, `iasl`).

### Hay que cambiarlo

| Parte | Windows | Mac |
|---|---|---|
| Listar discos (`list_disks`) | `Get-Disk` | `diskutil list -plist external physical` y `diskutil info -plist` |
| Comprobar el disco (`guard_lines`) | Número de serie, tamaño y bus | Identificador, tamaño, bus y que no sea interno; repetirlo dentro del proceso con permisos |
| Formatear | `New-Partition`, `Format-Volume` | `diskutil partitionDisk diskN GPT …` |
| Escribir el instalador | `\\.\PhysicalDriveN` | Desmontar y escribir en `/dev/rdiskNsM` con `hfs_writer`, o usar `createinstallmedia` |
| Permisos de administrador | `Start-Process -Verb RunAs` | `osascript … with administrator privileges` o un asistente firmado |
| Abrir una carpeta (`OpenFolder`) | `explorer.exe` | `open` |
| Datos de trabajo | `%LOCALAPPDATA%` | `~/Library/Application Support/OpCoreSimplify` |
| Python embebido | Paquete «embed» de python.org | Una distribución portátil para `x86_64` y `arm64`; hay que conservar los permisos de ejecución al extraer |
| Consola (`Terminal.cs`) | ConPTY | No hace falta si no se incluye el mapeo |
| Compilación | `build.ps1` → `.exe` | Un script que cree el `.app` y el `.dmg`, con icono `.icns` |

### No existe en Mac

- **Reporte de hardware:** Hardware Sniffer solo funciona en Windows, y además el Mac no es el equipo de destino. La versión de Mac debe pedir un `Report.json` creado en el PC.
- **Mapa USB:** USBToolBox se usa en el PC de destino. En Mac se puede importar un `UTBMap.kext` ya hecho o seguir con el genérico.

### Decisiones tomadas

1. El pendrive se escribe con `hfs_writer`, igual que en Windows.
2. Mismo repositorio, con el código de discos separado por sistema.
3. Sin cuenta de desarrollador de Apple: la primera vez hay que autorizar la aplicación a mano.

### Falta

1. Crear un pendrive real y arrancarlo.
2. Abrir el paquete de Apple Silicon en uno de esos Mac: se compila, pero no se ha ejecutado.
3. Probar la versión de Windows con el código de discos separado, antes de fusionar.

## Compilar y probar

```powershell
python -m unittest discover -s tests
powershell -ExecutionPolicy Bypass -File gui\build.ps1   # deja dist\OpCoreSimplify.exe
gui/build-mac.sh x64      # en Mac; o arm64. Deja dist/OpCoreSimplify-<versión>-intel.dmg
```

Necesita Python 3 y el SDK de .NET 9. `test_my_hardware.py` se omite si no hay un reporte propio en `SysReport/`.
