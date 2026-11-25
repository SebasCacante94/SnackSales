# Páginas de error, sesión expirada y contratos HTMX

**Estado:** aprobada 2026-11-23.
**Autoridad:** este documento y ADR 0022. Para las superficies de identidad
relacionadas, `docs/ui-specs/company-identity.md` conserva su autoridad.
**Referencias:** ADR 0006 (Application Shell), ADR 0014 (frontera del
Superusuario técnico y despacho de login), ADR 0019 (Company identity),
ADR 0017 (contratos de confirmación y recuperación que no se sustituyen).

---

## 1. Alcance

**Incluido**

- Páginas propias para 400, 403, 404 y 500.
- Página propia para el fallo de CSRF.
- Favicon de las páginas de error desde una ruta pública estable.
- Redirección de `/` a `accounts:dashboard`.
- Middleware de sesión expirada para HTMX.
- Capa global mínima de errores HTMX.
- Corrección de `LOGIN_URL` a `accounts:login`.
- Mensaje de sesión expirada en el login.

**Fuera de alcance**

- Página personalizada de 405: se conserva el framework.
- 502/503/504/413: dependen de un proxy que no existe.
- Normalización de los 403 directos que hoy devuelven texto plano.
- 4xx silenciosos de flujos concretos.
- `StockContentionError`, timeout del `fetch` terminal y vista de media.
- Cambios en reglas de ventas, precios, inventario, autorización o auditoría.

---

## 2. Superficies

Las páginas de error son documentos completos, independientes del Application
Shell:

- Sin sidebar, header ni `#main-content`.
- Sin Tailwind, Flowbite, Alpine, HTMX ni CDN.
- CSS propio e inline, tipografía del sistema.
- Nombre comercial desde `COMPANY_NAME`; sin logo dentro de la tarjeta.
- Un único `h1`, código HTTP como etiqueta secundaria, una sola acción
  **Ir al inicio** a `/`.
- `lang="es"`, `meta robots noindex`.
- Contraste AA, foco visible, objetivos de 44 px, sin animaciones.
- Sin rutas internas, excepciones, identificadores ni `reason`.

La página de error no consulta la base de datos para generar su HTML. El
favicon se referencia por una ruta estable y su fallo no impide renderizar la
página.

---

## 3. Copy y estados

| Caso | H1 | Cuerpo | Etiqueta |
|---|---|---|---|
| 400 | No pudimos procesar la solicitud | Revisa el enlace o vuelve a intentarlo desde el inicio. | Error 400 |
| 403 | No tienes acceso a esta página | Tu cuenta no tiene permiso para ver este contenido. Si crees que es un error, contacta a un administrador. | Error 403 |
| 404 | No encontramos esta página | El enlace puede estar roto o el contenido ya no está disponible. | Error 404 |
| 500 | No pudimos completar la solicitud | Ocurrió un error inesperado. Inténtalo de nuevo en unos minutos. | Error 500 |
| CSRF | Tu sesión o el formulario venció | Recarga la página e intenta de nuevo. | Error 403 |
| Sesión expirada | - | Tu sesión expiró. Inicia sesión de nuevo. | - |
| Aviso HTMX 5xx | - | No se pudo completar la acción. Inténtalo de nuevo. | - |
| Aviso de red | - | Sin conexión. Revisa tu red e inténtalo de nuevo. | - |

El cuerpo del 500 es una precisión de copy de la revisión final de 2026-11-23,
no una decisión anterior: evita repetir el H1. Sustituye al cuerpo anterior,
"No pudimos completar la solicitud. Inténtalo de nuevo en unos minutos.".

### 3.1. 400

La solicitud no es válida. No se muestra el motivo técnico. Los formularios
nativos siguen renderizando sus propios errores inline; esta página es para el
400 del framework o una solicitud malformada, no para una validación de dominio.

### 3.2. 403

Se muestra cuando el flujo produce el 403 mediante `PermissionDenied` o el
mecanismo de Django. No se convierte un 403 en 404. Los `HttpResponseForbidden`
directos existentes conservan su respuesta actual; su uniformidad es una mejora
independiente, fuera de esta iniciativa.

El 403 del middleware del Superusuario técnico conserva su mensaje técnico: es
una frontera operativa, no una pantalla de negocio.

