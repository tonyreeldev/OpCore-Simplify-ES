# Interfaz gráfica de OpCore Simplify (Avalonia)

Este documento describe las pantallas de la versión gráfica de OpCore Simplify para diseñarlas en Google Stitch. La interfaz se hará en Avalonia y se distribuirá como un solo `.exe` para Windows. La lógica no cambia: la interfaz llama por dentro al código Python que ya existe (`Scripts/wizard.py` y `Scripts/usb_installer.py`) y le pasa las respuestas que antes se escribían en la consola.

## Qué hace la aplicación

Prepara en Windows todo lo necesario para instalar macOS en un PC: lee el hardware, deja que el usuario elija la versión de macOS, genera la carpeta EFI de OpenCore, mapea los puertos USB y crea un pendrive de instalación. Lo que pasa fuera de Windows (la BIOS, el arranque desde el USB, la instalación de macOS y los parches de OCLP) no se puede automatizar, así que la última pantalla lo explica como una guía.

## Estilo

- Aplicación de escritorio para Windows 11. Ventana de 1100 × 720 px, redimensionable, con un mínimo de 960 × 640.
- Todo el texto en español.
- Tema claro y tema oscuro, siguiendo el del sistema.
- Aspecto sobrio, de herramienta técnica. Un color de acento para las acciones principales, ámbar para avisos y rojo solo para lo que borra datos.
- Fuente del sistema (Segoe UI Variable). Monoespaciada para rutas, registros y nombres de archivos.

## Estructura de la ventana

Todas las pantallas del asistente comparten tres zonas:

1. **Barra lateral izquierda (240 px).** El logo y el nombre de la app arriba. Debajo, la lista de pasos con su estado: pendiente, actual, hecho o con error. Los pasos hechos se pueden pulsar para volver a ellos.
   1. Reporte de hardware
   2. Versión de macOS
   3. Ajustes del hardware
   4. Generar EFI
   5. Mapa USB
   6. Crear USB
   7. Instalar macOS
2. **Contenido central.** El título del paso ("Paso 2 de 7 · Versión de macOS"), una frase que explica qué se hace y el contenido propio del paso.
3. **Barra inferior.** "Atrás" a la izquierda y "Siguiente" a la derecha. Un botón "Ver registro" abre un panel desplegable con la salida técnica en texto monoespaciado. Las acciones de cada paso ("Generar EFI", "Crear USB") van dentro del contenido, no en esta barra.

## Navegación entre pasos

"Siguiente" empieza **desactivado**, con un tono gris y sin flecha de color. Se activa solo cuando el paso está completo. Mientras está desactivado, al pasar el ratón por encima aparece qué falta (por ejemplo "Elige una versión de macOS").

| Paso | Botón de la derecha | Se activa cuando | Qué falta (texto de ayuda) |
|---|---|---|---|
| 0. Bienvenida | Empezar | Siempre | — |
| 1. Reporte de hardware | Siguiente | Hay un reporte elegido y válido | "Elige o crea un reporte de hardware" |
| 2. Versión de macOS | Siguiente | Hay una versión elegida y, si necesita OCLP, se aceptó el aviso | "Elige una versión de macOS" |
| 3. Ajustes del hardware | Siguiente | Siempre: los valores propuestos ya son válidos | — |
| 4. Generar EFI | Siguiente | La EFI se generó sin errores | "Genera la EFI primero" |
| 5. Mapa USB | Siguiente | Se eligió una opción y, si se mapeó, ningún controlador pasa de 15 puertos | "Elige cómo mapear los puertos USB" |
| 6. Crear USB | Siguiente: instalar macOS | El USB se creó sin errores | "Crea el USB de instalación primero" |
| 7. Instalar macOS | Cerrar | Siempre | — |

Durante una operación larga (crear el reporte, generar la EFI, descargar la recuperación o formatear), "Atrás", "Siguiente" y los pasos de la barra lateral se desactivan hasta que termina. "Atrás" no aparece en la pantalla de bienvenida.

En la barra lateral solo se pueden pulsar los pasos hechos y el actual. Si el usuario vuelve atrás y cambia algo que afecta a lo siguiente (otro reporte u otra versión de macOS), los pasos posteriores vuelven a "pendiente".

## Pantallas

### 0. Bienvenida

- Qué hace la app, en tres líneas.
- Requisitos: Windows 10 u 11, conexión a internet y un pendrive de 16 GB o más.
- Aviso: crear el USB borra el pendrive y la instalación de macOS puede borrar un disco del equipo.
- Botón "Empezar".

### 1. Reporte de hardware

