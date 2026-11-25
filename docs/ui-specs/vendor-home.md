# UI Spec: Inicio del Vendedor (`/panel/`)

Estado: **aprobada el 2026-11-06, implementada y aceptada el 2026-11-06;
revisada el 2026-11-12 (BUG-041 / UIX-041) para incorporar la tarjeta
contextual «Venta en curso»; ampliada el 2026-11-12 (UIX-065 / BUG-065) con
la guarda de borrador, la jerarquía de Nueva venta y el indicador de la
sidebar; pulida el 2026-11-12 (UIX-066 / BUG-066) para eliminar la oferta
fantasma de la copia local tras descartar y reubicar el aviso de Inicio;
endurecida el 2026-11-12 (UIX-067 / BUG-067) con la confirmación del servidor,
la sincronización OOB del shell y la revalidación al volver con el navegador;
pulida el 2026-11-12 (UIX-068) para que ningún modal o drawer abierto quede
capturado en el historial**
(tickets 01-04 en `.scratch/vendor-home/issues/`, más los tickets 05, 06, 07, 08
y 09 de las enmiendas). Este documento especifica la
pantalla de Inicio del Vendedor, su navegación, su resumen personal del día y su
relación con el carrito de venta y el intento de confirmación existentes. Esta
especificación supera, solo para esta pantalla, la nota histórica "Vendor
workspace: no new metrics".

## 1. Propósito y alcance

Inicio del Vendedor es la primera pantalla que ve un Vendedor después de
autenticarse. Debe responder rápidamente cuatro preguntas:

1. Qué cuenta está abierta.
2. Qué puede hacer ahora.
3. Si dejó una venta a medio armar y cómo retomarla o descartarla.
4. Cómo va su propio día, si el resumen está aprobado.

No es un dashboard administrativo y nunca muestra cifras del negocio, datos de
otros Vendedores, rankings, metas ni comisiones.

En alcance:

- La rama de `/panel/` (`accounts:dashboard`) que `DashboardView` renderiza en
  `templates/accounts/workspace.html`.
- Las tres tarjetas principales: Nueva venta, Mis ventas y Resumen de hoy.
- La tarjeta contextual «Venta en curso» (enmienda 2026-11-12, BUG-041 /
  UIX-041), que solo aparece cuando el Sale Cart del servidor tiene un Client
  seleccionado, y su acción explícita de descarte.
- La guarda de borrador al pulsar Nueva venta (UIX-065 / BUG-065), la jerarquía
  neutral de esa tarjeta cuando existe un borrador y el indicador ámbar de la
  sidebar.
- La confirmación de cambio de cliente en `/registrar/` cuando el carrito tiene
  líneas (UIX-065 / BUG-065).
- El resumen personal del día (cantidad y monto de ventas válidas, más una nota
  cuando existen ventas canceladas creadas ese mismo día).
- La entrada `Inicio` en la navegación del Vendedor y el enlace de la marca de
  la sidebar.
- Estados, permisos, accesibilidad, rendimiento y criterios de aceptación.

Fuera de alcance:

- Una pantalla de detalle del resumen o una ruta nueva distinta de
  `sales:discard_cart`.
- Una tarjeta de intento de confirmación o de copia local. La única tarjeta de
  carrito es la contextual «Venta en curso».
- Un segundo carrito o una segunda autoridad de carrito local.
- Un banner global de conectividad.
- Enlaces atenuados/deshabilitados o un modal de permiso denegado.
- Permisos, modelos, migraciones, índices, dependencias o un segundo shell
  nuevos.
- Cambios en `docs/spec-mvp.md`.
- Cambios en las reglas del Sale Cart, la Local Cart Recovery Copy, el Sale
  Confirmation Attempt o la recuperación.

## 2. Decisiones aprobadas