### 3.3. 404

Es neutral para cualquier 404 que el flujo decida, incluido un recurso que se
oculta con 404 por política de privacidad. No se convierte un 403 en 404 ni al
revés. El código HTTP sigue siendo el que decidió el flujo.

### 3.4. 500

Se renderiza aunque la base de datos no esté disponible. Si la propia plantilla
falla, el handler devuelve un HTML mínimo sin ORM ni resolver. Django sigue
registrando la excepción original. No se muestra traza, ruta, excepción,
identificador ni detalle del servidor.

El fallback mínimo conserva el código 500, el copy genérico y una salida
literal **Ir al inicio** a `/`, que no depende del resolver. Omite el nombre
comercial y el Site icon porque la composición de la identidad o la resolución
de URL pueden ser justamente lo que falló.

### 3.5. CSRF

Vista propia con estado 403, sin `reason`. En una petición HTMX añade
`X-CSRF-Failed: 1`; la capa global (ticket 10) recarga la página para renovar el
token. En una petición nativa muestra la página.

**Implementado en el ticket 08 (2026-11-25):** `CSRF_FAILURE_VIEW` apunta a
`config.error_pages.csrf_failure`. La vista comparte el documento de los
handlers 400/403/404/500, usa el copy aprobado de sesión/formulario vencido y
descarta el `reason` técnico de Django. El contexto que pasa a la plantilla es
plano y no incluye `request`, así que no ejecuta context processors ni consulta
la base; la petición se lee solo para la cabecera `HX-Request`. Una petición con
`HX-Request: true` añade `X-CSRF-Failed: 1`; una nativa no lleva la marca. El
estado sigue siendo un 403 real, nunca un 200 ni un 400. La vista no tiene una
rama `DEBUG` ni una página técnica separada del framework: sirve el mismo copy
sin `reason` en todos los modos, porque mostrar la página técnica revelaría
justamente el detalle que este caso excluye.

### 3.6. 405

Sin cambios: cuerpo vacío y cabecera `Allow` del framework. No se añade
middleware, plantilla ni handler.

### 3.7. Implementación (tickets 06-08, 2026-11-25)

Las páginas 400, 403, 404, 500 y CSRF ya están implementadas:

- `apps/company/static_identity.py` es el módulo hoja que normaliza
  `COMPANY_NAME` y calcula la inicial. No importa modelos, almacenamiento ni
  ORM. `company_identity()` compone esa misma parte estática con el logo, de
  modo que el nombre y la inicial no pueden divergir entre una página normal y
  una página de error.
- `config/error_pages.py` contiene la tabla de copy aprobada y los cuatro
  handlers. Los 400/403/404 y el camino normal del 500 renderizan
  `templates/errors/error_page.html` con `render_to_string` y un contexto plano
  (identidad estática, código, título y cuerpo), sin pasar `request`; por eso no
  se ejecuta el context processor de empresa ni se consulta la base. Cada
  handler devuelve el código HTTP que le corresponde. El 500 añade
  `SERVER_ERROR_FALLBACK_HTML`, una cadena independiente que solo se usa si esa
  composición normal falla.
- `config/urls.py` declara `handler400`, `handler403`, `handler404` y
  `handler500`. La vista de CSRF se cablea con `CSRF_FAILURE_VIEW` en
  `config/settings/base.py`, porque Django la invoca desde el middleware de
  CSRF y no a través de un `handler`.
- El documento compartido es único, en español y autocontenido: un `h1`, el
  código como texto secundario, una sola acción «Ir al inicio» a `/`,
  `lang="es"`, `noindex`, CSS inline, contraste AA, `:focus-visible`, objetivos
  de 44 px, sin animaciones ni transiciones, sin shell, Tailwind, Flowbite,
  Alpine, HTMX, CDN ni imagen de logo. Enlaza la ruta estable del Site icon y
  `/favicon.ico`; el fallo de esos activos no impide renderizar la página. El
  fallback independiente del 500 es la única excepción: no incluye el documento
  compartido ni el Site icon, porque puede ser la pieza que falló.