- Si ya existe un reporte: una tarjeta con el nombre del equipo (por ejemplo "HP Laptop 15-ef2xxx"), el procesador, la gráfica y la fecha del reporte. Botón "Usar este reporte".
- Botón "Crear un reporte nuevo". Muestra una barra de progreso mientras lee el hardware y las tablas ACPI.
- Enlace "Elegir otro archivo…" para abrir un `Report.json`.
- Estado de error: si el reporte no es válido, una lista de errores en rojo y avisos en ámbar, con el botón "Crear un reporte nuevo".

### 2. Versión de macOS

- Lista de las versiones compatibles con el hardware, de la más nueva a la más antigua. Cada fila lleva el nombre (por ejemplo "macOS Sonoma 14") y etiquetas:
  - "Recomendada" (verde)
  - "Requiere OCLP" (ámbar)
  - "Sin descarga automática para el USB" (gris)
- La recomendada aparece marcada como sugerencia, pero el usuario tiene que elegir. Nada se selecciona por él sin que lo vea.
- Si el hardware no es compatible con ninguna versión, un estado vacío que lo explica.
- **Diálogo de OCLP**, al elegir una versión con la etiqueta "Requiere OCLP":
  - Título: "Esta versión necesita OpenCore Legacy Patcher".
  - Riesgos: desactiva SIP y AMFI; hay que volver a aplicar OCLP tras cada actualización de macOS; OCLP no da soporte oficial a Hackintosh.
  - Botones: "Elegir otra versión" y "Continuar con OCLP".

### 3. Ajustes del hardware

Hoy son preguntas sueltas en la consola. En la interfaz van agrupadas en una sola pantalla con secciones plegables. Cada sección muestra el valor propuesto y solo se despliega si el usuario quiere cambiarlo.

- **Arranque:** "Crear la EFI para UEFI" (interruptor, activado por defecto).
- **Gráfica:** si hay varias gráficas, elegir cuál usar. Si es AMD, elegir el kext (por ejemplo NootedRed).
- **WiFi:** kext propuesto según la tarjeta (por ejemplo AirPort_RTW89 o itlwm). Opción para importar las redes WiFi guardadas en Windows.
- **Audio:** lista de layout-id del códec con la opción propuesta marcada y una nota: "Si no hay sonido después de instalar, prueba otro".
- **Modelo de Mac (SMBIOS):** el modelo propuesto, con un desplegable para cambiarlo.
- **Parches ACPI** y **kexts:** listas de casillas para usuarios avanzados, plegadas por defecto.
- **Dispositivos sin soporte:** lista de lo que se desactiva (por ejemplo Bluetooth o micrófono), con un icono gris. Solo informativa.

### 4. Generar EFI

- Resumen antes de generar: equipo, versión de macOS (con "con OCLP" si aplica), modelo SMBIOS y dispositivos sin soporte.
- Botón "Generar EFI".
- Progreso por etapas, cada una con su icono de estado:
  1. Descargar OpenCore y los kexts
  2. Aplicar los parches ACPI
  3. Crear el config.plist
  4. Copiar los archivos
- Al terminar:
  - La ruta de la EFI, con el botón "Abrir carpeta".
  - Una tarjeta ámbar "Ajustes necesarios en la BIOS", con una lista de comprobación (por ejemplo "Desactivar Secure Boot").
- Si falla la descarga: mensaje de error y botón "Reintentar".

### 5. Mapa USB

- Explicación corta: "El mapa USB hace que funcionen todos los puertos y respeta el límite de 15 por controlador de macOS".
- Tres opciones en tarjetas seleccionables:
  - "Mapear ahora con USBToolBox" (recomendada)
  - "Usar el mapa existente (creado el AAAA-MM-DD HH:MM)", visible solo si ya hay un mapa
  - "Omitir y usar el mapa genérico"
- **Guía de USBToolBox.** USBToolBox se abre en otra ventana, así que esta pantalla le acompaña con instrucciones numeradas:
  1. Pulsa D y conecta un USB 2.0 y un USB 3.0 en cada puerto, incluidas las dos caras de cada USB-C.
  2. Pulsa B y luego S.
  3. Deja como máximo 15 puertos por controlador. La webcam y el Bluetooth deben ser tipo 255.
  4. Pulsa K para crear el kext y Q para salir.
  - Aviso: no actives "Use Native Classes".
  - Indicador "Esperando a que cierres USBToolBox…".
- **Resultado:** una fila por controlador con el número de puertos y una barra de 0 a 15. En rojo si pasa de 15, con el botón "Volver a mapear".

### 6. Crear USB