| # | Decisión | Resolución |
|---|---|---|
| Q1 | Ruta y shell | Mantener `/panel/`, `accounts:dashboard` y `templates/base.html`. Sin `base_vendor.html` ni `accounts:home`. |
| Q2 | Composición | Tres tarjetas principales (Nueva venta primaria, Mis ventas y Resumen de hoy) más la tarjeta contextual condicional «Venta en curso» (Q24). Cartera de clientes y Productos siguen en la navegación persistente. |
| Q3 | Nivel del resumen | Solo tarjeta compacta. Sin pantalla de detalle. |
| Q4 | Estados de venta | Las ventas válidas son `active` y `modified`. Las `cancelled` no cuentan ni suman. |
| Q5 | Métricas | Solo cantidad de ventas válidas y monto total vendido. Sin clientes distintos ni productos vendidos. |
| Q6 | Carrito | Tarjeta contextual condicional «Venta en curso» (enmienda 2026-11-12, BUG-041 / UIX-041). Nueva venta sigue retomando el comportamiento existente del carrito del servidor. |
| Q7 | Intento de confirmación | Sin tarjeta local. `SaleConfirmationAttempt` y la ruta de recuperación existentes siguen siendo el único mecanismo. |
| Q8 | Conectividad | La pantalla no añade un banner propio. La capa global mínima de ADR 0022 muestra un aviso no bloqueante en una acción HTMX sin respuesta; la confirmación de venta conserva su fallback nativo. |
| Q9 | Permisos faltantes | Ocultar el acceso. Sin enlaces atenuados ni modal de permisos. |
| Q10 | Navegación | Añadir Inicio a la navegación del Vendedor. La marca de la sidebar enlaza a `/panel/`. |
| Q11 | Header | Conservar el header global. El nombre de escritorio sigue enlazando a Mi perfil; en móvil no hay nombre en el header. Mi perfil sigue en la navegación. |
| Q12 | Móvil | Composición responsive, objetivos táctiles cómodos y validación con usuarios. Sin alineación forzada a la zona del pulgar. |
| Q13 | Nota de canceladas | Nota dinámica solo cuando existen ventas canceladas: "1 cancelada, no incluida". Es complementaria, nunca un indicador principal. |
| Q14 | Resumen en la navegación | Sin ítem de navegación separado. El resumen es una tarjeta; su enlace va a Mis ventas filtrado por hoy. |
| Q15 | Marca | La marca existente de la sidebar se convierte en enlace a `/panel/`. No se añade marca al header ni se convierte el título de la página en enlace. |
| Q16 | Ruta de recuperación | Usar la ruta real `sales:resolve_confirmation` (`/registrar/recuperar/<uuid>/`). Sin alias ni ruta de colección. |
| Q17 | Cuentas inactivas | Documentar el comportamiento observado en esta spec y en `AGENTS.md` §10. No cambiar autenticación, autorización ni continuidad de ventas. |
| Q18 | Mensaje de cuenta inactiva | Mostrar "Tu cuenta está inactiva. Contacta a un administrador." en Inicio como guarda de presentación si la vista se invoca directamente. En el camino HTTP real, la siguiente petición se redirige al login. |
| Q19 | Interacción del resumen | Toda la tarjeta enlaza a `sales:my_sales?period=today`; su nombre accesible incluye "Ver mis ventas de hoy". |
| Q20 | Saludo | Nombre completo mediante `get_full_name()`, con el correo como respaldo. Sin regla de abreviatura. Texto, no enlace. |
| Q21 | Después de reconocer un intento | Conservar el destino actual, `sales:create`. |
| Q22 | Significado de la nota de canceladas | Contar ventas **creadas hoy** cuyo estado actual es `cancelled`. Una venta creada ayer y cancelada hoy no aparece en el resumen ni en la nota de hoy. |
| Q23 | Cuenta activa sin rol | Puede ver Inicio en la navegación no-Administrador. Inicio no concede permisos ni operaciones; no se añade una comprobación de grupo. |
| Q24 | Tarjeta «Venta en curso» | Solo si existe un Sale Cart del servidor con Client seleccionado y el Vendedor conserva `sales.create`. Se inserta entre el saludo y Nueva venta. Un carrito sin Client no produce tarjeta. |
| Q25 | Contenido de la tarjeta | Encabezado «Venta en curso», nombre del Client, cantidad de Productos distintos y total aproximado. No muestra nombres de Productos. Sin líneas muestra "Aún sin productos" y omite el total. |
| Q26 | Total aproximado | Suma de las referencias de precios aceptados disponibles en el carrito, presentada con `~`. Inicio no resuelve precios; si no hay ninguna referencia, se muestra solo la cantidad. |
| Q27 | Descartar | Acción discreta de peligro detrás del diálogo compartido de confirmación. Borra el Sale Cart del servidor, marca la copia local como gastada y vuelve a Inicio. No modifica ventas registradas ni el intento de confirmación. |
| Q28 | Guarda de Nueva venta | Con un borrador que tiene al menos un Producto, la tarjeta y el enlace de la sidebar abren el diálogo compartido antes de iniciar otra venta. «Continuar venta actual» va a `sales:create` sin tocar el carrito; «Descartar e iniciar nueva» publica a `sales:new_sale`. Con cero Productos se navega directamente. |
| Q29 | Jerarquía con borrador | Mientras exista cualquier borrador (con o sin líneas), la tarjeta Nueva venta pierde su borde azul y su icono azul; pasan a gris neutro. Continuar queda como única acción primaria azul. Sin borrador, Nueva venta recupera su borde azul de 2 px. |
| Q30 | Indicador de sidebar | Un punto ámbar discreto junto a Nueva venta aparece en todas las páginas del shell cuando existe un Sale Cart, y el nombre accesible del enlace lo anuncia. La entrada usa navegación completa y el shell sincroniza el punto y la guarda desde los atributos de la página intercambiada cuando la navegación es interna. Fuera de Inicio la guarda usa texto genérico para no pagar una lectura de Client por página. |
| Q31 | Cambio de cliente | En `/registrar/`, con un carrito con líneas, «Cambiar» pide confirmación antes de descartar el carrito y advierte que los precios se resolverán de nuevo para el cliente elegido. Con cero líneas, cambia directamente al paso de búsqueda. |
| Q32 | Limpieza tras descartar | Los endpoints de descarte, nueva venta y cambio de cliente vacían el Sale Cart completo y marcan la copia local como gastada. La página que consume esa marca no renderiza el panel «Venta guardada en este dispositivo»; el shell elimina la copia. Nunca se ofrece restaurar el borrador recién descartado. |
| Q33 | Aviso de Inicio | En la rama Vendedor, los mensajes se renderizan debajo del saludo, antes de las tarjetas. El éxito «Venta en curso descartada.» usa tono verde suave con icono, botón de cierre y auto-ocultamiento a los 4 segundos; se pausa mientras se hovera o enfoca. Los errores y advertencias no se auto-ocultan. |
| Q34 | Avisos en otras pantallas | El orden histórico del bloque de mensajes de las demás pantallas se conserva; el auto-ocultamiento y el cierre explícito son exclusivos de la rama Vendedor de Inicio. |
| Q35 | Confirmación del servidor | Los endpoints de reemplazo (`sales:discard_cart`, `sales:new_sale` y `sales:change_client`) son POST-only y, si el Sale Cart tiene líneas, exigen el campo oculto `confirm=1` que añade el diálogo. Un POST directo o con la guarda obsoleta responde 400 y conserva el carrito; un carrito sin líneas mantiene su camino directo. |
| Q36 | Sincronización OOB | Las respuestas parciales de carrito incluyen el badge de la sidebar (`#sidebar-draft-badge`) y el control Cambiar (`#change-client-control`) con `hx-swap-oob="true"` y el estado actual. El shell actualiza el `data-confirm-open` y el nombre accesible desde los atributos del badge; no hace falta recargar para ver el punto ni la guarda. |
| Q37 | Volver con el navegador | El shell revalida con el servidor cuando `pageshow` llega con `event.persisted` o cuando htmx dispara `htmx:historyRestore` con una instantánea cacheada: recarga la URL en lugar de confiar en esa instantánea. Si htmx no encuentra instantánea (cache miss), la respuesta ya es un render fresco del servidor y no se recarga otra vez. Así Inicio vuelve con la tarjeta «Venta en curso» si el borrador existe. |
| Q38 | Cierre antes de navegar | «Continuar venta actual» cierra el diálogo y el drawer móvil de forma síncrona antes de asignar `window.location.href`. El modal raíz y el backdrop se ocultan con `display:none` y el drawer recibe su ancho cerrado sin transición, para que la instantánea del historial no los capture abiertos. |
| Q39 | Limpieza defensiva del historial | El shell fuerza el estado cerrado de `[data-confirm-modal]` y del drawer en `pagehide`, `htmx:beforeHistorySave`, `pageshow` y `htmx:historyRestore`. Es una limpieza exclusivamente visual: no toca endpoints, sesión, carrito ni badge. |

## 3. Ruta, shell y rol

- URL: `/panel/` (URL name `accounts:dashboard`).
- Vista: `DashboardView` en `apps/accounts/views.py`.
- Plantilla: `templates/accounts/workspace.html` para la rama Vendedor.
- Shell: `templates/base.html` (sidebar en escritorio, drawer en móvil,
  `#main-content`, modal compartido de confirmación fuera de `#main-content`).
- El Superusuario técnico nunca llega a Inicio: el middleware de rutas de
  negocio redirige `GET`/`HEAD` a `/admin/` y deniega los demás métodos
  (ADR 0014).
- Un `Administrador` recibe el dashboard del Administrador, no esta pantalla.
- Una cuenta activa no-Administrador, incluida una sin rol, recibe la rama
  Vendedor (Q23-A).

No se introduce una ruta, un shell ni un gate de rol nuevos.

## 4. Navegación

### 4.1 Navegación del Vendedor

`SIDEBAR_VENDOR_NAV` queda así:

1. Inicio (`codename=None`, `accounts:dashboard`, icono `home`).
2. Nueva venta (`sales.create`, `sales:create`, icono `plus`).
3. Mis ventas (`sales.view_own`, `sales:my_sales`, icono `shopping-bag`).
4. Cartera de clientes (`customers.view`, `customers:list`, icono `users`).
5. Productos (`products.view`, `products:list`, icono `cube`).

La lista sigue siendo plana, sin etiquetas de categoría. Inicio declara
`active_nav="accounts:dashboard"`, de modo que el ítem Inicio queda resaltado.

### 4.2 Navegación del Administrador

`SIDEBAR_ADMIN_NAV` y `ADMIN_MODULE_NAV` no cambian. El Administrador conserva
**Dashboard** (`codename=None`, `accounts:dashboard`) y no recibe un ítem Inicio
adicional.

### 4.3 Marca

La marca de `templates/components/sidebar.html` es la **Company identity**
vigente (ADR 0019): el logo de la empresa o su inicial, seguido del nombre
comercial configurado. Sigue siendo un enlace a `/panel/` con un nombre
accesible como "Ir al inicio"; el título del header sigue siendo el título de la
página actual, no un enlace. El nombre se trunca con tooltip; al contraer la
barra queda solo el logo o la inicial. No se superpone lápiz ni otra acción de
edición: la administración del logo vive en la página `company:identity`.
Actualización datada 2026-11-15/16: tickets 01-02 implementados (nombre comercial,
inicial circular y logo de 40 px o inicial en la sidebar); la página
`company:identity` y su editor quedan pendientes. La
autoridad es `docs/ui-specs/company-identity.md`.

### 4.4 Catálogo de operaciones

`OPERATIONAL_NAV` se reduce a las dos tarjetas-enlace:

- Nueva venta (`sales.create`).
- Mis ventas (`sales.view_own`).

El resumen **no** es un `NavItem`: lleva datos y un destino con query string, así
que se renderiza desde su propio contexto. La navegación persistente conserva
Cartera de clientes y Productos.

## 5. Composición

