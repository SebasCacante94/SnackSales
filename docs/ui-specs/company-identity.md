# Company Identity (nombre y logo de la empresa)

**Estado:** aprobada 2026-11-15; extensión Site icon aprobada 2026-11-23
(ADR 0022). Tickets 01 (nombre comercial y superficies visibles), 02 (singleton,
permiso, servicio de escritura, vistas pública y maestra, caché y auditoría),
03 (página Empresa y editor raster con Cropper), 04 (forma, conflicto de versión
y eliminación), 05 (encabezado de identidad del comprobante), 06 (retención,
poda y limpieza de huérfanos), 07 (inspección estructural de SVG y calidad
honesta), 08 (módulo «Empresa» en Auditoría) y las correcciones BUG-101 /
UIX-101 (arrastre en el recortador, validación temprana de 5 MB / 256 × 256 px
/ `.svgz`, SVG rasterizado sin deformación y vistas previas en vivo) y UIX-102
(slot único de errores de archivo, transición sin parpadeo, guard de cambios y
banner estándar de éxito) y UIX-103 (reposo limpio tras guardar, espaciado del
error y eliminación junto al resumen) y UIX-104 (miniaturas de Forma del logo
sincronizadas con el recorte en vivo) implementados. La extensión Site icon
(sección 8.6) queda especificada; su implementación se rige por ADR 0022 y
`docs/ui-specs/error-pages.md`.
**Autoridad:** este documento y ADR 0019 para la identidad; ADR 0022 y
`docs/ui-specs/error-pages.md` para el Site icon y las páginas de error. Para
esta capacidad, `docs/spec-mvp.md` se conserva como historial y no es la fuente
de implementación.
**Referencias:** ADR 0010 (datos congelados de Venta), ADR 0014 (Admin
exclusivo del superusuario), ADR 0006 (Application Shell), ADR 0009
(componente compartido de confirmación), ADR 0022 (Site icon y páginas de
error), `docs/PRD.md` (FR-045 / BR-035).

---

## 1. Alcance

**Incluido**

- Nombre comercial configurable por despliegue mediante `COMPANY_NAME`.
- Logo global único, con recorte cuadrado definitivo, tres formas y tres
  resoluciones.
- Site icon derivado del logo: PNG 32, ICO 16/32/48 y Apple Touch 180, con
  monograma y fallback estático, backfill para logos existentes y rutas
  versionada/estable.
- Página de administración del logo para un Administrador con
  `company.manage_logo`.
- Identidad en sidebar/drawer, login, cuatro pantallas de restablecimiento y
  las cuatro superficies del comprobante.
- Fallback sin logo.
- Auditoría de los cambios del logo.
- Vista pública versionada del logo.
- Retención y caché coherentes con la versión almacenada.

**Fuera de alcance**

- Editar el nombre comercial desde la interfaz.
- Varios logos, sucursales o identidad por usuario.
- Historial visible o restauración de versiones.
- Rotación, recorte libre, filtros o eliminación de fondos.
- Logo en CSV/XLSX.
- Almacenar o servir SVG.
- Cambios en el módulo de Inventario o en su clasificación de auditoría.
- Arrastrar y soltar para seleccionar el archivo (v1).

---

## 2. Términos

- **Company identity**: identidad visible de la empresa que opera el sistema,
  formada por el nombre comercial, un logo opcional y un Site icon derivado.
  Global para el despliegue, no por usuario, sucursal ni venta.
- **Company name**: nombre comercial visible. Por defecto `Snacksales`; el
  negocio actual usa `Snacho's`. Distinto de `SnackSales`, nombre técnico del
  proyecto. No se congela en los comprobantes.
- **Company logo**: imagen opcional, recortada a un cuadrado definitivo y
  almacenada en tres resoluciones. La forma se aplica en el servidor.
- **Site icon**: icono de pestaña y de pantalla de inicio derivado del logo.
  Tres variantes generadas por el servidor (PNG 32, ICO 16/32/48 y Apple Touch
  180); sin logo, monograma de la inicial; fallback estático si la generación
  falla. No es un segundo logo ni se edita por separado.
- **Logo shape**: cuadrada, redondeada o circular. Propiedad del logo; sin
  logo, circular.
- **Logo fallback**: inicial del nombre dentro de la forma, solo en pantalla;
  nunca en documentos.

---

## 3. Nombre comercial

- Se lee de `COMPANY_NAME` en `config/settings/base.py`, se normaliza y se
  expone como `settings.COMPANY_NAME`.
- Valor por defecto: `Snacksales`.
- El despliegue real configura `COMPANY_NAME=Snacho's`.
- `SnackSales` es el nombre técnico del proyecto y no se renombra en código,
  repositorio, contenedores, base de datos ni documentación técnica.
- Normalización: recortar, colapsar espacios internos, rechazar vacío, blanco,
  saltos de línea, caracteres de control y longitud superior a 60 caracteres.
- Un valor inválido falla al arrancar con `ImproperlyConfigured` y un mensaje
  que nombra la variable, sin volcar el valor.
- Cambiar el nombre requiere editar el entorno y reiniciar o recrear el
  contenedor. No hay migración, no se audita y no se congela por venta.
- Inicial: primera letra o carácter alfanumérico; si no hay, primer carácter no
  espacio; si no hay, `?`.
- La sidebar trunca con elipsis y conserva el nombre completo en `title` y en
  el texto accesible. Los documentos permiten que el nombre envuelva.

**Punto único de composición**

`company_identity()` devuelve un objeto inmutable con:

- `name`
- `initial`
- `has_logo`
- `shape`
- `version`
- `logo_url`
- `logo_small_url`
- `updated_at`

El context processor expone `company`. Ninguna plantilla lee `COMPANY_NAME`
directamente. El estado final paga una consulta por página completa (el
singleton del logo); el ticket 01 no realizaba ninguna y el ticket 02 añade esa
única lectura.

**Implementado en el ticket 01 (2026-11-15), sin lectura de base:**
`company_identity()` devuelve `name`, `initial`, `has_logo=False`,
`shape="circle"`, `version=0`, `logo_url=None`, `logo_small_url=None` y
`updated_at=None`. La normalización vive en `apps/company/naming.py` (módulo
hoja sin settings, modelos ni registro de apps) y `config/settings/base.py` la
aplica al arrancar; la composición vive en `apps/company/identity.py` y el
context processor en `apps/company/context_processors.py`.

**Implementado en el ticket 02 (2026-11-16):** el mismo `company_identity()`
lee el singleton `CompanyLogo` con una sola consulta por render y amplía el
objeto con `shape`, `version`, `logo_url`, `logo_small_url` y `updated_at`.
Sigue habiendo una sola función, un solo context processor y un solo objeto
`CompanyIdentity`; no se creó un segundo punto de composición. Sin logo (o con
la fila incompleta) reporta el estado sin logo documentado: forma circular,
URLs y `updated_at` nulos, y conserva la versión real de la fila porque la
versión nunca se reinicia (una eliminación futura también la incrementa). La
propiedad
`fallback_shape_class` da a la inicial de pantalla la forma vigente. El
presupuesto del dashboard pasa a 14 por esa lectura.

---

## 4. Modelo de datos

### 4.1 `CompanyLogo` (singleton)

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID fijo | `00000000-0000-0000-0000-000000000001`; `CheckConstraint` impide otro. |
| `shape` | `square` / `rounded` / `circle` | Por defecto `circle`. |
| `version` | entero positivo | Empieza en 0; solo sube con un cambio real, incluida la eliminación. Nunca se reinicia. |
| `master` | `FileField` | Nombre real del maestro de la versión vigente, 1024 × 1024, sin forma. |
| `display` | `FileField` | Nombre real del display de la versión vigente, 512 × 512, con forma. |
| `small` | `FileField` | Nombre real del small de la versión vigente, 128 × 128, con forma. |
| `updated_at` | fecha/hora | Para la página; la auditoría es la autoridad del autor. |

- Una sola fila, creada por migración de datos con `shape=circle`, versión 0 y
  archivos vacíos.
- Sin `updated_by`: el actor está en `AuditLog`.
- Sin registro en Django Admin.
- Sin borrado físico de la fila.

### 4.2 `CompanyLogoVersion` (metadatos de versiones)

| Campo | Tipo | Notas |
|---|---|---|
| `version` | entero único | Versión de los archivos. |
| `token` | UUID único | Directorio de almacenamiento del intento. |
| `master_name` | texto | Nombre real devuelto por `storage.save()`. |
| `display_name` | texto | Nombre real devuelto por `storage.save()`. |
| `small_name` | texto | Nombre real devuelto por `storage.save()`. |
| `created_at` | fecha/hora | Fecha determinista de la versión; fuente de la retención y de la caché. |

- No es una UI de historial. Es la fuente determinista para servir versiones,
  podarlas y conservar sus metadatos cuando la limpieza falla.
- Se crea en la misma transacción que la fila singleton y la auditoría, después
  de que las tres variantes se hayan escrito.
- No se expone en Admin ni en ninguna ruta.
- No se crea fila para la versión 0 ni para una eliminación sin archivos.

### 4.3 Restricciones y migraciones

- `company.0001_initial`: `CompanyLogo`, `CompanyLogoVersion`, UUID fijo,
  `CheckConstraint` de fila única, `version` única y `token` único.
- `company.0002_seed_company_logo`: crea la fila singleton, versión 0, sin
  archivos.
- `accounts.0008_seed_company_permission`: depende de `company.0001`, añade
  `company.manage_logo` y reconcilia el grupo Administrador mediante
  `sync_permission_catalog()`.
- Las migraciones no importan modelos vivos; usan el estado histórico y el UUID
  literal.

**Implementado en el ticket 02 (2026-11-16):** `company.0001`, `company.0002`,
`accounts.0008` y `audit.0007` (las 31 acciones) están aplicadas. El singleton
existe desde la migración; el servicio nunca lo crea ni lo borra.

---

## 5. Archivos, versiones y consistencia

### 5.1 Nombres y URL

- Cada intento genera un `token` UUID y escribe bajo
  `company/logo/<token>/`.
- Los nombres solicitados son `master.png`, `display.png` y `small.png`, pero
  **nunca se asume que el almacenamiento los conserve**: se guarda el nombre
  real que devuelve `storage.save()`. Si el backend añade un sufijo por
  colisión, ese nombre real es el que queda en `CompanyLogoVersion` y en el
  singleton.
- La URL pública es versionada:
  `/empresa/logo/<int:version>/display/` y `/small/`.
- La vista busca `CompanyLogoVersion` por `version` y sirve el nombre real del
  campo correspondiente. No construye la ruta a partir de un nombre supuesto.
- El maestro se sirve en `/empresa/logo/maestro/`, con sesión y permiso,
  `private, no-store`, desde la versión vigente.
- No se conserva la imagen original ni zonas fuera del recorte. Para cambiar el
  encuadre hay que volver a cargar la imagen.

### 5.2 Protocolo de escritura

1. Procesar la imagen en memoria antes de tocar la base o el almacenamiento.
2. Abrir transacción y bloquear la fila singleton con `select_for_update`.
3. Generar un `token` UUID nuevo.
4. Escribir las tres variantes dentro del bloqueo.
5. Capturar y conservar los nombres reales devueltos.
6. Si falla cualquiera de las tres escrituras: borrar los nombres reales ya
   escritos, revertir la transacción y no crear fila de versión, ni actualizar
   el singleton, ni auditar. El logo anterior queda intacto.
7. Si las tres escrituras terminan: crear `CompanyLogoVersion` con versión,
   token, nombres reales y `created_at`; actualizar `CompanyLogo`; escribir la
   auditoría; confirmar.
8. En `on_commit`, podar versiones vencidas.

La transacción de PostgreSQL no hace atómicas las operaciones del
almacenamiento. La consistencia se apoya en el bloqueo de fila, el token único
por intento, los nombres reales en la tabla de versión y la limpieza de
intentos fallidos. No se presenta como una operación atómica única.

**Implementado en el ticket 02 (2026-11-16):** `set_company_logo` procesa la
imagen rasterizada en memoria, bloquea el singleton, escribe las tres variantes
bajo un token UUID, guarda los nombres reales devueltos, crea la fila de
versión, actualiza el singleton y audita dentro de la transacción. Si falla una
escritura, borra las variantes ya escritas y deja intacto el logo anterior; si
falla la base después de escribir, los archivos quedan huérfanos bajo un token
no referenciado y un reintento usa un token nuevo. **Ticket 06 (2026-11-16):**
el paso 8 se ejecuta con `transaction.on_commit` desde el guardado y desde la
eliminación, mediante `prune_company_logo_versions`.

### 5.3 Fallos y recuperación

| Fallo | Resultado |
|---|---|
| Falla una variante | Se borran las variantes ya escritas; el singleton existente permanece intacto; no hay fila de versión ni auditoría; el logo anterior sigue. |
| Falla la transacción después de escribir | El singleton existente permanece intacto; no hay fila de versión ni auditoría; los archivos quedan huérfanos bajo un token no referenciado. |
| Reintento tras un huérfano | Token nuevo; la versión puede reutilizarse sin colisión; el huérfano no se referencia. |
| Dos reemplazos consecutivos | El bloqueo serializa; cada uno obtiene versión y token propios; no se mezclan archivos; ambos se auditan. |
| Colisión de nombre en el backend | Se guarda el nombre real; la URL no codifica el nombre del archivo; la vista lo resuelve desde la fila. |
| Limpieza parcial de un intento | El huérfano queda sin fila de versión; el comando de limpieza lo puede borrar sin tocar la versión vigente. |

El protocolo normativo ante el fallo de una variante es el de la primera fila:
se borran los nombres reales ya escritos. El criterio de aceptación que habla
de archivos parciales huérfanos describe el caso en que ese borrado no puede
completarse o el fallo ocurre después de las tres escrituras (la transacción
de base); ambos son limpiables y nunca se referencian desde una fila vigente.