- Lista de los discos USB conectados: nombre, tamaño y número de disco. Botón "Buscar de nuevo". Si no hay ninguno, un estado vacío que pide conectar el pendrive.
- **Confirmación** (pantalla o diálogo con borde rojo):
  - Qué se descarga: la recuperación oficial de Apple de la versión elegida.
  - Qué se copia: la EFI generada.
  - En rojo: "Se borrará todo el contenido de: Disco 2 · Kingston DataTraveler (28,9 GB)".
  - Nota: "Windows pedirá permiso de administrador para formatear".
  - Campo de texto: "Escribe BORRAR para continuar". El botón "Crear USB" se activa solo cuando el texto coincide.
- **Progreso por etapas:**
  1. Descargar la recuperación de Apple (barra con MB y velocidad)
  2. Formatear el USB en FAT32
  3. Copiar la recuperación
  4. Copiar la EFI
- **Final:** "USB de instalación listo en D:\" y el botón "Siguiente: instalar macOS".
- **Error:** el mensaje, si se llegó a borrar algo o no, y el botón "Reintentar".

### 7. Instalar macOS (guía)

Una lista de comprobación que el usuario marca a mano. La app no puede comprobar estos pasos.

1. Revisa los ajustes de la BIOS del paso 4.
2. Reinicia y abre el menú de arranque (en equipos HP, F9). Elige el USB.
3. En el menú de OpenCore elige la entrada del instalador. Si no aparece, pulsa la barra espaciadora.
4. En la Utilidad de Discos, borra el disco de destino como APFS con esquema GUID. Aviso en rojo: esto borra todo el disco, Windows incluido.
5. Instala macOS. En cada reinicio elige en OpenCore la entrada del instalador o del disco.
6. Si el instalador no tiene WiFi, usa un adaptador USB-Ethernet.
7. Si la versión necesita OCLP, aplica los root patches cuando termines de instalar.

Al final, el botón "Abrir carpeta de la EFI" (para copiarla después al disco interno) y el botón "Cerrar".

## Elementos comunes

- **Panel de registro:** se despliega desde abajo, con texto monoespaciado, desplazamiento automático y botón "Copiar".
- **Diálogo de error:** un título, un mensaje en lenguaje claro, los detalles técnicos plegados y los botones "Reintentar" y "Copiar detalles".
- **Aviso de administrador:** antes de cualquier acción que muestre el aviso de Windows, una línea que explique por qué se pide.
- **Actualizaciones:** una barra fina arriba cuando hay una versión nueva de los datos o de los kexts.

## Prompt para Stitch

> Diseña una aplicación de escritorio para Windows 11 llamada "OpCore Simplify", en español, con tema claro y oscuro. Es un asistente de 7 pasos con una barra lateral izquierda que muestra el progreso (Reporte de hardware, Versión de macOS, Ajustes del hardware, Generar EFI, Mapa USB, Crear USB, Instalar macOS), un área central con el contenido del paso y una barra inferior con "Atrás" y "Siguiente". "Siguiente" se ve desactivado (gris) hasta que el paso está completo, y muestra qué falta al pasar el ratón por encima; dibuja cada pantalla en su estado inicial, con "Siguiente" desactivado, salvo en Bienvenida, Ajustes del hardware y la guía final. Estilo sobrio de herramienta técnica: un color de acento, ámbar para avisos y rojo solo para acciones que borran datos. Incluye estas pantallas: bienvenida; tarjeta del reporte de hardware; lista de versiones de macOS con etiquetas "Recomendada" y "Requiere OCLP"; ajustes del hardware en secciones plegables; generación de la EFI con progreso por etapas y una lista de ajustes de BIOS; mapa USB con tres opciones y barras de puertos por controlador (máximo 15); creación del USB con lista de discos, una confirmación roja en la que hay que escribir BORRAR y progreso por etapas; y una guía final con casillas para instalar macOS.

## Implementación

- `gui/`: la aplicación Avalonia (.NET 9). `MainWindow.cs` contiene las pantallas y las reglas de "Siguiente"; `Backend.cs` arranca Python y habla con él.
- `Scripts/gui_bridge.py`: recibe órdenes en JSON por stdin y responde por stdout. Las preguntas que el código Python hace en la consola (layout de audio, kexts, SMBIOS…) aparecen como diálogos.
- `gui/build.ps1` genera `dist\OpCoreSimplify.exe`, un solo archivo con la interfaz, Python 3.14 embebido y el código. Necesita el SDK de .NET 9 y Python con pip.
- Al abrirse por primera vez, el .exe extrae su contenido en `%LOCALAPPDATA%\OpCoreSimplify`. Ahí quedan también `Results\`, `SysReport\` y `USBMap\`.
- Para desarrollar: `dotnet run --project gui`. Sin el paquete embebido, usa el código del repo y el `python` del PATH.