```text
┌──────────────────────────────────┐
│ ☰  Inicio                        │  header actual: sin nombre en móvil
├──────────────────────────────────┤
│ Hola, Ana Pérez                  │  nombre completo, texto, envuelve si hace falta
│                                  │
│ ┌──────────────────────────────┐ │
│ │  ◷   Venta en curso          │ │  solo si hay Sale Cart con Client
│ │      Tienda La Esquina       │ │  borde ámbar sutil, no compite como primaria
│ │      3 productos · ~$ 45.000 │ │
│ │      [Continuar]  Descartar  │ │
│ └──────────────────────────────┘ │
│ ┌──────────────────────────────┐ │
│ │  +   Nueva venta             │ │  tarjeta primaria, ancho completo, >=120 px
│ │      Registrar una venta     │ │
│ └──────────────────────────────┘ │
│ ┌───────────────┐ ┌─────────────┐│
│ │ Mis ventas    │ │ Resumen     ││
│ │ Historial y   │ │ de hoy      ││
│ │ correcciones  │ │ 8 ventas    ││
│ │               │ │ $ 412.000   ││
│ └───────────────┘ └─────────────┘│
│ 1 cancelada, no incluida         │  solo si cancelled_count > 0
└──────────────────────────────────┘
```

- El header no cambia: en móvil muestra la hamburguesa y el título de la página;
  no muestra el nombre del usuario. En escritorio, el nombre sigue enlazando a
  Mi perfil.
- El saludo de la página muestra el nombre completo tanto en escritorio como en
  móvil. No es un enlace y no reemplaza la entrada Mi perfil.
- Los avisos de esta rama se renderizan debajo del saludo y antes de las
  tarjetas. El éxito de descarte se auto-oculta a los 4 segundos y puede
  cerrarse; no desplaza el saludo (UIX-066).
- La tarjeta «Venta en curso» es la única representación del Sale Cart en Inicio;
  no se renderiza tarjeta de intento ni de copia local.
- Mientras exista un borrador, Nueva venta pierde su borde y su icono azules y
  pasa a gris neutro; Continuar es la única acción primaria azul. La entrada
  Nueva venta de la sidebar muestra un punto ámbar y anuncia "venta en curso" en
  su nombre accesible.
- Si el borrador tiene líneas, la tarjeta y el enlace de la sidebar abren el
  diálogo compartido antes de iniciar otra venta. Con cero líneas navegan
  directamente.
- No se renderiza banner de conectividad.
- No se renderizan enlaces atenuados ni modal de permisos.

## 6. Componentes

| Componente | Contenido | Regla |
|---|---|---|
| Saludo | "Hola, [nombre completo]." | `get_full_name()`; respaldo en el correo. Solo texto. |
| Venta en curso | Icono de reloj, "Venta en curso", nombre del Client, "N producto(s)" y "~$ X"; Continuar y Descartar | Solo con Sale Cart propio, vigente, con Client seleccionado y `sales.create`; Continuar enlaza a `sales:create`; Descartar abre el diálogo compartido y publica a `sales:discard_cart`. |
| Nueva venta | Icono `+`, "Nueva venta", "Registrar una venta" | Solo con `sales.create`; enlace GET a `sales:create`; si existe carrito del servidor, el flujo lo retoma; si el carrito tiene líneas, abre la guarda de borrador; si existe un intento bloqueante, el servidor redirige. |
| Mis ventas | Icono de lista, "Mis ventas", "Historial y correcciones" | Solo con `sales.view_own`; enlace a `sales:my_sales`. |
| Resumen de hoy | Icono de resumen, título, conteo y total; nota de canceladas si aplica | Solo con `sales.view_own`; tarjeta completa enlazada a `sales:my_sales?period=today`; sin consulta si falta el permiso. |
| Inicio (nav) | Icono `home`, "Inicio" | Solo en el catálogo del Vendedor; `codename=None`; `accounts:dashboard`. |
| Marca | Logo o inicial + nombre comercial vigente en la sidebar (ADR 0019; tickets 01-02 implementados) | Enlace a `/panel/`; sin lápiz de edición. |
| Mi perfil | Entrada existente del pie de la sidebar; nombre del header en escritorio | Sin cambios. |
| Cerrar sesión | Entrada existente | Sin cambios; modal compartido de confirmación. |

Las tarjetas base usan el lenguaje visual existente: fondo blanco, borde claro,
esquinas redondeadas, sombra suave y padding cómodo. La tarjeta primaria usa el
color de acento o un borde de acento. La tarjeta contextual «Venta en curso» usa
un tinte ámbar sutil y un borde ámbar para señalar trabajo pendiente sin competir
con la primaria. No se introduce un sistema de diseño nuevo.

## 7. Jerarquía y comportamiento responsive

- Móvil: una columna. La tarjeta «Venta en curso», cuando existe, ocupa el ancho
  completo antes de Nueva venta. Nueva venta sigue dominando visualmente sobre
  las tarjetas base con su borde de acento de 2 px.
- Mis ventas y Resumen de hoy se colocan lado a lado cuando el ancho lo permite
  y se apilan en pantallas muy estrechas.
- Escritorio: contenido centrado; la sidebar sigue siendo la navegación
  persistente. La pantalla no debe convertirse en un dashboard administrativo.
- Los objetivos táctiles son de al menos 44 px. El saludo puede envolver; no se
  trunca ni se abrevia.
- Sin alineación forzada al fondo. La composición se valida con dos o tres
  Vendedores antes de fijar detalles visuales; la validación no bloquea la
  aprobación de la especificación.
- El movimiento es mínimo y respeta `prefers-reduced-motion`.

## 8. Estados

| Estado | Comportamiento |
|---|---|
| Sin permiso operativo | "Tu cuenta no tiene funciones habilitadas. Contacta a un administrador." La navegación sigue mostrando Mi perfil y Cerrar sesión. |
| Cuenta inactiva | La siguiente petición HTTP se redirige al login: Django deja de autenticar la cuenta inactiva (`ModelBackend.get_user`). Si la vista se invoca directamente, muestra "Tu cuenta está inactiva. Contacta a un administrador.", sin tarjetas ni consulta del resumen; un intento bloqueante conserva la redirección existente a `sales:resolve_confirmation`. |
| Solo `sales.create` | Nueva venta y, si existe, la tarjeta «Venta en curso»; sin Mis ventas ni resumen. |
| Solo `sales.view_own` | Mis ventas + resumen; sin Nueva venta y sin tarjeta «Venta en curso». |
| Sin ventas válidas hoy | "Aún no has vendido hoy." Sin montos inventados. |
| Solo ventas canceladas hoy | "Aún no has vendido hoy." más "1 cancelada, no incluida". |
| Ventas válidas y canceladas | Conteo y total, más "N canceladas, no incluidas". |
| Error de la consulta del resumen | Sin cifras parciales; se muestra el error estándar de la página. Una recarga reintenta. |
| Intento pendiente o confirmado sin reconocer | Redirección a `sales:resolve_confirmation`; no se renderiza Inicio. |
| Carrito del servidor en curso | Se renderiza la tarjeta «Venta en curso» entre el saludo y Nueva venta; Continuar lo retoma y Descartar lo borra tras confirmación. |
| Carrito con Client pero sin productos | La tarjeta muestra "Aún sin productos" y conserva Continuar y Descartar. |
| Carrito con líneas y Nueva venta | La tarjeta y el enlace de la sidebar abren la guarda; Continuar conserva el carrito y Descartar e iniciar nueva publica a `sales:new_sale`. |
| Carrito vacío y Nueva venta | Nueva venta navega directamente a `sales:create`; no hay modal. |
| Descartar con líneas | El POST de `sales:discard_cart` exige `confirm=1`; sin él responde 400 y conserva el borrador. |
| Descartar sin líneas | El POST informa que no hay una venta en curso para descartar, sin cambios destructivos. |
| Cambio de cliente con líneas | "Cambiar" pide confirmación, advierte que se quitarán los productos y que los precios se resolverán para el nuevo cliente. Un POST sin `confirm=1` responde 400 y conserva el carrito. |
| Cambio de cliente sin líneas | "Cambiar" navega directamente al paso de búsqueda de Client, sin modal ni confirmación adicional. |
| Nueva venta con líneas | La guarda y el POST de `sales:new_sale` exigen `confirm=1`; sin él el servidor responde 400 y el carrito sigue intacto. |
| Nueva venta sin líneas | El enlace navega directamente a `sales:create`; el POST de cierre no exige confirmación. |
| Badge tras una mutación HTMX | La respuesta parcial reemplaza `#sidebar-draft-badge` por OOB; el punto y la guarda del enlace se actualizan sin recargar. |
| Volver con Atrás | `pageshow` persistido o una instantánea cacheada en `htmx:historyRestore` recargan la URL y renderizan el estado actual del Sale Cart; un cache miss ya trae ese render del servidor. |
| Borrador descartado | El Sale Cart completo y la copia local se marcan como gastados. La pantalla de selección de Client no renderiza el panel de restauración. |
| Aviso «Venta en curso descartada.» | Debajo del saludo, con icono de éxito, cierre manual y auto-ocultamiento a los 4 segundos; no deja espacio muerto al desaparecer. |
| Error o advertencia en Inicio | Debajo del saludo, con cierre manual y sin auto-ocultamiento. |
| Carrito sin Client seleccionado | No se renderiza la tarjeta; Nueva venta abre el paso de búsqueda de Client. |
| Carrito vencido | El servidor lo descarta al leer Inicio; no se renderiza la tarjeta. |
| Carrito de otro usuario | Se invalida, se explica con el mensaje de carrito ajeno y no se renderiza la tarjeta. |
| Copia local de recuperación disponible | No se muestra en Inicio; se ofrece en el paso sin cliente de `sales:create`. |
| Sin conexión | En una acción HTMX, aviso no bloqueante de red con Recargar/Cerrar (ADR 0022); el flujo de confirmación conserva su fallback nativo. Los errores de dominio siguen mostrando su propio mensaje. |
| Sesión expirada | Navegación nativa al login; en HTMX, `200 + HX-Redirect` al login (ADR 0022). La copia local sobrevive si no hubo logout. |
| Administrador | Dashboard del Administrador, no esta pantalla. |
| Superusuario técnico | `/admin/` o 403. |