El servicio **nunca elimina ni recrea el singleton** ante un error. La fila
existe desde la migración; lo que se garantiza es que permanezca sin
modificaciones.

### 5.4 Poda

- Umbral: 395 días desde `CompanyLogoVersion.created_at`.
- Se excluye siempre la versión vigente de `CompanyLogo`.
- Para cada versión vencida: borrar `master_name`, `display_name` y
  `small_name`.
- `FileNotFoundError` se considera éxito.
- Si cualquiera de los tres borrados falla por otra causa, la fila de versión se
  conserva y la poda se reintenta en un guardado posterior.
- La fila solo se elimina cuando los tres archivos se borraron o ya no existían.
- La auditoría nunca se toca.
- La poda corre en un guardado exitoso, incluida la eliminación del logo. No hay
  proceso periódico.
- Si no se vuelve a guardar el logo, las versiones antiguas pueden permanecer
  más tiempo.

**Implementado en el ticket 06 (2026-11-16):** `prune_company_logo_versions`
vive en `apps/company/pruning.py`, junto a la aritmética de retención. Se
programa con `transaction.on_commit` desde `_store_processed_version` (guardado
de imagen y cambio solo de forma) y desde `remove_company_logo`; un no-op no
programa nada. Elimina solo versiones con `created_at` estrictamente anterior a
`now - 395 días`, excluye siempre la versión vigente del singleton y nunca toca
`AuditLog`. Intenta borrar los tres nombres reales; un archivo que ya no existe
se tolera, y si otro borrado falla, la fila y sus nombres se conservan para el
siguiente guardado. Si el singleton no existe, no poda nada porque no puede
excluir la versión vigente. La poda es de mejor esfuerzo y nunca convierte un
guardado ya confirmado en un error para el Administrador. Borra los tres
archivos y la fila, pero no el directorio del token, que queda vacío; el comando
de huérfanos lo elimina después al no estar referenciado.

### 5.5 Eliminación del logo

`remove_company_logo(actor)`:

1. Comprueba el permiso y bloquea la fila.
2. Si no hay logo y la forma ya es circular, no escribe.
3. Incrementa `CompanyLogo.version`.
4. Vacía `master`, `display` y `small`.
5. Vuelve `shape` a `circle`.
6. Audita `logo` con `vN → ""` y, si cambió, `shape`.
7. **No borra ninguna fila de `CompanyLogoVersion` ni ningún archivo.**
8. Ejecuta la misma poda de versiones vencidas que un guardado normal.

Las versiones anteriores siguen sirviéndose por su URL versionada hasta que su
`created_at` supere los 395 días. La identidad vigente ya no tiene logo y
muestra el fallback, pero las páginas abiertas con URLs antiguas siguen
recibiendo 200. La poda posterior elimina las versiones vencidas aunque la
identidad actual no tenga logo. La auditoría permanece.

**Implementado en el ticket 04 (2026-11-16):** `remove_company_logo(actor)`
bloquea el singleton, incrementa la versión, vacía `master`/`display`/`small`,
vuelve la forma a `circle`, deja `updated_at` vacío y audita `logo` con
`vN → ""` y, solo si la forma cambió, `shape`. No borra ninguna fila de
`CompanyLogoVersion` ni ningún archivo: las URL versionadas anteriores siguen
respondiendo 200. **Ticket 06 (2026-11-16):** la eliminación programa la misma
poda en `on_commit`, de modo que una versión vencida se limpia tras la
eliminación aunque la identidad ya no tenga logo; dentro de la retención las
versiones y sus metadatos permanecen. Sin logo y con forma circular no escribe
versión, archivos, auditoría ni poda. El endpoint POST `company:remove_logo` es
el destino del diálogo compartido; el mensaje es «Logo eliminado. Se muestra la
inicial de la empresa.» y una petición directa sin logo informa «La empresa no
tiene logo.» sin escribir.

### 5.6 Limpieza de huérfanos

Comando de gestión `cleanup_company_logo_orphans`:

- Adquiere el mismo bloqueo de la fila singleton, para no competir con un
  guardado en curso.
- Lista los directorios de token bajo `company/logo/`.
- Conserva los tokens referenciados por `CompanyLogoVersion` y el token de la
  versión vigente.
- Borra únicamente directorios no referenciados.
- Tiene `--dry-run`.
- Si la fila de la versión vigente falta o no se puede verificar, aborta sin
  borrar nada.
- No se ejecuta periódicamente; es una herramienta de recuperación. No usa
  `mtime` para decidir retención.

**Implementado en el ticket 06 (2026-11-16):** el comando de gestión
`cleanup_company_logo_orphans` llama a `cleanup_company_logo_orphans()` en
`apps/company/pruning.py`, que abre una transacción, bloquea el singleton con
`select_for_update` y lista `company/logo/`. Antes de borrar nada verifica que
cada fila de versión tenga sus tres nombres dentro de
`company/logo/<token>/` y que la identidad vigente, si tiene logo, apunte a la
fila de su versión y al mismo token; si el singleton falta, la fila vigente
falta o una referencia no se puede verificar, aborta con
`CompanyLogoOrphanCleanupError` y el comando responde `CommandError` sin haber
tocado el almacenamiento. Solo considera tokens los directorios cuyo nombre es
un UUID; cualquier otro directorio se conserva y se informa como omitido. Un
token con subdirectorios anidados tampoco se borra: se conserva y se informa
como no eliminado, en vez de recorrer contenido desconocido. Un fallo al borrar
un token se informa por `stderr` y el token se conserva para un intento
posterior. `--dry-run` informa «Simulación» y no borra nada. La raíz
inexistente (despliegue nuevo) cuenta como cero tokens; un backend sin
`listdir` funcional, un error de listado del proveedor o un fallo local de
lectura se rechazan como caso inseguro antes de borrar nada.

---

## 6. Vista pública, caché y retención

- La URL pública es versionada y la vista busca la fila de versión por
  `version`.
- La respuesta calcula el `max-age` restante a partir de
  `CompanyLogoVersion.created_at`:

  ```text
  retencion = created_at + 395 días
  restante = retencion - now
  max_age = max(0, min(365 días, restante - 60 segundos))
  ```

- Si `max_age > 0`:
  `Cache-Control: public, max-age=<max_age>, immutable`
- Si `max_age == 0`:
  `Cache-Control: no-store`
- La caché anunciada nunca supera el tiempo durante el cual el servidor
  garantiza conservar la versión.
- La versión vigente y las antiguas usan la misma fórmula.
- El maestro sigue con `private, no-store`.
- Un 404 de versión inexistente lleva `no-store`.
- No hay `DatabaseCache` ni tarea periódica.
- La captura de una versión por primera vez con un año de vida útil es el caso
  normal; una versión cercana al vencimiento anuncia solo el tiempo restante.

**Implementado en el ticket 02 (2026-11-16):** `company:logo` sirve
`/empresa/logo/<version>/display/` y `/small/` sin sesión desde el nombre real
de la fila de versión; `company:logo_master` exige `company.manage_logo` y
responde `private, no-store`. La aritmética vive en
`apps/company/retention.py`: una versión fresca anuncia `max-age=31536000`,
una de 394 días solo lo que resta menos 60 s, y una vencida o un 404 usan
`no-store`. La ruta pública está exenta del bloqueo al superusuario; la maestra
no.

---

## 7. Formatos, validación y procesamiento

### 7.1 Navegador

- Formatos seleccionables: PNG, JPEG, WebP y SVG. `.svgz` y cualquier otro
  formato se rechazan de inmediato con un mensaje que pide SVG sin comprimir.
- Orden de validación en `change`, antes de abrir el recortador o leer el
  archivo: formato/MIME, peso y resolución de la fuente.
- Límite: 5 MB, el mismo contrato de la foto de Producto. Un archivo mayor se
  rechaza sin leerlo.
- Resolución mínima de una fuente raster: 256 × 256 px. Una imagen menor no
  abre el recortador ni muestra vista previa; se describe como una fuente
  inválida, no como un recorte pobre. El SVG es vectorial y no pasa por esta
  comprobación.
- Un archivo rechazado deja el `<input type="file">` vacío, pinta su borde de
  rojo y muestra el motivo inline bajo el selector (`role="alert"`). Sin logo,
  el editor vuelve al estado vacío y Forma del logo, Guardar cambios y Cancelar
  quedan deshabilitados; con un logo almacenado, el editor vuelve al maestro
  vigente y el selector de forma sigue disponible para un guardado de solo
  forma.
- El archivo se selecciona con clic; no hay arrastrar y soltar para elegir el
  archivo en la v1. Arrastrar dentro del recortador sí está soportado (§8.3).
- Se muestra una vista previa y los errores de validación en español.

**Implementado en la corrección BUG-101 / UIX-101 (2026-11-17):** el
formulario recibe `data-max-bytes` y `data-min-side` del servidor, de modo que
el límite de 5 MB y el mínimo de 256 px no pueden divergir de su contrato. El
`change` comprueba primero `.svgz`/formato, después el peso y solo entonces
decodifica la fuente raster para medir `naturalWidth`/`naturalHeight`. Un
rechazo limpia el input, mantiene el editor en el maestro vigente o vacío,
deshabilita Guardar/Cancelar, pinta el borde del selector y publica el mensaje
en `#company-logo-file-error` (`role="alert"`). La ayuda visible pasó a
«Formatos permitidos: PNG, JPEG, WebP o SVG (mín. 256 × 256 px, máx. 5 MB).».

### 7.2 SVG: inspección estructural

No se usan búsquedas de cadenas ni expresiones regulares como validación. Antes
de rasterizar:

1. Aplicar límites: archivo ≤ 5 MB, texto SVG dentro del límite, nodos ≤ 5.000,
   `viewBox`/dimensiones ≤ 20.000 px por lado.
2. Rechazar `<!DOCTYPE` o `<!ENTITY`.
3. Parsear con `DOMParser` como `image/svg+xml`; si hay `parsererror`, rechazar.
4. Verificar que la raíz es `svg`.
5. Recorrer el árbol completo:
   - Rechazar `script`, `foreignObject`, `iframe`, `object`, `embed`, `audio`,
     `video`, `canvas`, `animate`, `animateMotion`, `animateTransform`, `set`,
     `discard`, `handler`, `listener`.
   - Rechazar atributos `on*`.
   - Rechazar `href`/`xlink:href` externos. En `<use>` solo `#id`; en `<image>`
     solo `data:image/png`, `data:image/jpeg` o `data:image/webp`.
   - Rechazar `<a>` con `href`.
   - Analizar `style` y `<style>` con CSSOM; rechazar `@import`, `url()`
     externo, `javascript:` y `expression(`. Se permiten `url(#...)` locales y
     `data:image/...`.
   - Rechazar referencias externas en `fill`, `stroke`, `filter`, `clip-path`,
     `mask`, `marker-*` y `cursor`.
6. Serializar el DOM validado con `XMLSerializer` y cargar **ese** blob como
   `<img>`. Nunca se inserta SVG inline ni se usan los bytes originales.
7. Rasterizar conservando la relación de aspecto: el lado menor llega a 1024
   px y el otro crece proporcionalmente (un SVG 400 × 300 produce 1365 × 1024);
   no se estira a un cuadrado. Un tope de 8192 px en el lado mayor protege al
   canvas de `viewBox` extremos. Si el canvas queda contaminado o la imagen no
   carga, mostrar error y no enviar nada.
8. El servidor recibe exclusivamente el PNG y lo valida con Pillow.

La inspección del navegador es una defensa del navegador; **no se presenta como
garantía de seguridad del servidor**. El servidor solo confía en el PNG que
decodifica y recodifica. Esta limitación vive en la especificación y en el
README; desde UIX-095 (2026-11-16) la pantalla no la repite como microcopy.

**Implementado en el ticket 07 (2026-11-16):** el selector de archivo de
`/empresa/` acepta `image/svg+xml` además de PNG, JPEG y WebP. Un SVG se lee
como texto (límite de 1.000.000 de caracteres y 5 MB de archivo), se rechaza si
contiene `<!DOCTYPE` o `<!ENTITY`, se parsea con `DOMParser` como
`image/svg+xml` y se rechaza ante `parsererror` o una raíz que no sea `svg`.
Sobre el documento parseado se aplican los límites de 5.000 nodos y 20.000 px
por lado a **cada** elemento `svg` (`width`, `height` y las dos últimas
componentes de `viewBox`, incluidos los `svg` anidados), se rechazan los quince
elementos activos enumerados en §7.2 y cada atributo `on*`, `href`/`xlink:href`
externo, `style` y `<style>` que no pase el análisis CSSOM (`@import`,
`image()`, `image-set(`, `url()` externo, `javascript:` o `expression(`), y las
referencias externas de `fill`, `stroke`, `filter`, `clip-path`, `mask`,
`marker-*` y `cursor`. Las referencias internas `#id` se admiten en el resto de
elementos; en `<image>` solo se aceptan `data:image/png`,
`data:image/jpeg` o `data:image/webp` y todo `<a>` con `href` se rechaza. La
implementación es más estricta que la regla general de §7.2 para los data URI
CSS: también allí solo permite PNG, JPEG o WebP, no cualquier `data:image/...`.
Si el navegador no expone `CSSStyleSheet`/`CSSRule`, el SVG con CSS se rechaza
con un mensaje propio en lugar de acusar una estructura no permitida. El
documento validado se serializa con `XMLSerializer` y **ese** resultado se
carga como `<img>` desde un blob URL, nunca los bytes originales y nunca
insertado inline; el SVG resultante solo se carga en modo imagen estático, que
no ejecuta scripts. La imagen se dibuja en un canvas transparente cuyo lado menor
mide 1024 px y cuyo lado mayor crece proporcionalmente (con tope de 8192 px),
se exporta a PNG y solo ese PNG entra al editor y al formulario. Un canvas
contaminado, una imagen que no carga o una exportación vacía muestran un error
en español y no envían nada.
El servidor sigue recibiendo solo el PNG y conserva la validación Pillow; no
verifica la resolución original ni la inspección del SVG.

