# SnackSales

Sistema de gestión de ventas para una microempresa de snacks. Digitaliza el proceso de venta en campo y la gestión administrativa (clientes, productos, precios, usuarios), estableciendo el comprobante digital como fuente de verdad de las ventas.

## Language

### Users and Access

**User**:
Persona con acceso al sistema (Administrador o Vendedor). Se autentica con correo y contraseña. Puede estar activa o inactiva; desactivar un usuario revoca acceso sin eliminar historial. Cada User autenticado puede editar su propio perfil (nombre y apellido) y rotar su propia contraseña en sesión desde la pantalla "Mi perfil" (`accounts:my_profile`); es una capacidad de toda cuenta activa, no un permiso del catálogo, y nunca cambia el correo, el rol ni los permisos.
_Avoid_: usuario, cuenta, empleado

**Vendor**:
User con permisos para registrar ventas en campo desde su celular. Su nombre completo es obligatorio y se muestra en los comprobantes.
_Avoid_: vendedor, vendedora

**Administrator**:
User con el control de negocio del sistema: gestiona usuarios, clientes, productos, listas de precios, permisos y consulta ventas y auditoría. Opera únicamente las superficies del Application Shell (gestión de clientes, productos, listas de precios, usuarios, auditoría y dashboard); **no** accede a Django Admin, reservado al Superusuario técnico. Representa al grupo `Administrador`.
_Avoid_: admin, administrador (en código usar `admin`)

**Superusuario técnico (Technical Superuser)**:
Cuenta operativa del despliegue, distinta del grupo de negocio `Administrador`. Es la única que accede a Django Admin (`/admin/`) y exige `is_active=True` e `is_superuser=True` (no basta `is_staff`). No usa la interfaz de negocio: las rutas del shell le responden 302 a `/admin/` (GET/HEAD) y 403 (acciones). Es un concepto técnico de operación, no un rol de negocio ni un permiso del catálogo.
_Avoid_: administrador, admin del sistema, superadmin

**Group**:
Conjunto de permisos asignado a un User. Representa el rol del usuario. Los dos Groups semilla son `Administrador` (todos los permisos del catálogo) y `Usuario general` (conjunto base). Los permisos efectivos de un User son la unión de los permisos de sus Groups y sus concesiones directas, menos las revocaciones explícitas.
_Avoid_: role, rol

**Permission**:
Acción concreta que puede activarse o desactivarse por usuario, representada como un codename (ej: `sales.create`). El catálogo se define en código (`apps/accounts/permission_catalog.py` y `apps/accounts/permissions.py`), consta de 32 codenames (los 28 originales más `inventory.view`, `inventory.adjust`, `inventory.configure` de ADR 0016 y `company.manage_logo` de ADR 0019, este último implementado en el ticket 02) y se siembra en la base por las migraciones `accounts.0003`, `accounts.0006`, `accounts.0007` y `accounts.0008` (idempotentes, bidireccionales), sin ningún sistema de permisos paralelo.
_Avoid_: permiso, derecho

**PermissionOverride**:
Marcador que revoca un Permission concreto para un User, de forma que permanece revocado aunque un Group lo conceda. Una revocación explícita siempre vence a una concesión (incluso directa); el código de resolución estatal es `PermissionState` (`effective` + `source`) en `apps/accounts/permissions.py`.
_Avoid_: override (en español), excepción de permiso

**Invitación pendiente**:
Estado derivado de un User Usuario general creado pero que aún no ha establecido su contraseña: activo (`is_active=True`) con contraseña inutilizable (`set_unusable_password()`). El listado y el detalle lo muestran como estado propio y habilita la generación del Enlace de activación. Se distingue de Inactivo: desactivar gana sobre la dimensión de contraseña, así que un User inactivo es Inactivo aunque nunca haya tenido contraseña. El valor de código es `UserStatus.PENDING_INVITATION` (`apps/accounts/services.py`).
_Avoid_: usuario sin contraseña, invitado, pendiente de alta

**Enlace de activación**:
URL absoluta de un solo uso con la que un User en Invitación pendiente establece su contraseña. Se genera con `default_token_generator` más `uidb64`/`token` de Django y apunta a `accounts:password_reset_confirm`; no hay flujo de tokens paralelo. Solo es válido mientras la cuenta esté activa: la pantalla de confirmación rechaza a un User inactivo. No se persiste ni se envía por correo (la entrega automática es Post-MVP); el Administrador lo copia desde la pantalla de activación.
_Avoid_: link de invitación, enlace de contraseña, token de activación

### Business Entities

**Client**:
Tienda de barrio o puesto de comida al que se le vende. Entidad pasiva del dominio (no inicia sesión). Siempre tiene exactamente una PriceList asignada. Se desactiva en lugar de eliminarse para preservar historial. Su NIT y su teléfono son opcionales; si se proporcionan, deben ser válidos.
_Avoid_: customer, comprador, negocio

**Phone**:
Número telefónico del Client. Opcional; cuando se proporciona, debe ser un número colombiano válido según el plan de numeración. Concepto distinto de ContactInfo.
_Avoid_: teléfono, número de contacto, contacto

**Department**:
Departamento de Colombia en el que está ubicado el Client. Opcional, pero si se informa el Municipio es obligatorio. Sus nombres provienen del catálogo DIVIPOLA y se almacenan con la grafía del catálogo. No es un libre texto.
_Avoid_: departamento (traducción en código), estado, provincia

**Municipality**:
Municipio de Colombia en el que está ubicado el Client. Opcional, pero exige un Department: el par completo debe existir en el catálogo DIVIPOLA, y hay nombres de municipio repetidos en varios departamentos (por ejemplo `LA UNIÓN`), por lo que el municipio nunca se resuelve solo. Se almacena con la grafía del catálogo. No es un libre texto.
_Avoid_: municipio (traducción en código), ciudad, pueblo, localidad