**Nota datada 2026-11-23 (ADR 0022).** La sesión expirada en una petición HTMX
ya no vacía `#main-content` ni inserta el login dentro de un fragmento: el
middleware responde `200 + HX-Redirect` al login. El comportamiento nativo
sigue siendo el `302` de `login_required`. La capa global mínima (implementada
en el ticket 10, 2026-11-25) añade un aviso de red para una acción HTMX que no
llega al servidor; no sustituye el error propio de un flujo de dominio. La
copia local de recuperación y su TTL no cambian. Detalle:
`docs/ui-specs/error-pages.md`.

### 8.1 Cuentas inactivas: nota precisa de autorización

- `DashboardView` solo usa `LoginRequiredMixin`, pero Django deja de resolver la
  sesión de una cuenta inactiva: `ModelBackend.get_user` la rechaza, así que la
  siguiente petición HTTP se redirige al login antes de llegar a la vista. La
  rama de presentación con el mensaje específico se conserva como guarda
  defensiva para una invocación directa de la vista; no es el camino HTTP real.
- Si la vista se invoca con un intento bloqueante, `blocking_confirmation_attempt`
  redirige a `sales:resolve_confirmation` antes de renderizar Inicio. Esa vista
  conserva su control de autorización actual; esta especificación no lo cambia.
- Las vistas de venta están detrás de los decoradores `SALES_*_PERMISSION`
  existentes. Para una cuenta inactiva, `has_permission` devuelve `False`; el
  decorador deniega antes del cuerpo de la vista. Esta especificación no afirma
  un código HTTP universal ni redefine la respuesta de ningún endpoint.
- El camino 404 de propiedad (`_load_sale_for_actor`) corresponde a un usuario
  activo que pasa el decorador de permiso pero no tiene acceso a esa venta. No es
  el camino de una cuenta inactiva, porque el decorador se ejecuta primero.
- Los servicios conservan sus guardas de dominio actuales.
- `accounts:my_profile` es una superficie login-only fuera del gate del catálogo;
  queda fuera de esta especificación.
- Desactivar un User no invalida las sesiones ya emitidas. No se introduce
  middleware de invalidación de sesión.

## 9. Permisos

| Elemento | Permiso | Si falta |
|---|---|---|
| Venta en curso | `sales.create` | No se renderiza ni se lee el carrito |
| Nueva venta | `sales.create` | No se renderiza |
| Mis ventas | `sales.view_own` | No se renderiza |
| Resumen de hoy | `sales.view_own` | No se renderiza ni se consulta |
| Cartera de clientes | `customers.view` | No aparece en la navegación |
| Productos | `products.view` | No aparece en la navegación |
| Inicio | rol (no permiso) | Disponible en el catálogo no-Administrador; no concede operaciones |
| Mi perfil | autenticación | Disponible |
| Cerrar sesión | autenticación | Disponible |

- No se crea un codename nuevo.
- Ningún control se atenúa ni se deshabilita.
- El backend sigue siendo la autoridad. Una URL escrita a mano conserva su
  respuesta de autorización actual.
- El gate de la tarjeta «Venta en curso» y de `sales:discard_cart` es
  `user.is_active and "sales.create" in effective`; sin él no se renderiza, no
  se lee el carrito y el endpoint responde 403.
- El gate del resumen es `user.is_active and "sales.view_own" in effective`.
  `get_effective_permissions` no vacía el conjunto de una cuenta inactiva por sí
  solo; la comprobación explícita de `user.is_active` es obligatoria.
- Una cuenta activa sin rol puede ver Inicio y el mensaje de estado vacío, pero
  no tiene permisos operativos y no puede ejecutar operaciones (Q23-A).

## 10. Carrito, copia local e intento de confirmación

| Concepto | Dónde vive | Vigencia | Autoridad | Comportamiento de Inicio |
|---|---|---|---|---|
| Sale Cart | Sesión Django | 12 horas | Servidor | Se muestra como tarjeta «Venta en curso» cuando hay Client seleccionado; Continuar lo retoma y Descartar lo cierra |
| Local Cart Recovery Copy | `localStorage` | 12 horas | Ninguna | No se muestra; se ofrece en `sales:create`; Descartar en Inicio la marca como gastada |
| Sale Confirmation Attempt | PostgreSQL | `pending` y `confirmed` sin reconocer bloquean | Servidor | No se muestra; el hub redirige a `sales:resolve_confirmation` |
| Sale | PostgreSQL | Permanente | Servidor | No aplica |

- La tarjeta «Venta en curso» se alimenta exclusivamente del Sale Cart del
  servidor. Su total es aproximado y se compone con la referencia de precios
  aceptados que el flujo de venta ya guardó; Inicio no resuelve precios, no
  consulta Productos y no crea una segunda autoridad de carrito.
- No existe tarjeta de "Venta pendiente", "Reintentar" ni "Ya revisé y no se
  registró". La tarjeta de intento sigue prohibida: el hub redirige antes de
  renderizar Inicio.
- La copia local no guarda nombres de cliente, nombres de producto ni un total
  fiable; nunca se usa para construir la tarjeta de Inicio.
- Cuando una acción descarta el servidor cart a propósito —Descartar, Nueva
  venta o Cambiar cliente—, el endpoint marca la copia local como gastada y la
  página que consume la marca **no renderiza el panel de restauración**. El
  marcador `data-sale-cart-recovery-clear` sigue viajando para que el shell
  elimine el `localStorage`; la pantalla de selección queda limpia y nunca
  ofrece continuar el borrador recién descartado (UIX-066).
- Descartar publica a `sales:discard_cart` (POST, `sales.create`), borra el Sale
  Cart del servidor y marca la copia local como gastada. No modifica ninguna
  Sale, no toca la referencia de la última venta confirmada y no sustituye al
  intento de confirmación: si hay un intento bloqueante, el descarte se
  rechaza y el Vendedor va a `sales:resolve_confirmation`.
- Nueva venta es el segundo camino destructivo y tiene su propia guarda. Con un
  carrito con líneas, tanto la tarjeta de Inicio como la entrada de la sidebar
  abren el diálogo compartido: «Continuar venta actual» navega a `sales:create`
  sin tocar el carrito y «Descartar e iniciar nueva» publica a
  `sales:new_sale` con el campo oculto `confirm=1`. Con cero líneas no hay modal
  y el enlace directo retoma el carrito vacío. Un ancla con la guarda declara
  `hx-boost="false"` para que la navegación por defecto no compita con la
  confirmación; sin JavaScript el enlace sigue llevando a `sales:create`, que
  retoma el carrito en vez de perderlo.