**Actualizado en la corrección BUG-101 / UIX-101 (2026-11-17):** el canvas
dejó de ser un cuadrado de 1024 × 1024 con `contain`. La rasterización calcula
la escala desde el lado menor (`SVG_RASTER_SIZE / Math.min(sourceWidth,
sourceHeight)`), usa las dimensiones del `width`/`height` o del `viewBox` del
SVG cuando el `<img>` no las reporta y dibuja a `targetWidth` × `targetHeight`,
de modo que un SVG 400 × 300 llega al recortador como 1365 × 1024 y nunca se
deforma.

### 7.3 Servidor

- Nunca confía en extensión ni MIME.
- Abre, verifica y vuelve a abrir con Pillow.
- Formatos del recorte: PNG, JPEG, WebP.
- Máximo 5 MB.
- Cuadrado, 512–1024 px. Normaliza el maestro a 1024.
- Rechaza animados y totalmente transparentes.
- No rechaza monocromos.
- Corrige EXIF, convierte a RGBA, elimina metadatos e ICC y recodifica a PNG.
- Límite de píxeles de origen para evitar bombas de descompresión.
- Genera display y small desde el maestro.
- La resolución original no es una garantía del servidor: no recibe el
  original.

### 7.4 Forma

- Cuadrada: sin máscara.
- Redondeada: radio del 22 % del lado; valor visual por defecto ajustable.
- Circular: elipse.
- La misma constante alimenta el CSS de la vista previa y la máscara del
  servidor.
- La forma se aplica en el servidor; el cliente no exporta con `borderRadius`.
  La máscara redondeada del recortador es solo visual y el PNG exportado sigue
  siendo cuadrado.

**Implementado en el ticket 04 (2026-11-16):** `change_company_logo_shape`
regenera display y small desde el maestro almacenado y vuelve a escribir el
maestro bajo un token nuevo, de modo que cada versión queda autocontenida para
la poda. El selector de la página usa las tres formas de
`COMPANY_LOGO_SHAPES`, la etiqueta española compartida y la clase CSS derivada
de `ROUNDED_LOGO_RADIUS_RATIO`; las previsualizaciones usan el maestro sin
forma y CSS. La forma servida sigue aplicándose en el servidor.

### 7.5 Calidad

- Solo en el cliente.
- PNG/JPEG/WebP: se leen las dimensiones naturales antes de abrir el editor.
- Umbral raster: `naturalWidth < 256` o `naturalHeight < 256` bloquea la
  fuente con «La imagen debe tener al menos 256 × 256 píxeles.». No hay banda
  de advertencia: una imagen de 256 px o más se considera apta para el recorte
  y para la exportación final.
- SVG: se muestra «SVG rasterizado a 1024 px». No se compara su dimensión
  intrínseca con una fotografía rasterizada.
- Si el SVG contiene `<image>` con mapas de bits embebidos, se añade: «Contiene
  imágenes rasterizadas; su nitidez depende de esos recursos».
- El servidor solo valida el PNG recibido y no afirma haber verificado la
  resolución original.

**Implementado en el ticket 07 (2026-11-16):** un SVG válido muestra «SVG
rasterizado a 1024 px.» sin comparar su dimensión intrínseca con una fotografía
rasterizada. Si el SVG contiene un `<image>` con un PNG, JPEG o WebP embebido,
se añade el aviso «Contiene imágenes rasterizadas; su nitidez depende de esos
recursos». Un SVG rechazado por estructura, límites, lectura o rasterización
muestra su mensaje en la misma región de calidad, limpia el archivo y no
habilita el guardado. La estimación de calidad es del navegador; el servidor
solo valida y recodifica el PNG recortado y no verifica la resolución original
ni la inspección del SVG. Desde UIX-095 (2026-11-16) esa limitación no se
repite como microcopy en la página: la pantalla conserva la estimación dinámica
de calidad y solo muestra las reglas prácticas de formato y encuadre.

---

## 8. Página y editor

### 8.1 Ruta y navegación

- `/empresa/`, nombre `company:identity`.
- `active_nav="company:identity"`, título «Identidad de la empresa».
- Enlace «Volver al panel» con el componente compartido.
- Entrada «Empresa» en ADMINISTRACIÓN, icono `building-storefront`, filtrada
  por `sidebar_groups_for`.
- Sin tarjeta en el dashboard.
- Sin lápiz sobre el logo; el logo conserva su enlace a Inicio.

**Implementado en el ticket 03 (2026-11-16):** `/empresa/` es una página
completa del shell con `active_nav="company:identity"`, título «Identidad de la
empresa» y «Volver al panel» mediante el componente compartido. La entrada
«Empresa» vive en ADMINISTRACIÓN, se filtra por `company.manage_logo` y no tiene
tarjeta en el dashboard. Declara `hx-boost="false"`: el bundle local de Cropper
se sirve en el `<head>` de esta página, así que entrar por la barra lateral
siempre carga un documento completo (el editor no se reconstruye en un swap
parcial). El logo de la barra lateral conserva su enlace a Inicio y no se añadió
un lápiz.

### 8.2 Estados

- **Sin logo**: nombre como dato de solo lectura; vista previa de la inicial
  circular; selector de archivo; opciones de forma bloqueadas
  (`opacity-50 pointer-events-none select-none`), sin resaltado y
  deshabilitadas hasta elegir un archivo; al elegir un archivo se habilitan y
  el `circle` oculto deja de enviarse; sin «Quitar logo»; «Guardar cambios»
  deshabilitado hasta que exista un archivo válido.
- **Con logo**: resumen con el logo actual y la acción «Quitar logo»; editor
  en reposo vacío («Selecciona una imagen para comenzar el recorte.»); forma
  actual; opciones de forma a plena opacidad; «Guardar cambios» deshabilitado
  hasta cambiar la forma o elegir un archivo; «Cambiar imagen».
- **Con archivo nuevo**: cropper cuadrado; zoom; paneo; restablecer; calidad;
  formas; vista previa de sidebar desplegada, sidebar contraída y comprobante.
- **Guardando**: botón deshabilitado, texto «Guardando…», sin navegación.
- **Error de validación de archivo (cliente)**: siempre en el mismo slot inline
  bajo el selector, con el borde y el fondo rojos del campo; el mensaje de
  calidad y el recortador vigente no se mezclan con él.
- **Error de validación o almacenamiento (servidor)**: región de feedback; el
  cropper y el archivo permanecen.
- **Conflicto de versión**: mensaje «El logo cambió en otra sesión»; acción para
  recargar la identidad vigente; sin sobrescribir.
- **Permiso revocado**: 403; sin escritura.
- **Éxito**: `HX-Redirect` a la página; banner estándar descartable con
  autocierre y mensaje «Logo actualizado.»; sidebar reconstruida.
- **Quitar logo**: diálogo compartido; confirmación; PRG; el mismo banner
  estándar con «Logo eliminado. Se muestra la inicial de la empresa.»
- **Sin cambios**: sin versión, sin auditoría.
- **Cancelar**: deshabilitado sin cambios; al pulsarlo descarta el archivo,
  restaura la forma y el editor y limpia el feedback; sin JavaScript navega a
  `back_url`.
- **Cambios sin guardar**: `beforeunload`, desarmado antes de un envío real y
  restaurado si el servidor rechaza la operación.

**Implementado en el ticket 03 (2026-11-16), sin selector de forma:** la página
muestra el nombre como dato de solo lectura (UIX-095 sustituyó el campo por un
bloque estático, sin `<input>` ni foco interactivo), el estado sin logo (la
inicial y el selector de archivo) o el logo actual (variante display, versión y
forma vigente) con el editor alimentado por el maestro. Al elegir un archivo
aparece el cropper cuadrado con los controles de acercar, alejar y restablecer;
el botón
guardar permanece deshabilitado hasta que la calidad orientativa del navegador
permite el recorte. Guardar deshabilita el botón y muestra «Guardando…». Un error
de validación o de almacenamiento reemplaza solo la región de feedback: el
cropper y el archivo elegido siguen en pantalla. Como no hay selector, la página
no inventa una forma: sin logo usa la circular documentada y con un logo
existente conserva la forma almacenada, de modo que reemplazar la imagen no
vuelve a enmascarar un logo redondeado o cuadrado ni escribe una auditoría de
forma. La sustitución de imagen no tiene un estado «sin cambios»: cada archivo
nuevo es un cambio real.

**Implementado en el ticket 04 (2026-11-16):** la página añade el selector de
forma con las tres opciones lado a lado, cada una con su etiqueta y una
miniatura de 64 px sobre el maestro con la forma estática; la opción vigente
queda marcada. Con logo las opciones están
habilitadas y el botón «Guardar cambios» se habilita al elegir una forma
distinta o un archivo válido; sin logo quedan deshabilitadas, un campo oculto
envía `circle` y la nota explica que la forma es circular hasta subir una
imagen (UIX-097 las habilita en cuanto se elige un archivo y desactiva el campo
oculto). Un bloque «Vistas previas» añade la fila «Soportes» con barra lateral,
barra contraída y comprobante; Alpine la actualiza al cambiar el selector. El
archivo es opcional con logo: sin archivo se guarda solo la
forma mediante `change_company_logo_shape` y el `expected_version` oculto; con
archivo se reemplaza la imagen y se aplica también la forma elegida con la
política de último guardado válido. Un cambio de forma sin diferencia real
redirige con «No hubo cambios en el logo.» sin versión ni auditoría. Un
`expected_version` obsoleto responde con «El logo cambió en otra sesión», la
identidad vigente y el enlace «Recargar identidad», sin sobrescribir; una
página sin ese campo (POST antiguo o malformado) recibe el error de validación
«La página está desactualizada. Recarga e inténtalo de nuevo.» y no un falso
conflicto de sesión. «Quitar logo» abre el diálogo compartido en modo
formulario, hace PRG y deja la inicial circular; no borra versiones ni
archivos. Una forma elegida sin guardar cuenta como cambio pendiente para el
guard de `beforeunload`, igual que un archivo recortado.

**Implementado en el ticket 07 (2026-11-16):** el selector de archivo muestra
PNG, JPEG, WebP o SVG; en su momento la ayuda explicaba que un SVG se revisa y
se convierte a PNG en el navegador y que el servidor solo recibe el PNG
recortado (UIX-095 redujo esa ayuda a los formatos admitidos). Al elegir
un SVG, el editor lo inspecciona, lo rasteriza a 1024 × 1024 y usa ese PNG como
origen del recorte; el archivo original nunca se envía. Mientras la
inspección o la conversión están en curso el botón de guardar permanece
deshabilitado, y un fallo limpia el archivo rechazado, restaura el editor del
logo vigente si existe y muestra el mensaje en español en el slot inline bajo
el selector (UIX-102; antes vivía en la región de calidad).
El bloque `<noscript>` advierte que los SVG necesitan JavaScript para
convertirse a PNG.

**Implementado en la corrección UIX-102 (2026-11-17):** todos los rechazos de
archivo del cliente, incluido el SVG estructural/parseo/rasterización, usan un
único slot `#company-logo-file-error` inmediatamente bajo el selector, antes de
la ayuda. El campo recibe `border-red-500` y `bg-red-50/30` (la píldora
`file:` conserva su azul suave) y muestra el texto `text-sm text-red-600` con
`role="alert"`; el slot de calidad deja de recibir los errores de archivo y
conserva solo el progreso, el éxito y el fallo de preparación del recorte. Un
clic en el selector limpia el estado
rojo antes de que llegue el nuevo archivo. La carga deja de destruir el recorte
vigente antes de validar: el objeto URL nuevo se mantiene en
`pendingObjectURL`, la imagen se decodifica y solo entonces se sustituye el
cropper; el canvas generado nace `invisible` y se muestra tras
`cropper-image.$ready()`, con el placeholder cambiado en el mismo ciclo. Antes
de enviar, `setDirty(false)` desarma `beforeunload`; un rechazo posterior o un
fallo de exportación lo restauran con `refreshDirty()`. El éxito usa el
componente global de mensajes con `messages_auto_dismiss_ms=4000`: icono de
cierre, autocierre del éxito y errores/advertencias que permanecen.

**Implementado en la corrección UIX-103 (2026-11-17):** la página arranca
siempre con el recortador en reposo, incluso con un logo guardado: el
placeholder «Selecciona una imagen para comenzar el recorte.» está visible, el
editor y sus controles están ocultos y no se crea ningún Cropper al cargar. El
logo actual se ve en el resumen y en las vistas previas, las opciones de forma
siguen habilitadas con la forma guardada y Guardar/Cancelar esperan una nueva
modificación. Tras un guardado exitoso (o un Cancelar/rechazo) el mismo estado
se reconstruye, sin recargar el maestro en el recortador; el input queda vacío.
«Quitar logo» se movió junto al resumen del logo actual, como acción secundaria
discreta con el diálogo compartido, y dejó de repetirse al final de la tarjeta.
El error de archivo usa `mt-1.5` y la ayuda de formatos mantiene `mt-1`, en el
orden caja → error → ayuda. Cubierto en
`apps/company/tests/test_identity_page.py`: el estado de reposo con logo, la
ausencia de `initCropper` al arrancar y en `resetEditor`, el espaciado y la
posición del disparador de eliminación junto al resumen.

