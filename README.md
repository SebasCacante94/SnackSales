# SnackSales

Sistema de gestión de ventas para una microempresa de snacks. Digitaliza el proceso de venta en campo (vendedores en celular) y la gestión administrativa (clientes, productos, precios, usuarios), estableciendo el comprobante digital como fuente de verdad de las ventas.

![Python](https://img.shields.io/badge/Python-3.13+-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-6.x-092E20?logo=django&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3.x-06B6D4?logo=tailwindcss&logoColor=white)
![HTMX](https://img.shields.io/badge/HTMX-1.19-36C?logo=htmx&logoColor=white)
![Alpine.js](https://img.shields.io/badge/Alpine.js-3.x-8BC0D0?logo=alpine.js&logoColor=white)
![pytest](https://img.shields.io/badge/pytest-8.x-0A9EDC?logo=pytest&logoColor=white)
![Ruff](https://img.shields.io/badge/Ruff-0.5+-A300FF?logo=ruff&logoColor=white)
![MyPy](https://img.shields.io/badge/MyPy-1.11+-007ACC?logo=mypy&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-multi--stage-2496ED?logo=docker&logoColor=white)

---

## Qué es

SnackSales es un sistema de gestión de ventas para una microempresa de distribución de snacks (inicialmente papas fritas). Los vendedores visitan tiendas de barrio y puestos de comida en ruta, venden en el momento y cobran de inmediato. El sistema digitaliza ese flujo:

- **Administración**: gestión de clientes, productos, listas de precios, usuarios, existencias e identidad de la empresa en interfaz propia de SnackSales (ADR 0007, ADR 0008, ADR 0009, ADR 0016, ADR 0019) + consulta de auditoría read-only en el shell (ADR 0012); Django Admin queda reservado al Superusuario técnico como consola (ADR 0014).
- **Operación en campo**: registro de ventas desde el celular, selección de cliente, productos con precios resueltos automáticamente, confirmación y generación atómica de comprobante digital.

El comprobante digital (Receipt) es la **única fuente de verdad** de las ventas. No hay facturación electrónica (DIAN) ni modo offline. El control de existencias central por producto forma parte del MVP (ADR 0016); no hay inventario por ubicación, vehículo o vendedor, reservas ni previsión de demanda.

### Áreas funcionales actuales

| Área | Qué cubre |
|------|-----------|
| **Autenticación y usuarios** | Login con email/contraseña, recuperación por email, roles (Administrador / Usuario general), alta por invitación con enlace de activación, permisos efectivos con revocaciones explícitas |
| **Identidad de la empresa** | Nombre comercial configurable por despliegue y logo global opcional con recorte, formas, previsualización, fallback de inicial y presencia en navegación, login, restablecimiento, comprobantes y pestaña del navegador (ADR 0019 + ADR 0022; tickets 01-08 implementados: nombre, singleton, permiso, escritura, vistas pública/maestra, caché, auditoría, página Empresa con editor raster Cropper, inspección estructural de SVG en el navegador, forma editable, eliminación, encabezado de identidad del comprobante, poda por retención, limpieza manual de huérfanos y módulo «Empresa» en Auditoría; Site icon derivado implementado en su ticket 02 (2026-11-24): tres variantes por versión, seis archivos con nombres reales, ruta versionada con ETag SHA-256 y caché acotada por retención, y `<link>` en el shell, el login y las cuatro pantallas de restablecimiento; ticket 03 implementado 2026-11-24: monograma, ruta estable, `/favicon.ico` y fallback estático; ticket 04 implementado 2026-11-24: backfill idempotente de logos existentes con nombres deterministas SHA-256, sin subir versión, sin cambiar fechas y sin auditoría; ticket 05 implementado 2026-11-24: vista previa del icono de pestaña a 16/32 px en Empresa con el mismo recorte del editor, monograma sin logo o con logo heredado, restauración al cancelar/rechazar/reiniciar y sin formulario, guardado ni permiso nuevos) |
| **Páginas de error y sesión** | Páginas propias 400/403/404/500 y CSRF, independientes del shell y de la base de datos; favicon estable; raíz `/` como redirección no permanente a `accounts:dashboard` (el despacho por rol sigue siendo el existente); sesión expirada en HTMX con `HX-Redirect`; aviso mínimo para 5xx/red; `LOGIN_URL` corregido (ticket 01 implementado 2026-11-24: raíz `/` y `LOGIN_URL`; ticket 06 implementado 2026-11-25: páginas 400/403/404 sin base de datos, identidad estática y enlaces estables; ticket 07 implementado 2026-11-25: página 500 sin base de datos, fallback inline sin resolver y registro de la excepción original; ticket 08 implementado 2026-11-25: página propia de CSRF sin `reason`, sin consultas y con marca `X-CSRF-Failed` para HTMX; ticket 09 implementado 2026-11-25: middleware de sesión expirada en HTMX con `200 + HX-Redirect` y aviso en el login; ticket 10 implementado 2026-11-25: capa global mínima de errores HTMX con navegación de página, aviso único para 5xx/red, recarga de CSRF y aviso dentro del diálogo; ADR 0022) |
| **Clientes** | Cartera de clientes, activación/desactivación, asignación obligatoria de lista de precios, búsqueda, preservación de histórico |
| **Productos** | Catálogo de snacks, activación/desactivación, foto opcional, gestión en el shell (`products:admin_list`, ADR 0008); Django Admin queda reservado al Superusuario técnico (ADR 0014) |
| **Precios** | Listas de precios, lista predeterminada (fallback), resolución de precio por cliente, protección de reglas de negocio (máx. 5 activas, predeterminada intocable), gestión en el shell (`pricing:admin_list`, ADR 0009); Django Admin queda reservado al Superusuario técnico (ADR 0014) |
| **Existencias** | Control central por producto (saldo + libro inmutable), activación/desactivación, entradas, mermas, correcciones, conteos, mínimo, integridad, movimientos y disponibilidad informativa para el Vendedor (ADR 0016) |
| **Ventas** | Registro, modificación y anulación (vendedor solo sobre las suyas; administrador sobre todas), estados `active`/`modified`/`cancelled`, precios congelados en SaleItem |
| **Comprobantes** | Generación atómica en la misma transacción que la venta, número secuencial inmutable `YYYY-NNNNN`, HTML optimizado para pantalla e impresión |
| **Auditoría** | Registro inmutable de operaciones sensibles (quién, cuándo, qué cambió, valores anterior/nuevo), acciones semánticas (`SALE_CANCELLED`, `PRICE_CHANGED`, `PERMISSION_CHANGED`, etc.) |
| **Dashboard y reportes** | Dashboard del administrador con selector de período, comparación con el período anterior, tendencia diaria interactiva (Chart.js vendorizado, ADR 0020; tickets 01-05 implementados y aceptados en navegador), rankings top 5 y sección de existencias; listado de ventas con filtros por fecha/cliente/vendedor |

> **Anulación con restitución (ADR 0021; aprobada 2026-11-19, implementación en curso):** la anulación de ventas restituye el pendiente de la generación vigente con el tipo `sale_cancellation`; la modificación topa sus deltas positivos en `max(0, min(R, P))`; los KPI de ventas excluyen las anuladas; y el comprobante muestra la banda «ANULADA» con fecha, autor, motivo y nota. Tickets 01-04 implementados (restitución, tope de modificación, pantalla nativa y comprobante); los KPI y la aceptación quedan en los tickets 05-06. Autoridad: `docs/specs/sale-cancellation.md` + ADR 0021.

### Dos experiencias, por diseño

- **Administrador**: Dashboard con selector de período, métricas, tendencia interactiva con Chart.js vendorizado (ADR 0020; tickets 01-05 implementados y aceptados en navegador), rankings y sección de existencias + grid de módulos (gestión custom en el shell para clientes, productos, listas de precios, usuarios y la consulta de auditoría read-only; la identidad de la empresa vive en la entrada «Empresa» de ADMINISTRACIÓN; vistas custom para ventas; sin acceso a Django Admin, reservado al Superusuario técnico; ADR 0014).
- **Usuario general (Vendedor)**: Inicio del Vendedor con tres accesos principales (Nueva venta, Mis ventas y Resumen de hoy) y un resumen personal del día; Cartera de clientes y Productos siguen en la navegación persistente. Todas las acciones se filtran por permisos efectivos.

---

## Qué no es

- **No** es un sistema de producción ni de inventario por ubicación, vehículo o vendedor, ni de reservas o previsión de demanda. El control de existencias central por producto sí forma parte del MVP (ADR 0016).
- **No** gestiona facturación electrónica con validez fiscal ante la DIAN.
- **No** utiliza Django REST Framework en el MVP (todo es server-side rendered HTML).
- **No** tiene modo offline ni sincronización posterior.
- **No** es multi-tenant (un solo negocio, un solo despliegue).
- **No** incluye visualizaciones adicionales más allá de la tendencia interactiva aprobada para el Dashboard (ADR 0020), envío automático de comprobantes por WhatsApp/email, ni integraciones con pasarelas de pago.

---

## Características principales

### Autenticación y usuarios
- Usuario personalizado (`AbstractUser`) con `email` como `USERNAME_FIELD` y UUIDv7 como PK.
- `first_name` y `last_name` obligatorios (aparecen en los comprobantes).
- Dos grupos semilla: `Administrador` (28 permisos, incluido `company.manage_logo`: todo el catálogo salvo `sales.create` y los tres `sales.*_own`) y `Usuario general` (base: `sales.create`, `sales.view_own`, `sales.update_own`, `sales.cancel_own`, `customers.view`, `products.view`).
- Catálogo de 32 permisos declarativos en código (`apps/accounts/permission_catalog.py`), incluidos `inventory.*` y `company.manage_logo`; los `sales.*` se separan por alcance (`*_own` = ventas propias del vendedor, `*_all` = todas las ventas).
- Permisos efectivos = (grupos ∪ concesiones directas) − revocaciones explícitas; una revocación siempre gana.
- Gestión de usuarios en el shell (`accounts:users_list`): listado con estados derivados (Activo / Invitación pendiente / Inactivo), detalle, alta por invitación, edición, toggle de estado y pantalla de activación; `UserAdmin` queda como consola técnica, exclusiva del Superusuario técnico (ADR 0014).
- Pantalla de gestión de permisos por usuario (`accounts:user_permissions`) con toggles de revocar/restaurar sobre los seis permisos base de Usuario general (sin `grant` ni Guardar global) y auditoría `PERMISSION_CHANGED`.
- Desactivación de usuarios (soft delete, preserva histórico); **no** invalida sesiones existentes.

### Clientes
- Modelo `Client` con nombre comercial, datos del propietario/contacto (5 campos: nombre comercial, primer/segundo nombre, primer/segundo apellido), dirección, municipio, departamento, contacto, NIT opcional.
- Cada cliente tiene **exactamente una** `PriceList` asignada (FK `PROTECT`, never null).
- Desactivación lógica (`is_active`), preserva ventas históricas.
- Reasignación explícita de lista de precios vía servicio (`assign_client_pricelist`), auditable.

### Productos
- Modelo `Product`: nombre, descripción opcional, foto opcional (`ImageField`), código libre opcional.
- Desactivación lógica (`is_active`), preserva histórico de ventas.
- Administración en Django Admin.

### Precios
- `PriceList`: nombre, bandera `is_default` (exactamente una, índice único parcial), `is_active` (soft delete).
- `PriceListItem`: relación explícita (price_list, product, price), unique constraint, `price >= 50 COP` (CheckConstraint).
- Precios en **pesos colombianos enteros** (COP), sin decimales; valores fraccionarios se rechazan, nunca redondean.
- Resolución de precio: lista del cliente → lista predeterminada → no disponible.
- Lifecycle: predeterminada intocable; lista con clientes asignados no se desactiva; máx. 5 activas (cupo forzado con `pg_advisory_xact_lock`); reactivación solo si hay cupo.

### Ventas
- `Sale`: client (FK), vendor (FK), status (`active` | `modified` | `cancelled`), total, timestamps.
- `SaleItem`: product, quantity, `unit_price` **congelado** al momento de la venta, subtotal.
- Sin estado borrador; venta creada como `active` inmediatamente.
- Modificación ilimitada y sin límite de tiempo (BR-008); solo productos activos se pueden **añadir**; productos inactivos ya en la venta permanecen visibles.
- Venta anulada = read-only en "Mis ventas" del vendedor.
- **Anulación con restitución (ADR 0021; aprobada 2026-11-19, implementación en curso):** anular restituye el pendiente de la generación vigente como un movimiento `sale_cancellation`, de forma atómica, idempotente y una sola vez por venta y producto; no restituye generaciones cerradas ni crea deuda si el control está inactivo. La restitución y el noveno tipo de movimiento están implementados (ticket 01), la modificación topa sus deltas positivos en `max(0, min(R, P))` (ticket 02), la pantalla nativa con su ruta administrativa y el contrato `400`/`409` está implementada (ticket 03) y el comprobante muestra la banda ANULADA con fecha, autor, motivo y nota (ticket 04); los KPI y la aceptación quedan en los tickets 05-06.
- Validación de cliente activo **en confirmación** (no solo en selección).

### Exportación de ventas (ADR 0011)
- Botón "Exportar" en el listado administrativo de ventas, con su propio diálogo; la disponibilidad la exige el permiso `sales.export`, **no** los `sales.view_*` (el vendedor solo tiene `sales.view_own`, restringido a sus propias ventas).
- El diálogo reutiliza los filtros del listado (`SalesExportForm` hereda de `SalesFilterForm`), pero el rango de fechas es **obligatorio** y uno invertido se rechaza; el alcance mostrado junto al botón ("N ventas por $X del filtro activo") lo calculan los mismos agregados del listado.
- Formatos CSV (predeterminado) y XLSX, servidos como descarga adjunta (`FileResponse`, `as_attachment=True`). Sin paginación: el archivo es todo el queryset filtrado.
- Una fila por `SaleItem` y sin fila de totales, fórmulas ni gráficos: los datos identificables salen de los snapshots congelados de `Sale`/`SaleItem`, así que renombrar o anular una venta no reescribe un archivo ya entregado al contador.
- Es de solo lectura: no escribe filas ni `AuditLog` (leer no es un evento auditable).

### Comprobantes
- `Receipt`: one-to-one con `Sale`, número `YYYY-NNNNN`. Sin columna `html_content`: el snapshot es la data congelada en `Sale`/`SaleItem` y el HTML se renderiza en lectura (ADR 0010).
- `ReceiptSequence`: una fila por año, `SELECT ... FOR UPDATE` para concurrencia (ADR 0003).
- Accesible por URL, renderizado con `@media print` para impresión usable.
- **Anulación (ADR 0021; ticket 04 implementado):** conserva su número y añade una banda «ANULADA» visible en pantalla e impresión, con fecha, autor, motivo y nota. La fecha y el autor salen del `AuditLog`; no se añaden columnas a `Sale`.

### Auditoría
- `AuditLog`: inmutable (bloqueado en manager, queryset y modelo), una fila por campo modificado en UPDATE.
- Acciones semánticas + campos `field`/`old_value`/`new_value` con serialización determinista.
- Emisión exclusivamente desde servicios de dominio, dentro de la misma `transaction.atomic()`.
- Sin Django signals.

### Identidad de la empresa (ADR 0019)
- Nombre comercial configurable por despliegue con `COMPANY_NAME` (por defecto `Snacksales`; el negocio actual usa `Snacho's`). `SnackSales` es el nombre técnico del proyecto y no se muestra como identidad comercial.
- Logo global único con recorte cuadrado definitivo, tres formas (cuadrada, redondeada, circular) y tres resoluciones (maestro 1024 sin forma, display 512 y small 128 con forma). La forma se aplica en el servidor; el SVG nunca se almacena ni se sirve.
- Página **Empresa** (`/empresa/`) para el Administrador con `company.manage_logo`; sin registro del modelo en Django Admin. El Vendedor ve la identidad, pero no la administra.
- El selector acepta PNG, JPEG, WebP y SVG. Un SVG se inspecciona estructuralmente en el navegador (XML, elementos activos, `on*`, referencias externas, CSSOM y límites), se serializa el DOM validado y se rasteriza a un PNG de 1024 × 1024 con calidad honesta; el SVG original nunca se inserta inline, se almacena ni se envía. El servidor solo recibe, valida y recodifica ese PNG.
- El logo se muestra en sidebar/drawer, login, pantallas de restablecimiento y las cuatro superficies del comprobante; sin logo, la sidebar muestra la inicial y los documentos solo el nombre.
- Los comprobantes muestran la identidad vigente, no una copia congelada por venta (ADR 0019; los datos de Cliente/Vendedor/Producto siguen congelados por ADR 0010).
- Cropper.js 2.3.1 se sirve localmente, solo en la página de identidad, sin CDN ni Node. La exportación se hace con `cropper-selection.$toCanvas`; el teclado mueve y amplía la imagen, no la selección.
- Las versiones se conservan durante 395 días; la vista pública calcula un `max-age` que nunca supera la retención restante. La poda corre tras un guardado o una eliminación exitosa y nunca toca la versión vigente; si la identidad no se vuelve a guardar ni eliminar, una versión vencida puede permanecer más tiempo. Quitar el logo no borra versiones antes de tiempo.
- Los huérfanos de un intento fallido se limpian manualmente con `python manage.py cleanup_company_logo_orphans [--dry-run]`, que bloquea el singleton y no borra nada si el almacenamiento no permite listar o las referencias no se pueden verificar.
- Los cambios reales del logo y la forma se auditan como `COMPANY_LOGO_UPDATED`; el nombre no se audita. Tickets 01-08 implementados (2026-11-15/16): normalización de `COMPANY_NAME`, `company_identity()` con una lectura del singleton, barra lateral/drawer y login con logo o inicial, cuatro pantallas de restablecimiento, correo, títulos del shell, comprobante con el nombre, singleton `CompanyLogo`/`CompanyLogoVersion`, permiso `company.manage_logo` (32/28), servicio de escritura con fallos controlados, vistas pública versionada y maestra protegida, caché acotada por retención, acción de auditoría 31, la página Empresa con su editor raster Cropper, nombre como dato estático de solo lectura (UIX-095), columna única ampliada (UIX-096), jerarquía tipográfica del nombre, selector de forma bloqueado sin imagen y «Guardar cambios»/«Cancelar» sincronizados con los cambios pendientes (UIX-097/098), estados sin logo/con logo y guardado HTMX o nativo, el selector de las tres formas con previsualizaciones, el cambio solo de forma que regenera desde el maestro con conflicto de `expected_version`, el reemplazo de imagen de último guardado válido, la eliminación con el diálogo compartido que conserva versiones y archivos, el encabezado del comprobante con la identidad vigente (logo 64 px en pantalla y 24 mm impreso, número y fecha una sola vez, fila «Cliente:» y nombre solo sin logo), la poda a los 395 días programada en `on_commit` tras guardado o eliminación, el comando manual de huérfanos con `--dry-run` y comprobaciones de seguridad, la inspección estructural de SVG en el navegador con serialización del DOM validado, rasterización a 1024 × 1024, aviso de imágenes rasterizadas embebidas y errores en español sin envío, y el módulo «Empresa» en la consulta de Auditoría con «Identidad de la empresa», enlace filtrado por `company.manage_logo` y cambios de logo sin tokens ni rutas. La especificación aprobada está en `docs/ui-specs/company-identity.md`.

### Páginas de error, sesión y favicon (ADR 0022)

- **Site icon:** el logo guardado se usa como favicon en tres variantes generadas por el servidor: PNG 32, ICO 16/32/48 y Apple Touch 180 (maestro sin forma sobre blanco opaco). Sin logo se muestra un monograma de la inicial; si la generación falla, un activo estático por variante. La página Empresa muestra una vista previa de 16/32 px con el mismo recorte del editor; sin logo, o con un logo heredado, muestra el monograma.
- Las URLs normales del favicon son versionadas; las páginas de error y `/favicon.ico` usan una ruta estable con ETag SHA-256 completo y `no-cache`, y el fallback por error usa `no-store`. La caché versionada nunca supera la retención restante. Un cambio de logo o forma se refleja en la siguiente carga de página; una pestaña abierta conserva el icono anterior hasta recargar.
- **Ticket 03 implementado (2026-11-24):** sin logo, la ruta estable `company:site_icon_current` sirve el monograma de la inicial de `COMPANY_NAME` (azul `#2563eb`, texto blanco, forma circular, 180 opaco) sin consultar la base; `/favicon.ico` sirve el ICO vigente sin redirección; si fallan la base, el almacenamiento del logo o Pillow, se sirve un fallback estático por variante (`static/company/site-icon/`) con `no-store`. El shell, el login y el restablecimiento usan las URLs versionadas cuando existen y la ruta estable cuando no, de modo que la pestaña nunca queda vacía.
- El backfill de logos existentes (`python manage.py backfill_company_logo_site_icons [--dry-run]`, ticket 04, implementado 2026-11-24) reutiliza el maestro y la versión vigente, no sube la versión, no cambia `created_at`/`updated_at` y no escribe auditoría. Una identidad sin logo o con los tres Site icons ya presentes es un no-op, de modo que un logo del flujo normal no se repunta ni deja archivos sin referencia. Los nombres son deterministas con el SHA-256 completo del contenido: un archivo coincidente se reutiliza y uno con bytes distintos falla con un error de integridad sin sobrescribirse ni generar alternativas. La actualización de los tres nombres es una sola transacción; si la base falla solo se borran los archivos escritos por esa ejecución, y si la limpieza falla el reintento reutiliza los mismos nombres.
- **Páginas de error:** el diseño aprobado cubre 400, 403, 404, 500 y CSRF como páginas propias en español, independientes del shell, con el nombre comercial y el favicon, un único titular y **Ir al inicio**, sin rutas, excepciones, identificadores ni razones técnicas. Las páginas 400/403/404, la 500 y la de CSRF están implementadas (tickets 06-08), el middleware de sesión HTMX está implementado (ticket 09) y la capa global mínima de errores HTMX está implementada (ticket 10). El 404 es neutral para cualquier 404 que el flujo decida; un 403 sigue siendo 403; el 405 conserva el framework.
- **Ticket 06 implementado (2026-11-25):** `apps/company/static_identity.py` compone el nombre y la inicial sin modelos ni ORM, y `company_identity()` reutiliza esa misma parte. `config/error_pages.py` renderiza un documento único (`templates/errors/error_page.html`) con `render_to_string` y contexto plano, sin `request`: un `h1`, el código como texto secundario, una sola acción «Ir al inicio» a `/`, `lang="es"`, `noindex`, CSS inline, contraste AA, `:focus-visible`, objetivos de 44 px, sin animaciones, sin shell/Tailwind/Alpine/HTMX/CDN y sin imagen de logo, con la ruta estable del Site icon y `/favicon.ico`. `config/urls.py` cablea `handler400`, `handler403` y `handler404`; el 403 solo se usa con `PermissionDenied`, los `HttpResponseForbidden` directos no se normalizan y el 404 es neutral. Cero consultas en el handler, incluso con la base caída; `DEBUG=True` conserva las páginas técnicas de Django 404 y 400, con las excepciones documentadas de `PermissionDenied` y `MultiPartParserError` propias de Django 6.1. `tests/test_error_pages.py` y `apps/company/tests/test_static_identity.py` cubren copy, accesibilidad, seguridad, neutralidad, identidad estática y despacho real. La vista de CSRF se implementó en el ticket 08.
- **Ticket 07 implementado (2026-11-25):** `ERROR_PAGES[500]` añade el copy aprobado y `config/urls.py` cablea `handler500`. `server_error` acepta las dos formas en que Django invoca el handler (`request` sola y `request, exception=`) y renderiza el mismo documento estático sin `request` ni consultas. Si la plantilla, la resolución de URL o la identidad estática fallan, devuelve `SERVER_ERROR_FALLBACK_HTML`: una cadena independiente en español con el mensaje genérico, una salida literal «Ir al inicio» a `/`, sin cargador de plantillas, sin resolver de URL, sin ORM y sin enlaces del Site icon ni detalle técnico. El fallo interno se registra en el logger del módulo y Django sigue registrando la excepción original en `django.request`; `DEBUG=True` conserva la página técnica 500. `tests/test_error_pages.py` cubre la matriz completa del 500, ambas formas de invocación, el fallback con plantilla rota, con `ROOT_URLCONF` vacío y con la identidad estática fallando, cero consultas, el registro de la excepción original y de la falla interna, y la página técnica.
- **Ticket 08 implementado (2026-11-25):** `CSRF_FAILURE_VIEW = "config.error_pages.csrf_failure"` devuelve un 403 real con el copy «Tu sesión o el formulario venció» / «Recarga la página e intenta de nuevo.» / «Error 403» sobre el mismo documento estático, sin `reason`, sin pasar `request` a la plantilla y sin consultas. Una petición con `HX-Request: true` añade `X-CSRF-Failed: 1` para que la capa global recargue y renueve el token; una nativa no lleva la marca. `tests/test_error_pages.py` cubre el copy, el documento accesible, los enlaces estables del Site icon, la ocultación del `reason` y la ruta, cero consultas, la base caída, la marca en HTMX y su ausencia en nativo, `DEBUG=True` y un POST real sin token con `enforce_csrf_checks`.
- **Ticket 09 implementado (2026-11-25):** `HtmxLoginRedirectMiddleware`, registrado después de `AuthenticationMiddleware` y `MessageMiddleware`, responde a una petición HTMX anónima a una vista no exenta con `200`, `HX-Redirect` a `reverse("accounts:login")` y `Cache-Control: no-store`; la vista no se ejecuta y un POST con sesión vencida no deja efecto. Las solicitudes nativas conservan el `302`. Comparte con la frontera del Superusuario las exenciones públicas (los seis endpoints de autenticación y `company:logo`, `company:site_icon`, `company:site_icon_current` y `company:favicon_ico`) y añade el namespace `admin`, los estáticos y la media en `DEBUG`; `company:logo_master`, `company:identity`, `accounts:my_profile`, `accounts:dashboard` y `sales:create` no se eximen. Una sesión que conserva `_auth_user_id` encola «Tu sesión expiró. Inicia sesión de nuevo.» y el banner del login lo pinta en ámbar hasta que se descarta; una primera visita anónima no inventa el mensaje. `apps/accounts/tests/test_htmx_session_expiry.py` cubre GET/POST, ausencia de efecto, `302` nativo, exenciones por nombre y URL real, rutas protegidas, media con `DEBUG` on/off, el cortocircuito y el aviso. La checklist de navegador (Chrome contra el contenedor de desarrollo, 2026-11-25) confirmó la navegación completa a `/login/` sin `?next`, sin `#main-content` vacío y con el aviso visible.
- **Ticket 10 implementado (2026-11-25):** `templates/components/htmx_error_layer.html`, incluido una sola vez por el shell fuera de `#main-content`, es la capa global mínima. Un GET de página con 4xx/5xx navega a `xhr.responseURL`; un 4xx de fragmento conserva el contrato del flujo; un 5xx de fragmento o un fallo de red (`sendError`/`timeout`) muestra un único aviso no bloqueante con «Recargar» y «Cerrar»; un fallo de CSRF (`X-CSRF-Failed: 1`) recarga. El aviso (`role="alert"`, `aria-live="assertive"`, botones reales de 44 px) se monta dentro del panel del diálogo de confirmación mientras está abierto, de modo que `x-trap.inert` no lo vuelve inerte, y vuelve al host al cerrar. «Recargar» ejecuta `window.location.reload()` sin repetir el POST fallido; una petición exitosa oculta solo el aviso de red. No se modifica `htmx.config.responseHandling` ni se añade una segunda barra de carga. `tests/test_htmx_error_layer.py` fija el contrato de markup y la checklist de navegador (2026-11-25, con interceptación de rutas) confirmó 404/500 de página, 4xx/5xx de fragmento (incluido un 4xx con `HX-Retarget`), red/timeout, el aviso dentro del diálogo, el ocultamiento solo del aviso de red y la recarga segura.
- **CSRF:** página propia que explica que la sesión o el formulario venció, sin `reason`; en HTMX añade `X-CSRF-Failed: 1` y la capa global recarga.
- **Sesión expirada en HTMX:** middleware que responde `200 + HX-Redirect` al login, evitando vaciar `#main-content` o insertar el login dentro de un fragmento. Las solicitudes nativas conservan el `302` de `login_required`. Cuando el servidor puede determinar que la sesión expiró, el login muestra el mensaje correspondiente.
- **Capa global mínima (implementada, ticket 10):** un GET de página con 4xx/5xx navega a la página de error; un 4xx de fragmento conserva el contrato del flujo; un 5xx de fragmento o un error de red (`sendError`/`timeout`) muestran un aviso no bloqueante; CSRF recarga. “Recargar” usa `window.location.reload()` y nunca repite el POST. No se modifica `responseHandling`. El aviso se monta dentro del panel del diálogo de confirmación cuando está abierto; una petición exitosa oculta solo el aviso de red.
- **Raíz `/`:** redirige a `accounts:dashboard`; el despacho existente mantiene al superusuario en `/admin/`, al anónimo en el login y a los roles de negocio en `/panel/`. `LOGIN_URL` se corrige a `accounts:login`.
- **Fuera de alcance:** media de producto en producción, páginas 502/503/504/413, normalización de los 403 directos, 405 personalizado y los hallazgos del Grupo 3 (4xx silenciosos, contención de inventario, timeout del fetch terminal).

---

## Experiencia de usuario / Roles

| Rol | Post-login (`/panel/`) | Acceso principal |
|-----|------------------------|------------------|
| **Administrador** (superuser o grupo `Administrador`) | Dashboard con selector de período, métricas, tendencia interactiva con Chart.js vendorizado (ADR 0020; tickets 01-05 implementados y aceptados en navegador), rankings, sección de existencias y grid de módulos (filtrados por permisos efectivos) | Gestión de clientes, productos, listas de precios, usuarios y consulta de auditoría custom en el shell (ADR 0007, ADR 0008, ADR 0009, ADR 0012) + vistas custom de ventas |
| **Usuario general / Vendedor** | Inicio del Vendedor con tres accesos principales y resumen personal del día, según permisos efectivos | Nueva venta, Mis ventas y Resumen de hoy; Cartera de clientes y Productos en la navegación persistente |

> **Nota**: La navegación se resuelve en `apps/accounts/navigation.py` contra el catálogo de permisos (Ticket 12). Un vendedor con un permiso extra **nunca** ve el dashboard administrativo.

---

## Arquitectura

```mermaid
flowchart TD
    Browser[Navegador] --> Views[Django Views / Templates]
    Views --> Services[Capa de Aplicación / Servicios]
    Services --> ORM[Django ORM]
    ORM --> PG[(PostgreSQL)]

    subgraph Presentación
        Templates[Django Templates]
        HTMX[HTMX fragments]
        Alpine[Alpine.js]
        Tailwind[Tailwind CSS]
        Admin[Django Admin]
    end

    subgraph Dominio
        Accounts[accounts]
        Customers[customers]
        Products[products]
        Pricing[pricing]
        Sales[sales]
        Reports[reports]
        Audit[audit]
        Company[company]
        Inventory[inventory]
    end

    Views --> Templates
    Views --> HTMX
    Templates --> Alpine
    Templates --> Tailwind
    Admin --> Customers
    Admin --> Products
    Admin --> Pricing
    Admin --> Accounts
    Admin --> Audit
    Views --> Sales
    Views --> Reports
    Services --> Accounts
    Services --> Customers
    Services --> Products
    Services --> Pricing
    Services --> Sales
    Services --> Audit
    Services --> Company
    Services --> Inventory
    Views --> Company
    Views --> Inventory
```

### Capas

| Capa | Responsabilidad | Qué NO hace |
|------|-----------------|-------------|
| **Presentación** (Views, Forms, Templates, HTMX, Django Admin) | Parse request, validar forms, llamar **un** servicio, renderizar template/HTML fragment | Multi-step ORM writes, resolución de precios, transiciones de estado de venta |
| **Aplicación** (Services - `services.py` por app) | Casos de uso, reglas de negocio, coordinar escrituras multi-modelo en transacción, levantar excepciones de dominio | Importar `django.http`, conocer HTMX, renderizar templates |
| **Persistencia** (Models) | Campos, constraints, índices, `Meta`, permissions custom | Orquestación multi-entidad (eso va en services) |

**Regla de oro**: la línea divisoria son las **reglas de negocio**, no "lecturas vs escrituras". Una query que resuelve precio (p.ej. `resolve_price`) es lógica de negocio aunque solo lea, y vive en `pricing/services.py`.

---

## Principios de arquitectura

### Django Views + Templates + HTMX (sin DRF)
El MVP no usa DRF. Toda interacción HTTP devuelve HTML (página completa o fragmento HTMX). La lógica de negocio vive en `services.py`, desacoplada de la capa HTTP. Si en el futuro se necesita API, se agregan serializers/DRF views que llaman a los **mismos** servicios.

### Capa de Servicios
Toda regla de negocio de `docs/PRD.md` (secciones 7-8, `FR-0xx`/`BR-0xx`) se implementa en `apps/<app>/services.py`. Las views son delgadas: validan forma (Django Forms), llaman **un** servicio, traducen resultado/excepción a template.

### UUIDv7
Todas las entidades de negocio usan UUIDv7 como PK (`core.models.UUIDModel`). El campo `code` (opcional, libre) es independiente y sin validación en MVP. El singleton `CompanyLogo` usa un UUID fijo como configuración global, no como entidad de negocio (ADR 0019).

### PostgreSQL obligatorio
**PostgreSQL en todos los entornos** (desarrollo local, CI, tests, producción). SQLite no soporta `SELECT ... FOR UPDATE` ni UUIDv7 de forma equivalente; usarlo invalidaría la garantía de concurrencia de `ReceiptSequence` y el advisory lock del cupo de PriceLists.

### Django Admin vs Templates custom
- **Django Admin**: consola exclusiva del Superusuario técnico (ADR 0014) para Usuarios, Clientes, Productos, Listas de precios y el AuditLog read-only. El `CatalogPermissionAdminMixin`, que mapeaba los hooks de Admin al catálogo de permisos, fue retirado bajo este Admin (un superusuario hace bypass del catálogo; ADR 0014); los hooks vuelven a los permisos de modelo por defecto de Django.
- **Templates custom + HTMX**: Flujo de ventas (registro, modificación, anulación), workspace del vendedor, cartera de clientes, catálogo de productos, dashboard administrador, **Gestión de clientes** (CRUD administrativo de Clientes dentro del shell, ADR 0007), **Gestión de productos** (ADR 0008), **Gestión de listas de precios** (ADR 0009), **Gestión de usuarios** (CRUD administrativo de Usuarios dentro del shell, cuarto módulo migrado, con su pantalla de permisos) y **Auditoría** (consulta read-only dentro del shell, quinto y último módulo migrado, ADR 0012). `ClientAdmin`, `ProductAdmin`, `PriceListAdmin`, `UserAdmin` y `AuditLogAdmin` siguen registrados como consola técnica exclusiva del Superusuario técnico (ADR 0014).

### Permisos (modelo efectivo)
```mermaid
flowchart LR
    Catalog["Catálogo de Permisos"] --> Groups["Grupos / Roles<br/>Administrador<br/>Usuario general"]
    Groups --> Direct["Concesiones Directas<br/>user.user_permissions"]
    Direct --> Revokes["Revocaciones Explícitas<br/>UserPermissionOverride"]
    Revokes --> Effective["Permisos Efectivos<br/>(Grupo + Directos) - Revocados"]
    Effective --> Authz["Autorización<br/>has_permission()"]
```
- Esconder un enlace en la UI **no** constituye autorización; el chequeo real está en `has_permission()` (servicios y decorador `require_catalog_permission`).
- `users.permissions` protege la pantalla de gestión de permisos; un administrador no-superuser **no puede** revocarse su propio `users.permissions`.

### Auditoría
- Emisión explícita desde servicios (`log_action`), parte de la transacción de negocio.
- Una fila por campo modificado + acciones semánticas.
- Inmutable: manager/queryset/modelo bloquean UPDATE/DELETE/bulk_create.
- Consulta en una pantalla custom read-only dentro del shell (ADR 0012), con `AuditLogAdmin` como consola técnica exclusiva del Superusuario técnico (ADR 0014).

---

## Estructura del proyecto

```text
SnackSales/
├── apps/
│   ├── accounts/           # Autenticación, usuarios, permisos, navegación post-login
│   ├── audit/              # AuditLog inmutable, acciones semánticas
│   ├── company/            # Identidad de la empresa, logo, retención y vistas públicas
│   ├── customers/          # Clientes, cartera, asignación de PriceList
│   ├── inventory/          # StockLevel, StockMovement, conciliación, devoluciones y conteos
│   ├── pricing/            # PriceList, PriceListItem, resolución de precio, lifecycle
│   ├── products/           # Catálogo de productos
│   ├── reports/            # Dashboard métricas (agregación cross-domain)
│   └── sales/              # Sale, SaleItem, Receipt, ReceiptSequence, flujos vendedor/admin
├── config/
│   ├── settings/
│   │   ├── base.py         # Config compartida (django-environ)
│   │   ├── dev.py          # Desarrollo
│   │   ├── prod.py         # Producción: validaciones estrictas y modo local de prueba
│   │   ├── build.py        # collectstatic exclusivo del build de la imagen
│   │   └── test.py         # Tests (PostgreSQL real)
│   ├── urls.py             # URLconf raíz
│   ├── wsgi.py
│   └── asgi.py
├── core/                   # Modelos base compartidos (UUIDModel, UUIDv7)
│   ├── models.py           # UUIDModel abstracto con PK UUIDv7
│   └── exceptions.py       # Excepciones base del dominio
├── templates/              # Templates globales + por app + components/
│   ├── accounts/           # login, workspace, user_permissions, password reset
│   ├── company/            # identidad de la empresa y editor del logo
│   ├── sales/              # Flujo vendedor + vistas admin de ventas
│   ├── customers/          # client_list.html
│   ├── products/           # product_list.html
│   ├── reports/            # dashboard.html
│   └── components/         # Fragmentos reutilizables (sale_status_badge.html)
├── static/                 # Cropper y Chart.js vendorizados; CSS Tailwind compilado en static/css/
├── media/                  # Subidas (fotos de productos, logo de la empresa)
├── ops/backup/             # Copias de seguridad cifradas, restauración y verificación (proveedor-agnóstico)
├── scripts/                # build-tailwind.ps1 / build-tailwind.sh (CLI standalone)
├── docs/
│   ├── PRD.md              # Requisitos de negocio (fuente de verdad funcional)
│   ├── spec-mvp.md         # Decisiones de implementación, user stories, catálogo permisos (histórico; no se reescribe para identidad de empresa, la tendencia del Dashboard, la anulación de ventas con restitución ni Site icon/páginas de error; admite notas datadas)
│   ├── specs/              # Especificaciones funcionales/técnicas, incluida sale-cancellation.md
│   ├── ui-specs/           # Especificaciones de interfaz, incluidas company-identity.md, dashboard-admin.md y error-pages.md
│   └── adr/                # Architecture Decision Records (ADR 0001-0022)
├── docker/
│   ├── Entrypoint.sh       # Migrate + exec CMD
│   ├── gunicorn.conf.py    # Workers por entorno (default 3), bind y logs
│   └── caddy/Caddyfile     # Proxy inverso HTTP(S) del stack de producción
├── docker-compose.yml      # Stack producción (caddy + api + db, target runtime)
├── docker-compose.dev.yml  # Stack desarrollo (api + db + pgadmin, target development)
├── Dockerfile              # Multi-stage: builder / tailwind / development / runtime (en raíz)
├── pyproject.toml          # uv, deps, ruff, mypy, pytest, coverage
├── uv.lock
├── .python-version         # 3.13
├── .env.example            # Variables de entorno de desarrollo
├── .env.production.local.example  # Plantilla local de producción (dummy)
└── manage.py               # Entry point Django (comandos manage.py)
```

> **Nota de despliegue:** la configuración de producción ya está preparada y es verificable en local (proxy Caddy, fotos de producto servidas por Django, Tailwind compilado, backups cifrados con scripts y chequeos de salud). SnackSales **todavía no está listo para un despliegue real** mientras falten TLS/dominio definitivos, SMTP real, la copia fuera del host en un proveedor concreto y observabilidad externa. Ver «Estado de producción» y `AGENTS.md` §21.

### Responsabilidad por app

| App | Owns | Reglas clave |
|-----|------|--------------|
| `accounts` | `User`, Groups, Catálogo permisos, `UserPermissionOverride`, Hub Dashboard/Workspace (Inicio del Vendedor) | Email login, nombre obligatorio para Vendedores, permisos efectivos, navegación por rol |
| `company` | `CompanyLogo`, `CompanyLogoVersion`, composición `company_identity()`, vistas pública/maestra, página Empresa y editor raster, encabezado de identidad del comprobante y servicios de identidad | Identidad global, nombre por despliegue, singleton de logo, una sola vía de escritura, forma y recodificación en servidor, caché acotada por retención, poda a los 395 días, limpieza manual de huérfanos e inspección estructural de SVG solo en el navegador (ADR 0019). Tickets 01-08 implementados: nombre, singleton, permiso, escritura, vistas pública/maestra, caché, auditoría, página Empresa con Cropper local, SVG inspeccionado y rasterizado en el navegador, forma editable, eliminación, encabezado del comprobante con la identidad vigente, poda, comando de huérfanos y módulo «Empresa» en Auditoría |
| `customers` | `Client` | `PriceList` obligatoria, desactivación suave, servicio reasignación |
| `products` | `Product` | Desactivación suave, foto opcional, sin categorías/variantes |
| `pricing` | `PriceList`, `PriceListItem` | Una default (fallback), unique (price_list, product), cupo 5 activas (advisory lock), precios enteros COP |
| `inventory` | `StockLevel`, `StockMovement`, movimientos manuales, devoluciones, conteos, integridad y restitución al anular (ADR 0016 / ADR 0021; restitución implementada) | Saldo = suma del libro, generaciones de control, conciliación compartida por modificación y anulación, `sale_cancellation`, tope `max(0, min(R, P))` y unicidad parcial `(sale, product)` |
| `sales` | `Sale`, `SaleItem`, `Receipt`, `ReceiptSequence`, vistas admin de ventas, resumen personal del día (`vendor_day_summary`) | Lifecycle venta, unit_price congelado, receipt atómico, cliente re-validado en confirmación, restitución del pendiente al anular y comprobante con banda ANULADA (ADR 0021; implementado) |
| `reports` | Métricas del dashboard del Administrador | Solo lectura cross-domain (sales + customers + products + inventory), incluida la tendencia interactiva (Chart.js vendorizado, ADR 0020; tickets 01-05 implementados y aceptados en navegador); cifras de ventas vigentes = `active` + `modified`, anuladas excluidas (ADR 0021; especificado, pendiente); el resumen personal del Vendedor vive en `sales` |
| `audit` | `AuditLog` | Trail inmutable, campo a campo + acciones semánticas |

---

## Primeros pasos

### Requisitos
- **Python 3.13+** (ver `.python-version`)
- **uv** (gestor de dependencias, ver `pyproject.toml`)
- **PostgreSQL 16+** (requerido en todos los entornos)
- **Docker** (opcional, para stack completo local)

> No se requiere Node.js/npm: Tailwind se compila con el binario **standalone** (versión pineada en `scripts/build-tailwind.ps1` / `.sh` y en la etapa `tailwind` del Dockerfile). El CSS generado vive en `static/css/tailwind.css`; en desarrollo hay que regenerarlo tras cambiar clases (ver «Archivos estáticos / Frontend»).

### Instalación

```bash
# Clonar y entrar
git clone <repo-url>
cd SnackSales

# Instalar dependencias (incluye dev groups: ruff, mypy, pytest, etc.)
uv sync --all-groups
```

### Entorno

Copiar `.env.example` a `.env` y ajustar:

```bash
cp .env.example .env
# Editar .env con tus valores (SECRET_KEY, credenciales BD, email, etc.)
```

Variables clave (ver `.env.example` para lista completa):

| Variable | Descripción | Requerida | Default |
|----------|-------------|-----------|---------|
| `SECRET_KEY` | Clave Django; producción exige un valor generado de al menos 50 caracteres | Sí | — |
| `DEBUG` | Modo debug | Solo dev | `False`; `prod.py` siempre lo fuerza a `False` |
| `ALLOWED_HOSTS` | Hosts permitidos; producción rechaza `*` y hosts solo locales | Sí en prod | `localhost,127.0.0.1` en dev |
| `DJANGO_SETTINGS_MODULE` | Módulo de settings | En contenedores | `config.settings.dev` en `manage.py`; Compose lo fija explícitamente |
| `DEPLOYMENT_ENV` | `production` o `local-production-test` | Sí con `prod.py` | — |
| `COMPANY_NAME` | Identidad comercial visible; no el nombre técnico del repositorio | Sí en prod | `Snacksales` solo en dev |
| `HTTPS_ENABLED` | Publicación mediante HTTPS | Sí en prod | `False` |
| `TRUST_X_FORWARDED_PROTO` | Proxy confiable que envía `X-Forwarded-Proto` | No | `False` |
| `SECURE_HSTS_SECONDS` | HSTS; producción exige > 0 | Sí en prod | `0` |
| `CSRF_TRUSTED_ORIGINS` | Orígenes `https://` adicionales | Si aplica | — |
| `DATABASE_URL` | URL completa de PostgreSQL; sustituye a `POSTGRES_*` | Alternativa | — |
| `POSTGRES_HOST` | Host PostgreSQL | Sí en prod | `localhost` en dev; el Compose de producción fija `db` |
| `POSTGRES_PORT` | Puerto PostgreSQL | No | `5432` |
| `POSTGRES_DB` | Nombre de la base | Sí en prod | `snacksales` en dev |
| `POSTGRES_USER` | Usuario de la base | Sí en prod | `snacksales` en dev |
| `POSTGRES_PASSWORD` | Password de la base; no se exige si hay `DATABASE_URL` | Sí sin URL | — |
| `POSTGRES_DB_TEST` | Base para tests | No | `snacksales_test` |
| `CONN_MAX_AGE` | Persistencia de conexiones | No | `60` |
| `GUNICORN_WORKERS` | Workers de Gunicorn en el runtime; se deja en 3 hasta medir | No | `3` |
| `ENV_FILE` | Archivo de entorno que Compose inyecta en la API | No | `.env` |
| `CADDY_SITE_ADDRESS` | Dirección del sitio para Caddy; un hostname habilita HTTPS automático, `http://...` mantiene HTTP | No | `http://localhost` |
| `CADDY_HTTP_PORT` / `CADDY_HTTPS_PORT` | Puertos publicados del proxy (los internos son 80/443) | No | `80` / `443` |
| `MAILERS_DEFAULT_BACKEND` | Backend de correo en dev; producción fuerza SMTP | Solo dev | `console.EmailBackend` |
| `SMTP_HOST` | Host SMTP | Sí en prod; dummy en local | — |
| `SMTP_PORT` | Puerto SMTP | No | `587`; `1025` en local |
| `SMTP_USERNAME` | Usuario SMTP | No | — |
| `SMTP_PASSWORD` | Password SMTP | No | — |
| `SMTP_USE_TLS` | Usar TLS | No | `True`; `False` en local |
| `DEFAULT_FROM_EMAIL` | Remitente de correo | Sí en prod | — |
| `SESSION_COOKIE_AGE_SECONDS` | Duración de sesión (segundos) | No | `1209600` (14 días) |
| `PGADMIN_DEFAULT_EMAIL` | pgAdmin email (solo dev) | No | `admin@snacksales.local` |
| `PGADMIN_DEFAULT_PASSWORD` | pgAdmin password (solo dev) | No | `admin123` |

`EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` y `EMAIL_USE_TLS` son la vía legacy de Django. Este proyecto define `MAILERS`, así que el correo real se configura en `MAILERS["default"]`; no se usan dos fuentes de verdad.

> **Nunca** commitear valores secretos reales. `.env` está en `.gitignore`.

### Base de datos (con Docker)

Desarrollo:

```bash
docker compose -f docker-compose.dev.yml up -d db pgadmin
```

Producción local de verificación (sin proveedor real):

```powershell
Copy-Item .env.production.local.example .env.production.local
$env:ENV_FILE = ".env.production.local"
docker compose --env-file .env.production.local up --build
```

```bash
cp .env.production.local.example .env.production.local
ENV_FILE=.env.production.local docker compose --env-file .env.production.local up --build
```

`ENV_FILE` selecciona el archivo completo de la API; `--env-file` permite que Compose interpole las tres variables `POSTGRES_*` que recibe PostgreSQL. El contenedor de base de datos nunca recibe el archivo completo.

Las migraciones se ejecutan en el entrypoint del contenedor de la API. No lances `uv run python manage.py migrate` desde el host contra la base del contenedor.

Para desarrollo local fuera de Docker:

```bash
uv run python manage.py migrate
```

### Ejecución (desarrollo)

```bash
# Opción A: Docker (stack completo desarrollo)
docker compose -f docker-compose.dev.yml up

# Opción B: Local (requiere PostgreSQL en localhost:5432 con credenciales de .env)
uv run python manage.py runserver
```

Acceder a `http://localhost:8000/` → `/` redirige a `/panel/`; sin sesión, `/panel/` redirige al login. Tras el login, el despacho por rol lleva al superusuario a `/admin/` y a los roles de negocio a `/panel/`.

### Archivos estáticos / Frontend

- **Desarrollo y producción**: Tailwind se compila con el CLI **standalone** (v3.4.17, sin Node.js) y el resultado se sirve como un estático más (`{% static 'css/tailwind.css' %}`). Ya no se carga `cdn.tailwindcss.com` en ninguna pantalla.
  - `scripts/build-tailwind.ps1` (Windows) o `scripts/build-tailwind.sh` (Linux/macOS) regeneran `static/css/tailwind.css` escaneando `templates/`, `static/`, `apps/`, `core/` y `config/` (`tailwind.config.js`).
  - En desarrollo, el bind-mount `.:/app` de `docker-compose.dev.yml` tapa el CSS horneado en la imagen: tras cambiar clases hay que ejecutar el script y recargar.
  - En la imagen de producción, la etapa `tailwind` del Dockerfile genera y minifica el CSS antes de `collectstatic`.
- **Producción estática (implementado):** el Dockerfile ejecuta `collectstatic` durante el build con `config.settings.build`; se usa `CompressedManifestStaticFilesStorage` y WhiteNoise sirve los archivos hasheados con gzip. El entrypoint **no** ejecuta `collectstatic` y ya no existe el volumen `prod_static_data`: los estáticos viven en la imagen.
- **Consecuencia:** cambiar un archivo de `static/` (o una clase Tailwind) exige reconstruir la imagen. No se ejecuta `collectstatic` en tiempo de arranque ni se muta un volumen estático.
- **Cropper.js 2.3.1** (identidad de la empresa): se distribuye localmente en `static/vendor/cropperjs/2.3.1/` con su licencia MIT y SHA-256; no se carga desde CDN ni requiere Node. Solo se carga en `/empresa/`.
- **Chart.js 4.6.1** (tendencia del Dashboard, ADR 0020): vendorizado en `static/vendor/chart.js/4.6.1/` con licencia MIT, SHA-256 y nota de procedencia. No se carga desde CDN ni requiere Node. El helper `static/js/charts.js` se carga en el shell y solo descarga Chart.js cuando la pantalla de la tendencia lo pide. **Tickets 01-05 implementados y aceptados en navegador (2026-11-18):** el activo, el helper, el payload generado por el servidor, la gráfica interactiva, la selección con lectura fija, las etiquetas permanentes de máximo/último/seleccionado, el resumen renderizado por el servidor, el tooltip HTML externo acotado a la región, los refinamientos móviles y la degradación completa (región y lectura ocultas hasta tener runtime, `<noscript>` y respaldo si Chart.js falla) están en el repositorio; el `collectstatic` de build los recoge sin cambiar esta arquitectura.
- **Media (fotos de producto):** `prod_media_data` conserva fotos y logo. En producción (con `DEBUG=False`) la ruta `/media/products/<archivo>` la sirve la vista `product_photo` (`apps/products/views.py`), que exige sesión y una unión de permisos del catálogo (`products.view`, `products.update`, `sales.create`, `sales.update_own`, `sales.update_all`), valida que el nombre pertenezca a una fila de `Product` y responde `404` a un anónimo o a quien no tenga permiso. No expone `/media/` genérico ni los archivos del logo, que siguen sirviéndose por `company:logo` / `company:logo_master`. Es una solución mínima: Gunicorn ocupa un worker por descarga; la migración a almacenamiento de objetos o a un proxy con `X-Accel-Redirect` queda documentada como pendiente y no cambia modelos ni templates.

---

## Configuración

Variables de entorno reales usadas (ver `.env.example` y `config/settings/base.py`):

### Django
- `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DJANGO_SETTINGS_MODULE`
- `DEPLOYMENT_ENV=production|local-production-test` (obligatorio con `prod.py`)
- `HTTPS_ENABLED`, `TRUST_X_FORWARDED_PROTO`, `SECURE_HSTS_SECONDS`, `CSRF_TRUSTED_ORIGINS`
- `DEBUG` se ignora en `prod.py`: siempre es `False`. `production` exige HTTPS y HSTS > 0.

### Identidad de la empresa
- `COMPANY_NAME`: identidad comercial visible; `prod.py` la exige explícita. No es el nombre técnico del repositorio y no se hardcodea en la configuración de producción. En desarrollo, `base.py` conserva `Snacksales` como default. Se recorta, colapsa espacios internos y se valida al arrancar (no vacío, una línea, sin caracteres de control, máximo 60 caracteres); cambiarla requiere reiniciar o recrear el contenedor.
- El logo no se configura por entorno: se administra desde `/empresa/` con `company.manage_logo` y se guarda en el volumen de media.

### Base de datos
- `DATABASE_URL` (alternativa completa) o `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- `POSTGRES_PASSWORD` solo es obligatoria cuando no se usa `DATABASE_URL`
- `CONN_MAX_AGE` (default 60)
- `POSTGRES_DB_TEST` (para tests)

### Email (Django 6.1 MAILERS)
- `MAILERS["default"]` es la única autoridad efectiva; `send_mail` y `PasswordResetForm` lo consumen.
- Desarrollo: `MAILERS_DEFAULT_BACKEND=console.EmailBackend`, sin SMTP.
- Producción: `prod.py` fuerza `django.core.mail.backends.smtp.EmailBackend` y toma `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` como `OPTIONS`; `DEFAULT_FROM_EMAIL` es obligatorio. El backend console está prohibido.
- `EMAIL_BACKEND` y `EMAIL_*` son la vía legacy y **no** gobiernan el envío mientras `MAILERS` esté configurado. No se mantienen dos fuentes de verdad.
- La entrega real de correo queda pendiente hasta elegir proveedor y credenciales; el SMTP dummy local solo valida la configuración.

### Sesiones y cookies
- `SESSION_COOKIE_AGE_SECONDS` (default 14 días = 1209600)
- `SESSION_COOKIE_SECURE` y `CSRF_COOKIE_SECURE` se activan con `HTTPS_ENABLED=True`; en HTTP local permanecen desactivadas.

### pgAdmin (opcional, solo dev)
- `PGADMIN_DEFAULT_EMAIL`, `PGADMIN_DEFAULT_PASSWORD`

### Entorno local de producción

`prod.py` tiene dos modos explícitos y no confunde una prueba local con un despliegue real:

- `production`: exige HTTPS, HSTS > 0, hosts no locales, secreto fuerte, SMTP y `COMPANY_NAME`.
- `local-production-test`: permite HTTP local, hosts locales y SMTP dummy; sigue forzando `DEBUG=False`, un secreto de prueba largo y SMTP no-console.

Para verificar el stack de producción en local:

```powershell
Copy-Item .env.production.local.example .env.production.local
$env:ENV_FILE = ".env.production.local"
$env:CADDY_HTTP_PORT = "8080"
$env:CADDY_HTTPS_PORT = "8443"
docker compose --env-file .env.production.local up --build
```

```bash
cp .env.production.local.example .env.production.local
ENV_FILE=.env.production.local CADDY_HTTP_PORT=8080 CADDY_HTTPS_PORT=8443 \
  docker compose --env-file .env.production.local up --build
```

La API recibe el archivo completo; PostgreSQL recibe únicamente `POSTGRES_DB`, `POSTGRES_USER` y `POSTGRES_PASSWORD` mediante variables explícitas de Compose. `.env.production.local` está ignorado por Git.

El stack de producción incluye **Caddy** como único punto público: publica 80/443 (mapeados a 8080/8443 en local para no usar puertos privilegiados) y hace `reverse_proxy` a `api:8000`. El contenedor de la API **no publica** el puerto 8000: solo lo expone en las redes internas `edge`/`backend`, así que Gunicorn no es alcanzable desde el host. Caddy persiste certificados y estado en `prod_caddy_data` y `prod_caddy_config`. Con `CADDY_SITE_ADDRESS=http://localhost` la verificación local es HTTP; con un hostname real, Caddy gestiona el certificado automáticamente. `HTTPS_ENABLED`/`TRUST_X_FORWARDED_PROTO`/`SECURE_HSTS_SECONDS` se ajustan cuando exista el dominio definitivo; no se activa HSTS preload. El email de la cuenta ACME es opcional y no se templatiza: Caddy rechaza un `email` vacío al arrancar; si se quiere recibir avisos de renovación, se añade `email ops@dominio` al bloque global del Caddyfile.

Acceso local: `http://localhost:8080/` (a través de Caddy, no `:8000`).

Chequeos de salud y su contrato:

- `GET /health/`: liveness de la aplicación. No consulta PostgreSQL; responde `200` con `{"status": "ok"}` y `Cache-Control: no-store` mientras el proceso pueda atender. Es el chequeo que usa el `healthcheck` de Docker, de modo que una caída transitoria de la base no reinicia la API en bucle.
- `GET /health/db/`: readiness de PostgreSQL. Ejecuta `SELECT 1`; responde `200` con `{"status": "ok", "database": "ok"}` o `503` con `{"status": "unavailable", "database": "unavailable"}`. No se usa para reiniciar el contenedor.
- Ambas son solo `GET` (otro método responde `405`) y están exentas del redirect de sesión HTMX y del límite de superusuario.
- PostgreSQL tiene su propio `healthcheck` con `pg_isready`; la API espera a que esté sano antes de arrancar.

`CONN_HEALTH_CHECKS = True` está activo en `prod.py` (con `CONN_MAX_AGE = 60` sin cambios): una conexión persistente se valida antes de reutilizarse, así que una base reiniciada no entrega una conexión muerta a la primera petición. El ajuste no cambia el número máximo de conexiones.

Comprobaciones:

- `manage.py check`: sin errores en ambos modos.
- `check --deploy` en `local-production-test`: sin `mail.E001` ni `W009`; las advertencias `W004`, `W008`, `W012` y `W016` son esperadas porque este modo usa HTTP y no se silencian.
- `check --deploy` en `production` con HTTPS: sin errores; `W005` y `W021` pueden aparecer porque `SECURE_HSTS_INCLUDE_SUBDOMAINS` y `SECURE_HSTS_PRELOAD` dependen del inventario de dominio y de una decisión explícita de preload, que siguen fuera de alcance.

### Copias de seguridad (PostgreSQL + media)

`ops/backup/` contiene el procedimiento **proveedor-agnóstico**, ejecutable en local y reutilizable con cualquier destino que acepte archivos (S3, Backblaze, rsync, disco externo):

- `backup.sh` genera un `pg_dump -Fc` (restaurable con `pg_restore`) y un `tar.gz` de la media; ambos se comprimen, se cifran en el cliente (`age` recomendado; `gpg` disponible para pruebas locales) y se acompañan de `SHA256SUMS` y `manifest.json`. Cada ejecución crea un directorio nuevo; una ejecución fallida no publica un directorio válido.
- Retención: **7 copias diarias + 4 semanales** (la copia del domingo también alimenta la semanal). `check.sh` detecta ejecuciones perdidas (`.last_success` más antiguo que `MAX_AGE_HOURS`, 26 por defecto), fallos (`.last_failure` más reciente) y manifiestos/checksums inválidos.
- `restore.sh` verifica checksums, descifra, valida el archivo con `pg_restore --list` y restaura a una base temporal o a un directorio/volumen de media; por defecto **se niega a sobrescribir** (`RESTORE_ALLOW_OVERWRITE`, `RESTORE_ALLOW_MEDIA_OVERWRITE`). `verify.sh` compara conteos (usuarios, ventas, líneas, secuencia de comprobantes, movimientos y niveles de stock, productos con foto) y comprueba que cada archivo referenciado exista.
- Coherencia entre base y media: `QUIESCE=1` detiene la API durante la ventana de copia (la base queda quieta) y la reinicia al terminar; sin `QUIESCE` las dos copias pueden separarse por segundos y la restauración debe revisarse con `verify.sh`.
- **Seguridad:** la clave privada de descifrado nunca se guarda en el VPS; el host que ejecuta `backup.sh` solo necesita la clave pública. El directorio `BACKUP_DIR` vive fuera del stack (por defecto `/var/backups/snacksales`), así que la aplicación no puede borrar las copias. Los scripts no incluyen credenciales ni claves; se configuran en un archivo de entorno no versionado.
- **Pendiente de proveedor:** crear el bucket/destino real, verificar si soporta Object Lock/versionado antes de confiar en la retención, programar el cron/servicio y custodiar la clave privada. Nada de eso se aprovisiona desde el repositorio.

Instrucciones completas (variables, cifrado, restauración y prueba local): `ops/backup/README.md`.

### Rotación de logs

Los servicios `api`, `db` y `caddy` de `docker-compose.yml` usan el driver `json-file` con `max-size: 10m` y `max-file: 5` (50 MB máx. por servicio). No se añade logging externo. Ajustar esos valores si el volumen o la retención lo exigen; no desactivar la rotación.

### Estado real de producción

La configuración ya está preparada y es verificable, pero **SnackSales no está completamente listo para producción**. Siguen pendientes:

- Dominio/DNS/TLS reales, `CADDY_SITE_ADDRESS` definitivo y la decisión de `HTTPS_ENABLED` / `TRUST_X_FORWARDED_PROTO` / HSTS.
- Servicio de media: la vista autenticada `product_photo` cubre las fotos de producto en esta etapa; la migración a almacenamiento de objetos (o a un proxy con `X-Accel-Redirect`) para no ocupar un worker de Gunicorn sigue pendiente.
- Páginas 502/503/504/413 del futuro proxy y su límite de carga.
- Proveedor SMTP y prueba de entrega real.
- Copias de seguridad: scripts listos y probados en local; falta el destino real, la programación y la custodia de la clave privada.
- Observabilidad externa, gestión de secretos, escalado y HSTS preload.
- Rotación de logs y Tailwind compilado: **resueltos** (ver arriba).

No se presenta esta configuración como un despliegue productivo terminado mientras esos puntos sigan abiertos.

---

### Comandos Testing

```bash
# Suite completa
uv run pytest

# Una app concreta
uv run pytest apps/sales/tests/

# Un archivo
uv run pytest apps/sales/tests/test_services.py

# Detener en primer fallo
uv run pytest -x

# Con cobertura
uv run pytest --cov=apps --cov=core --cov=config
```

### Qué se prueba (seams mínimos no negociables, ver `spec-mvp.md`)

1. **Price resolution**: Client's list → default list → unavailable.
2. **Sale creation**: atomic `Sale` + `SaleItem`s + `Receipt` + `ReceiptSequence` increment.
3. **Sale modification**: solo productos activos añadibles; inactivos en histórico permanecen; transiciones de estado correctas.
4. **Permission enforcement**: Vendor no accede a vistas admin, no modifica venta de otro vendor.
5. **AuditLog generation**: registros correctos para cada operación auditable (US 69).
6. **Receipt number concurrency**: ventas concurrentes → números únicos y secuenciales (ejercita `SELECT ... FOR UPDATE`).
7. **PriceList lifecycle**: default intocable, cliente asignado bloquea, deactivate/reactivate idempotente, cupo 5 activas con race condition real (ejercita `pg_advisory_xact_lock`).
8. **Company identity** (autoridad `docs/ui-specs/company-identity.md` + ADR 0019): nombre por entorno, singleton/versionado del logo, fallos de almacenamiento y rollback con singleton intacto, retención/poda, caché acotada, permisos, auditoría, SVG estructural, Cropper local y superficies de la identidad.
9. **Tendencia del dashboard** (autoridad `docs/ui-specs/dashboard-admin.md` + ADR 0020): conteo diario y paridad con el importe, payload/tabla, enlaces por día generados por Django, único runtime vendorizado y ausente en pantallas del Vendedor, accesibilidad del canvas y de la tabla, estados sin gráfica, presupuesto de consultas y checklist de navegador ejecutada el 2026-11-18 con evidencia (hover, toque, selección, lectura, enlace, primera/media/última barra, 360/390/412 px, carga directa, sidebar, cambio de período, Atrás/Adelante, teclado, JavaScript desactivado y Chart.js bloqueado).
10. **Anulación con restitución** (autoridad `docs/specs/sale-cancellation.md` + ADR 0021; tickets 01-04 implementados): restitución del pendiente vigente, generaciones cerradas sin movimiento, control inactivo sin deuda, idempotencia/concurrencia, unicidad parcial `(sale, product)`, tope `max(0, min(R, P))` en modificación, pantalla nativa con `400`/`409` y comprobante con banda ANULADA y fecha/autor/motivo/nota; quedan los tickets 05-06 (KPI y aceptación).
11. **Site icon y páginas de error** (autoridad `docs/ui-specs/error-pages.md` + `docs/ui-specs/company-identity.md` + ADR 0022): tres variantes del favicon, nombres reales, seis archivos, backfill idempotente con nombres SHA-256 y error de integridad, ETag de representación, caché restante, versión próxima a vencer/vencida, fallback de las tres variantes, monograma, 400/403/404/500 y CSRF sin consultas, 500 con base caída y fallback inline sin resolver, registro de la excepción original, ausencia de shell y de datos técnicos, raíz `/` por rol, `LOGIN_URL`, middleware de sesión HTMX con sus exenciones y su aviso (implementado y probado en el ticket 09), y capa global mínima (implementada y probada en el ticket 10: navegación de página, aviso único 5xx/red, recarga de CSRF, aviso dentro del diálogo, recarga segura y ausencia de override de `responseHandling`). La media de producto, el proxy y los hallazgos del Grupo 3 no se prueban aquí.

### Factories
- Una `factories.py` por app en `apps/<app>/tests/factories.py` (modelos de **esa** app).
- `ClientFactory` en `customers`, `ProductFactory` en `products`, `SaleFactory` en `sales` importa de las otras.
- **No** fixture `client` (colisiona con `pytest-django` test client); usar `ClientFactory()` directo en tests.

---

## Comprobaciones de calidad

```bash
# Lint + format check
uv run ruff check .
uv run ruff format --check .

# Type checking (strict)
uv run mypy .

# Migraciones: detectar cambios de modelo sin migración
uv run python manage.py makemigrations --check --dry-run

# Tests con cobertura (fail_under = 75% global; pricing/sales requieren cobertura efectiva completa)
uv run pytest --cov=apps --cov=core --cov=config
```

> Todos los checks deben pasar antes de commitear. Un commit = un cambio lógico.

---

## Flujo de negocio: Registro de Venta

```mermaid
sequenceDiagram
    participant V as Vendedor
    participant UI as Navegador Móvil
    participant S as Sales Services
    participant DB as PostgreSQL

    V->>UI: Abre /registrar/
    UI->>V: Busca cliente (HTMX)
    V->>UI: Selecciona cliente
    UI->>V: Lista productos con precio resuelto (client list → default)
    V->>UI: Agrega productos + cantidades (cart HTMX)
    UI->>V: Running total
    V->>UI: Confirma venta
    UI->>S: register_sale(actor=vendor, client, items[])
    S->>DB: BEGIN TRANSACTION
    S->>DB: SELECT FOR UPDATE ReceiptSequence (year)
    S->>DB: INSERT Sale (active)
    S->>DB: INSERT SaleItems (unit_price congelado)
    S->>DB: INSERT Receipt (number YYYY-NNNNN, html_content)
    S->>DB: UPDATE ReceiptSequence last_number
    S->>DB: INSERT AuditLog (SALE_REGISTERED + field-level)
    S->>DB: COMMIT
    S-->>UI: Sale + Receipt creados
    UI->>V: Muestra receipt (created.html)
```

**Puntos clave**:
- Precio resuelto **en servicio** (`pricing.services.resolve_price`), no en template.
- `unit_price` congelado en `SaleItem` (BR-005).
- Cliente re-validado `is_active=True` **en confirmación** (no solo en selección).
- Todo atómico: venta sin recibo no puede existir.

---

## Modelo de Permisos

El sistema de autorización se basa en **Django Groups + Permissions nativas + catálogo declarativo + overrides explícitos**.

### Componentes

1. **Catálogo de Permisos** (32 codenames; `company.manage_logo` implementado en el ticket 02, `apps/accounts/permission_catalog.py:PERMISSION_CATALOG`):
   ```
   sales.create, sales.view_own, sales.update_own, sales.cancel_own
   sales.view_all, sales.update_all, sales.cancel_all, sales.export
   customers.view, customers.create, customers.update, customers.deactivate
   products.view, products.create, products.update, products.deactivate
   price_lists.view, price_lists.create, price_lists.update,
   price_lists.manage_items, price_lists.deactivate, price_lists.set_default
   users.view, users.create, users.update, users.deactivate, users.permissions
   audit.view
   inventory.view, inventory.adjust, inventory.configure
   company.manage_logo
   ```

2. **Grupos (Roles)**:
   - `Administrador`: 28 permisos, incluido `company.manage_logo` — todo el catálogo salvo `sales.create` y los tres `sales.*_own`.
   - `Usuario general`: `sales.create`, `sales.view_own`, `sales.update_own`, `sales.cancel_own`, `customers.view`, `products.view` (deliberadamente sin `sales.export`).

3. **Direct Grants**: `user.user_permissions.add(permission)` — concesión individual.

4. **Explicit Revokes**: `UserPermissionOverride` (FK user + permission) — revoca aunque un grupo conceda; **revoke always wins**.

5. **Effective Permissions**:
   ```
   effective = (group_permissions ∪ direct_grants) − revokes
   ```
   - Superuser bypass: todos los permisos del catálogo.
   - Usuario inactivo: ningún permiso efectivo.

6. **Autorización**:
   - Servicios: `has_permission(user, codename)` → `bool`.
   - Vistas custom: decorador `@require_catalog_permission("codename")` (403 si no).
   - Django Admin: consola exclusiva del Superusuario técnico; el `CatalogPermissionAdminMixin`, que mapeaba `has_view/add/change/delete_permission` a codenames del catálogo, fue retirado (un superusuario hace bypass del catálogo; ADR 0014).

7. **Gestión de permisos** (pantalla `accounts:user_permissions`):
   - Renderiza exactamente los seis permisos base de Usuario general como toggles de revocar/restaurar; nunca `*_all`, `sales.export` ni codenames de administración.
   - Sin acción de otorgar (`grant`) ni Guardar global: restaurar es el inverso exacto de revocar.
   - Respuesta HTMX: fragmento de la fila (`outerHTML`); sin HTMX: PRG de respaldo.
   - Audita cada cambio real como `PERMISSION_CHANGED` (before/after state string).
   - Protección: actor debe tener `users.permissions`; non-superuser no puede revocarse su propio `users.permissions`.

---

## Documentación

| Documento | Qué contiene | Fuente de verdad para... |
|-----------|--------------|--------------------------|
| `AGENTS.md` | Guías de ingeniería, capas, convenciones, reglas de contribución | Cómo modificar código, arquitectura, principios |
| `CONTEXT.md` | Glosario ubicuo (términos en inglés para código) | Nombrado de modelos, variables, enums, commits |
| `docs/PRD.md` | Requisitos funcionales (FR), reglas de negocio (BR), NFR, criterios de aceptación | Qué debe hacer el sistema (negocio) |
| `docs/spec-mvp.md` | Decisiones de implementación, user stories, catálogo permisos, data model, Out of Scope (histórico; no se reescribe para identidad de empresa, la tendencia del Dashboard, la anulación de ventas con restitución ni Site icon/páginas de error; admite notas datadas) | Cómo se implementa el MVP (técnico), salvo la autoridad específica de `docs/ui-specs/company-identity.md` + ADR 0019, `docs/ui-specs/dashboard-admin.md` + ADR 0020, `docs/specs/sale-cancellation.md` + ADR 0021 y `docs/ui-specs/error-pages.md` + ADR 0022 |
| `docs/adr/` | ADR 0001–0022 (User model, Audit, ReceiptSequence, Frontend stack, Sale lifecycle, migraciones de módulos administrativos, export, auditoría, perfil, Admin exclusivo del superusuario, precios/recuperación, inventario, carrito local, identidad de la empresa, tendencia del dashboard con Chart.js, anulación con restitución de inventario, y páginas de error/Site icon/HTMX) | Decisiones arquitectónicas vinculantes |
| `docs/specs/` | Especificaciones funcionales/técnicas; `sale-cancellation.md` contiene la anulación con restitución y la matriz AC-01..AC-35 | Comportamiento funcional y técnico de la anulación (junto con ADR 0021) |
| `docs/ui-specs/` | Especificaciones de interfaz: dashboard del Administrador, inventario y disponibilidad del Vendedor, Inicio del Vendedor, identidad de la empresa, páginas de error/sesión/HTMX, perfil y restablecimiento | Comportamiento visual e interacción de esas pantallas; `company-identity.md`, `dashboard-admin.md` y `error-pages.md` también son la autoridad técnica de sus capacidades (ADR 0019, ADR 0020 y ADR 0022) |

> **Jerarquía de conflicto**: ADR > `AGENTS.md`. Sobre reglas de negocio, `PRD.md` prevalece sobre `AGENTS.md`; sobre decisiones de implementación ya tomadas, `spec-mvp.md` prevalece sobre `AGENTS.md`. `AGENTS.md` no prevalece sobre un ADR. **Excepción aprobada (2026-11-15):** para identidad de empresa, la autoridad es `docs/ui-specs/company-identity.md` + ADR 0019; `spec-mvp.md` se conserva como historial y no se reescribe para esa capacidad. **Excepción aprobada (2026-11-18):** para la tendencia del Dashboard, la autoridad es `docs/ui-specs/dashboard-admin.md` + ADR 0020; `spec-mvp.md` se conserva como historial, no se reescribe y las decisiones posteriores se añaden como notas datadas. **Excepción aprobada (2026-11-19):** para la anulación de ventas con restitución de inventario, la autoridad es `docs/specs/sale-cancellation.md` + ADR 0021; `spec-mvp.md` se conserva como historial y no se reescribe para esa capacidad. **Excepción aprobada (2026-11-23):** para el Site icon y las páginas de error/sesión HTMX, la autoridad es `docs/ui-specs/error-pages.md` + `docs/ui-specs/company-identity.md` + ADR 0022; `spec-mvp.md` se conserva como historial y solo recibe notas datadas.

---

## Estado actual

✅ **MVP funcional implementado** — las funcionalidades planificadas y aprobadas antes de esta revisión están implementadas y probadas. La especificación de Inicio del Vendedor (`docs/ui-specs/vendor-home.md`) fue aprobada, implementada y aceptada el 2026-11-06 (tickets 01-04 en `.scratch/vendor-home/issues/`).

**Identidad de la empresa:** especificación aprobada el 2026-11-15 (`docs/ui-specs/company-identity.md` + ADR 0019). Tickets 01-08 implementados: nombre comercial configurable, identidad en la barra lateral/drawer, login, cuatro pantallas de restablecimiento, correo, títulos del shell y comprobante; singleton `CompanyLogo` y sus versiones, permiso `company.manage_logo` (catálogo 32/28), servicio de escritura con fallos controlados, vistas pública versionada y maestra protegida, caché acotada por retención, auditoría `COMPANY_LOGO_UPDATED`, página Empresa (`/empresa/`) con nombre como dato estático de solo lectura (UIX-095), columna única ampliada (UIX-096), jerarquía tipográfica del nombre, selector de forma bloqueado sin imagen y «Guardar cambios»/«Cancelar» sincronizados con los cambios pendientes (UIX-097/098), estados sin logo/con logo y editor raster Cropper local, selector de las tres formas con previsualizaciones, cambio solo de forma desde el maestro con conflicto de `expected_version`, reemplazo de imagen de último guardado válido, eliminación con el diálogo compartido que conserva versiones y archivos, encabezado de identidad del comprobante (logo 64 px en pantalla y 24 mm impreso, número y fecha una sola vez, fila «Cliente:» y nombre solo sin logo) en las cuatro superficies, poda a los 395 días programada en `on_commit` tras guardado o eliminación, comando manual `cleanup_company_logo_orphans` con `--dry-run` y validaciones de seguridad, inspección estructural de SVG en el navegador con serialización del DOM validado, rasterización a 1024 × 1024, aviso honesto de imágenes rasterizadas embebidas y errores en español sin envío, y módulo «Empresa» en Auditoría con «Identidad de la empresa», enlace filtrado por `company.manage_logo`, cambios de logo sin tokens ni rutas y formas legibles.

**Site icon y páginas de error:** especificación aprobada el 2026-11-23 (`docs/ui-specs/error-pages.md` + `docs/ui-specs/company-identity.md` + ADR 0022), **implementación en curso: ticket 01 implementado el 2026-11-24** (raíz `/` como redirección no permanente a `accounts:dashboard`, resoluble para la frontera del Superusuario técnico, y `LOGIN_URL = "accounts:login"` para los trece decoradores que usaban la ruta por defecto), **ticket 02 implementado el 2026-11-24** (campos y nombres de las tres variantes, generación de PNG 32, ICO 16/32/48 y Apple Touch 180 en el flujo de escritura del logo, seis archivos por versión con nombres reales, poda y verificación de referencias de los seis nombres, ruta pública versionada `company:site_icon` con ETag SHA-256 completo y caché acotada por retención, y enlaces en el shell, el login y las cuatro pantallas de restablecimiento) **y ticket 03 implementado el 2026-11-24** (monograma desde `COMPANY_NAME` sin consultar la base, ruta pública estable `company:site_icon_current` con la variante vigente, `/favicon.ico` sin redirección, fallbacks estáticos 32/ICO/180 independientes del almacenamiento del logo, ETag de representación `logo`/`monogram`/`fallback`, `no-cache` para logo y monograma, `no-store` para el fallback por error y enlaces estables en el shell, el login y el restablecimiento cuando no hay Site icon versionado) **y ticket 04 implementado el 2026-11-24** (comando `backfill_company_logo_site_icons` con `--dry-run`: reutiliza el maestro y la forma de la versión vigente, escribe las tres variantes con nombres deterministas SHA-256 bajo el token actual, actualiza singleton y versión en una transacción sin subir versión, cambiar fechas ni escribir auditoría, reutiliza archivos coincidentes, rechaza bytes distintos o nombres alternativos como error de integridad, limpia solo lo escrito por la ejecución fallida y permite reintentar con los mismos nombres) **y ticket 05 implementado el 2026-11-24** (vista previa del icono de pestaña a 16 y 32 px dentro de la tarjeta «Vistas previas», con el mismo recorte de 128 px que las tarjetas de forma, la URL versionada del Site icon o el monograma de la ruta estable sin logo/heredado, restauración al cancelar, rechazar un archivo o reiniciar, clases de forma en vivo y sin formulario, guardado ni permiso nuevos) **y ticket 06 implementado el 2026-11-25** (identidad estática sin ORM para las páginas de error, handlers 400/403/404 con contexto plano y sin `request`, documento único en español con un `h1`, el código como etiqueta secundaria, una sola acción «Ir al inicio» a `/`, `lang="es"`, `noindex`, CSS inline, contraste AA, foco visible, objetivos de 44 px, sin animaciones ni dependencias del shell, enlace a la ruta estable del Site icon y a `/favicon.ico`, cero consultas y render con la base caída, 404 neutral, 403 directos sin normalizar y `DEBUG=True` conservando las páginas técnicas) **y ticket 07 implementado el 2026-11-25** (copy aprobado del 500, `handler500` cableado, `server_error` con las dos formas de invocación de Django, mismo documento sin `request` ni consultas, fallback inline `SERVER_ERROR_FALLBACK_HTML` sin cargador de plantillas, resolver ni ORM cuando fallan la plantilla, el URLconf o la identidad estática, salida literal «Ir al inicio» sin enlaces del Site icon, registro de la excepción original en `django.request` y de la falla interna aun con el fallback, y `DEBUG=True` conservando la página técnica 500) **y ticket 08 implementado el 2026-11-25** (vista de CSRF cableada con `CSRF_FAILURE_VIEW`, copy de sesión/formulario vencido sobre el mismo documento estático, `reason` descartado, cero consultas y base caída, 403 real, marca `X-CSRF-Failed: 1` solo en HTMX y pruebas del POST real sin token) **y ticket 09 implementado el 2026-11-25** (middleware `HtmxLoginRedirectMiddleware` después de autenticación y mensajes: `200`, `HX-Redirect` al login y `no-store` para una petición HTMX anónima a una vista no exenta, sin ejecutar la vista ni dejar efecto en un POST; `302` nativo intacto; exenciones públicas compartidas con la frontera del Superusuario más `admin`, estáticos y media en `DEBUG`; `company:logo_master`, `company:identity`, `accounts:my_profile`, `accounts:dashboard` y `sales:create` protegidas; aviso ámbar «Tu sesión expiró. Inicia sesión de nuevo.» solo si la sesión conserva `_auth_user_id`; pruebas de GET/POST, exenciones, rutas protegidas, media, cortocircuito y aviso; checklist de navegador con navegación completa a `/login/` sin `?next` ni `#main-content` vacío). **Ticket 10 implementado el 2026-11-25** (capa global mínima de errores HTMX: navegación de página a `xhr.responseURL`, 4xx de fragmento sin intervención, aviso único para 5xx/red con «Recargar»/«Cerrar», recarga de CSRF, aviso dentro del panel del diálogo cuando está abierto y sin override de `responseHandling`). Incluye el Site icon derivado (32 PNG, ICO 16/32/48, Apple Touch 180), monograma y fallback estático, backfill idempotente con nombres SHA-256, ETag de representación, caché acotada por retención, páginas propias 400/403/404/500 y CSRF sin shell ni consultas a la base, la raíz `/` como redirección al hub (sin un segundo despacho por rol), el middleware de sesión expirada en HTMX y la capa global mínima de errores. La media de producto (resuelta después, 2026-12-11, con la vista `product_photo`), las páginas 502/503/504/413, la normalización de los 403 directos y los hallazgos del Grupo 3 quedaron fuera de esa iniciativa y documentados como trabajo independiente.

**Tendencia interactiva del Dashboard:** aprobada el 2026-11-18 (`docs/ui-specs/dashboard-admin.md` + ADR 0020). **Tickets 01-05 implementados y aceptados en navegador (2026-11-18).** Chart.js 4.6.1 vendorizado con licencia, SHA-256 y procedencia; helper `static/js/charts.js` síncrono en el shell con carga memoizada y limpieza en `htmx:beforeCleanupElement`; conteo diario con la misma población que el importe; payload generado por el servidor con fechas, importes, cantidades, índice del máximo y marcas del eje ya formateados; gráfica de barras interactiva con tooltip HTML externo acotado a la región y canvas accesible; selección fija de un día con lectura `aria-live` (fecha, importe y cantidad) y enlace al listado administrativo filtrado por ese día, copiado del enlace de la fila correspondiente; etiquetas permanentes de máximo, último y seleccionado con prioridad de colisión y solo la seleccionada por debajo de 480 px; línea de resumen renderizada por el servidor con el máximo y el último valor y sus fechas; objetivo táctil de 44 px ya existente y etiquetas del eje X auto-omitidas, ambos fijados por pruebas; animación reducida que respeta `prefers-reduced-motion`; tabla accesible con encabezados, valores y un enlace «Ver ventas del día» por fila, independiente de la gráfica; región de la gráfica y lectura ocultas hasta que exista runtime, `<noscript>` que explica el estado sin JavaScript y remite a la tabla, respaldo visible si Chart.js o el helper fallan o si la carga supera los 10 segundos, rankings sin cambios; sin comparación entre períodos ni métricas de utilidad o gasto. La checklist manual de navegador se ejecutó el 2026-11-18 en Chrome sobre el servidor de desarrollo, con evidencia en `.scratch/dashboard-trend-chartjs/evidence/`: hover, toque, selección, lectura, enlace del día, primera/media/última barra, 31 días a 360/390/412 px sin scroll horizontal, carga directa, sidebar, cambio de período, Atrás/Adelante, recorrido de teclado por la tabla, JavaScript desactivado, Chart.js bloqueado y una petición detenida que termina en el respaldo.

**Anulación con restitución de inventario:** especificación aprobada el 2026-11-19 (`docs/specs/sale-cancellation.md` + ADR 0021). **Implementación en curso:** tickets 01-04 implementados. Incluye la restitución del pendiente de la generación vigente con `sale_cancellation`, el tope `max(0, min(R, P))` en modificación y su escritor de conciliación compartido, la pantalla nativa con rutas de Vendedor y Administrador y el contrato `400`/`409`, y el comprobante con banda ANULADA más fecha, autor, motivo y nota leídos del `AuditLog`. Quedan pendientes la exclusión de anuladas de los KPI y la aceptación final (tickets 05-06).

**Configuración de producción:** implementada como preparación genérica y verificable en local. Incluye `prod.py` con modos `production`/`local-production-test`, `build.py` para `collectstatic` de imagen, estáticos manifest+gzip sin volumen, Tailwind compilado en la imagen, proxy Caddy con la API sin puerto público, vista autenticada de fotos de producto, endpoints de salud, separación de variables entre API y PostgreSQL, rotación de logs de Docker, scripts de backup/restauración cifrados, WSGI/ASGI sin fallback a desarrollo y correo SMTP no-console. **No es un despliegue productivo terminado**: TLS/dominio definitivos, entrega SMTP real, destino de backup fuera del host, almacenamiento de objetos para media y observabilidad externa siguen pendientes.

**Pendientes conocidos (fuera de alcance MVP, documentados en `spec-mvp.md` y `PRD.md`)**:
- Almacenamiento de objetos y/o `X-Accel-Redirect` para las fotos de producto: la vista autenticada `product_photo` ya cubre esta etapa, pero Gunicorn sirve cada archivo y ocupa un worker.
- Páginas propias 502/503/504/413 en Caddy y su límite de tamaño de petición; Caddy ya existe, pero sus páginas de error no están personalizadas.
- Proveedor SMTP real y prueba de entrega (la configuración SMTP ya existe; `local-production-test` usa un dummy).
- TLS, dominio y decisión de HSTS include-subdomains/preload.
- Destino real de backups fuera del host, programación, custodia de la clave privada y verificación de inmutabilidad del proveedor.
- Observabilidad externa, gestión de secretos y escalado (incluido medir el número de workers de Gunicorn; hoy 3).
- Revisión futura de un límite de tiempo para modificar/anular ventas (BR-008; hoy no existe límite).
- Hallazgos del Grupo 3: 4xx silenciosos en carrito/exportación/toggles/permisos/cuadrícula de precios, `StockContentionError` en ventas/inventario y timeout del `fetch` terminal de confirmación. Requieren su propio análisis de transacciones y reintentos.

**Riesgo residual reconocido - zona horaria del negocio**: todo el cálculo de tiempo (ventanas y tendencia del dashboard, filtros de auditoría, exportación de ventas) resuelve en la **zona activa** de Django, que es `America/Bogota` porque se declara una sola vez en `TIME_ZONE` (`config/settings/base.py`) y no existe `LocaleMiddleware` ni ninguna llamada a `timezone.activate` que pueda cambiarla por petición. Introducir `LocaleMiddleware` o soporte multi-zona (p. ej. preferencia de zona por usuario) movería en silencio todas esas ventanas y cubetas: el contrato debe revisarse primero, junto con sus pruebas (ver `AGENTS.md` sección 21 y `docs/ui-specs/dashboard-admin.md`).

---

## Licencia / Autor

Proyecto interno — sin licencia pública definida. Para información de autor contactar al equipo de desarrollo.

---
