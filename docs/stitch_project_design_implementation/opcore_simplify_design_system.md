---
name: "OpCore Simplify"
description: "Sobrio sistema de diseño técnico para escritorio Windows 11, con soporte nativo para tema claro y oscuro, jerarquía clara de asistente por pasos y acentos semánticos estrictos."
---

## Overview

OpCore Simplify es una herramienta técnica de escritorio para Windows 11 (Avalonia) que guía al usuario paso a paso en la preparación de OpenCore y macOS. La interfaz prioriza la claridad operativa, la legibilidad de datos de hardware y la seguridad en acciones críticas: sobria, precisa y sin adornos superfluos.

El estilo combina la limpieza estructural de **Fluent Design (Windows 11)** con una jerarquía funcional de herramienta de ingeniería: una barra lateral fija de 240 px para el progreso del asistente, un área central espaciosa para la toma de decisiones y una barra inferior persistente con acceso al registro técnico.

## Colors

La interfaz parte por defecto de un **tema oscuro profundo** sobre superficies obsidiana-índigo (`#0F0E17`) —con soporte para alternar a tema claro— combinado con un índigo eléctrico saturado (`#818CF8` / `#4F46E5`) como color de acento principal y cian brillante (`#22D3EE`) para iconos y detalles técnicos. Los colores semánticos mantienen su significado estricto: esmeralda vivo para pasos completados y versiones recomendadas, ámbar intenso para avisos, y rojo para errores y acciones destructivas que borran datos.

```yaml
colors:
  light:
    primary: "#3525CD"
    on-primary: "#FFFFFF"
    primary-container: "#4F46E5"
    on-primary-container: "#DAD7FF"
    secondary: "#006780"
    on-secondary: "#FFFFFF"
    secondary-container: "#76DCFF"
    on-secondary-container: "#003543"
    tertiary: "#7E3000"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#A44100"
    on-tertiary-container: "#FFD2BE"
    success: "#15803D"
    on-success: "#FFFFFF"
    success-container: "#DCFCE7"
    on-success-container: "#14532D"
    warning: "#B45309"
    on-warning: "#FFFFFF"
    warning-container: "#FEF3C7"
    on-warning-container: "#78350F"
    error: "#BA1A1A"
    on-error: "#FFFFFF"
    error-container: "#FFDAD6"
    on-error-container: "#93000A"
    background: "#F5F2FF"
    on-background: "#1B1B24"
    surface: "#FCF8FF"
    surface-dim: "#DCD8E5"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F5F2FF"
    surface-container: "#F0ECF9"
    surface-container-high: "#EAE6F4"
    surface-container-highest: "#E4E1EE"
    on-surface: "#1B1B24"
    surface-variant: "#E3E0F4"
    on-surface-variant: "#464555"
    outline: "#777587"
    outline-variant: "#C7C4D8"
    inverse-surface: "#302F39"
    inverse-on-surface: "#F3EFFC"
    inverse-primary: "#818CF8"
  dark:
    primary: "#818CF8"
    on-primary: "#0B0A1F"
    primary-container: "#4F46E5"
    on-primary-container: "#EEF2FF"
    secondary: "#22D3EE"
    on-secondary: "#042F38"
    secondary-container: "#0891B2"
    on-secondary-container: "#1C1F1F"
    tertiary: "#FB923C"
    on-tertiary: "#431407"
    tertiary-container: "#9A3412"
    on-tertiary-container: "#FFEDD5"
    success: "#4ADE80"
    on-success: "#052E16"
    success-container: "#14532D"
    on-success-container: "#DCFCE7"
    warning: "#FBBF24"
    on-warning: "#451A03"
    warning-container: "#78350F"
    on-warning-container: "#FEF3C7"
    error: "#F87171"
    on-error: "#450A0A"
    error-container: "#7F1D1D"
    on-error-container: "#FEE2E2"
    background: "#0B0A12"
    on-background: "#E8E6F3"
    surface: "#0F0E17"
    surface-dim: "#0B0A12"
    surface-bright: "#302D45"
    surface-container-lowest: "#08070D"
    surface-container-low: "#161522"
    surface-container: "#1D1B2B"
    surface-container-high: "#262438"
    surface-container-highest: "#302D45"
    on-surface: "#E8E6F3"
    surface-variant: "#3D3A54"
    on-surface-variant: "#C2BFD6"
    outline: "#8C89A3"
    outline-variant: "#3D3A54"
    inverse-surface: "#E8E6F3"
    inverse-on-surface: "#1B1B24"
    inverse-primary: "#4F46E5"
```