**Implementado en la corrección UIX-104 (2026-11-17):** las tres miniaturas de
las tarjetas «Forma del logo» (`data-shape-preview-img`) reutilizan el mismo
dataURL de 128 px que actualiza las Vistas previas con el debounce existente de
150 ms, conservando la clase de redondeo de cada opción. El resumen superior
«Logo actual» no cambia: sigue mostrando la identidad persistida. Al cancelar,
un rechazo o un reset, `restorePreviews()` devuelve las tarjetas al maestro
guardado; sin logo previo vuelve a mostrar los marcadores grises
(`data-shape-preview-placeholder`) y oculta las imágenes. El marcado de la
tarjeta sin logo mantiene una imagen oculta lista para el primer recorte.
Cubierto en `apps/company/tests/test_identity_page.py`: las tres imágenes y
marcadores, la actualización desde `setPreviewSource` y la restauración desde
`restorePreviews`.

**Actualizado el 2026-11-16 (UIX-095):** el nombre comercial se presenta como
dato estático de solo lectura, con la etiqueta «Nombre» y el valor en texto
nítido (`dl`/`dt`/`dd`, como la tarjeta de solo lectura de «Mi perfil»), sin
`<input>`, borde de campo, cursor de texto ni foco interactivo; se mantiene la
nota «Se configura en el despliegue y no se edita desde aquí.». La ayuda del
selector de archivo se reduce a «Formatos permitidos: PNG, JPEG, WebP o SVG
(máx. 5 MB).», más «Si no eliges una imagen, se guarda solo la forma.» cuando ya
hay logo. Bajo el área de recorte se lee «Ajusta el encuadre cuadrado antes de
guardar.». La nota de las vistas previas deja de nombrar al servidor («La forma
se aplica al guardar; estas vistas son orientativas.»). Las notas ya no repiten
la validación interna del servidor ni la inspección del SVG: esas limitaciones
siguen documentadas en §7.2, §7.5 y el README, no como microcopy de la pantalla.
La nota `<noscript>` conserva las reglas prácticas del envío sin JavaScript.
Cubierto en `apps/company/tests/test_identity_page.py`: el nombre se renderiza
como dato estático sin `<input>` con ese id, y la ayuda contiene las dos frases
prácticas y no las referencias internas retiradas.

**Actualizado el 2026-11-16 (UIX-096):** la pantalla mantiene una sola columna
centrada y amplía su ancho máximo en escritorio (`mx-auto w-full max-w-4xl` y
`space-y-6`), sin dividir el flujo en dos columnas y conservando el ancho
completo en móvil. La tarjeta «Nombre comercial» usa `p-6`, con título
`text-base font-semibold`, valor `text-lg font-semibold` a `mt-2` y nota
`text-xs` a `mt-2.5`; sustituye el `dl` anterior y suprime la sub-etiqueta
«NOMBRE» repetida. Las tres opciones de «Forma del logo» se atenúan con
`opacity-60` mientras no haya logo guardado ni archivo seleccionado; la nota
explicativa permanece legible. El script del editor retira la atenuación al
elegir una imagen y la restaura al limpiar o rechazar el archivo cuando no hay
logo guardado. Las fichas individuales ya no aplican `opacity-60`, para no
componer una doble opacidad. (UIX-097 refinó la atenuación a `opacity-50` y
añadió `pointer-events-none`/`select-none`.) Cubierto en
`apps/company/tests/test_identity_page.py`: el contenedor ampliado, la tarjeta
sin sub-etiqueta con sus tres espacios, las opciones atenuadas sin logo y a
plena opacidad con logo, y el contrato del script que sincroniza la atenuación
con la selección de archivo.

**Actualizado el 2026-11-16 (UIX-097):** la tarjeta «Nombre comercial» separa
jerarquía: rótulo `text-xs font-medium uppercase tracking-wider text-gray-500`,
valor `text-xl font-bold text-gray-900 mt-1` y nota `text-xs text-gray-500
mt-2`. Las tres opciones de forma se bloquean con `opacity-50
pointer-events-none select-none`, sin borde azul resaltado, mientras no haya
logo guardado ni archivo seleccionado. Al elegir un archivo se habilitan los
radios, se desactiva el `circle` oculto para que se envíe la forma elegida y se
retira el bloqueo; al limpiar o rechazar el archivo se restaura el bloqueo y el
`circle` oculto. «Guardar cambios» se renderiza `disabled` y solo se habilita
con un archivo válido (`fileReady`) o una forma distinta de la guardada;
`shapeChanged` no cuenta una forma obsoleta mientras no haya logo ni archivo.
El respaldo `<noscript>` conserva un botón nativo habilitado y oculta el
primario. Vistas previas no se atenúa. El editor resuelve el input real con
`form.querySelector('input[type="file"][name="image"]')` en lugar de un id
fijo, que no coincidía con `id_image` y hacía que la inicialización retornara
antes de establecer el estado de las opciones y del botón. Cubierto en
`apps/company/tests/test_identity_page.py`: la jerarquía tipográfica, el bloqueo
inicial y el resaltado con logo, los radios y el `circle` oculto, el botón
`disabled` y su respaldo sin JavaScript, y el selector real del archivo.

**Actualizado el 2026-11-16 (BUG-098/UIX-098):** el valor «Snacho's» usa
`mt-2 mb-2.5` para separarse del rótulo superior y de la nota de despliegue; la
etiqueta «Imagen del logo» añade `mb-2` antes del selector de archivo, en
armonía con el espacio de «Forma del logo». «Cancelar» es un botón
`type="button"` que empieza `disabled` y sigue la misma regla de cambios
pendientes que «Guardar cambios»: se habilita con un archivo elegido o una
forma distinta de la guardada. Al pulsarlo descarta el archivo, restaura la
forma almacenada y el editor, limpia la región de feedback y el estado inválido
compartido de los controles, y vuelve al estado inicial sin navegar; se
deshabilita mientras un guardado está en curso. Sin
JavaScript, un enlace «Cancelar» dentro de `<noscript>` conserva la navegación
de respaldo a `back_url` y el botón primario queda oculto. Cubierto en
`apps/company/tests/test_identity_page.py`: el espaciado del nombre y de la
etiqueta de imagen, el botón «Cancelar» deshabilitado al cargar, el contrato de
reinicio y el enlace de respaldo sin JavaScript.

### 8.3 Cropper.js 2.3.1

Contrato exacto, verificado contra la documentación de migración y las APIs de
la versión 2.3.1:

- La selección es cuadrada, fija y cubre el marco completo:
  - `initial-coverage="1"`
  - `aspect-ratio="1"`
  - sin `movable`, sin `resizable`, sin handles de redimensión.
  - contiene un único `<cropper-handle action="move" plain>` transparente que
    ocupa toda la selección. Es el asa que permite arrastrar la imagen.
- La imagen se declara con `translatable scalable` e
  `initial-center-size="contain"`.
- **No se declara `movable` en la selección.** Con una selección fija que cubre
  todo el marco, `movable` movería la selección (y el clamp la dejaría quieta) y,
  peor aún, `cropper-image` dejaría de mover la imagen cuando el puntero empieza
  dentro de la selección. El arrastre se resuelve con el asa `action="move"`
  sobre una selección no movable: el `actionstart` apunta al asa y Cropper mueve
  la imagen. El cursor del asa es `grab` / `grabbing`.
- El movimiento y el zoom se aplican a **`cropper-image`**:
  - `image.$move(...)`
  - `image.$zoom(...)`
  - `image.$resetTransform()`
  - `image.$center("contain")`
  - `image.$ready()` antes de exportar.
- La exportación final se hace con:
  - `selection.$toCanvas({ width: 1024, height: 1024 })`
- **No se usa `cropper-canvas.$toCanvas()` para el recorte.** El canvas genera
  el contenido del canvas de Cropper; la selección genera el área seleccionada.
- **Las vistas previas en vivo usan un canvas ligero de 128 × 128.** La imagen
  emite `transform` en cada `$move`/`$zoom` y la selección emite `change`; el
  editor escucha ambos eventos y aplica un debounce de 150 ms antes de
  `selection.$toCanvas({ width: 128, height: 128 })` y de asignar el data URL a
  las tres miniaturas. La exportación de 1024 × 1024 queda reservada al guardado.
- **La forma es visual en el recortador.** El selector aplica a
  `<cropper-selection>` la misma clase de redondeo que usan las miniaturas
  (`rounded-none`, `rounded-[22%]`, `rounded-full`), derivada de
  `ROUNDED_LOGO_RADIUS_RATIO`. No se asigna `selection.borderRadius`: eso
  recortaría el PNG exportado y el maestro perdería las esquinas que una forma
  posterior necesita.
- No se mueve ni redimensiona la selección; el teclado mueve y amplía la
  imagen.
- No se usa el atributo `keyboard` de `cropper-selection` para el teclado del
  editor: ese atributo mueve y redimensiona la selección.
- El teclado se implementa en el contenedor enfocable:
  - Flechas: `image.$move(±paso, 0)` y `image.$move(0, ±paso)`.
  - `+` / `-`: `image.$zoom(±paso)`.
  - `0` o «Restablecer»: `image.$resetTransform()` y
    `image.$center("contain")`.
- Los botones externos de acercar, alejar y restablecer llaman a las mismas
  operaciones.
- `theme-color="#2563eb"` (Tailwind `blue-600`, el color primario real) en la
  selección o el canvas; no se usan selectores globales contra el shadow DOM.
- El desmontaje no se apoya en `destroy()` como contrato. La versión 2.3.1 lo
  declara, pero la documentación de la rama 2.x lo trata como un método
  heredado. El desmontaje explícito es:
  1. Eliminar del DOM el `<cropper-canvas>` generado.
  2. Restaurar el `<img>` original.
  3. Retirar los listeners de teclado, puntero y ventana añadidos por el
     wrapper.
  4. Revocar todos los object URLs creados.
  5. Limpiar el input de archivo y el estado del editor.
- Si `destroy()` se invoca como optimización, no sustituye los pasos anteriores.

**Implementado en el ticket 03 (2026-11-16):** Cropper.js 2.3.1 se vendoriza
en `static/vendor/cropperjs/2.3.1/` con su licencia MIT, su SHA-256 y una nota
de procedencia; solo `/empresa/` lo carga. El template del editor declara
`<cropper-image translatable scalable>` y una `<cropper-selection
initial-coverage="1" aspect-ratio="1" outlined theme-color="#2563eb">` sin
`movable`, `resizable`, handles ni teclado propio. El teclado del contenedor
enfocable mueve (`$move`) y amplía (`$zoom`) la imagen; `0`, «Restablecer» y el
botón equivalente llaman a `$resetTransform()` y `$center("contain")`. La
exportación usa `selection.$toCanvas({ width: 1024, height: 1024 })`.
El desmontaje explícito elimina el `<cropper-canvas>` generado, restaura el
`<img>` original, retira el listener de teclado, revoca todos los object URLs y
limpia el input de archivo y el estado del editor; también se ejecuta antes de
una navegación parcial y en `pagehide`. `destroy()` no se usa como contrato.

**Actualizado en la corrección BUG-101 / UIX-101 (2026-11-17):** el puntero ya
arrastra la imagen dentro del marco mediante
`<cropper-handle action="move" plain>`; sin esa asa el `pointerdown` caía en la
selección fija, cuya acción es `none`, y el arrastre no hacía nada. El
`cropper-image` declara `initial-center-size="contain"` y el wrapper pinta el
cursor `grab`/`grabbing` con CSS del documento (gana al estilo por defecto del
shadow root). El editor aplica la forma seleccionada a la máscara del recortador
con las clases del `json_script` `company-logo-shape-classes` y refresca las
tres miniaturas con un debounce de 150 ms y un canvas de 128 × 128 en cada
`transform`/`change`. La exportación final sigue siendo
`selection.$toCanvas({ width: 1024, height: 1024 })`. El bloque «Vistas previas»
gana una imagen oculta también sin logo, de modo que una fuente elegida
reemplaza a la inicial antes de guardar; al cancelar o rechazar un archivo, la
fuente visible vuelve al maestro o a la inicial. Cubierto en
`apps/company/tests/test_identity_page.py`: la selección fija sin `movable`, el
asa de movimiento y sus cursores, el `initial-center-size`, las clases
compartidas por el `json_script`, la reaplicación de la forma, el debounce de
150 ms, la miniatura de 128 px, la exportación de 1024 px y las miniaturas
ocultas/restauradas.

### 8.4 HTMX y códigos HTTP

| Situación | Código | Comportamiento |
|---|---|---|
| Validación de formulario que debe mostrar el fragmento | **200** | Fragmento de feedback; el cropper y el archivo permanecen. |
| Error de dominio de almacenamiento | **200** | Fragmento de feedback con reintento; el cropper y el archivo permanecen. |
| Conflicto de versión | **200** | Fragmento de feedback con la identidad vigente y acción para recargar. |
| Autorización insuficiente | **403** | Sin swap, sin éxito falso; la siguiente navegación completa deniega. |
| Recurso inexistente | **404** | Sin swap. |
| Petición malformada o CSRF | **400 / 403** | Sin swap. |
| Éxito | **200 + `HX-Redirect`** | Navegación completa a la página de identidad; sidebar reconstruida. |
| Sin JavaScript, validación | **400** | Página completa con errores inline. |
| Sin JavaScript, éxito | **302** | PRG. |

- El formulario declara `hx-post`, `hx-encoding="multipart/form-data"` y
  `hx-target="#company-logo-feedback"`.
- No se modifica `htmx.config.responseHandling` ni se fuerza el intercambio de
  4xx. Los errores que deben renderizar feedback usan 200, igual que el patrón
  ya usado por el filtro de Auditoría con `HX-Retarget`.
- Cropper sigue siendo responsable de la edición visual; el servidor de la
  validación y persistencia. HTMX solo transporta el formulario y los errores.