**DIVIPOLA**:
Catálogo oficial de departamentos y municipios de Colombia (Datos Abiertos Colombia, DNP), cargado en memoria al iniciar el proceso desde `apps/customers/data/divipola.csv`. Fuente única de verdad para Department y Municipality: 1.122 registros, 33 departamentos. No es tabla de base de datos ni se consulta por API.
_Avoid_: catálogo de municipios, lista de ciudades

**ContactInfo**:
Información de contacto libre del Client (texto, opcional). Nunca se interpreta ni se valida como número telefónico. Concepto distinto de Phone.
_Avoid_: info de contacto, campo de contacto

**Product**:
Snack vendible. Entidad independiente sin categorías ni variantes jerárquicas. Tiene estado activo/inactivo y foto opcional. Se desactiva en lugar de eliminarse.
_Avoid_: artículo, ítem, producto

**PriceList**:
Agrupación de precios por producto, asignable a uno o más Clients. Exactamente una PriceList está marcada como predeterminada (fallback). Cuando un producto no tiene precio en la lista del Client, se busca en la predeterminada. Tiene estado activo/inactivo y se desactiva en lugar de eliminarse (sin delete físico). La predeterminada nunca se desactiva ni se elimina; una lista asignada a Clients tampoco se desactiva sin reasignarlos antes.
_Avoid_: lista de precios, tarifa

**PriceListItem**:
Relación explícita entre PriceList y Product con un valor de precio. Un producto puede aparecer como máximo una vez en cada lista. No todo producto tiene PriceListItem en toda lista.
_Avoid_: precio de lista, entrada de precio

### Company Identity

**Company identity**:
Identidad visible de la empresa que opera el sistema: su nombre comercial, un logo opcional y un Site icon derivado. Es global para el despliegue, no por usuario, sucursal ni venta. El nombre se configura al desplegar; el logo lo administra un Administrator autorizado con `company.manage_logo`. Se muestra en la navegación, el inicio de sesión, el restablecimiento, los comprobantes y la pestaña del navegador. Los tickets 01-08 (2026-11-15/16) están implementados: nombre, logo global, página Empresa, forma editable, eliminación, encabezado de identidad de los comprobantes, poda por retención, limpieza manual de huérfanos, inspección y rasterización de SVG en el navegador y módulo «Empresa» en Auditoría.
_Avoid_: marca, branding, identidad de usuario

**Company name**:
Nombre comercial visible de la empresa. Por defecto `Snacksales`; el negocio actual usa `Snacho's`. Es distinto de `SnackSales`, nombre técnico del proyecto, y no se congela en los comprobantes. No se edita desde la interfaz en el MVP. Se normaliza al arrancar (recorte, espacios colapsados, una línea, máximo 60 caracteres) y se compone en `company_identity()`; ninguna plantilla lee `COMPANY_NAME`.
_Avoid_: nombre del sistema, nombre del proyecto, SnackSales (como identidad comercial)

**Company logo**:
Imagen opcional de la empresa, recortada a un cuadrado definitivo y almacenada en tres resoluciones (maestro 1024 sin forma, display 512 y small 128 con la forma aplicada por el servidor), bajo un singleton de UUID fijo con versiones retenidas. La vista pública es versionada y su caché nunca supera la retención; la maestra exige `company.manage_logo`. Si no existe, las pantallas muestran la inicial y los documentos solo el nombre.
_Avoid_: imagen de marca, avatar, favicon

**Site icon**:
Icono de pestaña y de pantalla de inicio de la Company identity. Se deriva del Company logo en tres variantes generadas por el servidor (PNG 32, ICO 16/32/48 y Apple Touch 180); sin logo se usa un monograma de la inicial, y si la generación falla un activo estático. Los logos existentes se completan con un backfill idempotente que no sube la versión ni cambia las fechas. Se sirve con URLs versionadas para las páginas normales y una ruta estable para las páginas de error y `/favicon.ico`, con ETag y caché acotada por la retención. No es un segundo logo ni se edita por separado.
_Avoid_: favicon como sinónimo del logo, segundo logo, icono de marca independiente

**Logo shape**:
Forma aplicada al logo: cuadrada, redondeada o circular. Es propiedad del logo; sin logo, la forma es circular.
_Avoid_: máscara, estilo de logo

**Logo fallback**:
Inicial del Company name mostrada en la pantalla cuando no hay Company logo. Nunca se imprime en documentos.
_Avoid_: logo por defecto, placeholder de logo

### Inventory *(ampliación aprobada 2026-10, ADR 0016 - modelos, ciclo de activación/desactivación, operaciones físicas manuales, deducción al registrar la venta, ajuste al modificar, restitución al anular (ADR 0021), devoluciones (generación vigente y de generación anterior) y conteos (individual y por lote, idempotentes por operación) implementados; mínimo por producto, clasificación de estados e interfaz administrativa implementados 2026-11; resto del alcance pendiente)*

**StockLevel**:
Saldo físico de un Product en el almacén central, solo mientras su control de existencias está activo. Un Product tiene como máximo un StockLevel. Se almacena como unidades enteras, mínimo 0, y siempre debe coincidir con la suma de los deltas de sus StockMovements. Desactivar el control lo congela, no lo borra, y conserva su Minimum stock level.
_Avoid_: inventario (como entidad), stock, bodega

**StockMovement**:
Entrada inmutable del libro de existencias: cada cambio físico se registra una sola vez, con su signo físico (positivo = entrada, negativo = salida), el saldo resultante, la secuencia y la generación de control a la que pertenece. Solo inserciones: nunca se edita ni se borra. Nueve tipos cerrados: venta, modificación de venta, devolución de venta, anulación de venta, entrada física, merma, corrección, inicial y ajuste por conteo.
_Avoid_: transacción de inventario, registro de stock