- El servidor no confía solo en la UI: `sales:discard_cart`, `sales:new_sale` y
  `sales:change_client` son POST-only y, si el carrito tiene líneas, rechazan
  con 400 cualquier petición que no traiga `confirm=1`. Un botón con la guarda
  obsoleta no puede vaciar el borrador en silencio (UIX-067).
- Fuera de Inicio, el indicador de la sidebar y su guarda se alimentan de las
  banderas de sesión `active_sale_cart` y `active_sale_cart_has_items`. Esa
  lectura no consulta la base de datos; por eso el cuerpo del modal es genérico
  fuera de Inicio (sin nombre de Client ni monto), mientras que en Inicio
  reutiliza la vista previa que la tarjeta ya calculó.
- La entrada Nueva venta de la sidebar declara siempre el contrato completo de
  la guarda y `hx-boost="false"`; su `data-confirm-open` se enciende o apaga
  desde `#sidebar-draft-badge` (o desde `#main-content` como respaldo) en el
  `syncUI` del shell, y el punto ámbar desde los mismos flags. Así una
  navegación interna no deja la guarda ni el indicador con el estado anterior.
- Las respuestas parciales de carrito incluyen
  `#sidebar-draft-badge` y `#change-client-control` con
  `hx-swap-oob="true"`, de modo que el punto y la guarda de Cambiar cambian en
  el mismo intercambio que el carrito, sin recargar. La guarda de Cambiar se
  recalcula con `summary.item_count`: aparece al agregar la primera línea y
  vuelve al POST directo al quitar la última (UIX-067).
- El shell escucha `pageshow` con `event.persisted` y `htmx:historyRestore`;
  recarga la URL cuando restaura una instantánea cacheada, para que la vista no
  sea anterior al carrito actual. Un cache miss de htmx ya es una respuesta
  fresca del servidor y no se recarga una segunda vez; en ese caso el shell
  adopta de la respuesta los atributos de `#main-content` (título, navegación
  activa y banderas del carrito), porque htmx solo intercambia sus hijos
  (UIX-107/UIX-109). Además, la
  instantánea de htmx cubre solo `#main-content` (`hx-history-elt`), no el shell
  persistente. Los fragments de carrito no
  reemplazan `#main-content`, por lo que una pantalla de venta abierta puede
  quedar desfasada hasta la siguiente navegación; el badge OOB es la excepción
  que sí se mantiene al día.
- En `/registrar/`, «Cambiar» es un tercer camino destructivo. Con líneas abre
  el diálogo compartido y advierte que se quitarán los productos y que los
  precios se resolverán de nuevo para el cliente destino; con cero líneas
  conserva el intercambio directo del fragmento de búsqueda.
- La ruta real de recuperación es `sales:resolve_confirmation`
  (`/registrar/recuperar/<uuid>/`), y el hub redirige al intento bloqueante
  específico. No se crea un alias.
- Después de reconocer un intento, el flujo existente redirige a `sales:create`
  (Q21-A). El Vendedor puede volver a Inicio mediante la navegación persistente.

## 11. Resumen personal del día

### 11.1 Definición

Una venta válida del día es una `Sale` que cumple:

- `Sale.vendor == user`.
- `Sale.created_at` está dentro del día calendario local de `America/Bogota`.
- `Sale.status` es `Sale.Status.ACTIVE` o `Sale.Status.MODIFIED`.

El resumen es estrictamente personal. Nunca incluye ventas de otro Vendedor.

### 11.2 Indicadores principales

- `count`: número de ventas válidas.
- `total`: `Sum(Sale.total)` de las ventas válidas; entero COP; se renderiza con
  el filtro `money` (`$ 1.250`).

### 11.3 Nota complementaria de canceladas

- `cancelled_count`: ventas **creadas hoy**, de este Vendedor, cuyo estado actual
  es `Sale.Status.CANCELLED` (Q22-A).
- Una venta creada ayer y cancelada hoy queda fuera del resumen y de la nota de
  hoy.
- La nota se renderiza solo cuando `cancelled_count > 0`.
- Texto: "1 cancelada, no incluida" / "2 canceladas, no incluidas".
- Nunca modifica `count` ni `total`.
- Se calcula en la misma consulta agregada, con el mismo Vendedor y la misma
  ventana de fechas.

### 11.4 Exclusiones

- Las ventas canceladas no cuentan ni suman en los indicadores principales.
- Las ventas creadas ayer y modificadas hoy no cuentan hoy.
- Las ventas de otros Vendedores no se consultan.
- Clientes distintos, productos vendidos, promedios, comparaciones, rankings,
  metas y comisiones no forman parte de esta pantalla.
- No hay pantalla de detalle; la tarjeta enlaza a
  `sales:my_sales?period=today`.

## 12. Contrato del servicio y consulta

```python
# apps/sales/services.py
from apps.sales.models import VALID_SALE_STATUSES

# La definición única vive en apps/sales/models.py; este nombre es el alias
# que conserva la pantalla del Vendedor (ADR 0021).
VENDOR_DAY_STATUSES = VALID_SALE_STATUSES


@dataclass(frozen=True, slots=True)
class VendorDaySummary:
    count: int
    total: int
    cancelled_count: int


def vendor_day_summary(
    vendor: User,
    *,
    today: date | None = None,
) -> VendorDaySummary:
    day = today or timezone.localdate()
    start = timezone.make_aware(datetime.combine(day, time.min))
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))

    base = Sale.objects.filter(
        vendor=vendor,
        created_at__gte=start,
        created_at__lt=end,
    )
    valid = Q(status__in=VENDOR_DAY_STATUSES)

    row = base.aggregate(
        count=Count("id", filter=valid),
        total=Sum("total", filter=valid, default=0),
        cancelled_count=Count("id", filter=Q(status=Sale.Status.CANCELLED)),
    )
    return VendorDaySummary(
        count=int(row["count"] or 0),
        total=int(row["total"] or 0),
        cancelled_count=int(row["cancelled_count"] or 0),
    )
```

Reglas:

- `Sale.total` es el campo real. `total_amount` no existe.
- Los estados son exactamente `Sale.Status.ACTIVE`, `MODIFIED` y `CANCELLED`.
- No se filtra el queryset base por estados válidos y luego se cuenta
  `CANCELLED` sobre él; eso devolvería siempre cero.
- La ventana es semiabierta y usa la zona activa `America/Bogota`. No se usa
  `date.today()` ni `created_at__date`.
- El servicio vive en `sales`, no en `reports`: es una lectura de un solo
  dominio.
- La vista no reimplementa la regla.
- La plantilla no compara estados ni calcula totales.
- La vista gatea la llamada con
  `user.is_active and "sales.view_own" in effective`; sin el permiso o para una
  cuenta inactiva, el servicio no se llama.

## 13. Presentación de la tarjeta

- Título: "Resumen de hoy".
- Cifras: "8 ventas" / "1 venta"; "$ 412.000".
- Estado vacío: "Aún no has vendido hoy."
- Nota de canceladas: "1 cancelada, no incluida" solo cuando aplica. Se coloca
  fuera del bloque de cifras para que también aparezca cuando no hay ventas
  válidas.
- Toda la tarjeta es un `<a>` a `sales:my_sales?period=today`.
- El nombre accesible incluye el contenido visible más un texto visualmente
  oculto "Ver mis ventas de hoy". No se usa un `aria-label` que oculte las
  cifras.
- La tarjeta se distingue visualmente de "Mis ventas" por título, icono y cifras.
- Sin etiquetas "ingresos", "recaudado", "utilidad" ni "promedio".

Lógica sugerida en la plantilla:

```django
{% if day_summary.count %}
  <p>{{ day_summary.count }} venta{{ day_summary.count|pluralize:"s" }}</p>
  <p>{{ day_summary.total|money }}</p>
{% else %}
  <p>Aún no has vendido hoy.</p>
{% endif %}
{% if day_summary.cancelled_count %}
  <p>
    {{ day_summary.cancelled_count }}
    cancelada{{ day_summary.cancelled_count|pluralize:"s" }},
    no incluida{{ day_summary.cancelled_count|pluralize:"s" }}
  </p>
{% endif %}
```