**Implementado en el ticket 03 (2026-11-16):** el formulario declara los
atributos contractuales (`hx-post`, `hx-encoding="multipart/form-data"`,
`hx-target="#company-logo-feedback"`, `hx-swap="innerHTML"` y
`hx-select="unset"` para no heredar el `#main-content` del shell). La captura
del `submit` sustituye el archivo original por el PNG exportado en un
`DataTransfer` antes de que HTMX envíe el formulario; una segunda fase deja
pasar la petición. La validación y los errores de dominio responden `200` con
el fragmento de feedback; la autorización conserva `403`; el éxito responde
`200 + HX-Redirect` y encola el mensaje «Logo actualizado.»; sin JavaScript el
mismo formulario es un POST nativo con `400` y la página completa en validación
y `302` en éxito. Sin JavaScript no hay recorte en el navegador: el archivo se
envía tal cual, así que el `302` solo se alcanza cuando ese archivo ya cumple el
contrato del servidor (cuadrado de 512 a 1024 px). La página lo advierte en un
bloque `<noscript>` y el archivo no se conserva ante un error del servidor en
ese camino, porque el navegador no permite repoblarlo.

**Implementado en el ticket 04 (2026-11-16):** el mismo formulario envía la
forma y el `expected_version`. Sin archivo seleccionado, la captura del
`submit` no interviene: la petición es HTMX normal o un POST nativo. Un
conflicto de versión se traduce en `200` con el fragmento (identidad vigente y
«Recargar identidad», que navega completo con `hx-boost="false"`) y en `400`
con la página completa sin JavaScript; una autorización insuficiente sigue
siendo `403` y nunca se convierte en éxito. «Quitar logo» usa el diálogo
compartido en modo `form` con su POST nativo (`hx-boost="false"`) y responde
`302`; una petición HTMX recibe `200 + HX-Redirect`. Un guardado sin cambios
responde igual pero informa «No hubo cambios en el logo.».

### 8.5 Accesibilidad y responsive

- Botones de al menos 44 px en táctil.
- Calidad con texto, no solo color.
- Región del editor etiquetada; errores con `role="alert"` o el bloque de
  mensajes.
- Campos con `aria-invalid` y `data-field-error` según UIX-088.
- En móvil, editor a todo el ancho, vista previa debajo, acciones al final.
- La página no es un modal; no hay trampa de foco.
- El bundle de Cropper solo se carga en `/empresa/`.
- La exportación se verifica con una imagen de prueba que tiene un marcador
  fuera de la selección: el PNG exportado no debe contenerlo.

**Implementado en el ticket 03 (2026-11-16):** los botones de zoom y
restablecer tienen 44 px de alto (`min-h-11`), el editor es un grupo enfocable
con etiqueta y la calidad se comunica con texto, no solo con color (región
`role="status"`/`alert`). El error de archivo marcado por el servidor usa la
pareja de UIX-088 (`aria-invalid` en el control, `data-field-error` y
`data-field-for` en el mensaje) y el controlador global lo pinta también tras el
swap. En móvil el editor ocupa el ancho disponible y las acciones quedan al
final; la página no es un modal ni atrapa el foco. La interacción del cropper se
verifica manualmente en navegador; no se introduce un arnés JavaScript.

**Implementado en el ticket 04 (2026-11-16):** el selector es un `<fieldset>`
con leyenda y radios nativos dentro de etiquetas clicables; cada opción lleva su
etiqueta textual además de la miniatura, y la opción vigente se marca con
`checked` más borde y anillo. Sin logo los radios son `disabled` y una nota
explica el estado circular. Un error de forma usa `data-field-name="shape"`,
por lo que el controlador UIX-088 marca todo el grupo. Las previsualizaciones de
barra lateral, barra contraída, comprobante y las tres formas son texto más
imagen, no solo color. El aviso de conflicto y el enlace de recarga viven dentro
de la región `role="alert"`; el enlace fuerza navegación completa.

### 8.6 Site icon (favicon)

**Aprobado 2026-11-23 (ADR 0022).** El logo guardado se usa también como icono
de pestaña, sin una segunda carga. La página Empresa muestra una vista previa de
16/32 px, actualizada con el mismo `dataURL` del recorte; sin logo muestra el
monograma.

**Variantes**

| Variante | Composición |
|---|---|
| PNG 32×32 | Maestro redimensionado, forma actual, transparencia. |
| ICO 16/32/48 | Cada frame redimensionado y enmascarado a su tamaño. |
| Apple Touch 180×180 | Maestro sin forma al 80 %, centrado sobre blanco opaco. |

No se generan 192/512, manifest ni `mask-icon`.

**Persistencia y escritura**

- El singleton y la fila de versión guardan los nombres reales de las tres
  variantes. La migración posterior a la identidad de empresa añade los campos
  vacíos para las filas existentes.
- La generación ocurre en el mismo flujo de escritura del logo, antes de tocar
  la base. El guardado normal escribe seis archivos bajo un token nuevo y
  captura los nombres reales; un fallo de escritura borra lo escrito y deja la
  identidad anterior intacta.
- La poda borra los seis nombres; `_verify_references` comprueba los seis no
  vacíos. La limpieza de huérfanos sigue siendo por token.

**Backfill**

- `python manage.py backfill_company_logo_site_icons [--dry-run]` reutiliza el
  maestro y la forma de la versión vigente, sin subir `version`, sin cambiar
  `created_at` ni `updated_at` y sin auditoría.
- Los nombres son deterministas con el SHA-256 completo del contenido. Antes de
  escribir, comprueba los tres: si existe uno con bytes distintos, falla con un
  error de integridad; si coincide, lo reutiliza. No hay sobrescritura ni
  nombres alternativos.
- La actualización de los tres nombres en la base es una sola transacción. Si
  la base falla, intenta borrar solo lo escrito por esa ejecución; si la
  limpieza falla, un reintento reutiliza los mismos nombres.
- Un fallo de base deja la identidad anterior y el favicon en el monograma; no
  hay referencias parciales.

**Rutas y caché**

- `company:site_icon` (`/empresa/icono/<version>/<variante>/`) sirve un activo
  almacenado o 404 `no-store`; nunca un fallback.
- `company:site_icon_current` (`/empresa/icono/actual/<variante>/`) sirve la
  versión vigente; sin logo, el monograma; ante error, el fallback estático.
- `company:favicon_ico` (`/favicon.ico`) sirve el ICO vigente sin redirección.
- Las rutas son públicas y están exentas del middleware del Superusuario.
- ETag = SHA-256 completo de los bytes + estado (`logo`, `monograma`,
  `fallback`). `logo` y `monograma`: `no-cache` + ETag; fallback por error:
  `no-store`. Un `304` solo si la representación actual coincide.
- La ruta versionada anuncia el tiempo restante de retención menos 60 s, nunca
  395 días; una versión vencida responde `no-store` (o 404 si el archivo ya no
  está). Una URL versionada no cambia de contenido; un reemplazo crea versión
  nueva.
- El backfill añade nombres a la versión vigente; su URL versionada pasa de 404
  `no-store` a 200, sin un 200 previo que quede obsoleto.

**Sin logo y fallback**

- Monograma de la inicial de `COMPANY_NAME`, azul `#2563eb`, texto blanco,
  circular; 180 opaco. `ImageFont.load_default(size=...)` con comprobación de
  FreeType.
- Fallback estático por variante: PNG 32, ICO 16/32/48 y PNG 180. No depende de
  Pillow, de la base ni del almacenamiento de logos. Si falta el activo, la ruta
  responde 404 `no-store`; la página de error sigue funcionando.
- Es un favicon de respaldo, no un segundo logo.

**Páginas de error**

- Las páginas de error enlazan la ruta estable y `/favicon.ico`.
- El HTML de error no consulta la base; el favicon es una petición
  independiente y su fallo no impide renderizar la página.
- Detalle funcional de las páginas: `docs/ui-specs/error-pages.md`.

**Implementado en el ticket 03 (2026-11-24):** `company:site_icon_current`
(`/empresa/icono/actual/<variante>/`) lee el singleton una sola vez y sirve el
activo almacenado de la versión vigente, el monograma sin logo o con un logo
heredado sin Site icons, o el fallback estático ante un `DatabaseError`, un
archivo ausente o un fallo de lectura del almacenamiento. `company:favicon_ico`
(`/favicon.ico`) resuelve la misma representación para el ICO y responde `200`
directo, sin redirección. La precedencia logo → monograma → fallback vive en
`apps/company/site_icon_serving.py`, no en la vista. El monograma vive en
`apps/company/monogram.py`, usa la inicial de `COMPANY_NAME`, la paleta azul
`#2563eb`/blanco y la forma circular, y no consulta la base; si FreeType no
está disponible o la generación falla, la ruta sirve el fallback. Los tres activos estáticos están en
`static/company/site-icon/` y se leen con `staticfiles_storage` y los finders,
nunca con el almacenamiento del logo; si faltan, la ruta responde `404
no-store`. Los ETags son `logo`, `monogram` o `fallback` con el SHA-256 completo
de los bytes exactos; `logo` y `monogram` usan `no-cache` y admiten `304` solo
con la misma representación, y el fallback por error usa `no-store` y nunca
responde `304`. Las dos rutas son públicas y quedan exentas de la frontera del
Superusuario técnico. El middleware de sesión HTMX aún no existe (ticket 09);
cuando se implemente, su tabla de exenciones debe incluir `company:site_icon_current`
y `company:favicon_ico`. La página de error que enlaza la ruta estable es el
ticket 06: este ticket fija el activo y su `404 no-store`, no la plantilla de
error. El componente `site_icons.html` compone el href desde
`CompanyIdentity` (URL versionada o ruta estable) para que la pestaña muestre
el monograma antes del backfill.

**Implementado en el ticket 04 (2026-11-24):**
`backfill_company_logo_site_icons [--dry-run]` reutiliza el maestro y la forma
de la versión vigente y escribe las tres variantes bajo el token actual con
nombres `site_icon_32-<sha256>.png`, `site_icon-<sha256>.ico` y
`apple_touch_icon-<sha256>.png`, con el SHA-256 completo del contenido. Antes
de escribir comprueba los tres nombres: un archivo coincidente se reutiliza sin
volver a guardarlo y uno con bytes distintos aborta con un error de integridad
sin sobrescribir ni generar un nombre alternativo. La actualización del
singleton y de la fila de versión ocurre en una sola transacción; se preservan
`version`, `created_at` y `updated_at` y no se escribe auditoría. Si la base
falla después de escribir, se borran solo los archivos escritos por esa
ejecución; si la limpieza falla, el reintento reutiliza los mismos nombres. Una
identidad sin logo o con los tres Site icons ya presentes es un no-op (no se
repunta un logo del flujo normal, que dejaría sus archivos anteriores sin
referencia) y `--dry-run` informa sin escribir. El no-op se decide por los
nombres y no sondea el almacenamiento: si los tres archivos de una identidad
completa se perdieron, es un incidente de almacenamiento, no un backfill
pendiente, y la ruta estable sirve el fallback estático mientras se investiga.
Los tres campos de Site icon
del singleton se ampliaron a 255 caracteres
(`company.0004_extend_site_icon_name_length`) porque el nombre determinista no
cabe en los 100 por defecto. Antes del comando la
ruta estable sirve el monograma y la URL versionada responde `404 no-store`;
después sirven el Site icon real.

**Implementado en el ticket 05 (2026-11-24):** la tarjeta «Vistas previas»
añade «Pestaña del navegador» con dos miniaturas de 16 y 32 px
(`data-site-icon-preview`) dentro de `#company-site-icon-preview`. La de 16 px
usa `company.site_icon_ico_href` (el frame ICO de 16) y la de 32 px
`company.site_icon_32_href`; con el conjunto completo son las URLs versionadas
y, sin logo o con un logo heredado, la ruta estable que sirve el monograma. El
recorte vivo de 128 px (`setPreviewSource`) reemplaza la fuente de ambas con el
mismo `dataURL` que las tarjetas de forma, y `restorePreviews` vuelve a la
fuente guardada de cada miniatura (`data-site-icon-stored-src`) al cancelar,
rechazar un archivo o reiniciar el editor. Las clases de forma siguen al
selector mediante Alpine para el recorte en curso; el icono guardado ya lleva
su máscara y la forma definitiva se aplica al guardar. El resumen «Logo actual»
conserva la identidad persistida y no se toca. La vista previa vive en la
tarjeta existente y fuera del formulario: la página sigue teniendo un solo
formulario y un solo endpoint de guardado (`company:identity`), sin permiso
nuevo. Cobertura en `apps/company/tests/test_identity_page.py`
(`TestSiteIconPreview`): markup y tamaños, monograma sin logo, URL versionadas
con logo, monograma con logo heredado, actualización compartida, restauración
desde cancelar/rechazo/reset y un solo formulario con un solo endpoint.

---

## 9. Superficies

### 9.1 Sidebar y drawer

- Logo de 40 px o inicial circular.
- Nombre a la derecha, truncado con tooltip.
- Contraída: solo logo o inicial centrada.
- Sin lápiz; el logo enlaza a Inicio.
- `alt=""`; el enlace conserva `aria-label="Ir al inicio"`.
- Si la imagen falla, se revela la inicial sin mover el layout.

**Implementado en el ticket 02 (2026-11-16):** la sidebar/drawer muestra la
variante small de 40 px cuando hay logo y conserva la inicial como fallback en
el DOM (revelada si la imagen falla); el drawer y la sidebar contraída siguen
mostrando solo la marca. El bloque de login/restablecimiento muestra la small
de 56 px y el nombre, o solo el nombre sin logo.

### 9.2 Login y restablecimiento

- Bloque de identidad sobre el formulario: logo de 56 px si existe y nombre;
  sin logo, solo el nombre.
- El nombre no es el `h1`; el `h1` es la acción de la página.
- Las cuatro pantallas de restablecimiento usan el mismo bloque.

### 9.3 Comprobante