**Control generation**:
Ciclo de control de existencias de un Product: se abre con un conteo inicial (que puentea el saldo congelado) y se cierra al desactivar el control. El pendiente de devolución de una Venta se calcula únicamente con los movimientos de su generación vigente; una generación cerrada nunca se reabre ni se le agregan movimientos retroactivos. Las generaciones cerradas conservan la deducción anterior de la Venta, que es el cupo exclusivo de la entrada física ligada a ella.
_Avoid_: generación (solo), versión de inventario

**Physical return**:
Reingreso físico de mercancía registrado como entrada (tipo `receipt`) del StockMovement. Cuando corresponde a una Venta de la generación vigente es una `sale_return` que consume el pendiente descontado de esa Venta. Cuando corresponde a una Venta de una generación anterior de control es exclusivamente una entrada física de la generación vigente que conserva la referencia comercial de la Venta de origen: nunca se cuenta como devolución de venta, no altera el pendiente de esa Venta ni permite doble contabilización. La anulación restituye automáticamente el pendiente de la generación vigente; por eso la devolución de venta de esa misma generación queda cerrada cuando el pendiente llega a 0. El reingreso ligado de una generación anterior sigue disponible para una Venta anulada, porque la anulación no restituyó esas unidades, y la operación de inventario nunca modifica esa Venta.
_Avoid_: devolución automática, restock, reposición

**Pending deduction**:
Unidades de un Product que una Venta descontó en la generación de control vigente y todavía no devolvió: `pending = -SUM(delta)` sobre los movimientos de venta, modificación de venta, devolución de venta y anulación de venta de esa Venta en la generación vigente. Es el cupo exclusivo de la devolución de venta (`record_sale_return`); una entrada física ligada a la Venta nunca lo consume. La modificación topa sus deltas positivos en este pendiente (`max(0, min(R, P))`), de modo que no restituye unidades que la Venta nunca descontó en la generación vigente. Puede ser negativo por movimientos históricos de modificación anteriores a esa regla, o por una modificación de una Venta de generación anterior.
_Avoid_: pendiente histórico (eso es la deducción anterior), saldo pendiente

**Reentry quota**:
Cupo exclusivo de la entrada física ligada a una Venta de una generación anterior: deducción neta de esa Venta en generaciones cerradas menos las unidades ya reingresadas mediante entradas ligadas a ella, acotado por lo que la Venta todavía adeuda físicamente (pendiente vigente más ese cupo), es decir `max(0, min(prior_quota, outstanding))`. La anulación de venta forma parte de los tipos de ciclo de vida, así que al cerrarse su generación reduce la deducción anterior neta y el cupo no se infla con unidades ya restituidas. Una Venta sin deducción neta anterior no tiene cupo de reingreso y su mercancía se devuelve con la devolución de venta; una Venta cuyo cupo ya se agotó lo informa como cupo agotado.
_Avoid_: cupo de devolución (sin distinguir la puerta), pendiente

**Stock count**:
Reconteo físico de las unidades de un Product que ajusta el saldo a lo contado mediante un movimiento `count_adjustment` (delta con el signo físico; delta 0 cuando el conteo coincide con el saldo, guardado como evidencia de que alguien contó). Individual (`register_count`) o por lote (`register_batch_counts`): cada Product se procesa en su propia transacción y cada fila enviada se clasifica `applied`, `already_applied`, `conflict` o `error`; la etiqueta `operation_id` hace el reenvío idempotente por (operación, producto), de modo que un conteo repetido nunca se aplica dos veces.
_Avoid_: recuento, ajuste manual (eso es la corrección), conteo inicial (eso es la activación del control)

**Minimum stock level**:
Umbral entero (≥ 0, por defecto 0) configurado por Product que clasifica su existencia como existencia baja. Es configuración del producto, no parte del saldo ni de la generación de control: solo se define mientras el control está activo, se conserva al desactivarlo y se mantiene al reactivarlo. Un mínimo de 0 desactiva el aviso: con existencia mayor que 0 el estado es normal. Nunca crea un StockLevel por sí mismo y su cambio se audita como `STOCK_MINIMUM_LEVEL_CHANGED`, nunca como una edición genérica del producto ni como un ajuste de existencias.
_Avoid_: stock mínimo (como saldo), punto de reorden, alerta (el estado es la alerta)

**Stock state**:
Clasificación derivada de la existencia de un Product, definida una sola vez en el dominio y reutilizada por todas las superficies: `uncontrolled` (control inactivo), `out_of_stock` (control activo y existencia 0), `low` (control activo, existencia > 0 y ≤ mínimo) y `normal` (control activo y existencia > mínimo). El indicador de control activo se recibe explícitamente: `uncontrolled` nunca se infiere de una existencia 0. Un Product sin control no está agotado. Los Products comercialmente inactivos conservan su estado e historial pero no participan en contadores, badge ni disponibilidad de venta.
_Avoid_: estado de inventario, semáforo, alerta

### Sales

**Sale**:
Transacción registrada por un Vendor para un Client. Tiene estados: `active`, `modified`, `cancelled`. Se crea inmediatamente como `active` (sin borradores). El número de comprobante se genera atómicamente al crearla. El precio unitario de cada línea queda congelado al momento de la venta. Su Cliente es inmutable una vez registrada: para vender a otro Cliente se anula y se registra una nueva.
_Avoid_: venta, factur

**Venta vigente**:
Sale cuyo estado actual es `active` o `modified`. Es la población de los KPI de ventas del Dashboard y del resumen diario del Vendedor; las `cancelled` no cuentan ni suman, aunque siguen visibles en el listado administrativo y en la exportación. La exclusión se evalúa por el estado actual, así que una venta de un período anterior anulada hoy deja de contribuir a ese período.
_Avoid_: venta registrada (para KPI), ingreso, recaudo