## 14. Rendimiento

- Una consulta agregada del resumen; sin N+1 ni consultas por venta.
- El número de consultas no debe crecer con el número de ventas. Una prueba
  compara una venta contra cincuenta y verifica el mismo número.
- Sin consulta del resumen cuando falta `sales.view_own` o la cuenta está
  inactiva.
- La tarjeta «Venta en curso» añade como máximo **una** consulta: la lectura del
  Client seleccionado. No resuelve precios, no consulta Productos y su coste no
  crece con el número de líneas; sin carrito o sin `sales.create` no ejecuta
  ninguna consulta.
- El indicador de la sidebar se calcula en un context processor que lee solo la
  sesión (`read_owned_cart` + `cart_has_items`): **cero consultas**. No resuelve
  Client, precios ni total; por eso no añade coste a las demás pantallas.
- Los OOB de la sidebar y del control Cambiar reutilizan el `summary` que la
  respuesta de carrito ya construyó: no añaden consultas ni un render extra de
  la pantalla de venta.
- El índice existente `(vendor, created_at)` cubre el acceso. No se añade un
  índice nuevo en v1. Si la medición muestra un problema, una tarea de rendimiento
  separada decide si un índice parcial está justificado.
- Esta especificación no impone un techo numérico arbitrario. La implementación
  mide la línea base actual de Inicio del Vendedor y la registra en la prueba; si
  se quiere un presupuesto numérico, se deriva de esa medición. Con carrito, la
  línea base medida es la del Inicio sin carrito más una consulta.
- Sin caché, polling, WebSocket ni auto-refresh. El resumen y la tarjeta se
  recalculan en cada render de la página; volver a Inicio los actualiza.

## 15. Accesibilidad

- Las tarjetas son elementos `<a>` reales, con foco visible y orden de tabulación
  natural.
- `aria-current="true"` en el ítem Inicio de la navegación.
- Los iconos decorativos son `aria-hidden="true"`; las etiquetas son texto
  visible.
- El resumen se anuncia como texto: "Resumen de hoy, 8 ventas, $ 412.000".
- La tarjeta del resumen incluye el texto visualmente oculto "Ver mis ventas de
  hoy".
- La tarjeta «Venta en curso» no es un enlace completo porque contiene dos
  acciones: Continuar es un enlace real y Descartar un `<button type="button">`
  que abre el diálogo compartido. Su encabezado se asocia con
  `aria-labelledby`; el icono decorativo es `aria-hidden="true"`.
- Ambas acciones de la tarjeta miden al menos 44 px de alto, tienen foco visible
  y conservan el orden de tabulación natural (Continuar antes que Descartar).
- La guarda de Nueva venta y la de cambio de cliente usan el diálogo compartido:
  el foco inicial queda en la acción segura («Continuar venta actual» o
  «Volver»), el botón destructivo es rojo y la acción segura puede pintarse como
  primaria azul con `data-confirm-cancel-tone="primary"`. Un disparador que
  además es enlace declara `hx-boost="false"` y el diálogo cancela su navegación
  por defecto antes de abrirse.
- El punto ámbar de la sidebar es decorativo (`aria-hidden`); el nombre accesible
  del enlace Nueva venta añade "venta en curso" cuando el indicador está activo.
- Los avisos de Inicio se anuncian como `role="status"` (o `alert` si son
  errores), tienen un botón con nombre accesible "Cerrar aviso" y pausan el
  auto-ocultamiento mientras reciben hover o foco. Al ocultarse no dejan un
  hueco permanente.
- Los objetivos táctiles son de al menos 44 px; el contraste cumple WCAG AA.
- La nota de canceladas es texto, nunca solo color.
- El saludo envuelve; no se trunca ni se abrevia.

## 16. Casos límite

1. Una venta a las 23:59:59 de Bogotá cuenta en el día local; una a las 00:01 del
   día siguiente no.
2. Una venta creada ayer y modificada hoy no cuenta hoy.
3. Una venta creada hoy y cancelada hoy no suma; la nota aparece cuando aplica.
4. Una venta creada hoy y modificada hoy cuenta con sus cantidades y total
   actuales.
5. Solo ventas canceladas: mensaje vacío más la nota de canceladas.
6. Sin `sales.view_own`: sin tarjeta de resumen y sin consulta.
7. Cuenta inactiva: la siguiente petición se redirige al login. La guarda de
   presentación muestra el mensaje específico, sin tarjetas y sin consulta del
   resumen, si la vista se invoca directamente; un intento bloqueante conserva
   la redirección existente.
8. Intento pendiente o confirmado sin reconocer: redirección; no se renderiza
   Inicio.
9. Carrito del servidor vencido: el servidor lo descarta; no se renderiza la
   tarjeta y Nueva venta abre el paso sin cliente.
10. Carrito de otro usuario: se invalida, se explica y no se muestra la tarjeta.
11. Copia local vencida, corrupta o de otro usuario: se ignora o se elimina;
    nunca se ofrece en Inicio.
12. Falla de la consulta del resumen: sin cifras parciales; se muestra el error
    estándar de la página.
13. Múltiples pestañas: el carrito del servidor es la autoridad; la copia local
    converge al último snapshot del servidor. Una pestaña puede descartar el
    carrito mientras otra lo muestra; al recargar Inicio, la tarjeta desaparece.
14. Sesión expirada: login; en HTMX, navegación completa al login (ADR 0022); la copia local sobrevive si no hubo logout.
15. Administrador: dashboard, no esta pantalla.
16. Superusuario técnico: `/admin/` o 403.
17. Permiso revocado a mitad de sesión: la siguiente carga de Inicio oculta la
    tarjeta y no ejecuta la consulta.
18. Intento bloqueante sin permiso de recuperación: se conserva la respuesta
    actual de `sales:resolve_confirmation`; esta spec no la redefine.
19. Cuenta activa sin rol: ve Inicio y el mensaje de estado vacío; Inicio no
    concede operaciones (Q23-A).
20. Carrito con Client pero sin líneas: la tarjeta muestra "Aún sin productos" y
    permite Continuar o Descartar; no inventa un total.
21. Carrito con líneas pero sin referencia de precios aceptados: la tarjeta
    muestra la cantidad y omite el total aproximado.
22. Descartar con un intento pendiente o confirmado sin reconocer: no se borra
    nada y el Vendedor va a `sales:resolve_confirmation`.
23. Descartar sin carrito: no hay efecto; Inicio informa que no hay una venta en
    curso para descartar.
24. Nueva venta con un borrador con líneas: se abre la guarda; cancelar la deja
    intacta y confirmar descarta el carrito antes de abrir el paso inicial.
25. Nueva venta con un borrador sin líneas: navega directamente y no muestra
    modal.
26. La guarda de Nueva venta desde la sidebar fuera de Inicio usa texto genérico
    (sin Client ni monto) y no ejecuta consultas adicionales.
27. Cambio de cliente con líneas: la confirmación advierte el reinicio del
    carrito y la nueva resolución de precios; con cero líneas no hay modal.
28. Doble clic en el botón destructivo de la guarda de Nueva venta: el guard de
    envío evita el segundo POST.
29. Descartar, iniciar nueva venta o cambiar cliente con un borrador: la
    pantalla de selección de Client no muestra el panel de restauración de la
    copia local, aunque el `localStorage` aún no se haya purgado en el instante
    de la respuesta.
30. El aviso de descarte aparece debajo del saludo y desaparece a los 4
    segundos sin dejar un hueco; si el usuario lo hovera o enfoca, el contador
    se pausa.
31. Un error o advertencia en Inicio no se auto-oculta; permanece hasta que el
    usuario lo cierre.
32. Varios avisos simultáneos conservan su orden, se apilan y cada uno puede
    cerrarse.
33. Un POST directo a `sales:new_sale` o `sales:change_client` con líneas y sin
    `confirm=1` responde 400 y deja el Sale Cart intacto.
34. Agregar la primera línea actualiza por OOB el punto de la sidebar y la
    guarda de Cambiar; quitarla vuelve al cambio directo y conserva el punto
    de que hay un borrador sin líneas.
