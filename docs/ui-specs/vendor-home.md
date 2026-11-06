# UI Spec: Inicio del Vendedor (`/panel/`)

Estado: **aprobada el 2026-11-06, implementada y aceptada el 2026-11-06**
(tickets 01-04 en `.scratch/vendor-home/issues/`). Este documento especifica la
pantalla de Inicio del Vendedor, su navegación, su resumen personal del día y su
relación con el carrito de venta y el intento de confirmación existentes. Esta
especificación supera, solo para esta pantalla, la nota histórica "Vendor
workspace: no new metrics".

## 1. Propósito y alcance

Inicio del Vendedor es la primera pantalla que ve un Vendedor después de
autenticarse. Debe responder rápidamente tres preguntas:

1. Qué cuenta está abierta.
2. Qué puede hacer ahora.
3. Cómo va su propio día, si el resumen está aprobado.

No es un dashboard administrativo y nunca muestra cifras del negocio, datos de
otros Vendedores, rankings, metas ni comisiones.

En alcance:

- La rama de `/panel/` (`accounts:dashboard`) que `DashboardView` renderiza en
  `templates/accounts/workspace.html`.
- Las tres tarjetas principales: Nueva venta, Mis ventas y Resumen de hoy.
- El resumen personal del día (cantidad y monto de ventas válidas, más una nota
  cuando existen ventas canceladas creadas ese mismo día).
- La entrada `Inicio` en la navegación del Vendedor y el enlace de la marca de
  la sidebar.
- Estados, permisos, accesibilidad, rendimiento y criterios de aceptación.

Fuera de alcance:

- Una pantalla de detalle del resumen o una ruta nueva.
- Una tarjeta de carrito, de intento de confirmación o de copia local.
- Un banner global de conectividad.
- Enlaces atenuados/deshabilitados o un modal de permiso denegado.
- Permisos, modelos, migraciones, índices, dependencias o un segundo shell
  nuevos.
- Cambios en `docs/spec-mvp.md`.
- Cambios en el flujo de venta, el carrito, el intento de confirmación o la
  recuperación.

## 2. Decisiones aprobadas

| # | Decisión | Resolución |
|---|---|---|
| Q1 | Ruta y shell | Mantener `/panel/`, `accounts:dashboard` y `templates/base.html`. Sin `base_vendor.html` ni `accounts:home`. |
| Q2 | Composición | Tres tarjetas principales: Nueva venta (primaria), Mis ventas y Resumen de hoy. Cartera de clientes y Productos siguen en la navegación persistente. |
| Q3 | Nivel del resumen | Solo tarjeta compacta. Sin pantalla de detalle. |
| Q4 | Estados de venta | Las ventas válidas son `active` y `modified`. Las `cancelled` no cuentan ni suman. |
| Q5 | Métricas | Solo cantidad de ventas válidas y monto total vendido. Sin clientes distintos ni productos vendidos. |
| Q6 | Carrito | Sin tarjeta independiente. Nueva venta retoma el comportamiento existente del carrito del servidor. |
| Q7 | Intento de confirmación | Sin tarjeta local. `SaleConfirmationAttempt` y la ruta de recuperación existentes siguen siendo el único mecanismo. |
| Q8 | Conectividad | Diferida. Sin banner global en esta pantalla. |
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

La marca "SnackSales" de `templates/components/sidebar.html` se convierte en un
enlace a `/panel/` con un nombre accesible como "Ir al inicio". El título del
header sigue siendo el título de la página actual, no un enlace.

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
- No se renderiza tarjeta de carrito, de intento ni de copia local.
- No se renderiza banner de conectividad.
- No se renderizan enlaces atenuados ni modal de permisos.

## 6. Componentes