**SaleItem**:
Línea de producto dentro de una Sale. Contiene product, quantity, unit_price (congelado) y subtotal. Los productos inactivos permanecen intactos en el historial. Una línea recién agregada mediante modificación congela el Product en ese momento. El `unit_price` congelado se aplica a todas las unidades de la línea, incluso cuando una modificación aumenta su cantidad; el aumento no recalcula ni cambia el precio unitario de la línea.
_Avoid_: detalle de venta, línea de venta

**Receipt**:
Documento digital interno generado automáticamente al confirmar una Sale. Se renderiza al leerlo, desde los Frozen Data de la venta, y es accesible por URL, optimizado para pantalla e impresión. Solo persiste su identidad: número secuencial inmutable por año (YYYY-NNNNN) y fecha de generación. Se crea en la misma transacción atómica que la Sale. Su encabezado muestra la Company identity vigente al renderizar (nombre y logo opcional, 24 mm impreso), nunca una copia congelada por venta. Si la Sale fue modificada, el comprobante lo indica y referencia la última modificación registrada en la auditoría; si además fue anulada, el estado principal es anulado y la modificación queda como referencia histórica. Una modificación no emite un comprobante nuevo.
_Avoid_: comprobante, factura

**ReceiptSequence**:
Control de secuencia de números de comprobante por año. Una fila por año con `last_number`. Se usa `SELECT ... FOR UPDATE` para seguridad ante concurrencia.
_Avoid_: secuencia, numeración

**Frozen Data**:
Copia de los datos identificativos que el comprobante necesita, capturada en la Sale o SaleItem en la misma transacción que la crea y nunca actualizada después. Cubre el nombre comercial y el nombre completo del cliente, su NIT, dirección, departamento, municipio y teléfono, el nombre completo del vendedor, y el nombre y código del producto de cada línea. Las claves foráneas originales se conservan para reportes y relaciones. Define qué es un comprobante, y por eso se decide campo por campo y no "todo lo que el maestro tenga".
_Avoid_: desnormalización, copia, caché, datos vivos

**Cancellation Reason**:
Motivo por el que una Sale pasa a `cancelled`. Es uno de un vocabulario cerrado (`error_al_registrar`, `venta_duplicada`, `cliente_rechazo`, `otro`) y cuando es `otro` la nota es obligatoria. Se registra en la Sale y en el AuditLog, porque una anulación sin motivo explicable no es auditable. Cancelar no borra: la venta, sus líneas, su total y su número de comprobante sobreviven.
_Avoid_: motivo de borrado, razón de eliminación, estado

**Cancellation Restitution**:
Restitución automática de existencias que una Venta anulada descontó y todavía no había restituido en la generación de control vigente. Se registra como un movimiento `sale_cancellation` positivo por Product, con `max(0, pendiente)`, en la misma transacción que el cambio de estado y una sola vez por Venta y Product. No restituye deducciones de generaciones cerradas, no crea deuda pendiente si el control está inactivo y no certifica el estado físico de la mercancía; una merma posterior es una operación explícita del Administrador.
_Avoid_: devolución, reposición, restock, devolución automática

**Sale Version**:
Número entero de la Sale que comienza en 1 y que el cliente de unmodified indica como la versión sobre la que está trabajando. Se incrementa solo ante un cambio real. Detecta que la pantalla quedó obsoleta, que es un problema distinto del que resuelve el bloqueo de fila: el bloqueo serializa escritores, la versión avisa que lo que se vio ya no es lo que hay. Una anulación es terminal y deliberada, por lo que no exige versión.
_Avoid_: concurrencia optimista, lock, revisión

**Sale Cart**:
Estado efímero del vendedor mientras arma una venta: el cliente seleccionado y las líneas con su cantidad. Vive en la sesión de Django y el servidor es su autoridad. Está ligado explícitamente al usuario autenticado que lo creó (el servidor verifica la propiedad antes de modificarlo o confirmarlo). No es un borrador ni una venta. Se invalida al confirmar la venta, al cambiar de cliente (con confirmación previa si hay líneas), ante una discrepancia de propiedad, al iniciar una nueva venta (con confirmación previa si hay líneas), mediante el descarte explícito desde la tarjeta «Venta en curso» de Inicio, al vencer su vigencia propia de 12 horas o mediante la lógica de recuperación definida para el flujo. El servidor exige el campo de confirmación del diálogo para reemplazar un carrito con líneas; un POST directo sin él se rechaza y el carrito permanece. La duración configurada de la sesión de Django (14 días) no es la vigencia del carrito: son plazos independientes. Lleva una clave de idempotencia que se invalida para el carrito al confirmar, de modo que un reenvío no registre dos veces la misma venta; el Sale Confirmation Attempt puede conservar esa clave para recuperar el resultado y demostrar que no hubo duplicado. En el Workspace se proyecta como la tarjeta contextual «Venta en curso» cuando hay un cliente seleccionado; esa tarjeta no es una segunda autoridad, solo una lectura del carrito del servidor con sus acciones de continuar o descartar (UIX-041).
_Avoid_: borrador, venta sin confirmar; "carrito local" solo se usa para la Local Cart Recovery Copy, nunca como sinónimo del Sale Cart

**Local Cart Recovery Copy**:
Copia local, en el dispositivo del vendedor, del último estado del Sale Cart que el servidor confirmó. Sirve solo para recuperar trabajo cuando la sesión o su cookie se pierden; no es fuente de verdad, no autoriza operaciones, no confirma ventas y no contiene datos personales, credenciales ni tokens. Tiene un TTL propio de 12 horas, independiente de la duración de la sesión de Django y de la vigencia del Sale Cart, y se limpia al cerrar sesión, al confirmar, al iniciar una nueva venta o tras un descarte explícito. Cuando el servidor marca la copia como gastada, la pantalla de selección de Client no ofrece restaurarla, aunque el `localStorage` todavía no se haya purgado. Restaurarla es una acción explícita y el servidor revalida su estructura y todas las condiciones comerciales.
_Avoid_: borrador local, venta guardada, carrito local como autoridad