- `receipt_body.html` compartido por las cuatro superficies:
  - `/mis-ventas/<uuid>/comprobante/`
  - `/registrar/<uuid>/creada/`
  - `/ventas/<uuid>/`
  - `/ventas/<uuid>/recibo/`
- Encabezado: logo 24 mm impreso / 56–64 px en pantalla, nombre, número y fecha
  a la derecha.
- En móvil se apila sin solaparse.
- Sin filas duplicadas de número/fecha.
- La fila del cliente se rotula «Cliente:».
- El logo es una imagen, no un fondo. `alt=""`. Si falla, se oculta y queda el
  nombre.
- Estado «Venta registrada / modificada / anulada», historial de modificación y
  pie no cambian.
- *(Enmienda datada 2026-11-19, ADR 0021: el comprobante de una venta anulada
  añade una banda «ANULADA» visible en pantalla e impresión y la fecha y el
  autor de la anulación leídos de `AuditLog`, junto al motivo y la nota. El
  badge «Venta anulada» sigue siendo el estado principal. El encabezado de
  identidad y los datos congelados de Cliente, Vendedor y Producto no cambian.)*
- Se comprueba en pantalla, impresión en color y blanco y negro.
- Identidad vigente, no congelada por venta (ADR 0019).

**Implementado en el ticket 05 (2026-11-16):** `receipt_body.html` es una
sección `data-receipt-body` con un encabezado `data-receipt-identity` común a
las cuatro superficies enumeradas en §9.3 (la pantalla de resultado de
confirmación reutiliza el mismo cuerpo). El logo usa la variante display de
la identidad vigente, mide 64 px en pantalla (`h-16 w-16`) y 24 mm en
impresión
(`print:h-[24mm] print:w-[24mm]`), con `alt=""`, `object-contain` y
`onerror="this.style.display='none';"` para que un fallo de carga deje el
nombre como único contenido. El nombre, la etiqueta «Comprobante de venta», el
estado y las filas «Número:» y «Fecha:» comparten el bloque derecho; la
columna se apila en móvil (`flex-col`, `sm:flex-row`) sin solaparse. Sin logo
no se renderiza ninguna imagen ni la inicial. El número y la fecha aparecen
una sola vez, en el bloque derecho; no se conserva la fila separada anterior. La fila del
cliente se rotula «Cliente:». El encabezado es la identidad actual para una
venta histórica, porque no se añade ninguna copia a la Sale (ADR 0019). El
resultado se comprobó en pantalla, en una simulación de impresión que aplica
las reglas `@media print` del navegador (solo el comprobante y el logo a
24 mm) y en blanco y negro; la suite fija el marcado y las cuatro
superficies.

### 9.4 Correo y títulos

- Asunto y cuerpo del restablecimiento usan el nombre.
- Sin imágenes remotas.
- `base.html` compone los títulos del shell; las 43 plantillas dejan de repetir
  el sufijo literal.
- Las páginas públicas y el comprobante standalone usan el nombre.
- No queda `SnackSales` como identidad visible. Los identificadores técnicos se
  conservan.

### 9.5 Django Admin

- Sin cambios. Consola técnica del superusuario, plano separado.
- `CompanyLogo` no se registra en Admin: la única vía de escritura es el
  servicio.

---

## 10. Permisos y auditoría

- Catálogo: 32 codenames. `company.manage_logo`, etiqueta «Gestionar el logo de
  la empresa».
- Administrador: 28. Usuario general: 6, sin cambios.
- Migración `accounts.0008_seed_company_permission`.
- Entrada de sidebar filtrada por `sidebar_groups_for`.
- Vista, maestro, eliminación y servicios comprueban el permiso.
- Vendedor: no ve la entrada; 403 en página, maestro y endpoints.
- El Site icon usa el mismo `company.manage_logo` y no añade codename. El
  backfill es una operación de mantenimiento, no una escritura de UI: no pide un
  actor, no sube la versión y no escribe auditoría; su salida es el registro de
  la ejecución.
- La pantalla de permisos de Usuario general no muestra el codename.
- `AuditLog.Action` pasa de 30 a 31: `COMPANY_LOGO_UPDATED`, «Logo de la empresa
  actualizado».
- `entity_type="company.companylogo"`, `entity_id` = UUID fijo.
- `field="logo"` o `"shape"`; valores `vN`/`""` y etiquetas de forma.
- Una fila por campo. Sin bytes, rutas ni nombres de archivo.
- Filtro Módulo «Empresa». Resolver «Identidad de la empresa» con enlace solo
  para quien tiene el permiso.
- Inventario no se toca: sus filas se auditan contra `products.product`.

**Implementado en el ticket 02 (2026-11-16):** `company.manage_logo` está
materializado por `accounts.0008` (catálogo 32, Administrador 28, Usuario
general 6) y anclado a `company.CompanyLogo`; la pantalla de permisos de
Usuario general no cambia. `COMPANY_LOGO_UPDATED` es la acción 31 del enum. Una
operación real escribe una fila por campo (`logo` con `vN`/`""`, `shape` con
sus etiquetas) bajo `company.companylogo` y el UUID fijo, sin bytes, rutas ni
nombres de archivo.

**Implementado en el ticket 08 (2026-11-16):** el filtro Módulo de Auditoría
presenta la sexta superficie «Empresa», mapeada a `company.companylogo`. El
registro afectado se resuelve como «Identidad de la empresa» con enlace a
`company:identity` solo para quien efectivamente tiene `company.manage_logo`; el
enlace del shell no cuenta, porque el resolver decide desde el actor que
consulta. `field="logo"` se muestra como «Logo actualizado» o «Logo eliminado»
según haya o no valor nuevo, y nunca expone el token `vN`, rutas internas,
nombres de archivo, contenido binario ni información de acceso privado, aunque
una fila histórica los contuviera. `field="shape"` conserva los nombres
legibles de la forma anterior y la nueva. Cada campo modificado sigue siendo
una fila y una operación sin cambios no produce ninguna, porque la escritura
sigue siendo la del ticket 02. El enlace es navegación completa
(`hx-boost="false"`), porque la página Empresa sirve su Cropper en `<head>`, y
un `entity_id` que no sea el UUID fijo se muestra como su propio UUID, nunca
como la identidad. Inventario no se toca.

---

## 11. Inventario de plantillas y títulos

| Superficie | Cantidad | Tratamiento |
|---|---:|---|
| Plantillas del shell con `{% block title %}` | **43** | El bloque queda con la etiqueta de página; `base.html` añade ` - {{ company.name }}`. La página Empresa (ticket 03) es la 43. |
| `base.html` | **1** | Título por defecto y dos fallbacks de `page_title` / `data-page-title`; pasan a `company.name`. |
| Páginas independientes | **6** | Login, cuatro pantallas de restablecimiento y la página legacy `/ventas/<uuid>/recibo/`; cada una compone su propio `<title>` y su bloque de identidad. |
| `<h1>` de identidad técnica sustituidos | **6** | Login, cuatro restablecimientos y la barra de la página legacy del recibo. |
| Correo | **2** | `password_reset_email.html` y `password_reset_subject.txt`. |
| Sidebar | **1** | `templates/components/sidebar.html`. |
| Cuerpo del comprobante | **1** | `templates/sales/partials/receipt_body.html`. |
| Coincidencias de identidad técnica en el inventario previo | **62** | 43 archivos con título (42 + base) en el inventario previo, 6 h1 y el resto en sidebar, recibo, correo y fallbacks; la página Empresa del ticket 03 añade un bloque de título más. |

**Implementado en el ticket 01 (2026-11-15):** las plantillas del shell (42 en
ese ticket; 43 desde la página Empresa del ticket 03) llevan solo la etiqueta de
página y `base.html` compone el nombre; las seis páginas independientes, el
correo, la sidebar y el comprobante leen `company.name`. El barrido de
`templates/` no encuentra `SnackSales` ni `COMPANY_NAME`.

Desglose de las 43 plantillas del shell:

- `accounts`: 8 (`my_profile`, `user_activation`, `user_create`, `user_detail`,
  `user_list`, `user_permissions`, `user_update`, `workspace`).
- `audit`: 1.
- `company`: 1 (`identity`, ticket 03).
- `customers`: 5.
- `inventory`: 6.
- `pricing`: 5.
- `products`: 5.
- `reports`: 1.
- `sales`: 11 (`admin_sale_detail`, `admin_sales_list`, `cancel`,
  `confirmation_result`, `create`, `created`, `detail`, `modify_conflict`,
  `modify`, `my_sales`, `vendor_receipt`).

**Identidad comercial visible que cambia:** los 43 bloques de título, el bloque
por defecto y los fallbacks de `base.html`, los 6 `<h1>`, las 6 páginas
independientes, el correo, la sidebar y el cuerpo del comprobante. También la
línea «Marca» de `docs/ui-specs/vendor-home.md` y la aserción de marca de
`apps/accounts/tests/test_shell_templates.py`.

**Referencias técnicas que permanecen:** `SnackSalesError`,
`SnackSalesAdminSite`, `SnackSalesAdminConfig`, nombres de tests y docstrings,
nombres de base de datos y contenedores, `snacksales.sale-cart-recovery` en
`localStorage`, dominio de `DEFAULT_FROM_EMAIL`, nombre del paquete en
`pyproject.toml`, título del README/CONTEXT y documentación técnica.

**Regla de verificación:** después del cambio, ninguna plantilla de
`templates/` debe contener `SnackSales` como texto visible. Una prueba global
sobre `templates/` lo verifica, además de las pruebas de composición de títulos
y de las páginas independientes.

---

## 12. Pruebas

**Nombre**
- Default, valor personalizado, recorte, espacios, vacío, saltos, control,
  longitud, apóstrofes/tildes, inicial, fallo al arrancar.
- Render de sidebar, login, restablecimiento, comprobante y títulos con
  `override_settings`.

**Modelo y versiones**
- Singleton, UUID fijo, `CheckConstraint`, fila inicial.
- `CompanyLogoVersion` con versión, token, nombres reales y `created_at`.
- Página, `company_identity()`, una consulta.

**Servicios y almacenamiento**
- Fallo al escribir cada variante; limpieza de nombres reales; singleton
  intacto; sin versión ni auditoría.
- Fallo de transacción después de escribir; singleton intacto; sin versión ni
  auditoría; huérfano no referenciado.
- Reintento tras huérfano; token nuevo; versión reutilizada sin colisión.
- Backend que devuelve un nombre con sufijo; fila y URL correctas.
- Dos administradores consecutivos; bloqueo; versiones y tokens distintos.
- Poda parcial; fila conservada; reintento posterior; auditoría intacta.
- Comando de huérfanos; dry-run; tokens no referenciados; versión vigente y
  referenciadas intactas.
- Eliminación del logo; versiones y filas retenidas; URL antiguas 200; poda
  posterior; auditoría.
- Cambio de forma; no-op; conflicto `expected_version` dentro de la
  transacción.

**Site icon**
- Generación de 32 PNG, ICO 16/32/48 y Apple Touch 180 con la composición
  acordada; nombres reales; seis archivos y seis nombres.
- Fallo de escritura y de base; identidad anterior intacta; huérfanos bajo el
  token nuevo.
- Poda y verificación de referencias con los seis nombres.
- Backfill: mismo maestro/forma, sin subir versión ni cambiar fechas; no-op si
  ya está completo; nombres deterministas; colisión con bytes distintos falla
  sin sobrescribir; rollback de base + fallo de limpieza + reintento reutiliza
  los mismos archivos; `--dry-run`.
- ETag SHA-256 completo; `304` solo con la representación idéntica; versión
  próxima a vencer con `max-age` restante; versión vencida `no-store`.
- Monograma, fallback 32/ICO/180 y ruta estable con base/almacenamiento caídos.
- Favicon en páginas normales y de error; sin consulta adicional por página.
- Vista previa del Site icon en Empresa a 16/32 px con el mismo `dataURL` del
  recorte; monograma sin logo o con logo heredado; restauración al cancelar,
  rechazar un archivo o reiniciar; sin formulario, guardado ni permiso nuevos.

**Auditoría**
- El filtro Módulo incluye «Empresa» y solo devuelve filas
  `company.companylogo`; la selección se conserva.
- «Identidad de la empresa» con enlace a la página Empresa solo con
  `company.manage_logo`; con solo `audit.view`, la etiqueta aparece sin enlace.
- `logo`: «Logo actualizado» o «Logo eliminado»; ningún token `vN`, ruta,
  nombre de archivo ni bytes, incluso si una fila histórica los almacena.
- `shape`: nombres legibles de la forma anterior y la nueva.
- Una fila por campo modificado; ninguna por una operación sin cambios.
- Inventario intacto.

**Vistas y caché**
- Página, HTMX, éxito `HX-Redirect`, errores 200, 403, 404, sin JavaScript.
- Logo público: versión recién creada `max-age=31536000`; 394 días con
  `max-age` restante; 395 días `no-store`; 404 `no-store`; `nosniff`.
- Maestro protegido; superusuario puede el logo público y no la página ni el
  maestro.
- Presupuesto: dashboard 14.

**SVG**
- Script, `foreignObject`, `onload`, `href` externo, CSS externo, `@import`,
  entidad/DOCTYPE, demasiados nodos, dimensiones fuera de límite.
- SVG con `<image>` data URI; aviso de mapa de bits.
- `parsererror`, canvas contaminado, imagen que no carga.
- Serialización del DOM validado, no de los bytes originales.

**Cropper**
- Teclado mueve y amplía la imagen, no la selección.
- Botones externos equivalentes.
- Exportación por `selection.$toCanvas`, no por `canvas.$toCanvas`.
- Imagen de prueba con marcador fuera de la selección: no aparece en el PNG.
- Desmontaje: canvas eliminado, `<img>` restaurado, listeners retirados, object
  URLs revocados.