35. Volver a Inicio con el botón Atrás, desde bfcache o desde la caché de
    historial de htmx, recarga la vista y muestra la tarjeta «Venta en curso»
    si el borrador existe.
36. Una respuesta con OOB no duplica el badge ni el control en el DOM.
37. «Continuar venta actual» oculta el modal y el drawer antes de la
    navegación; volver con Atrás no muestra un destello del modal o del drawer
    abiertos.
38. `pagehide` y `htmx:beforeHistorySave` fuerzan el estado cerrado de los
    overlays antes de guardar la instantánea; `pageshow` y
    `htmx:historyRestore` lo hacen antes de revalidar. Solo cambia la
    presentación: carrito, sesión, endpoints y badge no se tocan.

## 17. Criterios de aceptación

1. Un Vendedor activo que abre `/panel/` ve Inicio; no ve métricas del
   Administrador.
2. Nueva venta aparece solo con `sales.create` y enlaza a `sales:create`.
3. Mis ventas aparece solo con `sales.view_own` y enlaza a `sales:my_sales`.
4. El resumen aparece solo con `sales.view_own`; sin el permiso, no se ejecuta la
   consulta.
5. El resumen cuenta solo ventas activas/modificadas del Vendedor en el día
   local; las canceladas no suman.
6. Una venta de las 23:59 de Bogotá cuenta hoy; una de las 00:01 del día
   siguiente no.
7. Una venta de ayer modificada hoy no cuenta hoy.
8. La nota de canceladas cuenta solo ventas creadas hoy que actualmente están
   canceladas; no incluye cancelaciones de ventas de días anteriores.
9. La nota no altera las cifras y aparece solo cuando `cancelled_count > 0`.
10. Con solo ventas canceladas: "Aún no has vendido hoy." más la nota.
11. Un intento pendiente o confirmado sin reconocer redirige a
    `sales:resolve_confirmation`; no se renderiza Inicio.
12. La copia local no se muestra en Inicio; la restauración sigue en el paso sin
    cliente de `sales:create`.
13. Existe una única tarjeta de carrito, «Venta en curso», solo con Sale Cart
    propio, vigente, con Client seleccionado y `sales.create`. No existen
    tarjetas de venta pendiente, de reintento ni de "ya revisé y no se registró".
14. No existen enlaces atenuados ni modal de permisos; una URL manual conserva
    la respuesta de autorización actual del backend.
15. El drawer muestra Inicio, Nueva venta, Mis ventas, Cartera de clientes,
    Productos, Mi perfil y Cerrar sesión, según permisos.
16. Inicio queda resaltado con `aria-current` / `active_nav`.
17. La marca de la sidebar enlaza a `/panel/`.
18. El dinero se renderiza como `$ 1.250`; sin decimales. El total aproximado de
    la tarjeta se renderiza como `~$ 1.250`.
19. El resumen no añade consultas por fila y no crece con el volumen; no se
    ejecuta sin permiso.
20. No se añade ningún modelo, migración, permiso, índice ni dependencia. Se
    añade una única ruta de descarte (`sales:discard_cart`) y ninguna pantalla
    nueva.
21. Las pruebas existentes de permisos, propiedad, intento, carrito y copia local
    siguen pasando.
22. `docs/spec-mvp.md` no se modifica.
23. Una cuenta inactiva no recibe Inicio por HTTP: la siguiente petición se
    redirige al login. La guarda de presentación de la vista muestra el mensaje
    específico y no ejecuta la consulta del resumen si se invoca directamente;
    sus vistas y servicios de venta conservan los controles de autorización
    actuales.
24. La tarjeta «Venta en curso» se inserta entre el saludo y Nueva venta y
    muestra el nombre del Client, la cantidad de Productos distintos y el total
    aproximado cuando hay referencia de precios.
25. Continuar enlaza a `sales:create` y el flujo retoma el mismo Sale Cart.
    Leer Inicio no modifica ni borra el carrito.
26. Descartar abre el diálogo compartido, borra el Sale Cart del servidor, marca
    la copia local como gastada y vuelve a Inicio. No modifica ventas registradas
    ni la referencia de la última venta confirmada.
27. Un intento de confirmación pendiente o confirmado sin reconocer impide
    descartar y redirige a `sales:resolve_confirmation`.
28. La tarjeta añade como máximo una consulta (el Client) y su coste no crece con
    el número de líneas; sin carrito o sin `sales.create` no ejecuta consultas.
29. Las acciones de la tarjeta cumplen el contrato de accesibilidad de la
    sección 15.
30. Con un borrador de al menos un Producto, Nueva venta (tarjeta y sidebar)
    abre el diálogo compartido con las acciones «Continuar venta actual» y
    «Descartar e iniciar nueva».
31. «Continuar venta actual» navega a `sales:create` sin modificar el carrito;
    «Descartar e iniciar nueva» publica a `sales:new_sale`, que descarta el
    borrador y abre el paso inicial.
32. Con un borrador sin líneas, Nueva venta navega directamente sin modal.
33. Mientras exista un borrador, la tarjeta Nueva venta usa borde e icono
    neutros; sin borrador recupera el borde azul de 2 px.
34. La sidebar muestra un punto ámbar en Nueva venta en todas las páginas con un
    Sale Cart y su nombre accesible lo anuncia. El indicador no ejecuta
    consultas de base de datos.
35. Cambiar cliente con líneas pide confirmación y advierte el reinicio del
    carrito; con cero líneas navega directamente.
36. El diálogo compartido conserva sus dos acciones, el foco inicial seguro y
    las guardas de doble envío, y sigue siendo el único mecanismo de
    confirmación.
37. Tras confirmar Descartar, Nueva venta o Cambiar cliente, la pantalla de
    selección de Client no muestra el panel «Venta guardada en este
    dispositivo»; el Sale Cart completo y su marca de copia local quedan
    limpios.
38. El aviso «Venta en curso descartada.» se renderiza debajo del saludo, antes
    de las tarjetas, con icono de éxito, cierre manual y auto-ocultamiento a los
    4 segundos sin dejar espacio muerto.
39. El auto-ocultamiento se pausa con hover o foco; errores y advertencias no se
    auto-ocultan.
40. Las demás pantallas conservan su bloque de mensajes histórico y
    `docs/spec-mvp.md` sigue sin modificarse.
41. `sales:discard_cart`, `sales:new_sale` y `sales:change_client` no vacían el
    carrito en un GET; con líneas exigen `confirm=1` y sin él responden 400
    conservando el carrito. El POST confirmado desde el diálogo sigue limpiando
    y redirigiendo.
42. Cada mutación parcial de carrito devuelve el badge `#sidebar-draft-badge`
    y el control `#change-client-control` con `hx-swap-oob="true"` y el estado
    actual.
43. El badge aparece al seleccionar Client o agregar la primera línea, cambia
    a "sin líneas" al quitar la última y desaparece al cambiar de Client sin
    líneas, sin recargar.
44. La guarda de Cambiar aparece y desaparece con el item count actualizado por
    OOB; un POST directo sin confirmación no destruye el carrito.
45. `pageshow` persistido y una instantánea cacheada en `htmx:historyRestore`
    recargan la URL; un cache miss ya trae el render fresco y no se recarga otra
    vez. Volver a Inicio muestra la tarjeta «Venta en curso» cuando corresponde.
46. La sincronización OOB no añade consultas, no duplica elementos y conserva
    el foco del campo que el Vendedor está editando.
47. «Continuar venta actual» oculta el diálogo y el drawer antes de navegar;
    la entrada de historial no contiene overlays abiertos y Atrás pinta Inicio
    limpio desde el primer fotograma.
48. La limpieza de historial es solo de presentación y no altera ningún
    endpoint, sesión, carrito, badge ni regla de negocio.

## 18. Puntos de prueba

- **Servicio:** `vendor_day_summary` sobre ventas reales: activas, modificadas y
  canceladas en el día local; una venta creada ayer y cancelada hoy; una venta
  creada hoy y cancelada hoy; cero ventas válidas con y sin canceladas;
  exactamente una consulta; sin datos de otro Vendedor.