**Sale Confirmation Attempt**:
Registro operativo de un intento de confirmación de venta. Identifica al actor y la clave de idempotencia, y su estado (`pending`, `confirmed`, `failed`). No contiene cliente, líneas, cantidades, precios ni totales; no es un borrador ni una venta. Sirve para resolver un resultado incierto, impedir una nueva venta mientras el resultado no esté resuelto y asociar la clave con la Sale confirmada. Solo un intento pendiente bloquea; uno confirmado es una venta cerrada y no exige reconocimiento ni bloquea la siguiente venta (UIX-070). Un intento pendiente se resuelve bajo bloqueo; uno confirmado se conserva 90 días como identificador de recuperación y uno fallido se conserva por un tiempo limitado.
_Avoid_: borrador de venta, venta pendiente, intento de borrador

**Modification Conflict Attempt**:
Estado temporal de formulario que conserva el objetivo de una modificación rechazada por conflicto de versión: cantidades, eliminaciones y productos nuevos. Vive en la sesión durante 30 minutos, no es un borrador ni una Sale y nunca se aplica automáticamente. La pantalla de revisión muestra la venta actual y el intento; solo una acción explícita reabre el formulario con la versión actual, y el servicio revalida todas las reglas. Si la venta fue anulada, si hay una línea actual que el intento no conocía o si una línea que el intento quería conservar ya no existe, no se precarga; una línea que el intento quería quitar y ya no está no bloquea la reapertura, porque el estado actual ya cumple ese extremo. Guardar con éxito, descartar explícitamente o vencer lo consumen; un nuevo conflicto reemplaza el anterior.
_Avoid_: borrador de modificación, venta pendiente, merge automático

### Operations

**AuditLog**:
Registro inmutable de operaciones sensibles. Un registro por campo modificado en UPDATE. Almacena: user, timestamp, action, entity_type, entity_id, field, old_value, new_value. Soporta acciones semánticas (ej: `SALE_CANCELLED`).
_Avoid_: auditoría, log de auditoría

**Price Resolution**:
Proceso de determinar el precio aplicable a un Product para un Client en el momento de una Sale. Busca en la PriceList del Client; si no existe, busca en la PriceList predeterminada; si tampoco, el producto no está disponible para ese Client. En el flujo de Nueva venta, se distingue entre *precio vigente (current price)* - el resuelto por el dominio en ese momento - y *precio aceptado (accepted price)* - el último precio mostrado al vendedor por línea, almacenado en el carrito de sesión. Al confirmar, se comparan ambos sin avanzar la referencia; si difieren, no se registra la venta y se muestra la diferencia por línea (anterior → nuevo) junto con el total actualizado, solicitando una reconfirmación explícita para registrar con los precios vigentes. La misma distinción rige las líneas nuevas de una modificación: el precio mostrado al agregarlas es la referencia, se compara con el precio vigente antes de guardar y, si difiere, la modificación no se aplica hasta que el vendedor acepte explícitamente los precios actuales; las líneas existentes conservan su precio congelado y no participan.
_Avoid_: resolución de precio, lookup de precio

### Presentation

**Application Shell**:
Estructura visual persistente definida en `templates/base.html` que contiene sidebar, header y `#main-content`. Todas las páginas autenticadas extienden este shell. HTMX reemplaza únicamente `#main-content` durante la navegación interna; la sidebar y el header permanecen en el DOM. Se define en ADR 0006.
_Avoid_: layout, plantilla base

**SidebarGroup**:
Agrupación de navegación en la sidebar. Contiene un `label` (nombre de la categoría, `None` para navegación plana del Vendor) y una tupla de `NavItem`s. La sidebar del Administrator tiene múltiples SidebarGroups con categorías (GENERAL, VENTAS, CATÁLOGO, CLIENTES, ADMINISTRACIÓN). La sidebar del Vendor tiene un solo SidebarGroup sin categoría. Devuelto por `sidebar_groups_for()`.
_Avoid_: grupo de navegación, sección de sidebar

**NavItem**:
Elemento de navegación en la sidebar. Contiene `codename` (permiso del catálogo), `label` (texto visible en español), `url_name` (nombre de URL de Django), `icon` (referencia al Heroicons SVG, metadata estática) y `category` (categoría para agrupamiento en la sidebar del Administrator, `None` para items sin categoría). Definido en `apps/accounts/navigation.py`.
_Avoid_: item de navegación, entrada de menú

**Dashboard**:
Página post-login del Administrator (`/panel/`). Es el hub por rol: la ruta y el URL name (`accounts:dashboard`) son únicos para todos los Users de negocio; el contenido divide en Dashboard (membresía del Group `Administrador`) y Workspace (el resto). El Superusuario técnico no usa este hub: se despacha a `/admin/` (ADR 0014). El acceso al hub - incluida la entrada «Dashboard» de la sidebar - es una decisión de rol, no de permiso: un Vendor con un permiso adicional nunca ve métricas agregadas, y un Administrador sin `sales.view_all` conserva el acceso al Dashboard. Dentro del Dashboard, cada sección de datos obedece a los permisos efectivos: sin el permiso correspondiente la sección no se calcula ni se muestra. Se implementa en `apps/accounts/navigation.py` + `views.py`; la agregación de métricas vive en `apps/reports/services.py`.
_Avoid_: home, home del admin; «Inicio» es la etiqueta del Workspace del Vendedor, no del Dashboard