- El handler 403 solo aparece cuando el flujo usa `PermissionDenied`; el fallo
  de CSRF usa su propia vista y copy, y los `HttpResponseForbidden` directos
  existentes conservan su cuerpo, incluido el mensaje técnico de la frontera
  del Superusuario. El 404 es neutral para cualquier `Http404` y ningún código
  se convierte en otro.
- `tests/test_error_pages.py` fija el render con cero consultas y con la base
  caída, el copy, el documento, el contraste AA, la independencia del shell y
  de los CDN, la ocultación de ruta y excepción, la neutralidad del 404, el
  cableado real del URLconf, un 404 real, un 403 por `PermissionDenied`, un 400
  real, la respuesta directa 403 sin normalizar y `DEBUG=True` conservando las
  páginas técnicas 404 y 400. `apps/company/tests/test_static_identity.py`
  fija la identidad estática sin consultas, su normalización, la composición
  compartida con `company_identity()` y sus hrefs estables. Django 6.1 no tiene
  página técnica de 403: un `PermissionDenied` usa esta página en todos los
  modos, y se documenta como comportamiento del framework, sin una rama
  `DEBUG` propia. Tampoco ofrece una rama técnica para `MultiPartParserError`:
  esa variante concreta llega a `handler400` incluso con `DEBUG=True`, mientras
  `BadRequest` y `SuspiciousOperation` conservan la página técnica. La excepción
  del multipart también se documenta como comportamiento del framework, no como
  una omisión de una rama `DEBUG` propia.

**500 (ticket 07, 2026-11-25).** `ERROR_PAGES[500]` usa el H1 «No pudimos
completar la solicitud» y el cuerpo «Ocurrió un error inesperado. Inténtalo de
nuevo en unos minutos.». `server_error` acepta las dos formas en que Django
invoca un handler 500 (`request` sola desde `handle_uncaught_exception` y
`request, exception=` desde `get_exception_response`) y renderiza el mismo
documento mediante `render_error_page(500)`, sin `request` y sin consultas. Si
la plantilla, la resolución de URL o la identidad estática fallan, devuelve
`SERVER_ERROR_FALLBACK_HTML`: una cadena independiente en español con el
mensaje genérico, sin cargador de plantillas, sin resolver de URL y sin ORM.
Conserva una salida literal «Ir al inicio» a `/`, que no usa el resolver, y
omite el nombre y el Site icon porque la identidad o la resolución pueden ser
la pieza que falló; no expone detalle técnico. El fallo interno se registra en
el logger del módulo y Django sigue registrando la excepción original en
`django.request` como siempre. `tests/test_error_pages.py` añade el 500 a la
matriz de documentos, cero consultas y base caída, prueba ambas formas de
invocación, el fallback con la plantilla rota, con un `ROOT_URLCONF` vacío y con
la identidad estática fallando, la salida literal y la ausencia de enlaces del
Site icon, el registro de la excepción original también cuando el fallback
responde, el registro interno del handler y `DEBUG=True` conservando la página
técnica 500 del framework.

**CSRF (ticket 08, 2026-11-25).** `CSRF_FAILURE_VIEW` apunta a
`config.error_pages.csrf_failure`, que comparte `ERROR_TEMPLATE_NAME` y el
contexto plano de los handlers, pero toma su copy de `CSRF_FAILURE_PAGE` («Tu
sesión o el formulario venció» / «Recarga la página e intenta de nuevo.» /
«Error 403»). El `reason` que Django pasa a la vista nunca se renderiza; el
estado es un 403 real y no se convierte en 200 ni en 400. Una petición con
`HX-Request: true` añade `X-CSRF-Failed: 1`; una nativa no lleva la marca.
`tests/test_error_pages.py` cubre el copy, el documento autocontenido y
accesible, los enlaces estables del Site icon, la ausencia de `reason`, ruta y
copy técnico, cero consultas, la base caída, la marca en HTMX y su ausencia en
nativo, `DEBUG=True` conservando la página de marca, el cableado de
`CSRF_FAILURE_VIEW` y un POST real sin token con `enforce_csrf_checks`.

---

## 4. Favicon de las páginas de error

- Las páginas enlazan la ruta pública estable del Site icon
  (`company:site_icon_current`) y `/favicon.ico`.
- La ruta estable resuelve la versión vigente; sin logo sirve el monograma; si
  la base, el almacenamiento o Pillow fallan, sirve el fallback estático de la
  variante.