- Prueba manual en Chrome, Firefox, Safari, escritorio y móvil; táctil y
  teclado. No se introduce arnés JS.

**Plantillas**
- Barrido de `templates/` sin `SnackSales`.
- 43 bloques de shell sin el nombre comercial.
- `base.html` compone el título.
- 6 páginas independientes, correo, sidebar y comprobante con el nombre.
- Referencias técnicas intactas.
- Exportaciones CSV/XLSX con encabezado en la fila 1.

**Implementado en el ticket 02 (2026-11-16):** la suite de `apps/company`
cubre el singleton y su `CheckConstraint`, las versiones reales, el servicio de
escritura y sus fallos de almacenamiento/base, la limpieza de intentos
parciales, el reintento con token nuevo, los nombres reales de un backend con
sufijo, la validación y recodificación PNG, las tres máscaras, los dos tramos
de la caché, los 404 `no-store`, la vista maestra protegida, la exención del
superusuario solo para la ruta pública, las superficies de sidebar/login y el
presupuesto 14 del dashboard. **Implementado en el ticket 03 (2026-11-16):** la
suite de la página Empresa cubre el acceso (anónimo, Vendedor, Administrador,
permiso revocado y superusuario), el estado sin logo y con logo, el nombre en
solo lectura, el enlace de vuelta, la entrada de sidebar y su navegación
completa, la carga local de Cropper (y su ausencia en otras pantallas), el
contrato del template (selección fija, `selection.$toCanvas`, imagen movida y
ampliada, teardown, validación temprana 5 MB/256 px y aviso honesto), la
persistencia y la auditoría del guardado, el feedback HTMX `200`, la autorización
`403`, el éxito
`HX-Redirect` con el mensaje y el nuevo logo en la sidebar, el fallo de
almacenamiento que conserva la versión anterior y el camino sin JavaScript
`400`/`302` sin repoblación del archivo. La interacción real de Cropper
(teclado, táctil, exportación con marcador fuera de la selección y desmontaje
en el navegador) sigue siendo una prueba manual; no se introduce arnés
JavaScript. **Implementado en el ticket 04 (2026-11-16):** la suite cubre el
selector con las tres opciones (habilitadas con logo, deshabilitadas y con
`circle` oculto sin logo; UIX-097 las habilita al elegir un archivo), las tres
miniaturas y las previsualizaciones de
soporte, el cambio solo de forma con versión nueva y auditoría `shape` sin
fila `logo`, el no-op sin versión ni auditoría, el conflicto de
`expected_version` léido tras el bloqueo (secuencial y con dos conexiones
reales, donde exactamente un cambio gana) con la identidad vigente y el enlace
de recarga en `200` HTMX y `400` sin JavaScript, más el error de página
desactualizada cuando el campo falta; el reemplazo de imagen con
forma y `expected_version` obsoleto que mantiene último guardado válido, el
maestro ausente o corrupto sin escritura, el fallo de almacenamiento sin tocar
el logo anterior, la eliminación con PRG, HX-Redirect, GET `405` y Vendedor
`403`, la retención de versiones y archivos con la URL antigua todavía `200`,
la auditoría `logo` (`vN → ""`) y `shape`, el no-op sin escritura y el estado
sin logo de la página. Las pruebas del filtro de auditoría se añaden en el
ticket 08.

**Implementado en el ticket 05 (2026-11-16):** `apps/company/tests/
test_receipt_header.py` recorre las cuatro superficies
(`sales:receipt`, `sales:created`, el clon de impresión de
`sales:admin_sale_detail` y `sales:admin_sale_receipt`) y fija el encabezado
compartido: identidad y logo vigentes, nombre comercial escapado, URL
versionada `/empresa/logo/<version>/display/`, `alt=""`, `onerror`, 64 px en
pantalla y 24 mm en impresión; una sola aparición del número y de la fecha;
la fila «Cliente:»; el estado sin logo sin `<img>` ni inicial; y que una venta
registrada antes de almacenar el logo muestra la identidad actual. La
comprobación visual de pantalla, color y blanco y negro es manual, como el
resto de las superficies de marca.

**Implementado en el ticket 06 (2026-11-16):** `apps/company/tests/
test_pruning.py` fija la poda y la limpieza de huérfanos. Cubre la versión
vencida que pierde fila y tres archivos mientras la vigente se conserva; la
versión dentro de la retención y la que está exactamente en el borde; la
versión vigente vencida que nunca se elimina; la poda parcial donde un borrado
falla y conserva la fila con sus nombres, con un reintento directo y otro en un
guardado posterior que toleran los archivos ya ausentes; la auditoría intacta;
el singleton ausente que no poda nada; la poda programada en `on_commit` tras un
guardado y tras una eliminación, sin programarse en los no-op de forma y
eliminación; la retención tras la eliminación con la URL antigua todavía `200`;
y la URL podada que responde `404 no-store`. Para la limpieza: el token no
referenciado que se borra sin tocar el vigente ni los referenciados, `--dry-run`
que informa sin borrar, el directorio que no es token que se omite, el despliegue
nuevo sin raíz que informa cero tokens, la limpieza sin logo, el singleton
ausente que aborta, el directorio con una entrada anidada que se conserva, el
fallo de borrado que conserva el token y lo informa, el backend sin `listdir` y
las referencias inverificables (fila vigente ausente o nombre fuera de su token)
que abortan sin eliminar nada. Las pruebas del filtro de auditoría se añaden
en el ticket 08.

**Implementado en el ticket 07 (2026-11-16):** `apps/company/tests/
test_identity_page.py` fija el contrato del camino SVG sin introducir un arnés
JavaScript: el `accept` con los cuatro formatos y la ayuda práctica de formatos
(UIX-095 retiró de la pantalla la explicación de la conversión en el navegador);
`DOMParser` con `image/svg+xml`, `parsererror` y el
rechazo de `<!DOCTYPE`/`<!ENTITY`; los quince elementos activos; los atributos
`on*`; las reglas de `href`/`xlink:href` (`#id` en `<use>`, data PNG/JPEG/WebP
en `<image>`, ningún `<a>` con href); el análisis CSSOM con `CSSStyleSheet`,
`replaceSync`, `CSSRule.IMPORT_RULE`, `image-set(`, `url()` externo,
`javascript:` y `expression(`; los atributos `fill`, `stroke`, `filter`,
`clip-path`, `mask`, `marker-*` y `cursor`; los límites de 5 MB recibidos del
servidor como `data-max-bytes`, 1.000.000 de caracteres, 5.000 nodos y
20.000 px también en `svg` anidados; la serialización con `XMLSerializer` y el
blob del DOM validado; el canvas proporcional con lado menor de 1024 px,
`drawImage` y `toBlob`; el mensaje exacto «SVG rasterizado a 1024 px.» y el
aviso de mapas de
bits embebidos; y los mensajes en español de lectura, parseo, estructura,
límites, navegador sin CSSOM y rasterización. En el borde HTTP se comprueba que
un SVG enviado directamente al servidor se rechaza sin escribir versión,
archivo ni auditoría, y que el servidor solo valida el PNG.

**Implementado en el ticket 08 (2026-11-16):** `apps/audit/tests/
test_company_module.py` fija la sexta superficie del filtro Módulo (`company`
mapea a `company.companylogo`, la opción «Empresa» se renderiza y su selección
se conserva), el filtro que solo deja pasar las filas de la empresa y excluye
las de otro módulo, la resolución del registro afectado a «Identidad de la
empresa» con enlace a `company:identity` solo para quien tiene
`company.manage_logo` (y sin enlace con solo `audit.view`), el enlace marcado
`hx-boost="false"` porque la página Empresa sirve su bundle de Cropper en
`<head>` y un swap boosted de `#main-content` nunca lo cargaría, un
`entity_id` ajeno al singleton que se muestra como su propio UUID en vez de
como la identidad, la representación segura del logo («Logo actualizado» /
«Logo eliminado») en el helper puro y en el HTML, sin tokens `vN`, rutas ni
nombres de archivo, incluida una fila histórica que almacene una ruta; los
nombres legibles de la forma; las etiquetas de campo «Logo» y «Forma»; y la
conservación de una fila por campo como dos filas. `apps/company/tests/
test_audit_module.py` cierra el camino de aceptación contra la escritura real:
una carga, un cambio solo de forma y una eliminación producen cuatro filas, se
ven el autor, las frases seguras y las formas, no aparecen `vN` ni `.png`, y
un cambio de forma igual a la almacenada no añade fila. La suite existente de
filtros siembra la fila de empresa con el UUID fijo y conserva las aserciones
de UUID para las demás superficies. La clasificación de Inventario no cambia.

**Implementado en la corrección BUG-101 / UIX-101 (2026-11-17):**
`apps/company/tests/test_identity_page.py` añade el contrato de validación
temprana y de las vistas previas sin arnés JavaScript: `data-max-bytes` y
`data-min-side` en el formulario; la ayuda con «mín. 256 × 256 px, máx. 5 MB»;
la región `#company-logo-file-error` con `role="alert"`; el orden `.svgz`/
formato → peso → sonda de resolución; el rechazo de `.svgz` y del archivo de
5 MB antes de decodificar; la lectura de `naturalWidth`/`naturalHeight` antes de
`initCropper`; el reset del input, el borde rojo y los mensajes exactos de
tamaño, formato y resolución; el `<cropper-handle action="move" plain>` con
cursores `grab`/`grabbing` y la selección sin `movable`; el
`initial-center-size="contain"`; el `json_script` con las tres clases de forma y
su aplicación a `selection.classList`; el debounce de 150 ms, la miniatura de
128 px y la exportación de 1024 px reservada al guardado; y la imagen de
previsualización oculta sin logo, que una fuente elegida reemplaza y que un
rechazo restaura. La rasterización SVG se fija como proporcional
(`SVG_RASTER_SIZE / Math.min(...)`, `targetWidth`/`targetHeight`, tope 8192) en
lugar de un cuadrado con `contain`.

**Implementado en la corrección UIX-102 (2026-11-17):** la suite fija el slot
único de errores (`#company-logo-file-error` antes de la ayuda), el estado
`border-red-500`/`bg-red-50/30`/`bg-white` y su limpieza al hacer clic en el
selector; que los fallos de SVG usan `rejectFile` y no `setQuality`; que el
recorte y el placeholder vigentes sobreviven a la sonda de un archivo nuevo;
que el raster SVG se instala solo después de `pendingObjectURL`/`onload`; que el
canvas nace `invisible` y aparece tras `cropper-image.$ready()` con el
`source.decode()` previo; que `setDirty(false)` precede al envío, `dispose` lo
desarma y los rechazos lo restauran; y que el guardado exitoso renderiza el
banner global con `data-auto-dismiss="4000"`, cierre `aria-label="Cerrar aviso"`
y `x-init="start()"`.

**Implementado en la corrección UIX-103 (2026-11-17):** la suite fija el estado
de reposo inicial con logo (placeholder visible, editor y controles ocultos,
`initCropper` ausente del arranque y de `resetEditor`), la vuelta al reposo tras
un guardado exitoso, el espaciado `mt-1.5`/`mt-1` del error y la ayuda, y la
acción «Quitar logo» dentro del resumen, antes del formulario, con el diálogo
compartido y sin repetirse al final de la tarjeta.

**Implementado en la corrección UIX-104 (2026-11-17):** la suite fija las tres
imágenes `data-shape-preview-img` de las tarjetas (maestro con logo, ocultas y
con marcador gris sin logo), la actualización de `setPreviewSource` y la
restauración de `restorePreviews` con el maestro o los marcadores. El
comportamiento en navegador se verificó con una imagen nueva: las tres tarjetas
y las Vistas previas pasan al dataURL, el resumen «Logo actual» permanece, y
Cancelar devuelve las tarjetas al maestro.

---

## 13. Criterios de aceptación