**Workspace**:
Página post-login de la rama no-Administrador (`/panel/`, `accounts:dashboard`), etiquetada «Inicio» en la interfaz. Muestra tres accesos principales resueltos por permisos efectivos: Nueva venta (`sales.create`), Mis ventas (`sales.view_own`) y Resumen de hoy (`sales.view_own`), más un saludo con el nombre completo. Cuando el Sale Cart del servidor tiene un cliente seleccionado, inserta antes de Nueva venta una tarjeta contextual «Venta en curso» con el cliente, la cantidad de productos y el total aproximado, y las acciones Continuar y Descartar (UIX-041); la tarjeta solo se lee con `sales.create` y el carrito sigue siendo la única autoridad. Si el borrador tiene líneas, Nueva venta (en la tarjeta y en la sidebar) pide confirmación antes de iniciar otra venta, y mientras exista un borrador la tarjeta cede su borde azul y su icono al gris neutro para que Continuar sea la única acción primaria (UIX-065). La sidebar muestra un punto ámbar junto a Nueva venta y anuncia «venta en curso» en su nombre accesible; el indicador se calcula solo desde la sesión, sin consultas, y las mutaciones parciales del carrito lo actualizan por OOB junto con la guarda de Cambiar (UIX-067). Los avisos de esta rama se muestran debajo del saludo; el éxito de descarte se auto-oculta a los 4 segundos y puede cerrarse, mientras errores y advertencias permanecen (UIX-066). Volver a Inicio con el botón Atrás revalida la URL en lugar de confiar en la instantánea del historial, y el modal o drawer abiertos se cierran antes de navegar y antes de guardar esa instantánea (UIX-068). Cartera de clientes y Productos siguen en la navegación persistente (sidebar en escritorio, drawer en móvil). Un User sin permisos ve un mensaje de cuenta sin permisos. Una cuenta inactiva se redirige al login en su siguiente petición; la vista conserva además un mensaje específico de cuenta inactiva como guarda de presentación. Se mantiene como landing page; la sidebar complementa la navegación, no la reemplaza.
_Avoid_: home, escritorio del vendedor; «Inicio» es la etiqueta visible, no un término de dominio

**Resumen personal del día**:
Indicador compacto de la pantalla de Inicio del Vendedor. Muestra la cantidad de ventas válidas del día (Activas y Modificadas, por `created_at` en `America/Bogota`) y el monto total vendido. Las ventas Canceladas creadas ese mismo día no suman; se informan como nota complementaria cuando existen. Es estrictamente personal: no es un reporte, un dashboard ni una métrica del negocio, y no incluye clientes distintos, productos vendidos, promedios, comparaciones, rankings ni datos de otros vendedores.
_Avoid_: dashboard del vendedor, métricas del vendedor, resumen de ventas del negocio

**Período del dashboard**:
Ventana temporal que selecciona el Administrator en el Dashboard: `hoy`, `últimos 7 días` o `este mes` (predeterminado). Solo las métricas de ventas responden al período; los conteos de Clients y Products activos son instantáneos. Todos los intervalos son semiabiertos (inicio incluido, fin excluido) en la zona horaria del negocio (`America/Bogota`, que es la zona activa de Django: se declara una sola vez en `settings.TIME_ZONE` y el código usa las utilidades locales de Django, sin fijar la zona a mano), y cada período se compara con su período anterior equivalente (día calendario anterior, 7 días inmediatamente anteriores, o los días equivalentes del mes anterior según el día del mes). La pantalla declara esas dos reglas una sola vez, en una leyenda discreta junto a los períodos: no incluye ventas anuladas y la variación compara contra el período anterior equivalente; las tarjetas no repiten la aclaración (UIX-105; enmienda 2026-11-19, ADR 0021).
_Avoid_: filtro de fecha, rango de fechas, ventana libre

**Valor promedio por venta vigente**:
Importe total del período dividido por la cantidad de ventas vigentes (`active` o `modified`) de ese mismo período. Se muestra «—» cuando no hay ventas; el redondeo es solo de presentación. La tarjeta muestra además su propia variación contra el promedio del período anterior equivalente cuando esa base existe; sin ventas en el período anterior, la línea dice «Sin datos del período anterior» y no inventa una cifra (UIX-107). Nunca significa ingreso promedio neto ni dinero recaudado.
_Avoid_: ticket promedio, ticket medio, average ticket

**Tendencia**:
Serie diaria del importe asociado a las ventas vigentes (`active` o `modified`) y de la cantidad de ventas vigentes de cada día, que el Dashboard muestra para los períodos «Últimos 7 días» y «Este mes»; no se muestra para «Hoy» ni el día 1 de un mes, cuando «Este mes» aún abarca un solo día (un solo punto no es una tendencia). Se dibuja como gráfica de barras interactiva alimentada por el servidor: cada columna es un área clicable completa, con cursor de mano y realce al pasar el puntero, y seleccionar un día oscurece su barra y llena el panel inferior con la fecha, el importe exacto, la cantidad de ventas vigentes y un enlace al listado administrativo filtrado por ese día. La cantidad y el importe cubren el mismo conjunto de ventas vigentes y salen de la misma consulta agrupada. Una tabla de datos equivalente, con una fila y un enlace por día, es la representación completa y el camino de teclado; seleccionar una fila no actualiza el panel. No representa ingresos netos ni dinero efectivamente recaudado; los días sin ventas valen cero, y ese cero se muestra tanto en el importe como en la cantidad. La presentación interactiva está aprobada en ADR 0020. Al 2026-11-18 los tickets 01-05 están implementados y la aceptación integral en navegador se ejecutó con evidencia (conteo diario, gráfica de barras con Chart.js 4.6.1 vendorizado, tooltip HTML externo acotado a la región de la gráfica, tabla accesible con un enlace por día, panel de detalle anunciado con enlace al listado filtrado, etiquetas permanentes de máximo/último/seleccionado con prioridad de colisión en todos los anchos, resumen máximo/último conservado como texto solo para tecnología asistiva -sin duplicar la línea bajo el eje-, refinamientos móviles con respeto a `prefers-reduced-motion`, y degradación completa: la región y el panel solo aparecen con un runtime disponible, un `<noscript>` remite a la tabla y un runtime fallido muestra el respaldo). UIX-105 homologó las tarjetas blancas del Dashboard, dejó una sola leyenda de inclusión de anuladas junto a los períodos y retiró las repeticiones de esa aclaración en encabezados y notas. El SVG generado en servidor ya fue retirado.
_Avoid_: gráfico de ventas, chart, sparkline, time series