## Typography

La jerarquía tipográfica sustituye la fuente de sistema Segoe UI Variable por **Mulish** en títulos de paso y encabezados, e **Instrument Sans** para etiquetas, controles y texto funcional. **Source Code Pro** se reserva exclusivamente para rutas de archivos, identificadores SMBIOS, códecs, registros de consola y comandos técnicos.

```yaml
typography:
  display-md:
    fontFamily: "Mulish"
    fontSize: 36px
    fontWeight: 700
    lineHeight: 44px
    letterSpacing: -0.5px
  display-md-mobile:
    fontFamily: "Mulish"
    fontSize: 28px
    fontWeight: 700
    lineHeight: 36px
    letterSpacing: -0.25px
  headline-lg:
    fontFamily: "Mulish"
    fontSize: 24px
    fontWeight: 700
    lineHeight: 32px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Mulish"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: 0px
  title-md:
    fontFamily: "Instrument Sans"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 16px
    letterSpacing: 0.2px
  label-sm:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 14px
    letterSpacing: 0.3px
  mono-md:
    fontFamily: "Source Code Pro"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Source Code Pro"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
```

## Layout & Spacing

La ventana de escritorio sigue una retícula estructurada pensada para 1100 × 720 px (mínimo 960 × 640 px) con tres zonas fijas: barra lateral izquierda de 240 px, área de contenido central con ancho máximo legible y barra inferior de acciones. La escala de espaciado usa pasos estrictos de 4 px y 8 px.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 12px
  gutter-lg: 16px
  gutter-xl: 24px
  section: 32px
  page-margin: 32px
```

## Elevation & Depth

La profundidad se construye mediante **capas tonales** y **bordes sutiles de 1 px** (`outline-variant`), sin sombras pesadas ni desenfoques decorativos. La barra lateral y la barra inferior usan `surface-container-low`, el lienzo central usa `surface` y las tarjetas interactivas o de resumen se elevan sobre `surface-container-lowest` con un borde de 1 px.

## Shapes

Geometría limpia y técnica propia de Windows 11: radios contenidos de 6 px para controles y botones, 8 px para tarjetas y paneles, y 9999 px solo para píldoras de estado o indicadores circulares.

```yaml
rounded:
  sm: 4px
  DEFAULT: 6px
  md: 8px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Las transiciones son rápidas y discretas, sin rebotes ni animaciones decorativas continuas. Los cambios de estado en botones y filas responden de inmediato; el panel desplegable de registro entra con desaceleración suave.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  panel-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  panel-exit:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

- **Tono:** Directo, técnico y claro, siempre en español. Sin tecnicismos innecesarios cuando hay una explicación simple, y sin mensajes de relleno.
- **Mayúsculas:** Tipo oración en títulos, pasos y botones ("Paso 1 de 7 · Reporte de hardware", "Crear un reporte nuevo", "Ver registro").
- **Acciones:** Verbos concretos que describen el resultado ("Usar este reporte", "Generar EFI", "Crear USB", "Abrir carpeta").
- **Seguridad:** Todo aviso sobre borrado de discos o pérdida de datos se formula de forma explícita y en rojo únicamente en el punto de confirmación.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Alert** → `@components/alert.html` — `alert-info`
- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Typography** → `@components/typography.html` — `typography-display`, `typography-body`, `typography-label`