```text
Given un despliegue sin COMPANY_NAME
When se abre el login, la sidebar o un comprobante
Then se muestra «Snacksales» como nombre comercial, nunca «SnackSales» como identidad visible

Given COMPANY_NAME=Snacho's y la aplicación reiniciada
When se abre el login, la sidebar o un comprobante
Then se muestra «Snacho's» en todos ellos y en el título de la página

Given COMPANY_NAME vacío, con salto de línea o de más de 60 caracteres
When arranca Django
Then el proceso falla con un error de configuración claro y no se muestra un encabezado vacío

Given un Administrador con company.manage_logo
When abre Empresa y carga un PNG, JPEG o WebP válido, lo recorta y guarda
Then el servidor revalida y recodifica la imagen, genera maestro/display/small con la forma elegida,
incrementa la versión, crea la fila de versión y registra COMPANY_LOGO_UPDATED

Given un SVG seleccionado
When el navegador lo inspecciona estructuralmente, lo rasteriza a PNG y lo envía
Then el servidor nunca recibe ni almacena el SVG y valida el PNG resultante

Given un SVG con estructuras activas, referencias externas o CSS externo
When se inspecciona estructuralmente
Then se rechaza antes de rasterizar y no se envía nada

Given un SVG con imágenes rasterizadas embebidas
When se muestra la calidad
Then se indica «SVG rasterizado a 1024 px» y se advierte que la nitidez depende de esos recursos

Given un archivo inválido por formato, peso, dimensiones, animación, transparencia total o corrupción
When se intenta guardar
Then se muestra un error en español y no se escribe ningún archivo, versión ni auditoría

Given un logo existente
When el Administrador cambia solo la forma y guarda
Then se regeneran display/small desde el maestro, se crea una nueva versión,
se audita shape y no se vuelve a subir la imagen

Given un logo existente y un cambio de forma sin diferencia real
When se guarda
Then no se incrementa la versión ni se escribe auditoría

Given un logo existente con versiones todavía dentro de retención
When el Administrador confirma Quitar logo
Then la identidad vigente queda sin logo, la forma vuelve a circular, la versión sube,
la auditoría se escribe y las versiones anteriores, sus archivos y sus filas permanecen;
las URL antiguas siguen respondiendo 200

Given versiones antiguas y la identidad actual sin logo
When se ejecuta una poda posterior
Then solo se eliminan las versiones con más de 395 días,
nunca la versión vigente, y la auditoría permanece

Given un fallo al escribir cualquiera de las tres variantes
When el servicio termina
Then el singleton CompanyLogo existente permanece intacto
con su versión, forma, nombres de archivo, updated_at y logo anteriores,
no se crea una nueva fila CompanyLogoVersion,
no se crea ninguna fila de auditoría
y los archivos parciales quedan huérfanos y sin referencias

Given un fallo de la transacción después de escribir las tres variantes
When se revierte la base
Then el singleton existente permanece intacto,
no se crea una nueva fila CompanyLogoVersion,
no se crea ninguna fila de auditoría,
el logo anterior sigue sirviéndose
y los archivos nuevos quedan huérfanos bajo un token no referenciado

Given un reintento después de un fallo
When se guarda de nuevo
Then se usa un token nuevo, el singleton se actualiza solo con el resultado exitoso
y el intento fallido no deja fila de versión ni auditoría

Given un backend que devuelve un nombre distinto al solicitado
When se guarda la versión
Then la fila de versión y el singleton guardan el nombre real,
la URL versionada sigue sirviendo la imagen y no se asume la ruta solicitada

Given una poda parcial donde uno de los tres archivos no se puede borrar
When termina el intento
Then la fila de versión se conserva con sus nombres,
la versión vigente no se toca y un intento posterior reintenta la limpieza

Given un token sin fila de versión
When se ejecuta cleanup_company_logo_orphans
Then se borra el token no referenciado y se conservan la versión vigente
y todas las versiones referenciadas por la tabla

Given una versión recién creada
When se solicita su URL pública
Then Cache-Control anuncia max-age=31536000

Given una versión con 394 días desde created_at
When se solicita su URL pública
Then el max-age anunciado no supera el tiempo restante hasta los 395 días,
descontado el margen de seguridad

Given una versión con 395 días o más
When se solicita su URL pública y el archivo aún existe
Then se sirve con Cache-Control: no-store

Given una versión eliminada por la poda
When se solicita su URL pública
Then responde 404 con no-store

Given una venta histórica
When se abre su comprobante en /mis-ventas/<uuid>/comprobante/, /registrar/<uuid>/creada/, /ventas/<uuid>/ o /ventas/<uuid>/recibo/
Then se muestra la identidad vigente de la empresa, no una copia congelada,
con el logo a la izquierda, el número a la derecha y sin filas duplicadas de número/fecha

Given una venta histórica
When se imprime el comprobante
Then el logo mide 24 mm, el nombre y el número son legibles
y el resultado es usable en color y en blanco y negro

Given un logo ausente
When se abre la sidebar, el login o el comprobante
Then la sidebar muestra la inicial en un círculo, el login solo el nombre
y el comprobante solo el nombre, sin cambios de dimensiones

Given un Vendedor
When navega por la interfaz
Then no ve la entrada Empresa y no puede abrir la página, el maestro ni los endpoints de escritura

Given un Administrador sin company.manage_logo
When intenta abrir o guardar
Then recibe 403 y no se escribe nada

Given un error de validación o dominio en el formulario HTMX
When el servidor responde
Then responde 200 con el fragmento de feedback, sin reemplazar el cropper,
y el archivo seleccionado permanece

Given un usuario sin company.manage_logo
When envía el formulario HTMX
Then responde 403, sin swap y sin éxito falso

Given un guardado exitoso en HTMX
When el servidor responde
Then responde 200 con HX-Redirect

Given una selección cuadrada fija
When el usuario usa flechas o + / -
Then se mueve y se amplía la imagen, nunca la selección

Given una imagen cargada en el recortador
When el usuario la arrastra con el puntero dentro del marco
Then la imagen se desplaza y el cursor muestra grab/grabbing,
sin mover ni redimensionar la selección

Given un SVG 400 × 300 seleccionado
When el navegador lo rasteriza y lo entrega al recortador
Then el PNG mide 1365 × 1024 (lado menor de 1024 px), conserva la proporción
y no se estira a un cuadrado

Given un archivo .svgz, un archivo de más de 5 MB, una imagen de 1 × 1 o una de 174 × 174
When el Administrador los elige
Then se rechazan antes de abrir el recortador,
el input queda vacío y con borde rojo, el mensaje se muestra inline,
Guardar cambios y Cancelar quedan deshabilitados
y sin logo el editor permanece vacío

Given un SVG con estructura no permitida, un SVG ilegible o una rasterización fallida
When el Administrador lo elige
Then el error aparece en el mismo slot inline bajo el selector,
con el campo en rojo y sin usar la región de calidad del recortador

Given un rechazo de archivo visible
When el Administrador vuelve a hacer clic en el selector
Then el estado rojo y el mensaje se limpian antes de elegir otro archivo

Given un recorte visible y un archivo nuevo válido
When el Administrador lo elige
Then el recorte anterior sigue visible mientras se valida y decodifica el nuevo,
el placeholder y el editor se intercambian en el mismo ciclo
y el canvas aparece solo cuando la imagen está lista

Given un archivo elegido y cambios pendientes
When el Administrador pulsa Guardar cambios
Then el guard de beforeunload se desarma antes del envío,
no aparece una advertencia de pérdida de cambios
y un rechazo posterior lo restaura

Given un guardado exitoso
When la página vuelve con el mensaje
Then el banner global muestra el cierre × y el autocierre de 4000 ms

Given un logo ya guardado
When se abre /empresa/
Then el resumen muestra el logo actual y la acción Quitar logo,
el editor está en reposo con «Selecciona una imagen para comenzar el recorte.»,
las opciones de forma siguen habilitadas y Guardar/Cancelar están deshabilitados
sin crear un Cropper al cargar

Given un guardado de logo exitoso
When la página se recarga con la nueva versión
Then el resumen muestra el logo nuevo, el input queda vacío,
el editor vuelve al placeholder y Guardar/Cancelar esperan una nueva modificación

Given un error de archivo y la nota de ayuda
When se renderiza el bloque
Then el orden es caja → error → ayuda, con mt-1.5 en el error y mt-1 en la ayuda

Given un logo guardado y una imagen nueva en el recortador
When se actualiza la vista previa con el debounce de 150 ms
Then las tres tarjetas de Forma del logo muestran el mismo recorte que las Vistas previas
mientras el resumen Logo actual conserva la identidad persistida

Given una imagen nueva en edición
When el Administrador pulsa Cancelar
Then las tarjetas de Forma del logo vuelven al maestro guardado
o a los marcadores grises si no había logo previo

Given la página Empresa con o sin logo
When se muestra la vista previa de la pestaña
Then el icono aparece a 16 y 32 px con el Site icon guardado
o con el monograma cuando no hay logo o es heredado

Given una imagen nueva en el recortador
When se mueve o amplía el encuadre
Then las dos miniaturas de la pestaña usan el mismo dataURL que las vistas previas

Given una imagen nueva en edición
When el Administrador pulsa Cancelar, la imagen se rechaza o el editor se reinicia
Then la vista previa de la pestaña vuelve al Site icon guardado o al monograma
y el resumen Logo actual sigue mostrando la identidad persistida

Given la página Empresa
When se renderiza
Then conserva un solo formulario y un solo endpoint de guardado, sin un permiso
nuevo para la vista previa

Given una imagen válida en el recortador
When el usuario mueve o amplía el encuadre
Then las tres vistas previas se actualizan con un debounce de 150 ms y una miniatura de 128 × 128
y la exportación de 1024 × 1024 sigue reservada al guardado

Given una imagen en el recortador
When el usuario cambia la forma del logo
Then la máscara del recortador y las tres miniaturas adoptan la misma clase de redondeo
sin alterar el PNG cuadrado que se exporta al guardar

Given una imagen de prueba con un marcador fuera de la selección
When se exporta el recorte
Then el PNG resultante contiene únicamente el área seleccionada
y no incorpora zonas externas

Given el editor abierto con una imagen seleccionada
When el usuario cambia de imagen o sale de la página
Then se elimina el cropper-canvas generado, se restaura el img original,
se retiran los listeners y se revocan los object URLs

Given las 43 plantillas del shell
When se ejecuta la prueba de inventario
Then ninguna contiene SnackSales y base.html compone el nombre una sola vez

Given las 6 páginas independientes
When se renderizan
Then su título y su bloque de identidad usan el nombre comercial directamente

Given una exportación CSV o XLSX
When se genera
Then el encabezado sigue en la primera fila y no se añade logo ni título

Given un cambio de logo
When se consulta Auditoría con el módulo Empresa
Then se ven las filas COMPANY_LOGO_UPDATED como «Identidad de la empresa»,
el campo logo como «Logo actualizado» o «Logo eliminado», el campo forma con
sus nombres anterior y nuevo, y el autor, sin tokens, rutas, nombres de
archivo ni bytes de imagen

Given un logo nuevo o un cambio de forma
When se guarda
Then se generan PNG 32, ICO 16/32/48 y Apple Touch 180 bajo el token nuevo,
con nombres reales y sin una segunda carga

Given un logo heredado sin site icon
When se ejecuta el backfill
Then añade las tres variantes a la versión vigente sin subir versión ni cambiar
created_at/updated_at, y la ruta estable pasa del monograma al logo

Given un nombre determinista existente con bytes distintos
When se ejecuta el backfill
Then falla con un error de integridad, no sobrescribe y no genera un nombre
alternativo

Given un fallo de base después de escribir y un fallo de limpieza
When se reintenta el backfill
Then reutiliza los mismos tres archivos deterministas y no acumula huérfanos

Given una versión de site icon próxima a vencer
When se sirve su URL versionada
Then el max-age es el tiempo restante menos 60 s, nunca 395 días

Given una página de error
When se renderiza sin base de datos
Then muestra el nombre comercial y el favicon estable, sin consultar la base
para construir el HTML
```

---

## 14. Impacto documental

| Documento | Cambio |
|---|---|
| `docs/ui-specs/company-identity.md` | Este documento; autoridad de la capacidad. |
| `docs/adr/0019-company-identity.md` | Identidad emisora vigente, no Frozen Data; no modifica ADR 0010. La extensión datada 2026-11-23 remite el Site icon a ADR 0022. |
| `docs/adr/0022-error-pages-and-site-icon.md` | Site icon, páginas de error, sesión HTMX, raíz y `LOGIN_URL`. |
| `docs/PRD.md` | §1 nombre comercial; §4 alcance MVP; §6 UC-010; §7 FR-045; §8 BR-035; §10 entidad e invariantes; §12 UX; §14 seguridad de carga; §15 auditoría; §18 pendientes de media/proxy; §20 criterios. |
| `AGENTS.md` | Superficie y app `company`; permisos 32/28; acción 31; rutas; almacenamiento; Cropper; Site icon; pruebas; nota de autoridad y conservación histórica de `spec-mvp.md`. |
| `CONTEXT.md` | Términos Company identity, Company name, Company logo, Site icon, Logo shape y Logo fallback; Permission 31→32; reglas de identidad vigente, fallback y Site icon. |
| `.env.example` | `COMPANY_NAME=Snacksales`, comentario y ejemplo `Snacho's`. |
| `README.md` | Variable, app, áreas, estructura, permisos 32/28, Cropper vendored, Site icon, páginas de error, documentos y estado de implementación (tickets 01-08 + extensión 2026-11-23). |
| `docs/ui-specs/vendor-home.md` | §4.3 «Marca» y tabla: la marca pasa a la identidad vigente; nota de sesión/red de ADR 0022. |
| `docs/ui-specs/dashboard-admin.md` | Nota del presupuesto: la identidad añade una lectura; el GET completo pasa a 14 (ticket 02). |
| `docs/ui-specs/error-pages.md` | Páginas de error, CSRF, sesión HTMX y capa global mínima. |
| `docs/spec-mvp.md` | Historial; no se reescribe para esta capacidad. Las decisiones posteriores se añaden como notas datadas. |

---

## 15. Riesgos y prerrequisitos

- *(Nota datada 2026-11-18)* `config.settings.prod` ya existe y los estáticos
  se generan durante el build de la imagen; el stack de producción es
  verificable en local. Siguen abiertos el servicio de media, TLS/dominio, la
  entrega SMTP real y Tailwind compilado. *(Nota datada 2026-11-23)* ADR 0022
  documenta una propuesta de vista Django autenticada para `products/`, pero no
  la implementa ni modifica `MEDIA_ROOT`, `STORAGES` o Docker; las páginas
  502/503/504/413 dependen de un proxy que tampoco existe.
- El volumen `prod_media_data` es persistente, pero no hay política de respaldos
  implementada.
- `MEDIA_URL` no se sirve en producción sin un proxy; el logo evita esa ruta con
  su propia vista, pero las fotos de Producto siguen dependiendo de ese hueco.
- Tailwind sigue por CDN en desarrollo; Cropper se sirve localmente y no añade
  otra CDN.
- No hay arnés de pruebas JavaScript; la interacción del cropper se verifica
  manualmente.
- El SVG se procesa en el navegador; el servidor no puede garantizar la
  resolución original ni la sanitización del SVG.
- El procesamiento con Pillow es síncrono y ocasional; se acepta.
- La poda solo ocurre al guardar o al quitar el logo. Si no se modifica la
  identidad, las versiones antiguas pueden permanecer más tiempo; la limpieza de
  huérfanos es manual y no sustituye a la poda.
- El radio del 22 % es un valor visual por defecto; se puede ajustar sin cambiar
  la arquitectura.
- El README tiene desactualizaciones ajenas a esta capacidad; no se corrigen en
  este trabajo.