| Componente | Contenido | Regla |
|---|---|---|
| Saludo | "Hola, [nombre completo]." | `get_full_name()`; respaldo en el correo. Solo texto. |
| Nueva venta | Icono `+`, "Nueva venta", "Registrar una venta" | Solo con `sales.create`; enlace GET a `sales:create`; si existe carrito del servidor, el flujo lo retoma; si existe un intento bloqueante, el servidor redirige. |
| Mis ventas | Icono de lista, "Mis ventas", "Historial y correcciones" | Solo con `sales.view_own`; enlace a `sales:my_sales`. |
| Resumen de hoy | Icono de resumen, título, conteo y total; nota de canceladas si aplica | Solo con `sales.view_own`; tarjeta completa enlazada a `sales:my_sales?period=today`; sin consulta si falta el permiso. |
| Inicio (nav) | Icono `home`, "Inicio" | Solo en el catálogo del Vendedor; `codename=None`; `accounts:dashboard`. |
| Marca | "SnackSales" en la sidebar | Enlace a `/panel/`. |
| Mi perfil | Entrada existente del pie de la sidebar; nombre del header en escritorio | Sin cambios. |
| Cerrar sesión | Entrada existente | Sin cambios; modal compartido de confirmación. |

Las tarjetas usan el lenguaje visual existente: fondo blanco, borde claro,
esquinas redondeadas, sombra suave y padding cómodo. La tarjeta primaria usa el
color de acento o un borde de acento. No se introduce un sistema de diseño nuevo.

## 7. Jerarquía y comportamiento responsive

- Móvil: una columna. Nueva venta ocupa el ancho completo y domina visualmente.
  Mis ventas y Resumen de hoy se colocan lado a lado cuando el ancho lo permite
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
| Solo `sales.create` | Nueva venta; sin Mis ventas ni resumen. |
| Solo `sales.view_own` | Mis ventas + resumen; sin Nueva venta. |
| Sin ventas válidas hoy | "Aún no has vendido hoy." Sin montos inventados. |
| Solo ventas canceladas hoy | "Aún no has vendido hoy." más "1 cancelada, no incluida". |
| Ventas válidas y canceladas | Conteo y total, más "N canceladas, no incluidas". |
| Error de la consulta del resumen | Sin cifras parciales; se muestra el error estándar de la página. Una recarga reintenta. |
| Intento pendiente o confirmado sin reconocer | Redirección a `sales:resolve_confirmation`; no se renderiza Inicio. |
| Carrito del servidor en curso | Nueva venta lo retoma; sin tarjeta separada. |
| Copia local de recuperación disponible | No se muestra en Inicio; se ofrece en el paso sin cliente de `sales:create`. |
| Sin conexión | Sin banner; la acción fallida muestra su propio error. |
| Sesión expirada | Login; la copia local sobrevive si no hubo logout. |
| Administrador | Dashboard del Administrador, no esta pantalla. |
| Superusuario técnico | `/admin/` o 403. |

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
- El gate del resumen es `user.is_active and "sales.view_own" in effective`.
  `get_effective_permissions` no vacía el conjunto de una cuenta inactiva por sí
  solo; la comprobación explícita de `user.is_active` es obligatoria.
- Una cuenta activa sin rol puede ver Inicio y el mensaje de estado vacío, pero
  no tiene permisos operativos y no puede ejecutar operaciones (Q23-A).

## 10. Carrito, copia local e intento de confirmación

| Concepto | Dónde vive | Vigencia | Autoridad | Comportamiento de Inicio |
|---|---|---|---|---|
| Sale Cart | Sesión Django | 12 horas | Servidor | No se muestra; Nueva venta lo retoma |
| Local Cart Recovery Copy | `localStorage` | 12 horas | Ninguna | No se muestra; se ofrece en `sales:create` |
| Sale Confirmation Attempt | PostgreSQL | `pending` y `confirmed` sin reconocer bloquean | Servidor | No se muestra; el hub redirige a `sales:resolve_confirmation` |
| Sale | PostgreSQL | Permanente | Servidor | No aplica |

- No existe tarjeta de "Venta en curso", "Venta pendiente", "Reintentar" ni "Ya
  revisé y no se registró".
- La copia local no guarda nombres de cliente, nombres de producto ni un total
  fiable; nunca se usa para construir la tarjeta de Inicio.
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
VENDOR_DAY_STATUSES = (Sale.Status.ACTIVE, Sale.Status.MODIFIED)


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

- Una consulta agregada; sin N+1 ni consultas por venta.
- El número de consultas no debe crecer con el número de ventas. Una prueba
  compara una venta contra cincuenta y verifica el mismo número.