**Ventas vigentes del día**:
Cantidad de Sales cuyo `created_at` cae en un día local del período de la Tendencia y cuyo estado actual es `active` o `modified`. Es la misma población que el importe diario: ambas salen de la misma fila agrupada, de modo que no pueden representar conjuntos distintos. Una venta modificada cuenta una vez con su total actual; una venta anulada no cuenta ni suma, aunque sigue visible en el listado administrativo y en la exportación. No significa ingresos ni dinero recaudado.
_Avoid_: ventas registradas (como KPI), ventas efectivas, ticket, número de clientes

**Ranking del dashboard**:
Lista corta (top 5) que el Dashboard muestra para el período seleccionado, con la misma ventana y el mismo conjunto de ventas vigentes (`active` + `modified`) que las cifras de ventas. Dos rankings: vendedores (por importe, cada fila enlaza a la lista de ventas administrativa filtrada por vendedor y fechas; un vendedor desactivado se muestra sin enlace) y productos (por unidades, con importe como desempate; no existe filtro por producto, así que la única salida de una fila es el catálogo, solo para quien tiene `products.view`).
_Avoid_: leaderboard, tabla de posiciones, chart de vendedores

**Gestión de clientes (Client Management)**:
Superficie administrativa de gestión de Clients dentro del Application Shell (ADR 0007): listado (`customers:admin_list` → `/clientes/gestion/`), detalle, creación y edición como páginas completas, y toggle de estado Activo/Inactivo mediante un modal HTMX (`customers:toggle_status`). Independiente de la Cartera de clientes; es la interfaz principal que reemplazó el CRUD de Django Admin para Clients (que sigue registrado solo como consola técnica, exclusiva del Superusuario técnico; ADR 0014).
_Avoid_: crm de clientes, panel de clientes, clients admin

**Cartera de clientes (Client Cartera)**:
Superficie de consulta de Clients orientada al Vendor (`customers:list` → `/clientes/`). Mobile-first, es un directorio de consulta en ruta: lista los Clients activos con búsqueda reactiva y teléfono accionable, sin iniciar ventas ni exponer la estructura de PriceLists. Nueva venta es el único punto de entrada transaccional (BUG-060 / UIX-060). Independiente de la Gestión de clientes, aunque ambas representan la misma entidad Client.
_Avoid_: listado de clientes, agenda de clientes

**Gestión de productos (Product Management)**:
Superficie administrativa de gestión de Products dentro del Application Shell (ADR 0008): listado en cuadrícula de tarjetas (`products:admin_list` → `/productos/gestion/`), detalle, creación y edición como páginas completas, y toggle de estado Activo/Inactivo mediante el modal de estado compartido (`products:toggle_status`). Independiente del Catálogo de productos; es la interfaz principal que reemplazó el CRUD de Django Admin para Products (que sigue registrado solo como consola técnica, exclusiva del Superusuario técnico; ADR 0014). No muestra precios: pertenecen al dominio de Pricing.
_Avoid_: admin de productos, catálogo admin, products admin

**Catálogo de productos (Product Catalog)**:
Superficie de consulta de Products orientada al Vendor (`products:list` → `/productos/`). Lectura de productos activos sin administrar el catálogo. Independiente de la Gestión de productos, aunque ambas representan la misma entidad Product.
_Avoid_: listado de productos, gestor de productos

## Rules