- El ETag es el SHA-256 completo de los bytes y el estado de la representación.
  Un 304 solo se devuelve si la representación actual es idéntica.
- `logo` y `monograma` usan `no-cache` + ETag; el fallback por error usa
  `no-store`.
- La ruta es pública y está exenta del middleware del Superusuario y del
  middleware de sesión HTMX.
- No se sirve el maestro del logo ni una ruta genérica de media de empresa.

El detalle de variantes, composición, backfill y caché está en
`docs/ui-specs/company-identity.md` y ADR 0022.

**Implementado en el ticket 03 (2026-11-24):** `company:site_icon_current`
sirve el logo vigente, el monograma sin logo y el fallback estático ante un
fallo de base, almacenamiento o generación; `company:favicon_ico` sirve el ICO
vigente sin redirección. Ambas rutas son públicas, están exentas de la frontera
del Superusuario técnico y usan ETag de SHA-256 completo: `no-cache` para logo
y monograma, `no-store` para el fallback por error, y `304` solo para la
representación que el servidor serviría en ese momento. Un fallback estático
ausente responde `404 no-store`; la plantilla de error que lo enlaza es el
ticket 06, y el middleware de sesión HTMX que también debe eximir estas rutas
es el ticket 09. El componente `site_icons.html` usa la ruta estable cuando no
hay un conjunto versionado, de modo que la pestaña no queda vacía.

---

## 5. Raíz `/`

`GET /` responde con una redirección no permanente a `accounts:dashboard`:

| Principal | Resultado |
|---|---|
| Anónimo | `/` → `/panel/` → login |
| Vendor | `/` → `/panel/` → Inicio |
| Administrator | `/` → `/panel/` → dashboard |
| Sin rol | `/` → `/panel/` → workspace vacío |
| Superusuario técnico | `/` → `/admin/`, por el middleware existente |

No se crea un segundo despacho por rol: la ruta reutiliza `accounts:dashboard`
y el middleware del Superusuario sigue viendo una ruta resuelta.

---

## 6. Sesión expirada en HTMX

Un middleware específico, después de `AuthenticationMiddleware` y
`MessageMiddleware`, responde a una petición HTMX anónima a una vista protegida:

```text
HTTP 200
HX-Redirect: /login/
Cache-Control: no-store
```

- El destino se construye con `reverse("accounts:login")`.
- Si la sesión conserva `_auth_user_id`, se encola "Tu sesión expiró. Inicia
  sesión de nuevo." y la página de login lo muestra.
- Las solicitudes nativas no cambian: `login_required` sigue respondiendo 302.
- El `HX-Redirect` evita tanto el vaciado de `#main-content` como la inserción
  del login dentro de un fragmento.

### 6.1. Exenciones

Autenticación, por nombre de ruta y URL real:

| Nombre de ruta | URL real |
|---|---|
| `accounts:login` | `/login/` |
| `accounts:logout` | `/cerrar-sesion/` |
| `accounts:password_reset` | `/restablecer-contrasena/` |
| `accounts:password_reset_done` | `/restablecer-contrasena/enviado/` |
| `accounts:password_reset_confirm` | `/restablecer-contrasena/<uidb64>/<token>/` |
| `accounts:password_reset_complete` | `/restablecer-contrasena/completado/` |

Identidad y favicon:

| Nombre de ruta | URL real |
|---|---|
| `company:logo` | `/empresa/logo/<int:version>/<str:variant>/` |
| `company:site_icon` | `/empresa/icono/<int:version>/<str:variant>/` |
| `company:site_icon_current` | `/empresa/icono/actual/<str:variant>/` |
| `company:favicon_ico` | `/favicon.ico` |

También se eximen el namespace `admin`, los estáticos y, en `DEBUG`, el prefijo
de media. No se eximen `company:logo_master`, `company:identity`,
`accounts:my_profile`, `accounts:dashboard` ni `sales:create`.

**Implementado en el ticket 09 (2026-11-25).** `apps/accounts/middleware.py`
añade `HtmxLoginRedirectMiddleware`, registrado después de
`AuthenticationMiddleware` y `MessageMiddleware`:

- `process_view` solo actúa con `HX-Request: true`, principal anónimo y ruta no
  exenta. Devuelve `200`, `HX-Redirect` a `reverse("accounts:login")` y
  `Cache-Control: no-store`; la vista no se ejecuta, por lo que un POST con
  sesión vencida no deja efecto. Las solicitudes nativas conservan el `302` de
  `login_required`.
- Las exenciones públicas son un único `PUBLIC_EXEMPT_URL_NAMES` compartido con
  la frontera del Superusuario técnico: los seis endpoints de autenticación y
  `company:logo`, `company:site_icon`, `company:site_icon_current` y
  `company:favicon_ico`. Se suman el namespace `admin`, los estáticos (WhiteNoise
  los sirve antes de resolver la URL) y el prefijo de media en `DEBUG`. Las
  rutas del ticket siguen sin eximirse.
- Una sesión que todavía conserva `_auth_user_id` encola
  `messages.warning("Tu sesión expiró. Inicia sesión de nuevo.")`; una primera
  visita anónima no inventa el mensaje. El banner del login pinta los avisos
  `warning` en ámbar y no los autodescarta: el primer input en las credenciales
  o el control de descarte los cierra, igual que el componente compartido de
  mensajes del shell. Una rotación de contraseña hace que Django vacíe la
  sesión antes de este middleware, por lo que esa vía no conserva el aviso; el
  caso cubierto es la cuenta que el backend deja de autenticar (por ejemplo, una
  cuenta desactivada) con la sesión todavía presente.
- `apps/accounts/tests/test_htmx_session_expiry.py` cubre el GET y el POST
  anónimos, la ausencia de efecto del POST, el `302` nativo, cada exención por
  nombre y URL real, las cinco superficies protegidas, la media con `DEBUG`
  encendido y apagado, el cortocircuito de `process_view`, la cobertura del
  resolver y el aviso de sesión vencida. La checklist manual de navegador
  (Chrome contra el contenedor de desarrollo, 2026-11-25) confirmó la navegación
  completa a `/login/` sin `?next`, sin `#main-content` vacío y sin el login
  dentro del shell, con el aviso ámbar visible.

---

## 7. Capa global mínima de errores HTMX

| Situación | Comportamiento |
|---|---|
| GET de página (`#main-content`) con 4xx | Navegación completa a `xhr.responseURL`; el navegador muestra la página de error. |
| GET de página con 500 y respuesta HTML | Navegación completa a `xhr.responseURL`; se muestra la página 500 personalizada. |
| GET de página con error de transporte | No hay respuesta a la que navegar; se muestra el aviso de red. |
| Fragmento con 4xx | Sin intervención global; el flujo conserva su contrato. |
| Fragmento con 5xx | Un aviso no bloqueante con "Recargar" y "Cerrar". |
| `sendError` de red | Un aviso no bloqueante con "Recargar" y "Cerrar". |
| CSRF (`X-CSRF-Failed: 1`) | Recarga completa. |
| 200, 204, `HX-Redirect`, `HX-Retarget` | Sin intervención. |

- No se modifica `htmx.config.responseHandling`.
- No se convierte todo 4xx en un modal.
- Un solo aviso; no se apilan. Un `htmx:afterRequest` exitoso oculta el aviso de
  red.
- El aviso de página vive fuera de `#main-content`. Si el diálogo de
  confirmación está abierto, el aviso se monta dentro de su panel para que
  `x-trap` no lo haga inerte.
- "Recargar" ejecuta `window.location.reload()` de forma explícita; nunca repite
  el POST fallido. "Cerrar" es un botón real.
- El aviso usa `role="alert"`, `aria-live="assertive"` y foco visible.
- La barra de carga existente escucha `beforeRequest` y `afterRequest` en
  `body`; htmx dispara `afterRequest` en load, error, abort y timeout. No se
  añade una segunda barra.

**Implementado en el ticket 10 (2026-11-25).**
`templates/components/htmx_error_layer.html` es la capa global mínima y
`templates/base.html` la incluye una sola vez, fuera de `#main-content`, para
que una navegación boost no pueda recrearla ni perderla. Sus cuatro listeners
viven en `document.body`:

- `htmx:responseError`: una navegación de página - GET cuyo objetivo original
  de la petición (`requestConfig.target`, no el `detail.target` que `HX-Retarget`
  puede reescribir) es `#main-content` y que no declara `hx-select="unset"` ni
  `hx-swap="none"` en el disparador o sus ancestros - navega con
  `window.location.assign(xhr.responseURL)`. Un fragmento 4xx no recibe
  intervención global; un fragmento 5xx muestra el aviso HTTP. Un `HX-Retarget`
  sobre un fragmento 4xx no lo convierte en navegación de página.
- `htmx:sendError` y `htmx:timeout`: muestran el aviso de red, porque no hay
  respuesta a la que navegar. htmx 2.0.4 emite `timeout` en lugar de
  `sendError` cuando vence el `xhr.timeout`.
- `htmx:afterRequest`: si la respuesta lleva `X-CSRF-Failed: 1`, recarga con
  `window.location.reload()`; si la petición fue exitosa, oculta solo el aviso
  de red. El aviso de un 5xx permanece porque nombra una acción que no se
  completó.

El aviso es un único nodo reutilizado (`role="alert"`,
`aria-live="assertive"`, `hidden` por defecto) con «Recargar» y «Cerrar» como
botones reales de 44 px y foco visible. «Recargar» ejecuta
`window.location.reload()` detrás de una bandera de un solo uso y nunca repite
el POST fallido. Los mensajes son los aprobados: «No se pudo completar la
acción. Inténtalo de nuevo.» y «Sin conexión. Revisa tu red e inténtalo de
nuevo.». El mensaje se escribe después de revelar la región viva, para que el
lector de pantalla anuncie la mutación.

Cuando el diálogo compartido está abierto, el mismo nodo se monta dentro de su
panel `[role="dialog"]`; un `MutationObserver` sobre `style`/`aria-hidden` lo
devuelve al host del shell al cerrar, de modo que `x-trap.inert` nunca lo vuelve
inerte y el aviso sigue visible después de cerrar el diálogo. No se apilan
avisos: cada fallo reemplaza el mensaje del nodo existente. No se modifica
`htmx.config.responseHandling` ni se añade una segunda barra de carga: la barra
existente sigue escuchando `beforeRequest`/`afterRequest` y queda en opacidad 0
tras un error.

`tests/test_htmx_error_layer.py` fija la inclusión única fuera de
`#main-content`, el `role`/`aria-live`/`hidden`, los dos botones, los cuatro
listeners, la navegación a `responseURL` desde el objetivo original de la
petición, la separación 4xx/5xx de fragmento, el aviso HTTP y el de red, la
marca CSRF y la recarga, el ocultamiento exclusivo del aviso de red tras una
petición exitosa, el montaje en el panel del diálogo y la ausencia de un
override de `responseHandling`; la barra existente se fija
como un solo `#loading-bar` con sus dos listeners. La checklist manual de
navegador (Chrome contra el contenedor de desarrollo, 2026-11-25, con
interceptación de rutas para provocar cada respuesta) confirmó la navegación
completa en 404/500 de página, la ausencia de aviso en 4xx de fragmento, el
aviso en 5xx y en error de red/timeout, el ocultamiento exclusivo del aviso de
red tras una petición exitosa (el de 5xx permanece), que un 4xx con
`HX-Retarget: #main-content` sigue siendo fragmento, la recarga de CSRF con una
sola petición al endpoint fallido, la recarga segura sin repetir el POST, el
aviso dentro del panel del diálogo sin ancestro `inert`, su regreso al host al
cerrar y la operación con teclado. No se añade Playwright ni Selenium.

---

## 8. Accesibilidad

- Un `h1` por página.
- Contraste AA; foco visible; objetivos de 44 px.
- Sin dependencia exclusiva del color.
- Sin animaciones innecesarias.
- `lang="es"` y `noindex`.
- El aviso HTMX es legible y operable con teclado, incluido dentro del diálogo.

---

## 9. Pruebas y criterios de aceptación

La tabla siguiente es el mínimo de aceptación de esta pantalla; la cobertura
detallada se define en los tickets de implementación:

| ID | Escenario | Resultado esperado |
|---|---|---|
| EP-01 | 400 | Página española, sin shell, nombre y favicon; una acción a `/`. |
| EP-02 | 403 por `PermissionDenied` | Página 403; sin `exception`, ruta ni identificadores. |
| EP-03 | 404 | Página neutral para cualquier 404; el código sigue siendo 404; un 403 no se convierte. |
| EP-04 | 500 | Página 500; sin traza ni excepción. |
| EP-05 | CSRF nativo | 403 con página CSRF; sin `reason`. |
| EP-06 | CSRF HTMX | 403 + `X-CSRF-Failed: 1`; recarga. |
| EP-07 | 405 | Cuerpo vacío y `Allow`; sin página propia. |
| EP-08 | 500 con base caída | 0 consultas en el handler; plantilla renderiza. |
| EP-09 | 400/403/404 a nivel de handler | 0 consultas. |
| EP-10 | Fuga de datos | Sin `request_path`, `exception`, `reason`, rutas ni identificadores. |
| EP-11 | Independencia del shell | Sin Tailwind, Flowbite, Alpine, HTMX ni CDN. |
| EP-12 | Identidad | Nombre desde configuración; sin logo en la tarjeta; favicon estable. |
| EP-13 | Accesibilidad | Un `h1`, AA, foco, 44 px, sin animación, `lang="es"`, `noindex`. |
| EP-14 | 403 directos existentes | No se modifican; la uniformidad es mejora independiente. |
| EP-15 | Fallback del handler | HTML mínimo sin ORM ni resolver. |
| EP-16 | `DEBUG=True` | Se conservan las páginas técnicas de 400/404/500 con las excepciones documentadas; el 403 (sin página técnica en Django 6.1) y el CSRF usan la página de marca. |
| EP-17 | Copy del 500 | H1 "No pudimos completar la solicitud"; cuerpo "Ocurrió un error inesperado. Inténtalo de nuevo en unos minutos.", identificado como precisión de copy de la revisión final. |
| AU-03..AU-07 | Raíz `/` | Anónimo → login; Vendor/Admin/sin rol → `/panel/`; superusuario → `/admin/`. |
| HX-01..HX-05 | Sesión HTMX | `200 + HX-Redirect`; sin efecto secundario; nativo 302; rutas públicas exentas. |
| HX-06..HX-13 | Capa global | GET de página navega; fragmento 4xx no; 5xx/red avisa; CSRF recarga; diálogo accesible; recarga sin POST. |
| HX-17 | Barra de carga | Se oculta tras éxito, error, aborto y timeout con los listeners existentes. |

No se añade Playwright ni Selenium. La navegación completa, el aviso dentro del
diálogo y la recarga segura se comprueban con checklist manual de navegador.

---

## 10. Riesgos y dependencias

- Los handlers deben usar `render_to_string` sin `request`; un futuro
  `render(request, ...)` reintroduciría la consulta.
- La página 500 depende de una plantilla y un fallback mínimo; un fallo de
  ambos deja la respuesta de Django.
- `LOGIN_URL` debe resolver a `accounts:login`; los trece decoradores sin
  `login_url` dependen de la corrección central.
- El middleware HTMX no se ejecuta para URLs no resueltas; un 404 HTMX anónimo
  sigue siendo 404.
- El aviso del diálogo debe estar dentro del panel para no quedar inerte.
- La recarga de CSRF pierde el borrador del formulario; el usuario reintenta.
- La barra de carga no se duplica: se apoya en `afterRequest`.
- Las páginas 502/503/504/413 y la media de producto quedan fuera; no se afirma
  que estén configuradas.

---

## 11. Impacto documental

- `CONTEXT.md`: término Site icon.
- `docs/PRD.md`: UC-010, FR-045, BR-035, modelo conceptual, UX de identidad,
  UX/seguridad de error y criterios de aceptación.
- `docs/spec-mvp.md`: nota datada, sin reescribir el histórico.
- `AGENTS.md`: identidad, rutas, autenticación, pruebas, frontend y pendientes.
- `README.md`: características, raíz, comando de backfill y documentación.
- `docs/adr/0019`: extensión datada del Site icon; `docs/adr/0014`: nota sobre
  la suposición de media/proxy; `docs/adr/0022`: decisión vinculante.
- `docs/ui-specs/company-identity.md`: sección 8.6 y criterios; `vendor-home.md`:
  nota de sesión/red; `error-pages.md`: este documento.