- **Vista:** `/panel/` para un Vendedor con `sales.view_own` renderiza el
  resumen; sin el permiso no lo renderiza y no llama al servicio. Una cuenta
  inactiva se redirige al login en el camino HTTP; la guarda de presentación,
  invocada directamente, renderiza el mensaje y no llama al servicio.
- **Navegación:** `Inicio` está en el catálogo del Vendedor, no en el del
  Administrador; `active_nav` resalta solo Inicio; el enlace de la marca resuelve
  a `/panel/`.
- **Intentos:** un intento pendiente o confirmado sin reconocer redirige antes de
  renderizar Inicio.
- **Tarjeta «Venta en curso»:** renderiza con Client, cantidad y total
  aproximado; no muestra nombres de Productos; no renderiza sin Client, sin
  `sales.create`, con carrito vencido o ajeno; Continuar enlaza a `sales:create`
  sin tocar el carrito; Descartar usa el diálogo compartido y publica a
  `sales:discard_cart`; el total omite la referencia ausente.
- **Descarte:** borra solo el Sale Cart del servidor, marca la copia local,
  vuelve a Inicio, no toca ventas registradas, refusa un intento bloqueante y
  responde 405 a GET y 403 sin `sales.create`.
- **Guarda de Nueva venta:** con líneas, la tarjeta y la sidebar declaran la
  guarda, el destino `sales:new_sale`, la cancelación a `sales:create`, el tono
  primario de la acción segura y el foco inicial; sin líneas navegan directo.
  La tarjeta usa borde e icono neutros mientras existe cualquier borrador y
  recupera el azul sin él.
- **Indicador de sidebar:** presente en cualquier página con carrito, también
  sin líneas; nombre accesible "venta en curso"; sin carrito desaparece; el
  context processor no ejecuta consultas y el cuerpo del modal es genérico
  fuera de Inicio.
- **Cambio de cliente:** con líneas el control declara la confirmación (modo
  form, POST, `sales:change_client`) y no `hx-post`; con cero líneas conserva
  `hx-post`, `hx-target` y `hx-select="unset"`.
- **Limpieza fantasma:** después de `sales:new_sale`, de `sales:change_client`
  (form y HTMX) la página de selección conserva el marcador de copia gastada y
  no contiene la llamada `saleCartRestore(`; una sesión limpia normal sí puede
  ofrecer el panel.
- **Aviso de Inicio:** el mensaje de descarte queda después del saludo y antes
  de la tarjeta Nueva venta, aparece una sola vez, declara
  `data-auto-dismiss="4000"`, `x-init="start()"`, `role="status"` y el botón
  "Cerrar aviso"; los demás mensajes de Inicio no se auto-ocultan.
- **Sincronización OOB:** agregar, editar en vivo, quitar la última línea,
  seleccionar Client y cambiar de Client devuelven `#sidebar-draft-badge` y,
  donde aplica, `#change-client-control` con `hx-swap-oob="true"` y los flags
  esperados. La guarda de Cambiar sigue el item count.
- **Guardas del servidor:** un POST sin `confirm=1` a `sales:discard_cart`,
  `sales:new_sale` o `sales:change_client` con líneas responde 400 y conserva
  la sesión; con `confirm=1` limpia y redirige; sin líneas se mantiene el
  camino directo.
- **Historial:** la página completa contiene los listeners de `pageshow`
  (`event.persisted`) y `htmx:historyRestore` con `window.location.reload()`
  para una instantánea cacheada, y la rama que no recarga cuando
  `event.detail.cacheMiss` ya trajo una respuesta fresca; `#main-content`
  declara `hx-history-elt`.
- **Sin destello de overlays:** el modal declara `data-confirm-modal` y su acción
  segura llama `leave(cancelUrl)`, que cierra el diálogo y dispara
  `shell:before-navigation` antes de `window.location.href`. La base escucha
  `pagehide` y `htmx:beforeHistorySave` y fuerza cerrado el drawer/modal; la
  página completa incluye `#mobile-drawer-overlay` y `closeShellOverlays`.
- **Carrito/copia local:** Inicio nunca lee `localStorage`; el panel de
  restauración sigue en el paso sin cliente.
- **Rendimiento:** una consulta agregada; el número no crece entre una y
  cincuenta ventas; sin consulta del resumen sin permiso.
- **Accesibilidad:** enlace de tarjeta, nombre accesible, `aria-current`, foco
  visible, clases de objetivo táctil y nota de canceladas solo texto.
- **Factories:** usar las factories de la app (`VendorFactory`, `SaleFactory`,
  `ClientFactory`, `ProductFactory`) y evitar helpers de setup escritos a mano.

## 19. Relación con decisiones anteriores

- **`docs/spec-mvp.md` Application Shell -> "Vendor workspace"** decía "No new
  metrics or features added in this phase." Esa nota histórica queda superada
  para esta pantalla por esta especificación, aprobada el 2026-11-06.
  `docs/spec-mvp.md` se conserva como historial; no se reescribió para esta
  pantalla y las decisiones posteriores se añaden como notas datadas.
- **`.scratch/vendor-sales-surface/spec.md`** decía "No total del período" para
  la pantalla Mis ventas. Eso sigue siendo cierto: Mis ventas no tiene total de
  período. El nuevo resumen es una tarjeta de Inicio, no un total de Mis ventas.
- **ADR 0017** sigue siendo la autoridad para el Sale Cart, la Local Cart
  Recovery Copy y el Sale Confirmation Attempt. Esta pantalla no crea un
  borrador, una autoridad de carrito local ni un segundo mecanismo de
  recuperación. La tarjeta «Venta en curso» (UIX-041, 2026-11-12) es solo una
  lectura del Sale Cart del servidor y su descarte explícito; no cambia la
  vigencia, la propiedad, la idempotencia ni la recuperación. UIX-065
  (2026-11-12) añade guardas de intención alrededor de los tres caminos que
  pueden reemplazar un borrador —Nueva venta, Descartar y Cambiar cliente— sin
  cambiar ninguna regla del carrito. UIX-066 (2026-11-12) cierra el ciclo de
  limpieza: la copia local marcada como gastada nunca vuelve a ofrecerse en la
  pantalla de selección, y el aviso de descarte de Inicio se mueve debajo del
  saludo con cierre y auto-ocultamiento. UIX-067 (2026-11-12) cierra las tres
  brechas de sincronización: el servidor exige la confirmación del diálogo para
  reemplazar un carrito con líneas, las mutaciones parciales actualizan por OOB
  el badge y la guarda de Cambiar, y volver con el navegador revalida la página
  en lugar de mostrar una instantánea anterior. UIX-068 (2026-11-12) es una
  limpieza exclusivamente visual: la acción segura del diálogo cierra el modal
  y el drawer antes de navegar, y los hooks de historial fuerzan ese estado
  cerrado para que Atrás no pinte un destello de overlays.
- **ADR 0014** sigue siendo la autoridad para la frontera del Superusuario
  técnico.
- **`AGENTS.md` §10** contiene la corrección documental sobre cuentas
  desactivadas: la fila de sesión sobrevive, pero Django deja de autenticar al
  principal inactivo, la siguiente petición se redirige al login y las vistas y
  servicios con gate de catálogo también la deniegan. La corrección no cambia el
  comportamiento.

## 20. Documentos relacionados

- `AGENTS.md` §4 (propiedad de accounts/sales), §10 (cuentas inactivas), §18
  (frontend).
- `CONTEXT.md`: Workspace, Sale Cart, Local Cart Recovery Copy, Sale Confirmation
  Attempt, Sale, Resumen personal del día.
- `docs/PRD.md` §4, §12 (Vendedor móvil) y §20 (criterios de aceptación).
- `docs/spec-mvp.md`: Application Shell, Vendor workspace, Sale lifecycle,
  idempotency, permissions. Congelado; no editar.
- `docs/adr/0006-application-shell.md`, `0015-price-revalidation-and-uncertain-outcome-recovery.md`,
  `0017-sale-cart-local-recovery.md`.
- `docs/ui-specs/dashboard-admin.md` (patrones visuales y de rendimiento; no
  métricas).
- `.scratch/vendor-new-sale/spec.md`, `.scratch/vendor-sales-surface/spec.md`,
  `.scratch/application-shell/spec.md` (registros históricos de diseño).