- A Client always has exactly one PriceList assigned (never null).
- The unit_price in a SaleItem is frozen at the moment of sale; it does not change if PriceLists are modified later.
- The identifying data a Receipt displays is Frozen Data: later changes to a Client, Vendor or Product never alter an already-issued Receipt (ADR 0010).
- A Receipt is rendered when it is requested, never stored as pre-rendered HTML.
- Money is whole Colombian pesos end to end; no amount anywhere carries cents.
- A Sale's Client is immutable after registration; changing Client means cancelling and registering a new Sale.
- A Sale always has at least one SaleItem; removing the last line is a cancellation, not a modification.
- A modification never changes a line's unit_price, and never increases the quantity of a Product that has since been deactivated.
- A modification that changes nothing is not a change: it does not move the status, does not increment the Sale Version, and writes no AuditLog.
- Cancelling is terminal and read-only for everyone, restitutes the current-generation pending deduction once per Sale and Product, and never deletes the Sale, its items, its total or its receipt number (ADR 0021).
- A Sale cannot be created without an associated Client.
- A Product without a resolvable price (neither in the Client's list nor in the default list) cannot be included in a Sale for that Client.
- A Vendor can only modify or cancel Sales where they are the registered vendor; an Administrator may act on any Sale.
- A quantity is between 1 and 999; 1 is a data-integrity floor enforced by the database, 999 is a business rule enforced by the service.
- Deactivating a Product or Client preserves all historical Sale data intact.
- The default PriceList is always active and can never be deactivated or deleted; it stops being default only by explicit promotion through set_default_pricelist.
- A PriceList assigned to one or more Clients cannot be deactivated; Clients are never reassigned automatically.
- At most 5 PriceLists can be active at once (the default counts toward the cap); reactivating a deactivated PriceList requires an available slot.
- Deactivating a User does not invalidate existing sessions.
- A Sale always generates a Receipt atomically in the same transaction; a Sale without a Receipt cannot exist.
- The effective permissions of a User are (Group permissions union direct grants) minus explicit revokes; a revoke always wins, even over a direct grant.
- The Technical Superuser and the business `Administrador` are distinct principals: only the former reaches Django Admin, and the latter operates only the Application Shell surfaces.
- Explicitly granting a permission clears any standing revoke; restoring removes both the direct grant and the revoke.
- A non-superuser Administrator can never revoke their own `users.permissions` (management would strand the account).
- A Client's NIT and phone are optional; when provided, each must be valid (NIT: correct verification digit; phone: valid Colombian number). An invalid value rejects the save; there is no "save with warning".
- A Client's Department and Municipality are optional but not independent: a Municipality requires a Department, and the pair must exist in DIVIPOLA. Both are stored with the catalog's own spelling.
- A Municipality is never resolved on its own; 67 municipality names in DIVIPOLA belong to more than one Department.
- A Vendor's **Recent clients** are, for the Nueva venta flow, up to 5 distinct active clients to whom that vendor made their own non-cancelled sales, ordered by the most recent such sale. They are shown only with the client search box empty, never include inactive clients or cancelled sales, and are removed from the full alphabetical list so no client appears twice. With the search box empty, the rest of the active clients are listed below the recents in alphabetical order, so the Vendor can start a sale without typing (BUG-036 / UIX-036, 2026-11 amendment).
- The **Cartera de clientes** is a read-only directory: it never starts a Sale. Its Client card offers a `tel:` link when a phone exists and no quick-sale action; Nueva venta is the one transactional entry point (BUG-060 / UIX-060, 2026-11).
- The Nueva venta selector and the Cartera de clientes render **different Client cards on purpose** (UIX-061): the selector is compact for fast identification (business name, optional code pill, owner's short name, municipality and NIT base), while the directory is the full contact sheet (optional code and NIT with check digit, full owner name, full location, contact notes and a `tel:` action). Every optional field is omitted when empty. Visible phones gain a space after the country code (`+57 3147162295`) while the `tel:` href keeps the canonical E.164 value.
- The **Cartera de clientes search** covers business name, owner names, code, address, municipality and department; NIT stays excluded (ADR 0007). Location names are displayed in Spanish title case (`Santa Rosa de Cabal`), not the catalog's sustained uppercase. Directory rows top-align their icons and use a readable gray contrast (UIX-062).
- A StockLevel's quantity always equals the sum of its StockMovement deltas; the movement ledger is append-only, and a divergent balance is repaired only by an explicit, audited recomputation - never automatically (ampliación aprobada 2026-10, ADR 0016).
- Stock movements carry the sign of the physical change, not of the business event, and exist only within a control generation; sales made while control was inactive generate no movements, and reactivation requires a fresh physical count that bridges the frozen balance (ADR 0016).
- Cancelling a Sale restitutes the current-generation pending deduction as a positive `sale_cancellation` movement, once per Sale and Product and atomically with the status change; it never restitutes closed-generation deductions and writes nothing when control is inactive (ADR 0021).
- A cancellation's modification sibling is capped: a positive `sale_modification` delta is applied as `max(0, min(R, P_g))`, so it never restocks units the Sale never deducted in the current generation and never drives the pending negative. Negative deltas keep their physical availability check (ADR 0021).
- A cancelled Sale does not contribute to the current sales KPIs: the dashboard cards, trend and rankings use `active` + `modified` only. The Administrator sales list and the export keep every status as a historical record (ADR 0021).
- A physical return linked to a Sale from a previous control generation is exclusively an entry of the current generation that keeps the commercial origin reference: it is never a sale_return, never alters that Sale's pending, and never double-counts (ADR 0016).
- The two return doors have independent quotas: `record_sale_return` consumes only the pending of the current generation (which a cancellation restitutes to zero), and the linked entry consumes only the prior-generation reentry quota, capped by what the Sale still owes physically. Neither door may spend the other's units, in any order (ADR 0016, precision 2026-10; ADR 0021).
- Manual inventory writes require the Administrator's inventory catalog permissions; sale-derived movements ride on the existing sale permissions, and availability shown to the Vendor is informational - the server re-validates at confirmation (ADR 0016).
- A Product whose control is inactive has state `uncontrolled`: its balance is unknown to the system, not zero, and it is never counted as out of stock (ampliación aprobada 2026-11, ADR 0016).
- The minimum stock level is product configuration, not balance or generation state: it is only set while control is active, is preserved by deactivation and kept by reactivation, and a minimum of 0 never produces `low`. A change is audited as `STOCK_MINIMUM_LEVEL_CHANGED` in the same transaction (ADR 0016, precisión 2026-11).
- Commercially inactive Products keep their balance, state and movement history, but are excluded from alert counters, the sidebar badge and Vendor availability (ADR 0016, precisión 2026-11).
- Vendor availability never reserves units: the balance can change after it is shown, and the sale service re-validates at confirmation (ADR 0016, precisión 2026-11).
- The Receipt shows the current Company identity; it is not Frozen Data. The Sale freezes Client, Vendor and Product data only (ADR 0019).
- The Company name is deployment configuration; the Company logo is a single global asset managed with `company.manage_logo` and no parallel write path. A logo change is audited as `COMPANY_LOGO_UPDATED` per changed field; the name is not audited.
- Without a Company logo, screen chrome shows the Logo fallback and documents show only the Company name. The Logo shape is a property of the logo and is circular when there is no logo.
- The Company logo served to users is always a server-re-encoded raster image; an SVG is never stored or served. The cache lifetime announced for a logo version never exceeds its retention.
- The Site icon is derived from the current Company logo and is not a second identity. Its versioned URLs are immutable; the stable route and `/favicon.ico` use an ETag over the exact representation, and a fallback caused by a database or storage error is never cached as if it were the current logo. Without a logo, the monogram is the intended representation, not a failure.