- Sin consulta del resumen cuando falta `sales.view_own` o la cuenta está
  inactiva.
- El índice existente `(vendor, created_at)` cubre el acceso. No se añade un
  índice nuevo en v1. Si la medición muestra un problema, una tarea de rendimiento
  separada decide si un índice parcial está justificado.
- Esta especificación no impone un techo numérico arbitrario. La implementación
  mide la línea base actual de Inicio del Vendedor y la registra en la prueba; si
  se quiere un presupuesto numérico, se deriva de esa medición.
- Sin caché, polling, WebSocket ni auto-refresh. El resumen se recalcula en cada
  render de la página; volver a Inicio lo actualiza.

## 15. Accesibilidad

- Las tarjetas son elementos `<a>` reales, con foco visible y orden de tabulación
  natural.
- `aria-current="true"` en el ítem Inicio de la navegación.
- Los iconos decorativos son `aria-hidden="true"`; las etiquetas son texto
  visible.
- El resumen se anuncia como texto: "Resumen de hoy, 8 ventas, $ 412.000".
- La tarjeta del resumen incluye el texto visualmente oculto "Ver mis ventas de
  hoy".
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
9. Carrito del servidor vencido: el servidor lo descarta; Nueva venta abre el
   paso sin cliente.
10. Carrito de otro usuario: se invalida y se explica; no se muestra en Inicio.
11. Copia local vencida, corrupta o de otro usuario: se ignora o se elimina;
    nunca se ofrece en Inicio.
12. Falla de la consulta del resumen: sin cifras parciales; se muestra el error
    estándar de la página.
13. Múltiples pestañas: el carrito del servidor es la autoridad; la copia local
    converge al último snapshot del servidor.
14. Sesión expirada: login; la copia local sobrevive si no hubo logout.
15. Administrador: dashboard, no esta pantalla.
16. Superusuario técnico: `/admin/` o 403.
17. Permiso revocado a mitad de sesión: la siguiente carga de Inicio oculta la
    tarjeta y no ejecuta la consulta.
18. Intento bloqueante sin permiso de recuperación: se conserva la respuesta
    actual de `sales:resolve_confirmation`; esta spec no la redefine.
19. Cuenta activa sin rol: ve Inicio y el mensaje de estado vacío; Inicio no
    concede operaciones (Q23-A).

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
13. No existe tarjeta de carrito, de venta pendiente, de reintento ni de "ya
    revisé y no se registró".
14. No existen enlaces atenuados ni modal de permisos; una URL manual conserva
    la respuesta de autorización actual del backend.
15. El drawer muestra Inicio, Nueva venta, Mis ventas, Cartera de clientes,
    Productos, Mi perfil y Cerrar sesión, según permisos.
16. Inicio queda resaltado con `aria-current` / `active_nav`.
17. La marca de la sidebar enlaza a `/panel/`.
18. El dinero se renderiza como `$ 1.250`; sin decimales.
19. El resumen no añade consultas por fila y no crece con el volumen; no se
    ejecuta sin permiso.
20. No se añade ningún modelo, migración, permiso, ruta, índice ni dependencia.
21. Las pruebas existentes de permisos, propiedad, intento, carrito y copia local
    siguen pasando.
22. `docs/spec-mvp.md` no se modifica.
23. Una cuenta inactiva no recibe Inicio por HTTP: la siguiente petición se
    redirige al login. La guarda de presentación de la vista muestra el mensaje
    específico y no ejecuta la consulta del resumen si se invoca directamente;
    sus vistas y servicios de venta conservan los controles de autorización
    actuales.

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
  `docs/spec-mvp.md` sigue congelado y no se edita.
- **`.scratch/vendor-sales-surface/spec.md`** decía "No total del período" para
  la pantalla Mis ventas. Eso sigue siendo cierto: Mis ventas no tiene total de
  período. El nuevo resumen es una tarjeta de Inicio, no un total de Mis ventas.
- **ADR 0017** sigue siendo la autoridad para el Sale Cart, la Local Cart
  Recovery Copy y el Sale Confirmation Attempt. Esta pantalla no crea un
  borrador, una autoridad de carrito local ni un segundo mecanismo de
  recuperación.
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
