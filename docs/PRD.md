# PRD — Sistema de Ventas para Microempresa de Snacks

**Versión:** 1.0
**Estado:** Borrador para revisión
**Fecha:** 2026-08-23

---

## 1. Información del producto

**Nombre comercial:** `Snacksales` por defecto, configurable por despliegue mediante `COMPANY_NAME`; el negocio actual usa `Snacho's`. `SnackSales` es el nombre técnico del proyecto y no se muestra como identidad comercial. *(Enmienda datada 2026-11-15, ADR 0019.)*

**Descripción:**
Sistema de gestión de ventas para una microempresa dedicada a la venta de snacks (inicialmente papas) a tiendas de barrio y puestos de comida. Permite a los vendedores registrar ventas en campo desde el celular, generar comprobantes internos, y al administrador gestionar clientes, productos, listas de precios, usuarios y consultar la información de ventas.

**Problema que resuelve:**
Actualmente el negocio opera con facturación física informal, sin un formato estandarizado, lo que dificulta llevar un control confiable de ventas, precios diferenciados por cliente y contabilidad. No existe ningún sistema digital de respaldo; el papel es la única fuente de verdad, con los riesgos de pérdida, error y falta de trazabilidad que eso implica.

**Objetivo:**
Digitalizar el proceso de venta en campo y la gestión administrativa asociada (clientes, productos, precios, usuarios), estableciendo el comprobante digital como la única fuente de verdad de las ventas, y sentando una base de datos consultable para contabilidad y futuros reportes/dashboards.

**Usuarios objetivo:**
- Vendedores que visitan tiendas de barrio y puestos de comida para vender snacks.
- El administrador/propietario del negocio, que gestiona clientes, productos, precios, usuarios y consulta la información de ventas.

---

## 2. Contexto del negocio

El negocio es una microempresa que vende snacks (inicialmente papas) a otros negocios pequeños: tiendas de barrio y puestos de comida. La dinámica comercial es de **venta por ruta**: el vendedor visita físicamente al cliente, ve qué necesita, y le vende en el momento con el producto que lleva consigo. No existen pedidos anticipados ni reservas.

El pago es siempre inmediato (efectivo en el momento de la venta); si el cliente no paga, no se entrega producto. No existe hoy crédito, fiado ni consignación, en parte por las limitaciones del proceso manual actual.

El negocio maneja precios diferenciados por cliente, agrupados en **listas de precios** que el administrador arma según criterio propio (por ejemplo, zona geográfica o poder adquisitivo del negocio cliente), sin fórmulas automáticas.

Actualmente la escala es pequeña (bajos cientos de clientes y ventas, menos de 30 vendedores), pero existe la intención —sin plan concreto ni plazo definido— de que el software eventualmente evolucione hacia un producto comercializable a otros negocios similares.

---

## 3. Objetivos

### Objetivos principales

1. Permitir a los vendedores registrar ventas en campo de forma rápida desde el celular.
2. Establecer el comprobante digital generado por el sistema como única fuente de verdad de las ventas, reemplazando el papel informal.
3. Permitir al administrador gestionar clientes, productos, listas de precios y usuarios de forma centralizada.
4. Aplicar automáticamente el precio correcto a cada producto según la lista de precios del cliente, incluyendo un mecanismo de respaldo (lista predeterminada) cuando falte un precio específico.
5. Dejar una base de datos de ventas consultable, como fundamento para contabilidad y futuros reportes/dashboards.

### Objetivos secundarios

1. Sentar las bases de un sistema de permisos flexible que permita, en el futuro, granularidad de acciones por usuario sin rediseñar el modelo.
2. Registrar auditoría de operaciones sensibles (cambios en ventas, precios, permisos, etc.) para control interno.
3. Mantener el diseño lo suficientemente simple y desacoplado como para no bloquear una eventual evolución hacia comercialización a otros negocios (sin implementarla ahora).

---

## 4. Alcance

### Incluido en MVP

- Autenticación con correo electrónico y contraseña, con recuperación de contraseña.
- Gestión de usuarios (alta, desactivación) por parte del Administrador.
- Sistema de permisos por usuario, con conjunto base según rol y ajustes individuales por el Administrador.
- Gestión de clientes (alta, edición, activar/desactivar).
- Gestión de productos (alta, edición, activar/desactivar), sin categorías ni variantes jerárquicas.
- Gestión de listas de precios, incluyendo una lista predeterminada que actúa como fallback.
- Asignación obligatoria de una lista de precios a cada cliente.
- Registro de ventas desde el celular: selección de cliente registrado (por búsqueda ampliada o eligiéndolo de la lista precargada de clientes activos, con los recientes primero), productos con precios resueltos automáticamente, cálculo de totales, reconfirmación explícita si un precio cambió antes de confirmar, y confirmación.
- Modificación y anulación de ventas (vendedor solo sobre las propias; administrador sobre todas), sin eliminación física de registros.
- Generación de comprobante digital interno por cada venta (sin validez fiscal/DIAN).
- Consulta de ventas con filtros básicos (fecha, cliente, vendedor) y totales.
- Registro de auditoría de operaciones sensibles (quién, cuándo, qué cambió).
- Control de existencias central por producto (saldo + libro de movimientos inmutable), activable por el Administrador, con descuento al confirmar ventas, devoluciones explícitas, entradas/mermas/ajustes manuales auditados, mínimo de existencias por producto y disponibilidad informativa para el Vendedor. *(Enmienda datada 2026-10, ADR 0016: aprobada por el propietario del producto y parte del alcance del MVP. Enmienda datada 2026-11: se aprueban el mínimo por producto y la clasificación centralizada de estados, y se registra la especificación de interfaz `docs/ui-specs/inventory-admin.md`, **pendiente de revisión final del responsable del producto**; los servicios, migraciones y pantallas fueron autorizados e implementados por tickets. Actualización datada 2026-11: la implementación está completada; la revisión final del responsable del producto sigue pendiente.)*
- Identidad de la empresa: nombre comercial configurable por despliegue y logo global opcional administrado por el Administrador autorizado, con recorte cuadrado, formas cuadrada/redondeada/circular, fallback de inicial en pantalla y nombre en documentos. Se muestra en la navegación, el inicio de sesión, las pantallas de restablecimiento y los comprobantes. *(Enmienda datada 2026-11-15, ADR 0019; especificación en `docs/ui-specs/company-identity.md`.)*
- Site icon derivado del logo (PNG 32, ICO 16/32/48 y Apple Touch 180), con monograma/fallback, backfill para logos existentes y caché por versión; y páginas de error propias 400/403/404/500 y CSRF, sesión expirada en HTMX, raíz `/` con despacho por rol y `LOGIN_URL` corregido. *(Enmienda datada 2026-11-23, ADR 0022; especificaciones en `docs/ui-specs/company-identity.md` y `docs/ui-specs/error-pages.md`.)*
- Interfaz responsive: optimizada para celular (vendedores) y para escritorio (administrador).
- Pantalla de inicio del Vendedor con tres accesos principales (Nueva venta, Mis ventas y Resumen de hoy), una tarjeta contextual «Venta en curso» cuando existe un Sale Cart del servidor con cliente seleccionado, y un resumen personal del día (cantidad y monto de ventas válidas; las canceladas no suman). *(Enmienda datada 2026-11; especificación en `docs/ui-specs/vendor-home.md`. Enmienda datada 2026-11-12, BUG-041 / UIX-041: se incorpora la tarjeta «Venta en curso» con continuar/descartar.)*

### Post-MVP

- Precios especiales/individuales por cliente y producto (overrides sobre la lista de precios).
- Envío automático de comprobantes por WhatsApp o correo electrónico.
- ~~Dashboards visuales y reportes avanzados (más allá de listados con filtros y totales).~~ **(Enmienda datada 2026-10:** una primera ampliación del Dashboard del Administrador -selector de período, comparación con el período anterior, tendencia diaria en SVG generado en servidor, rankings top 5 y autorización por sección- fue aprobada por el propietario del producto y forma parte del alcance del MVP; ver la sección 16 y `docs/spec-mvp.md`. Permanecen fuera de alcance las bibliotecas de gráficos, salvo la tendencia del Dashboard aprobada el 2026-11-18 (ADR 0020), que adopta Chart.js vendorizado; el JavaScript de cliente para gráficos que no sea ese runtime, los rangos de fechas personalizados, el auto-refresh y el resto de analítica avanzada. La prohibición general de bibliotecas deja de aplicar a esa capacidad, no al resto.**)**
- Revisión de límite de tiempo para modificar/anular ventas, si el negocio lo solicita.
- Posible manejo de crédito/fiado y cuentas por cobrar, si el negocio decide adoptarlo.
- Definición y aplicación de un formato de códigos con prefijos para clientes, productos, listas, etc.
- Edición del nombre comercial desde la interfaz; el MVP lo mantiene como configuración de despliegue.
- Múltiples logos, sucursales o identidad por usuario.

### Fuera de alcance

- Facturación electrónica con validez fiscal ante la DIAN (numeración autorizada, resolución de facturación, firma digital).
- ~~Gestión de inventario, stock o producción.~~ **(Enmienda datada 2026-10, ADR 0016:** el control de existencias central por producto dejó de estar fuera de alcance y ahora forma parte del MVP (ver FR-035 a FR-044 y BR-027 a BR-034). Permanecen fuera de alcance la producción, el inventario por ubicación/vehículo/vendedor, las reservas de stock y la previsión de demanda. Precisión datada 2026-11: la interfaz administrativa de inventario está especificada en `docs/ui-specs/inventory-admin.md` y su implementación requiere autorización separada; las pantallas de devolución quedan fuera de la primera versión.**)**
- Modo offline con sincronización posterior (descartado deliberadamente por riesgo de conflictos de concurrencia entre vendedores).
- Arquitectura multi-tenant / comercialización a otros negocios (es visión a largo plazo, no un requisito actual).
- Impresión física de comprobantes (impresoras portátiles/bluetooth).
- Sistema de categorías o variantes jerárquicas de productos.
- Integraciones con pasarelas de pago, bancos o sistemas contables externos.
- Servicio de media para fotos de producto en producción, páginas de error 502/503/504/413 y páginas personalizadas de 405. El diseño de partida de media/proxy está documentado en ADR 0022; no forma parte de la iniciativa de Site icon/páginas de error.

---

## 5. Actores y roles

### Administrador

**Descripción:** Usuario con control de negocio del sistema. Es quien gestiona la operación administrativa del negocio. Opera exclusivamente la interfaz de negocio (Application Shell); no accede a Django Admin, reservado a la cuenta técnica de superusuario (ADR 0014).

**Responsabilidades:**
- Crear, editar y desactivar usuarios (vendedores).
- Configurar permisos individuales por usuario.
- Gestionar clientes (alta, edición, activación/desactivación).
- Gestionar productos (alta, edición, activación/desactivación).
- Crear y gestionar listas de precios, incluyendo la lista predeterminada.
- Asignar listas de precios a clientes.
- Consultar y filtrar todas las ventas del sistema.
- Modificar o anular cualquier venta.
- Gestionar las existencias: activar/desactivar el control, registrar entradas, mermas, correcciones y conteos, definir mínimos y comprobar la integridad del libro. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11.)*
- Consultar registros de auditoría.

**Permisos:** Acceso completo por defecto a todos los módulos.

**Restricciones:**
- No accede a Django Admin (`/admin/`), que queda reservado al Superusuario técnico (ADR 0014). Opera solo las superficies de negocio del Application Shell.
- *(Pregunta abierta: si existen operaciones que ni siquiera el administrador debería poder realizar bajo ciertas condiciones — no fue explorado en la entrevista; se documenta como pregunta abierta, no como ausencia confirmada de restricciones).*

### Superusuario técnico (cuenta de operación)

**Descripción:** Cuenta técnica de operación del despliegue, distinta del rol de negocio Administrador. Es la única que accede a Django Admin (`/admin/`) y requiere `is_active=True` e `is_superuser=True` (no basta `is_staff`). No opera la interfaz de negocio.

**Responsabilidades:**
- Operación y mantenimiento técnico a través de Django Admin.
- Gestión de las cuentas de Administrador y de sus privilegios.

**Permisos:** Acceso a Django Admin. No es un rol de negocio ni un permiso del catálogo.

**Restricciones:**
- No accede a las superficies de negocio del Application Shell: las rutas de negocio le responden `302` a `/admin/` (GET/HEAD) o `403` (acciones), sin ejecutar la vista ni producir efectos secundarios (ADR 0014).

### Usuario general (Vendedor)

**Descripción:** Empleado que visita clientes en campo y registra las ventas desde su celular.

**Responsabilidades:**
- Consultar/buscar clientes existentes.
- Consultar productos y sus precios (resueltos según la lista de precios del cliente seleccionado).
- Registrar ventas y generar comprobantes.
- Modificar o anular únicamente las ventas que él mismo registró.

**Permisos:** Conjunto de permisos base activado por defecto, ajustable individualmente por el Administrador. En el MVP, el conjunto base cubre: lectura de clientes, lectura de productos/precios, creación de ventas propias, edición/anulación de ventas propias.

**Restricciones:**
- No puede crear ni editar clientes, productos, listas de precios ni usuarios.
- No puede modificar ni anular ventas registradas por otros vendedores.
- No tiene límite de tiempo para anular/modificar sus propias ventas (regla consolidada en BR-008 y en el ciclo de vida de la venta, ADR 0005; solo el negocio podría pedir revisarla).

### Cliente (tienda / puesto de comida)

**Descripción:** No es un usuario del sistema (no inicia sesión). Es la entidad a la que se le vende: una tienda de barrio o puesto de comida gestionado por el Administrador. Cada cliente tiene un **nombre comercial** (nombre del establecimiento) y los datos del **propietario o persona de contacto** (nombres y apellidos).

**Responsabilidades:** N/A (entidad pasiva del dominio, no actor con acceso al sistema).

**Permisos:** N/A.

**Restricciones:** N/A.

*Nota: durante la entrevista no se identificaron otros actores (propietario separado del administrador, contador, repartidor, proveedor, etc.). Se documenta como confirmado que, por ahora, los únicos actores de negocio son Administrador, Usuario general y Cliente (pasivo); a ellos se suma la cuenta técnica de Superusuario, que no es un rol de negocio. La separación entre el Superusuario técnico y el rol Administrador se documenta en ADR 0014 y en `CONTEXT.md`.*

---

## 6. Casos de uso

### UC-001 — Registrar venta

- **Actor:** Usuario general (vendedor)
- **Precondiciones:** El vendedor tiene sesión iniciada; existe al menos un cliente activo con lista de precios asignada; existe al menos un producto activo con precio resoluble (en la lista del cliente o en la lista predeterminada).
- **Flujo principal:**
  1. El vendedor busca y selecciona un cliente registrado.
  2. El sistema muestra los productos disponibles con el precio resuelto según la lista de precios del cliente (o la lista predeterminada como fallback).
  3. El vendedor agrega uno o más productos con sus cantidades.
  4. El sistema calcula el total de la venta.
  5. El vendedor confirma la venta.
  6. El sistema registra la venta y genera el comprobante digital asociado.
- **Flujos alternativos:**
  - 3a. El vendedor busca un producto por nombre o código.
  - 2a. Un producto no tiene precio ni en la lista del cliente ni en la predeterminada → el sistema no lo muestra como disponible para ese cliente.
  - 5a. El precio vigente de una línea difiere del último mostrado → el sistema no registra la venta y pide una aceptación explícita de los precios actuales.
- **Errores:**
  - El cliente seleccionado está inactivo → el sistema impide continuar.
  - La respuesta de la confirmación se pierde → el sistema conserva un intento operativo y permite determinar si la venta se registró, sin duplicarla, incluso después de cerrar sesión.
  - No hay conexión a internet → la operación no puede completarse (no hay modo offline).
- **Postcondiciones:** Queda registrada una venta con estado "activa" y su comprobante digital asociado, visible en las consultas del vendedor y del administrador; el intento de confirmación queda resuelto y no permite iniciar otra venta mientras sea incierto.

### UC-002 — Modificar o anular venta propia

- **Actor:** Usuario general (vendedor)
- **Precondiciones:** Existe una venta previamente registrada por el propio vendedor.
- **Flujo principal:**
  1. El vendedor consulta sus ventas registradas.
  2. Selecciona la venta a modificar o anular.
  3. Realiza el cambio (edición de productos/cantidades, o anulación). Reducir o eliminar líneas es siempre una corrección permitida; aumentar una cantidad o agregar un producto exige que el producto y el cliente estén activos y que el producto tenga precio vigente para ese cliente, y conserva el precio congelado de las líneas existentes.
  4. El sistema registra el cambio, actualiza el estado de la venta y deja constancia en auditoría.
- **Flujos alternativos:**
  - 3a. Una línea nueva se agrega con un precio vigente distinto del mostrado → el sistema no guarda la modificación y pide aceptación explícita de los precios actuales.
  - 3b. Otra modificación se guardó primero → el sistema rechaza la versión obsoleta y conserva el intento para que el vendedor lo revise y lo reaplique explícitamente.
- **Errores:** El vendedor intenta modificar una venta que no le pertenece → el sistema deniega la acción. Un aumento o una línea nueva con producto inactivo, sin precio vigente o con cliente inactivo → el sistema rechaza la modificación completa sin escrituras parciales.
- **Postcondiciones:** La venta queda con su estado actualizado (modificada o anulada); no se elimina físicamente el registro; queda un rastro de auditoría. El comprobante conserva su número y fecha, indica la modificación y, si la venta se anula, muestra el estado anulado como principal.

### UC-003 — Gestionar clientes

- **Actor:** Administrador
- **Precondiciones:** El administrador tiene sesión iniciada.
- **Flujo principal:**
  1. El administrador crea un nuevo cliente ingresando:
     - **Datos del establecimiento:** nombre comercial, dirección, municipio, departamento, información de contacto y, opcionalmente, NIT.
     - **Datos del propietario/contacto:** primer nombre (obligatorio), segundo nombre (opcional), primer apellido (obligatorio), segundo apellido (opcional).
  2. El sistema asigna la lista de precios predeterminada si no se especifica otra.
  3. El administrador guarda el cliente.
- **Flujos alternativos:**
  - El administrador edita un cliente existente, incluyendo su lista de precios asignada y sus datos de nombre.
  - El administrador desactiva un cliente sin eliminarlo.
- **Errores:** Datos obligatorios faltantes (nombre comercial, primer nombre, primer apellido, dirección, municipio, departamento, contacto) → el sistema impide guardar.
- **Postcondiciones:** El cliente queda creado/actualizado y disponible (si está activo) para ser seleccionado en una venta.

### UC-004 — Gestionar productos

- **Actor:** Administrador
- **Precondiciones:** El administrador tiene sesión iniciada.
- **Flujo principal:**
  1. El administrador crea un producto con nombre, descripción, y opcionalmente una foto.
  2. El sistema asigna el producto con estado "activo" por defecto.
  3. El administrador guarda el producto.
- **Flujos alternativos:**
  - El administrador edita un producto existente.
  - El administrador desactiva un producto (deja de estar disponible para venta, sin eliminarse ni afectar ventas históricas).
- **Errores:** Nombre faltante → el sistema impide guardar.
- **Postcondiciones:** El producto queda creado/actualizado; si está activo y tiene precio resoluble, puede venderse.

### UC-005 — Gestionar listas de precios

- **Actor:** Administrador
- **Precondiciones:** El administrador tiene sesión iniciada; existen productos creados.
- **Flujo principal:**
  1. El administrador crea una lista de precios (nombre descriptivo).
  2. Define el precio de uno o más productos dentro de esa lista.
  3. Asigna la lista a uno o más clientes.
- **Flujos alternativos:**
  - El administrador edita precios existentes en una lista.
  - El administrador marca una lista como predeterminada (fallback).
  - El administrador desactiva o reactiva una lista de precios: desactivar es el mecanismo de baja lógica; la lista nunca se elimina físicamente.
- **Errores:**
  - Una lista puede tener productos sin precio definido (comportamiento esperado, no un error).
  - Desactivar la lista predeterminada se rechaza (la predeterminada es intocable).
  - Desactivar una lista asignada a clientes se rechaza; el administrador debe reasignar a los clientes antes de continuar.
  - Crear o reactivar una lista cuando ya hay 5 activas se rechaza (cupo máximo).
- **Postcondiciones:** La lista queda disponible para ser asignada a clientes y utilizada en la resolución de precios durante una venta; si se desactivó, deja de poder asignarse a nuevos clientes conservando su historial.

### UC-006 — Consultar ventas (Administrador)

- **Actor:** Administrador
- **Precondiciones:** Existen ventas registradas en el sistema.
- **Flujo principal:**
  1. El administrador accede al listado de ventas.
  2. Aplica filtros (fecha, cliente, vendedor).
  3. El sistema muestra el listado filtrado junto con totales agregados.
- **Flujos alternativos:** El administrador consulta el detalle/comprobante de una venta específica.
- **Errores:** Ninguno crítico identificado.
- **Postcondiciones:** Ninguna (operación de solo lectura).

### UC-007 — Gestionar usuarios y permisos

- **Actor:** Administrador
- **Precondiciones:** El administrador tiene sesión iniciada.
- **Flujo principal:**
  1. El administrador crea una cuenta de vendedor (correo, contraseña inicial o mecanismo equivalente).
  2. El sistema asigna el conjunto de permisos base del rol Usuario general.
  3. El administrador, opcionalmente, activa o desactiva permisos individuales para ese usuario.
- **Flujos alternativos:** El administrador desactiva la cuenta de un vendedor (sin eliminarla ni su historial de ventas).
- **Errores:** Correo ya registrado → el sistema impide la creación.
- **Postcondiciones:** El usuario queda creado con sus permisos definidos, o desactivado si corresponde.

### UC-008 — Autenticación y recuperación de contraseña

- **Actor:** Administrador, Usuario general
- **Precondiciones:** El usuario tiene una cuenta creada y activa.
- **Flujo principal:**
  1. El usuario ingresa correo y contraseña.
  2. El sistema valida credenciales y crea una sesión.
- **Flujos alternativos:**
  - El usuario solicita recuperación de contraseña mediante correo electrónico con enlace de restablecimiento.
- **Errores:** Credenciales inválidas → el sistema deniega el acceso. Cuenta desactivada → el sistema deniega el acceso. En ambos casos el mensaje es **idéntico e genérico** ("Correo o contraseña incorrectos."): el formulario de inicio de sesión no debe permitir descubrir qué correos están registrados ni si una cuenta existe pero está desactivada. Que la cuenta permanezca desactivada se comunica al Usuario por el canal administrativo, no por un mensaje differentiated en el login.
- **Postcondiciones:** El usuario queda autenticado con una sesión activa, o recibe instrucciones para restablecer su contraseña.

### UC-009 — Gestionar existencias *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11)*

- **Actor:** Administrador.
- **Precondiciones:** El producto existe en el catálogo.
- **Flujo principal:**
  1. El Administrador abre **Existencias** y consulta el saldo, el mínimo, el estado y el último movimiento de cada producto.
  2. Activa el control con un conteo físico inicial, o registra una entrada, una merma o un conteo sobre un producto con control activo. *(Precisión datada 2026-11-13, UIX-073: la acción Corrección se retiró de la pantalla por redundante frente a Entrada, Merma y Conteo; el tipo de movimiento y sus registros históricos se conservan en el libro y siguen siendo legibles.)*
  3. Define o modifica el mínimo de existencias de un producto con control activo.
  4. Consulta el historial de movimientos del producto, de solo lectura.
- **Flujos alternativos:**
  2a. Cuenta varios productos en un recorrido por lote: cada producto se procesa de forma independiente y el resultado se informa por fila.
  3a. Desactiva el control de un producto: el saldo y el historial se conservan; el mínimo se mantiene para una reactivación posterior.
  4a. Ejecuta una comprobación de integridad; si el saldo diverge y la cadena es coherente, puede repararlo mediante una acción explícita y auditada.
- **Errores:** Un producto sin control activo no admite mínimo, conteo, entrada, merma ni verificación de integridad. Una cantidad inválida o un permiso insuficiente rechazan la operación sin escribir movimientos ni auditoría. El intento de reparar una cadena corrupta se informa como incidente y no se ejecuta.
- **Postcondiciones:** Cada operación aceptada queda registrada como movimiento inmutable con su auditoría asociada, y el saldo coincide con la suma del libro.

### UC-010 — Administrar la identidad de la empresa *(Enmienda datada 2026-11-15, ADR 0019; extensión Site icon 2026-11-23, ADR 0022)*

- **Actor:** Administrador con `company.manage_logo` para el logo. El nombre comercial es configuración de despliegue.
- **Precondiciones:** El Administrador está autenticado y posee el permiso. La aplicación tiene un nombre comercial válido configurado.
- **Flujo principal:**
  1. El Administrador abre **Empresa** y ve el nombre comercial vigente en solo lectura.
  2. Selecciona una imagen, la recorta en un marco cuadrado fijo y elige una forma: cuadrada, redondeada o circular.
  3. Revisa la vista previa en la barra lateral desplegada, la contraída y el comprobante.
  4. Guarda. El servidor valida, normaliza y genera el maestro, las versiones display/small y el Site icon (PNG 32, ICO 16/32/48 y Apple Touch 180); la identidad vigente se actualiza en la navegación, el login, el restablecimiento, los comprobantes y la pestaña del navegador.
  5. Puede cambiar la forma sin volver a subir la imagen, o quitar el logo.
- **Flujos alternativos:**
  2a. El archivo es SVG: el navegador lo inspecciona estructuralmente y lo rasteriza; el servidor solo recibe el PNG.
  2b. La imagen no cumple formato, peso, dimensiones, animación o contenido: se rechaza con un mensaje y no se escribe nada.
  3a. No existe logo: la barra lateral muestra la inicial y los documentos solo el nombre.
  4a. Se quita el logo: la identidad vigente queda sin logo y vuelve la inicial; las versiones anteriores se conservan hasta cumplir la retención.
  5a. Otro Administrador reemplazó el logo antes de un cambio de forma: se rechaza la operación obsoleta y se muestra la identidad vigente.
- **Errores:** Un permiso insuficiente responde 403. Un nombre de empresa vacío, con saltos, control o más de 60 caracteres impide el arranque. Los errores de validación o almacenamiento no modifican la identidad vigente ni escriben auditoría.
- **Postcondiciones:** La identidad es global para el despliegue. Cada cambio real del logo sube la versión y se audita como `COMPANY_LOGO_UPDATED`; el nombre no se audita. La identidad no se congela por venta: los comprobantes muestran la vigente. El logo también se refleja en el Site icon; sin logo se muestra un monograma de la inicial, y los logos existentes se completan con un backfill idempotente sin volver a subir la imagen. *(Enmienda datada 2026-11-23, ADR 0022; detalle en `docs/ui-specs/company-identity.md`.)*

---

## 7. Requisitos funcionales

```text
FR-001  El sistema debe permitir autenticación mediante correo electrónico y contraseña.
FR-002  El sistema debe permitir la recuperación de contraseña mediante correo electrónico.
FR-003  Solo el Administrador puede crear cuentas de Usuario general.
FR-004  El Administrador puede activar o desactivar la cuenta de un Usuario general sin eliminarla.
FR-005  El sistema debe permitir asignar y modificar permisos individuales por usuario, además de un conjunto base por rol.
FR-006  El sistema debe permitir añadir nuevos tipos de permisos sin requerir cambios estructurales mayores.
FR-007  El Administrador puede crear, editar y desactivar clientes.
FR-008  Un cliente debe registrar como mínimo: **nombre comercial del establecimiento**, **primer nombre y primer apellido del propietario/contacto**, dirección, municipio, departamento e información de contacto. El segundo nombre, segundo apellido y el NIT son opcionales.
FR-009  Todo cliente debe tener asignada una lista de precios; si no se especifica una al crearlo, se asigna la lista predeterminada.
FR-010  El Administrador puede crear, editar y desactivar productos.
FR-011  Un producto debe registrar como mínimo: nombre y estado. Descripción y foto son opcionales.
FR-012  El sistema no gestiona categorías ni variantes jerárquicas de producto; cada producto es una entidad independiente.
FR-013  El Administrador puede crear, editar, desactivar y reactivar listas de precios, incluyendo el precio de productos individuales dentro de cada lista.
FR-014  Debe existir una lista de precios marcada como predeterminada, usada como fallback.
FR-015  Al resolver el precio de un producto para un cliente, el sistema debe usar el precio de la lista del cliente si existe; si no existe, debe usar el precio de la lista predeterminada; si tampoco existe allí, el producto no debe mostrarse como disponible para ese cliente.
FR-016  El Usuario general puede buscar y seleccionar únicamente clientes activos para registrar una venta.
FR-017  Toda venta debe estar asociada a un cliente registrado; no se permiten ventas sin cliente.
FR-018  El sistema debe calcular automáticamente el total de una venta a partir de los productos, cantidades y precios resueltos.
FR-019  Al confirmar una venta, el sistema debe generar un comprobante digital interno asociado. Si la venta se modifica, el comprobante debe indicar esa condición y la última modificación registrada en la auditoría, sin emitir un comprobante nuevo; si además se anula, el estado principal del comprobante es anulado. El comprobante anulado conserva su número y muestra una banda «ANULADA», la fecha y el autor de la anulación, el motivo y la nota cuando corresponde. *(Precisión datada 2026-11-19, ADR 0021.)*
FR-020  El Usuario general puede modificar o anular únicamente las ventas que él mismo registró.
FR-021  El Administrador puede modificar o anular cualquier venta.
FR-022  Las ventas modificadas o anuladas no deben eliminarse físicamente; deben conservar su historial y cambiar de estado.
FR-023  El sistema debe registrar auditoría (usuario, fecha/hora, valores anteriores y nuevos) de operaciones sensibles: cambios en ventas, precios, permisos, y datos de clientes/productos.
FR-024  El Administrador puede consultar el listado de ventas con filtros por fecha, cliente y vendedor, junto con totales agregados.
FR-025  El Administrador puede consultar el detalle y comprobante de cualquier venta individual.
FR-026  Las entidades principales (cliente, producto, lista de precios) deben contar con un identificador interno (UUID7) y un campo de código único, libre y opcional, sin formato validado en el MVP.
FR-027  La interfaz debe ser responsive, con una experiencia optimizada para uso en celular (vendedor) y en escritorio (administrador).
FR-028  La lista de precios predeterminada no puede desactivarse ni eliminarse; solo deja de ser predeterminada al ser reemplazada por otra mediante la acción explícita del Administrador.
FR-029  Una lista de precios asignada a uno o más clientes no puede desactivarse; el sistema nunca reasigna clientes automáticamente y el Administrador debe reasignarlos explícitamente antes de desactivarla.
FR-030  El sistema permite un máximo de 5 listas de precios activas a la vez (la lista predeterminada cuenta dentro del cupo); crear o reactivar una lista cuando el cupo está lleno debe rechazarse.
FR-031  El campo NIT de un Cliente es opcional. Si se proporciona, debe tener un dígito de verificación válido según el algoritmo oficial colombiano de NIT, y el valor se almacena normalizado (solo dígitos, conservando el dígito de verificación como último dígito).
FR-032  El campo teléfono de un Cliente es opcional. Si se proporciona, debe ser un número telefónico colombiano válido conforme al plan de numeración vigente, y el valor se almacena normalizado en formato E.164.
FR-033  El comprobante de venta debe seguir siendo legible y fiel aunque el cliente, el producto o el vendedor cambien después de registrada la venta. Para ello, la venta congela en el momento de crearse los datos que identifican a esas personas y productos (nombre comercial, nombre completo, NIT, dirección, departamento, municipio, teléfono del cliente; nombre del vendedor; nombre y código del producto), y el comprobante se genera leyendo esas copias congeladas, no consultando las entidades actuales.
FR-034  En el flujo de registro de ventas, con el cuadro de búsqueda vacío, el Usuario general debe ver hasta 5 clientes recientes: clientes activos a los que él mismo les vendió, sin contar ventas anuladas, ordenados por la venta propia más reciente y mostrando cada cliente una sola vez. Debajo de los recientes se listan todos los clientes activos restantes en orden alfabético, sin repetir ninguno, para que el vendedor pueda iniciar la venta sin escribir. Seleccionar un cliente usa el mismo flujo que un resultado de búsqueda. *(Enmienda datada 2026-11, BUG-036 / UIX-036: se incorpora la lista precargada de clientes activos y se aclara que Enter en el buscador ejecuta la búsqueda sin abandonar la pantalla.)*
FR-035  El sistema mantiene, para cada producto con control de existencias activo, un saldo físico entero (unidades, mínimo 0) respaldado por un libro de movimientos inmutable que registra cada cambio físico con su signo (entradas positivas, salidas negativas). El saldo debe coincidir siempre con la suma de los deltas del libro. *(Enmienda datada 2026-10, ADR 0016.)*
FR-036  El Administrador puede activar el control de existencias de un producto mediante un conteo inicial (entero ≥ 0) y desactivarlo; la reactivación exige un conteo físico nuevo, y mientras el control está desactivado no se generan movimientos por venta. Desactivar no borra el saldo ni el historial de movimientos. *(Enmienda datada 2026-10, ADR 0016.)*
FR-037  Al confirmar una venta de un producto con control activo, el sistema descuenta las unidades de existencias en la misma operación que registra la venta; si el saldo físico es insuficiente, la venta completa se rechaza indicando por producto cuántas unidades faltan. La disponibilidad se muestra al Vendedor en el flujo de venta como información de solo lectura, sin permiso adicional. *(Enmienda datada 2026-10, ADR 0016.)*
FR-038  Modificar una venta ajusta las existencias de las líneas afectadas (aumento o descuento según el cambio físico real). Los ajustes positivos de una modificación se limitan a las unidades que esa venta todavía tiene descontadas en la generación vigente: `max(0, min(R, P))`, donde `P` es el pendiente de la venta para ese producto en la generación vigente. Los aumentos y agregados siguen sujetos a la disponibilidad física y no se limitan por ese pendiente. Anular una venta restituye automáticamente las unidades que esa venta descontó y todavía no había restituido en la generación vigente de control; no restituye deducciones de generaciones cerradas, no crea deuda pendiente si el control está inactivo y no reescribe el historial. La restitución es atómica con el cambio de estado, idempotente y ocurre una sola vez por venta y producto. El reingreso físico de mercancía de generaciones cerradas sigue siendo una operación explícita y auditada del Administrador. *(Enmienda datada 2026-10, ADR 0016; enmienda datada 2026-11-19, ADR 0021: la anulación restituye el pendiente de la generación vigente y sustituye la regla anterior de no reponer automáticamente.)*
FR-039  El Administrador puede registrar entradas físicas, mermas, correcciones y conteos por producto (de forma individual o por lote), cada uno como movimiento auditable con autor, nota cuando corresponde y marca de tiempo. Un conteo por lote se procesa producto por producto con transacciones independientes, de modo que el conflicto de un producto no invalide los demás. *(Enmienda datada 2026-10, ADR 0016.)*
FR-040  El Administrador puede registrar la devolución física de una venta vigente como una entrada que consume únicamente el pendiente realmente descontado de esa venta en la generación vigente de control; la devolución no puede exceder ese pendiente, no consume deducciones de generaciones anteriores y no puede aplicarse dos veces al mismo producto. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-10; precisión datada 2026-11-19, ADR 0021: tras una anulación el pendiente de la generación vigente es 0 porque la anulación ya lo restituyó, por lo que la devolución de venta se rechaza; las unidades de generaciones cerradas siguen entrando por la puerta ligada de FR-041.)*
FR-041  Una entrada física asociada a una venta anterior a la generación actual de control se registra como una entrada de la generación vigente que conserva la referencia comercial de la venta de origen (venta y nota identificándola); no se cuenta como devolución de venta, no altera el pendiente de esa venta ni permite doble contabilización. Su cupo es la deducción neta de esa venta en generaciones anteriores menos las unidades ya reingresadas mediante entradas ligadas a ella, acotado además por lo que la venta todavía adeuda físicamente (pendiente vigente más ese cupo anterior), y nunca consume el pendiente de la generación vigente. Si la venta no tiene deducciones netas en generaciones anteriores, el sistema rechaza la entrada con un error tipado que remite a la devolución de venta; si existieron deducciones anteriores pero el cupo ya se agotó, informa el cupo agotado. El sistema rechaza registrar esa devolución como devolución de venta. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-10; precisión datada 2026-11-19, ADR 0021: el movimiento de anulación pertenece a los tipos de ciclo de vida y, al cerrarse su generación, reduce la deducción anterior neta, de modo que el cupo de reingreso no se infla con unidades ya restituidas.)*
FR-042  El Administrador puede ejecutar una comprobación de consistencia entre el saldo y el libro de movimientos; la comprobación es de solo lectura y auditable, y la reparación del saldo es una acción explícita y auditada, nunca automática, procediendo únicamente cuando la cadena de movimientos es coherente. *(Enmienda datada 2026-10, ADR 0016.)*
FR-043  El Administrador puede definir, por producto con control de existencias activo, un nivel mínimo entero (≥ 0) que clasifica la existencia en cuatro estados: sin control (control inactivo), agotado (control activo y existencia 0), existencia baja (control activo, existencia mayor que 0 y menor o igual al mínimo) y normal (control activo y existencia mayor que el mínimo). Un mínimo de 0 desactiva el aviso de existencia baja. El mínimo solo puede establecerse mientras el control está activo, se conserva al desactivarlo y se mantiene al reactivarlo; el sistema nunca crea un saldo únicamente para almacenar un mínimo. La clasificación se define una sola vez en el dominio y la reutilizan todas las superficies. *(Enmienda datada 2026-11, ADR 0016.)*
FR-044  El Administrador dispone de un módulo de inventario en la interfaz de negocio: listado de existencias por producto con estado, filtros, búsqueda y acciones; historial de movimientos de solo lectura; entradas, mermas, correcciones y conteos (individuales y por lote); configuración del mínimo y del control; y comprobación y reparación de integridad. Las operaciones manuales requieren los permisos de inventario del catálogo. La disponibilidad que ve el Vendedor en el flujo de venta es informativa, no reserva unidades y se valida definitivamente en el servidor al confirmar la venta. *(Enmienda datada 2026-11, ADR 0016; especificación de interfaz en `docs/ui-specs/inventory-admin.md`.)*
FR-045  El sistema debe mostrar la identidad vigente de la empresa (nombre comercial configurable y logo opcional) en la barra lateral/drawer, el inicio de sesión, las pantallas de restablecimiento y los comprobantes. El Administrador con `company.manage_logo` puede cargar, recortar, cambiar la forma y quitar el logo; sin logo, las pantallas muestran la inicial y los documentos solo el nombre. La identidad no se congela por venta. El logo también se usa como Site icon de la pestaña; sin logo se muestra un monograma de la inicial, y los logos existentes se completan con un backfill idempotente. *(Enmienda datada 2026-11-15, ADR 0019; enmienda datada 2026-11-23, ADR 0022; especificación en `docs/ui-specs/company-identity.md`.)*
```

---

## 8. Reglas de negocio

```text
BR-001  El pago de una venta siempre es inmediato; no existe modalidad de crédito, fiado o consignación en el MVP.
BR-002  Una venta siempre requiere un cliente registrado y activo; no se permiten ventas anónimas o a consumidor no registrado.
BR-003  Un cliente pertenece a exactamente una lista de precios a la vez.
BR-004  El precio aplicado a un producto en una venta se resuelve en el momento de la venta, según la lista de precios vigente del cliente, con fallback a la lista predeterminada.
BR-005  Una venta ya confirmada conserva el precio con el que fue registrada, independientemente de cambios posteriores en las listas de precios (la venta histórica no se recalcula retroactivamente).
BR-006  Un producto sin precio resoluble (ni en la lista del cliente ni en la predeterminada) no puede venderse a ese cliente.
BR-007  Un Usuario general solo puede modificar o anular las ventas que él mismo registró.
BR-008  No existe, por ahora, límite de tiempo para modificar o anular una venta (sujeto a revisión futura por el negocio).
BR-009  Los clientes, productos y listas de precios no se eliminan físicamente; se desactivan, preservando el historial de ventas asociado.
BR-010  El conjunto de permisos de un Usuario general parte de una base por rol, pero puede ser individualmente ajustado por el Administrador.
BR-011  Los precios siempre se expresan en pesos colombianos (COP) enteros; no se permiten decimales ni centavos (ej. 1250, nunca 1250.50). Un valor con centavos distintos de cero debe rechazarse, nunca redondearse ni truncarse.
BR-012  El precio de un producto en una lista es de al menos 50 COP; un valor menor, cero o negativo no tiene sentido económico y debe rechazarse (decisión de diseño del dominio colombiano, no exigida en la entrevista).
BR-013  La lista de precios predeterminada es siempre activa e intocable: no puede desactivarse ni eliminarse, y solo deja de ser predeterminada al ser reemplazada explícitamente.
BR-014  Una lista de precios asignada a uno o más clientes no puede desactivarse ni eliminarse; el sistema nunca reasigna clientes automáticamente.
BR-015  En ningún momento pueden existir más de 5 listas de precios activas (la lista predeterminada cuenta dentro del cupo); el límite se garantiza incluso ante creación o reactivación concurrente.
BR-016  Una lista de precios desactivada puede reactivarse si hay cupo disponible; las listas inactivas no consumen cupo.
BR-017  El NIT y el teléfono de un Cliente son opcionales; si se proporcionan, deben ser válidos (dígito de verificación correcto para el NIT, número colombiano válido para el teléfono). Un valor inválido rechaza el guardado; no existe modo de "guardar con advertencia".
BR-018  El departamento y el municipio de un Cliente son opcionales, pero no independientes: si se informa el municipio, el departamento es obligatorio; ambos deben existir en el catálogo DIVIPOLA y el municipio debe pertenecer al departamento informado. Un valor inválido rechaza el guardado. Ambos se almacenan con la grafía del catálogo.
BR-019  Los datos congelados de una venta (FR-033) son de solo lectura una vez creada la venta: ninguna modificación posterior del cliente, del producto o del vendedor los reescribe. En particular, modificar o anular una venta no altera sus datos congelados. El comprobante de una venta modificada indica esa condición y referencia la última modificación, sin emitir un comprobante nuevo; si la venta se anula, el estado principal sigue siendo anulado.
BR-020  Registrar una venta es idempotente: un reintento de la misma confirmación (doble toque, refresco, conexión inestable) devuelve la venta ya creada en lugar de crear una segunda venta y consumir un segundo número de comprobante. La clave que identifica la confirmación se crea junto con el carrito, se reutiliza en cada reintento y se retira del carrito al confirmar; no se reutiliza para una nueva venta. El registro operativo del intento puede conservarla para recuperar el resultado y demostrar que no hubo duplicado. Solo el vendedor que la creó puede reutilizarla. La recuperación de una confirmación incierta debe sobrevivir al cierre de sesión y a la pérdida del almacenamiento local, sin permitir iniciar otra venta mientras el resultado siga siendo incierto. La venta ya registrada no se duplica; el intento confirmado se conserva hasta que el vendedor reconozca el resultado.
BR-021  Todos los valores monetarios de una venta (total de la venta, precio unitario y subtotal de cada línea) son enteros de pesos colombianos. Las fracciones de peso no se redondean ni se truncan: se rechazan.
BR-022  La cantidad de una línea de venta es un entero entre 1 y 999 unidades. Una cantidad fuera de ese rango rechaza la venta o la modificación.
BR-023  Anular una venta exige indicar un motivo de la lista cerrada (error al registrar, venta duplicada, el cliente rechazó el pedido, otro); el motivo "otro" exige además una nota. La anulación es irreversible en el MVP: una venta anulada queda de solo lectura y no puede modificarse.
BR-024  Al modificar una venta, el cliente no puede cambiarse y los precios de las líneas existentes permanecen congelados; el precio unitario congelado se aplica a todas las unidades de la línea, incluso cuando la cantidad se aumenta. Solo las líneas nuevas se valoran con el precio vigente. Aumentar la cantidad de una línea existente o agregar una línea nueva exige que el producto esté activo, tenga precio vigente para el cliente y que el cliente esté activo; la existencia de precio vigente es una condición para permitir el aumento, no una autorización para repreciar la línea. Reducir o eliminar líneas se permite aunque el producto esté inactivo o sin precio vigente y aunque el cliente esté inactivo, siempre que la venta conserve al menos un producto. Una modificación que combine una corrección con una operación que agrega unidades se rechaza completa si el cliente está inactivo, sin escrituras parciales.
BR-025  Modificar una venta es concurrente: cada modificación se realiza sobre una copia que el sistema comprueba contra la versión de la venta al momento de guardarla. Si otra modificación se guardó primero, la segunda se rechaza indicando que la venta cambió, en lugar de sobrescribir el trabajo del otro usuario.
BR-026  Al confirmar una venta, si el precio vigente de una línea difiere del último precio mostrado al vendedor para esa línea, la venta no se registra: se muestran el precio anterior y el nuevo por producto junto con el total actualizado, y solo una acción explícita del vendedor registra con los precios vigentes en ese mismo paso. La comparación se resuelve en el servidor con los precios del dominio (nunca se confían importes del navegador), y la reconfirmación no elude la validación de cliente activo ni la disponibilidad de productos. La misma regla se aplica a las líneas nuevas agregadas al modificar una venta: si el precio vigente difiere del último mostrado, la modificación no se guarda y se muestra la diferencia hasta que el vendedor acepte explícitamente los precios actuales. Las líneas existentes no se reprecian.
BR-027  El saldo físico de un producto con control activo es siempre la suma de los deltas de su libro de movimientos; el libro es inmutable (solo inserciones, sin edición ni borrado) y cada movimiento conserva el saldo resultante. La reparación de un saldo divergente es una acción explícita y auditada, nunca automática, y solo procede cuando la cadena de movimientos es coherente; una cadena corrupta se detecta e informa como incidente y no se repara por el sistema. *(Enmienda datada 2026-10, ADR 0016.)*
BR-028  El control de existencias es por generaciones: activarlo crea un movimiento inicial puente con el conteo físico; desactivarlo congela el saldo y no permite movimientos retroactivos por ventas hechas sin control; reactivarlo exige un conteo físico nuevo. El pendiente de devolución de una venta se calcula únicamente con los movimientos de la generación vigente e incluye los movimientos de anulación de venta (`sale_cancellation`). *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11-19, ADR 0021.)*
BR-029  Registrar o modificar una venta con control activo es atómico con respecto a las existencias: la venta y sus movimientos se confirman juntos, o no se registra ninguno de los dos. Anular una venta es igualmente atómico: la venta, la restitución de existencias y la auditoría se confirman juntas o no se confirma ninguna. La anulación restituye únicamente las unidades que la venta descontó y todavía no había restituido en la generación vigente; no restituye deducciones de generaciones cerradas ni crea deuda pendiente si el control está inactivo. La restitución ocurre una sola vez por venta y producto. El reingreso físico explícito posterior sigue sujeto a las reglas de generación, cantidades, permisos y auditoría, y nunca modifica la venta anulada. *(Enmienda datada 2026-10, ADR 0016; enmienda datada 2026-11-19, ADR 0021.)*
BR-030  Una devolución de venta solo puede consumir el pendiente realmente descontado de esa venta (unidades vendidas y no devueltas en la generación vigente); no consume el cupo de generaciones anteriores, no puede aplicarse dos veces al mismo producto ni exceder ese pendiente. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-10; precisión datada 2026-11-19, ADR 0021: una anulación deja el pendiente de la generación vigente en 0, por lo que la devolución de venta se rechaza y no puede duplicar la restitución automática.)*
BR-031  Una entrada física asociada a una venta registrada antes de la activación de la generación actual de control es exclusivamente una entrada física de la generación vigente: conserva la referencia comercial de la venta de origen, pero no se cuenta como devolución de venta, no altera el pendiente de esa venta ni de ninguna otra, y no permite doble contabilización (la deducción de esa venta pertenece a una generación cerrada). Su cupo es la deducción neta de la venta en generaciones anteriores menos las unidades ya reingresadas mediante entradas ligadas a ella, acotado por lo que la venta todavía adeuda físicamente (pendiente de la generación vigente más ese cupo anterior), y nunca consume el pendiente vigente. Si no existe deducción neta anterior, el sistema rechaza la entrada con un error tipado que remite a la devolución de venta; si existió y el cupo ya se agotó, informa el cupo agotado. En particular, el sistema rechaza registrar esa devolución como devolución de venta. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-10; precisión datada 2026-11-19, ADR 0021: el movimiento de anulación forma parte de los tipos de ciclo de vida, por lo que al cerrarse su generación reduce la deducción anterior neta y el cupo de reingreso no se infla.)*
BR-032  Los conteos por lote se procesan producto por producto con transacciones independientes; el resultado distingue productos aplicados, ya aplicados (idempotentes), en conflicto y con error, y el conflicto de un producto no revierte los ya aplicados. *(Enmienda datada 2026-10, ADR 0016.)*
BR-033  La disponibilidad mostrada al Vendedor es informativa; la validación definitiva de existencias ocurre en el servidor al confirmar la venta. Los movimientos derivados de ventas se registran con los permisos de venta existentes; las operaciones manuales de inventario requieren los permisos de inventario del catálogo, sin un sistema de permisos paralelo. *(Enmienda datada 2026-10, ADR 0016.)*
BR-034  El mínimo de existencias es configuración del producto, no parte del saldo físico ni de la generación de control: solo se define con el control activo, se conserva al desactivarlo y se mantiene al reactivarlo, y un mínimo de 0 nunca produce existencia baja. La clasificación de estados (sin control / agotado / existencia baja / normal) se define una sola vez en el dominio; un producto sin control nunca se considera agotado. Cambiar el mínimo se audita como una operación propia, nunca como una edición genérica del producto ni como un ajuste de existencias. La disponibilidad del Vendedor no reserva unidades: el saldo puede cambiar después de mostrarse y el servidor revalida al confirmar. *(Enmienda datada 2026-11, ADR 0016.)*
BR-035  La identidad de la empresa es global y vigente: el nombre comercial es configuración de despliegue y el logo es un único activo administrado con `company.manage_logo`. El comprobante muestra la identidad vigente, no una copia por venta; los datos congelados de Cliente, Vendedor y Producto de BR-019 no cambian. El logo almacenado y servido es siempre una imagen rasterizada y re-codificada por el servidor; el SVG original no se almacena ni se sirve. Las versiones se conservan durante la retención definida y la caché anunciada nunca excede esa retención. El Site icon se deriva del logo y no es un segundo logo; su caché versionada tampoco supera la retención y una respuesta de fallback no se cachea como si fuera el logo vigente. *(Enmienda datada 2026-11-15, ADR 0019; enmienda datada 2026-11-23, ADR 0022.)*
```

---

## 9. Requisitos no funcionales

```text
NFR-001  [Recomendado] Las contraseñas deben almacenarse con hash seguro (no texto plano ni cifrado reversible).
NFR-002  [Recomendado] Toda comunicación entre cliente y servidor debe realizarse sobre HTTPS.
NFR-003  [Confirmado] El sistema requiere conexión a internet activa para operar; no se implementará modo offline ni sincronización posterior, para evitar conflictos de concurrencia entre vendedores.
NFR-004  [Confirmado] El sistema debe ser accesible mediante interfaz responsive, usable en navegador móvil (vendedores) y navegador de escritorio (administrador).
NFR-005  [Recomendado] El sistema de permisos debe diseñarse de forma que agregar o quitar tipos de permisos no requiera cambios estructurales significativos en el modelo de datos.
NFR-006  [Recomendado] El registro de auditoría no debe poder ser alterado ni eliminado por usuarios de la aplicación (solo lectura una vez creado).
NFR-007  [Contextual] Dada la escala actual (bajos cientos de clientes/ventas, menos de 30 usuarios), no se requiere arquitectura distribuida ni particionamiento de base de datos; se recomienda evitar sobre-ingeniería en el MVP.
NFR-008  [Recomendado] La infraestructura de despliegue debe priorizar bajo costo operativo, dado el tamaño de la empresa y la ausencia de presupuesto definido.
NFR-009  [Recomendado] El sistema debe registrar backups periódicos de la base de datos, aunque no fue solicitado explícitamente (riesgo de pérdida de la única fuente de verdad de ventas).
NFR-010  [Recomendado] Los tiempos de respuesta en el flujo de registro de venta desde el celular deben mantenerse bajos (idealmente por debajo de 1-2 segundos por interacción), dado que el vendedor opera en campo con el cliente presente.
```


---

## 10. Modelo conceptual del dominio

### Entidades principales

- **Usuario**: persona con acceso al sistema (Administrador o Usuario general). Atributos: id, correo, contraseña (hash), rol, estado (activo/inactivo), permisos individuales.
- **Permiso**: acción concreta que puede activarse o desactivarse por usuario (ej. "crear cliente", "anular venta propia"). Relación muchos-a-muchos con Usuario.
- **Cliente**: tienda o puesto de comida al que se le vende. Atributos: id (UUID7), código (opcional), **nombre comercial**, **primer nombre**, **segundo nombre** (opcional), **primer apellido**, **segundo apellido** (opcional), dirección, municipio, departamento, teléfono (opcional, validado, normalizado a E.164), información de contacto (texto libre), NIT (opcional, validado con dígito de verificación, normalizado a dígitos), estado (activo/inactivo), lista de precios asignada. Teléfono e información de contacto son dos conceptos distintos: solo el teléfono se valida como número marcable.
- **Producto**: snack vendible. Atributos: id (UUID7), código (opcional), nombre, descripción (opcional), foto (opcional), estado (activo/inactivo).
- **Lista de precios**: agrupación de precios por producto, asignable a uno o más clientes. Atributos: id, nombre, es_predeterminada (booleano), estado (activo/inactivo).
- **Precio de lista**: relación entre Lista de precios y Producto, con el valor del precio. No todo producto tiene precio en toda lista.
- **Venta**: transacción registrada por un vendedor para un cliente. Atributos: id, cliente, vendedor (usuario que la registró), fecha/hora, estado (activa/modificada/anulada), total (pesos enteros), versión (control de cambios concurrentes), clave de idempotencia, modalidad de pago y motivo/nota de anulación. Además congela los datos del cliente y del vendedor que el comprobante muestra (FR-033).
- **Detalle de venta**: línea de producto dentro de una venta. Atributos: producto, cantidad, precio unitario aplicado (congelado al momento de la venta), subtotal, y una copia congelada del nombre y código del producto.
- **Comprobante**: documento digital interno generado automáticamente al confirmar una venta. Relación uno-a-uno con Venta.
- **Identidad de la empresa** *(Enmienda datada 2026-11-15, ADR 0019; extensión Site icon 2026-11-23, ADR 0022)*: identidad visible global del negocio que opera el sistema. Atributos: nombre comercial configurable por despliegue (`COMPANY_NAME`, por defecto `Snacksales`; el negocio actual usa `Snacho's`), logo opcional, forma del logo (cuadrada, redondeada o circular), Site icon derivado, versión vigente y fecha de actualización. El logo se almacena como un recorte cuadrado definitivo y tres resoluciones; la forma se aplica en el servidor. El Site icon se genera en tres variantes (PNG 32, ICO 16/32/48 y Apple Touch 180) y no es un segundo logo. No pertenece a una Venta ni a un Usuario.
- **Registro de auditoría**: entrada de log de una operación sensible. Atributos: usuario que ejecutó la acción, fecha/hora, entidad afectada, valores anterior y nuevo.
- **Saldo de existencias** *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11)*: existencias físicas de un Producto en el almacén central. Atributos: producto (relación uno a uno), saldo (entero de unidades, mínimo 0), nivel mínimo (entero, por defecto 0: configuración del producto que clasifica la existencia baja, no forma parte del saldo ni de la generación y solo se define con el control activo) y generación de control. Solo existe para productos con el control activado; desactivar no lo borra y conserva el nivel mínimo para una reactivación posterior.
- **Movimiento de existencias** *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11-19, ADR 0021)*: entrada inmutable del libro de existencias. Atributos: producto, tipo (venta, modificación de venta, anulación de venta, devolución de venta, entrada física, merma, corrección, inicial, ajuste por conteo), delta con signo físico (positivo = entrada, negativo = salida), saldo resultante, secuencia, generación de control, venta (opcional), operación de lote (opcional), autor, nota y fecha/hora. Solo inserciones: nunca se edita ni se borra. La anulación de venta exige una venta referenciada y es única por venta y producto.

### Relaciones clave

- Un Cliente pertenece a exactamente una Lista de precios.
- Una Lista de precios puede estar asignada a varios Clientes.
- Una Lista de precios contiene precios para cero o más Productos (no todos los productos requieren precio en toda lista).
- Una Venta pertenece a un único Cliente y fue registrada por un único Usuario (vendedor).
- Una Venta contiene uno o más Detalles de venta, cada uno referenciando un Producto.
- Cada Venta tiene un Comprobante asociado.
- La Identidad de la empresa es global y única para el despliegue; no pertenece a una Venta, un Usuario ni una sucursal. El Comprobante muestra la identidad vigente, no una copia congelada por venta. *(Enmienda datada 2026-11-15, ADR 0019.)*
- Cada operación sensible (crear/editar/desactivar Cliente, Producto, Lista de precios, Usuario, Venta; activar/reactivar o desactivar un Producto o una Lista de precios; cambiar el mínimo de existencias de un Producto) genera un Registro de auditoría. *(Enmienda datada 2026-10: se suman las operaciones de existencias - activación/desactivación del control, entradas, mermas, ajustes, devoluciones y comprobaciones de consistencia. Precisión datada 2026-11: se suma el cambio del mínimo de existencias, con acción propia.)*
- Un Producto tiene como máximo un Saldo de existencias; cada Movimiento de existencias pertenece a un único Producto y puede referenciar una Venta. *(Enmienda datada 2026-10, ADR 0016.)*

### Estados relevantes

- **Cliente:** activo / inactivo.
- **Producto:** activo / inactivo.
- **Lista de precios:** activa / inactiva.
- **Venta:** activa / modificada / anulada (sin eliminación física).
- **Usuario:** activo / inactivo.
- **Control de existencias de un producto:** activo / inactivo, por generaciones (cada activación abre una generación nueva). *(Enmienda datada 2026-10, ADR 0016.)*
- **Estado de existencias de un producto:** sin control (control inactivo) / agotado (control activo y existencia 0) / existencia baja (control activo, existencia mayor que 0 y menor o igual al mínimo) / normal (control activo y existencia mayor que el mínimo). Es una clasificación derivada, definida una sola vez en el dominio y reutilizada por todas las superficies; un producto sin control nunca se considera agotado. *(Enmienda datada 2026-11, ADR 0016.)*
- **Identidad de la empresa:** con logo o sin logo; sin logo se usa el fallback de inicial en pantalla y solo el nombre en documentos. *(Enmienda datada 2026-11-15, ADR 0019.)*

### Invariantes

- Un Cliente siempre tiene una Lista de precios asignada (nunca nula).
- El precio unitario aplicado en un Detalle de venta queda "congelado" al momento de la venta; no cambia si la lista de precios se modifica después. El precio congelado se aplica a todas las unidades de la línea, incluso cuando una modificación aumenta su cantidad.
- No puede registrarse una Venta sin Cliente asociado.
- Aumentar la cantidad de una línea existente o agregar una línea nueva exige producto activo, precio vigente para el cliente y cliente activo; reducir o eliminar líneas se permite aunque el producto o el cliente estén inactivos, siempre que la venta conserve al menos una línea.
- El comprobante de una venta modificada indica esa condición y referencia la última modificación; si la venta se anula, el estado principal sigue siendo anulado y la modificación queda como referencia histórica.
- Un intento de confirmación es un registro operativo, no una venta ni un borrador: identifica actor, clave, estado y venta asociada cuando corresponde, y no contiene cliente, líneas, cantidades, precios ni totales. No puede usarse para reanudar ni editar una venta.
- Un Producto sin precio resoluble (ni en la lista del cliente ni en la lista predeterminada) no puede incluirse en una Venta para ese cliente.
- Un Usuario general solo puede modificar/anular Ventas donde él mismo sea el vendedor registrado.
- La lista de precios predeterminada es siempre activa y nunca puede desactivarse ni eliminarse.
- Una lista de precios asignada a clientes no puede desactivarse; sus clientes nunca se reasignan automáticamente.
- No pueden existir más de 5 listas de precios activas a la vez (la predeterminada cuenta dentro del cupo).
- El NIT y el teléfono de un Cliente son opcionales; si se proporcionan, deben ser válidos (BR-017). El NIT se almacena normalizado, solo con dígitos, y el teléfono se almacena en formato E.164.
- El departamento y el municipio de un Cliente son opcionales, pero el municipio exige departamento y el par debe existir en el catálogo DIVIPOLA (BR-018). Ambos se almacenan con la grafía del catálogo.
- El saldo de existencias de un producto con control activo es siempre la suma de los deltas de su libro de movimientos, y el libro es inmutable. *(Enmienda datada 2026-10, ADR 0016.)*
- Anular una venta restituye automáticamente las unidades que esa venta descontó y todavía no había restituido en la generación vigente de control; no restituye deducciones de generaciones cerradas ni crea deuda pendiente si el control está inactivo. *(Enmienda datada 2026-11-19, ADR 0021; sustituye la regla anterior de no reponer automáticamente.)*
- El pendiente de devolución de una venta solo se calcula con los movimientos de la generación vigente de control y solo lo consume la devolución de venta; una entrada física asociada a una venta de una generación anterior es una entrada de la generación vigente que conserva la referencia comercial de esa venta, nunca cuenta como devolución de venta ni altera su pendiente, y consume únicamente el cupo de deducciones anteriores aún no reingresadas, acotado por lo que la venta todavía adeuda físicamente. Ambos cupos son independientes: ninguna de las dos puertas puede consumir el cupo de la otra. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-10.)*
- Un producto con control inactivo no tiene estado agotado ni existencia baja: su existencia es desconocida para el sistema, no cero. *(Enmienda datada 2026-11, ADR 0016.)*
- El nivel mínimo nunca crea un Saldo de existencias ni se modifica como efecto de un movimiento: solo se define con el control activo y su cambio se audita como operación propia. *(Enmienda datada 2026-11, ADR 0016.)*
- Los productos comercialmente inactivos conservan su saldo, su estado y su historial, pero no participan en contadores de alerta, badge ni disponibilidad de venta. *(Enmienda datada 2026-11, ADR 0016.)*
- La disponibilidad mostrada al Vendedor no reserva unidades: el saldo puede cambiar después de mostrarse y la validación definitiva ocurre en el servidor al confirmar la venta. *(Enmienda datada 2026-11, ADR 0016.)*
- La identidad de la empresa es global y única; el nombre comercial no se congela en el Comprobante y el logo vigente se muestra incluso en ventas históricas. *(Enmienda datada 2026-11-15, ADR 0019.)*
- Sin logo, las superficies de pantalla muestran la inicial del nombre dentro de la forma y los documentos muestran solo el nombre. La forma es propiedad del logo; sin logo es circular. *(Enmienda datada 2026-11-15, ADR 0019.)*
- El logo servido es siempre una imagen rasterizada y re-codificada por el servidor; el SVG original no se almacena ni se sirve. La caché anunciada para una versión nunca excede su retención. *(Enmienda datada 2026-11-15, ADR 0019.)*

---

## 11. Flujos principales

### Autenticación
Usuario ingresa correo/contraseña → sistema valida → si es correcto y la cuenta está activa, se crea sesión → si olvida la contraseña, solicita recuperación por correo con enlace de restablecimiento.

### Gestión de usuarios
Administrador crea usuario (correo, rol) → sistema asigna permisos base del rol → Administrador ajusta permisos individuales si lo desea → Administrador puede desactivar el usuario más adelante sin borrar su historial.

### Gestión de permisos
Administrador accede al detalle de un usuario → visualiza sus permisos actuales (heredados del rol + ajustes individuales) → activa o desactiva permisos puntuales → sistema registra el cambio en auditoría.

### Gestión de clientes
Administrador crea cliente con datos básicos → **datos del establecimiento (nombre comercial, dirección, municipio, departamento, contacto, NIT opcional) + datos del propietario/contacto (primer nombre, segundo nombre opcional, primer apellido, segundo apellido opcional)** → asigna lista de precios (o se asigna la predeterminada automáticamente) → cliente queda disponible para ser seleccionado en ventas → Administrador puede editarlo o desactivarlo posteriormente.

### Gestión de productos
Administrador crea producto (nombre, descripción opcional, foto opcional) → producto queda activo por defecto → Administrador lo agrega con precio a una o más listas de precios → Administrador puede desactivarlo cuando ya no se venda.

### Gestión de listas de precios
Administrador crea una lista → define precios por producto dentro de ella → asigna la lista a los clientes correspondientes → puede marcar una lista como predeterminada (fallback). La predeterminada es intocable (no se desactiva ni elimina) y una lista con clientes asignados tampoco puede desactivarse; a lo sumo existen 5 listas activas. Una lista sin clientes y no predeterminada puede desactivarse, preservando su historial, y reactivarse después si hay cupo disponible.

### Gestión de existencias *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11)*
Administrador abre Existencias → consulta saldo, mínimo, estado y último movimiento por producto → activa el control con un conteo inicial o registra entrada, merma o conteo → define el mínimo de un producto con control activo → consulta el historial de movimientos de solo lectura. *(Precisión datada 2026-11-13, UIX-073: la acción Corrección se retiró de la pantalla; sus movimientos históricos siguen visibles en el libro.)* Los productos sin control se muestran como «Sin control» y nunca como agotados. La disponibilidad que ve el Vendedor en el flujo de venta es informativa y no reserva unidades.

### Registro de venta
Vendedor selecciona cliente → sistema resuelve productos disponibles con precios (lista del cliente, con fallback a predeterminada) → vendedor agrega productos y cantidades → sistema calcula total → vendedor confirma → sistema registra venta y genera comprobante. Si la respuesta de la confirmación se pierde, el sistema conserva un intento operativo para determinar si la venta se registró, incluso después de cerrar sesión, y no permite iniciar otra venta mientras el resultado siga siendo incierto. Una copia local de recuperación puede restaurar el carrito cuando la sesión se pierde, pero el servidor sigue siendo la autoridad y revalida todo al confirmar.

### Generación de comprobante/factura
Al confirmarse una venta, el sistema genera automáticamente un comprobante digital interno (no fiscal), disponible para consulta y descarga, asociado de forma permanente a esa venta. Si la venta se modifica, el mismo comprobante indica esa condición y referencia la última modificación; no se emite un comprobante nuevo. Si la venta se anula, el estado principal del comprobante es anulado.

---

## 12. UX

### Vendedor móvil

- Prioridad: velocidad y mínima cantidad de pasos, ya que el vendedor interactúa con el cliente presente físicamente.
- Flujo optimizado para uso con una mano cuando sea posible.
- Búsqueda rápida de clientes (por **nombre comercial**, mostrando nombre comercial, dirección, municipio, y contacto) y de productos (por nombre; no hay categorías para filtrar, por lo que la búsqueda textual y visual —foto opcional— cobra importancia).
- Confirmación clara antes de registrar la venta (evitar errores costosos de corregir en campo).
- Tras confirmar, mostrar el comprobante generado de forma inmediata y accesible (sin necesidad de imprimir).
- Pantalla de "mis ventas" simple, donde el vendedor pueda ver, editar o anular únicamente lo que él registró.
- *(Enmienda datada 2026-11)* En su pantalla de inicio, el vendedor ve tres accesos principales (Nueva venta, Mis ventas y Resumen de hoy) y un resumen compacto de sus ventas del día: cantidad de ventas válidas (Activas y Modificadas) y monto total vendido. Las ventas Canceladas no suman; se informan como nota complementaria cuando existen y corresponden a ventas creadas ese mismo día. No ve cifras del negocio ni de otros vendedores. Cartera de clientes y Productos siguen accesibles en la navegación persistente. Especificación: `docs/ui-specs/vendor-home.md`. *(Enmienda datada 2026-11-12, BUG-041 / UIX-041)* Cuando el Sale Cart del servidor tiene un cliente seleccionado, el inicio muestra antes de Nueva venta una tarjeta «Venta en curso» con el cliente, la cantidad de productos y el total aproximado, y las acciones Continuar y Descartar. Continuar retoma el mismo carrito; Descartar, tras confirmación, borra solo el borrador y la copia local de recuperación, sin modificar ventas registradas. Un intento de confirmación sin resolver sigue bloqueando el inicio con la recuperación existente. *(Enmienda datada 2026-11-12, UIX-065 / BUG-065)* Si el borrador tiene al menos un producto, Nueva venta (en la tarjeta y en la sidebar) pide confirmación antes de reemplazarlo; Continuar venta actual conserva el carrito y Descartar e iniciar nueva lo borra. Mientras exista un borrador, la tarjeta Nueva venta cede su borde e icono azules y la sidebar muestra un indicador ámbar. En el registro, cambiar de cliente con productos en el carrito pide confirmación y advierte que el carrito se reinicia y los precios se resuelven de nuevo. *(Enmienda datada 2026-11-12, UIX-066 / BUG-066)* Tras confirmar el descarte, la pantalla de selección de cliente no ofrece restaurar el borrador eliminado. El aviso «Venta en curso descartada.» aparece debajo del saludo, con cierre manual y auto-ocultamiento a los 4 segundos; los errores y advertencias permanecen hasta que el usuario los cierre. *(Enmienda datada 2026-11-12, UIX-067 / BUG-067)* Reemplazar un carrito con productos exige la confirmación del diálogo también en el servidor: los endpoints de descarte, nueva venta y cambio de cliente rechazan un POST sin la confirmación y conservan el borrador. El indicador de la sidebar y la guarda de Cambiar se actualizan con cada mutación parcial del carrito, y volver a Inicio con el botón Atrás revalida la página para mostrar la tarjeta «Venta en curso» cuando existe. *(Enmienda datada 2026-11-12, UIX-068)* Al elegir continuar la venta, el modal y el drawer móvil se cierran antes de navegar; los hooks de historial fuerzan el mismo estado cerrado para que Atrás no muestre un destello de overlays. Es una corrección exclusivamente visual: no cambia endpoints, sesión, carrito, badge ni reglas de negocio. *(Enmienda datada 2026-11-12, UIX-069 / BUG-069)* La confirmación de una venta se entrega como navegación completa a la pantalla del comprobante, no como un intercambio parcial del Application Shell: el Sale Cart ya se vació, la sidebar se renderiza de nuevo sin el indicador ámbar ni la guarda de borrador sobre Nueva venta, y la copia local de recuperación queda marcada como gastada. El comprobante muestra el aviso «Venta registrada correctamente.», que se cierra solo a los 4 segundos y se consume en esa misma pantalla, de modo que no reaparece en pantallas posteriores. Las acciones del comprobante salen del flujo como navegaciones independientes; Nueva venta vuelve a `/registrar/` sin modales de borrador. *(Enmienda datada 2026-11-12, UIX-070 / BUG-070)* Confirmar una venta es definitivo: no existe un paso posterior de reconocimiento ni un estado «venta sin reconocer» que bloquee Inicio, Nueva venta, Mis ventas o la navegación lateral. El comprobante ofrece exactamente dos acciones, Nueva venta (principal) e Imprimir (secundaria); el acceso a Mis ventas queda exclusivamente en el menú lateral. *(Enmienda datada 2026-11-13, UIX-071)* En `/registrar/`, el botón verde «Confirmar venta» abre un diálogo de confirmación previa en lugar de registrar la venta directamente. El diálogo resume el cliente, la cantidad de productos y el total, advierte que se emitirá el comprobante y se descontarán unidades del inventario, y ofrece «Confirmar y emitir» (acción primaria) y «Seguir editando» (acción secundaria, que cierra el diálogo sin modificar el pedido). Al confirmar, el carrito se purga, la copia local de recuperación se marca como gastada, la sidebar pierde el indicador de borrador y el comprobante se carga como página completa reemplazando la entrada de `/registrar/` en el historial, de modo que Atrás no regresa al carrito cerrado. Con un carrito vacío, productos no vendibles o una diferencia de precios pendiente, el disparador permanece deshabilitado y el camino sigue siendo corregir el pedido o aceptar los precios explícitamente.
- En el catálogo de venta, la disponibilidad de un producto con control activo se muestra como información («Disponible: N»; «Agotado» en 0): no reserva unidades y la validación definitiva ocurre al confirmar. Un producto sin control no muestra cifra.
- No requiere pantallas de gestión de clientes, productos, precios o usuarios (fuera de su alcance de permisos).

### Administrador desktop

- Dashboard/listado inicial con acceso a los módulos: usuarios, clientes, productos, listas de precios, ventas.
- Tablas con filtros y búsqueda para clientes, productos y ventas (por fecha, cliente, vendedor).
- Formularios de alta/edición para cliente, producto, lista de precios y usuario.
- Vista de asignación de lista de precios a clientes, y de precios por producto dentro de cada lista.
- Vista de gestión de permisos por usuario (activar/desactivar permisos individuales).
- Vista de auditoría (consulta de registros de cambios).
- Módulo de inventario: existencias por producto con estado, filtros y acciones; movimientos de solo lectura; entradas, mermas, correcciones, conteos individuales y por lote; configuración del mínimo y del control; comprobación y reparación de integridad por producto; alertas de agotados y existencia baja. *(Enmienda datada 2026-11, ADR 0016; especificación en `docs/ui-specs/inventory-admin.md`.)*
- Vista de totales/consulta agregada de ventas como base para futura evolución a dashboards.

### Identidad de la empresa *(Enmienda datada 2026-11-15, ADR 0019)*

- La barra lateral del Administrador y el drawer del Vendedor muestran el logo de la empresa o su inicial, seguido del nombre comercial. Al contraer la barra queda solo el logo o la inicial. El logo conserva su enlace a Inicio; no se superpone un lápiz ni otra acción ambigua. El nombre se trunca con puntos suspensivos y el nombre completo queda en la ayuda accesible.
- El inicio de sesión y las pantallas de restablecimiento muestran el logo si existe y el nombre comercial; sin logo, solo el nombre.
- El comprobante muestra el logo vigente a 24 mm al imprimir, el nombre comercial y el número a la derecha; en móvil se apila. No duplica las filas de número y fecha, y la fila del cliente se rotula «Cliente:». La identidad vigente se muestra también en ventas históricas.
- La página **Identidad de la empresa** permite al Administrador autorizado seleccionar una imagen, recortarla en un marco cuadrado fijo, elegir forma cuadrada/redondeada/circular, previsualizar en las superficies reales, cambiar la forma sin volver a subir la imagen y quitar el logo. El nombre comercial se muestra en solo lectura porque se configura en el despliegue.
- Sin logo, la barra lateral muestra la inicial en un círculo y los documentos solo el nombre; el espacio reservado no cambia de dimensiones.
- La edición es mobile-friendly, con botones táctiles, teclado y controles alternativos al gesto. Los errores se muestran junto al editor sin perder el recorte.
- El nombre visible `SnackSales` se sustituye por el nombre comercial configurado en todas las superficies de identidad; los identificadores técnicos del proyecto no se renombran.
- *(Enmienda datada 2026-11-23, ADR 0022)* El logo guardado se usa también como favicon de la pestaña: PNG 32, ICO 16/32/48 y Apple Touch 180 generados en el servidor. La página Empresa muestra una vista previa de 16/32 px. Sin logo se muestra un monograma de la inicial; si la generación falla, un activo estático. El favicon se actualiza en la siguiente carga de página tras un cambio de logo o forma; una pestaña abierta conserva el icono anterior hasta recargarse. Detalle: `docs/ui-specs/company-identity.md`.

### Páginas de error y sesión *(Enmienda datada 2026-11-23, ADR 0022)*

- Los errores 400, 403, 404 y 500 tienen páginas propias en español, independientes del Application Shell, con el nombre comercial y el favicon, un único titular y una acción **Ir al inicio**. No muestran rutas, excepciones, identificadores ni razones técnicas.
- La página 404 es neutral para cualquier 404 que el flujo decida; un 403 sigue siendo 403. La iniciativa no convierte códigos ni cambia la política de privacidad.
- La página 500 se renderiza aunque la base de datos no esté disponible. Las páginas de error no dependen del shell, de Tailwind, de Alpine, de HTMX ni de un CDN.
- El fallo de CSRF tiene una página propia que explica que la sesión o el formulario venció, sin detalle técnico.
- El 405 conserva el comportamiento del framework; no se personaliza.
- Una sesión expirada en una acción HTMX redirige al login con una navegación completa, sin vaciar el contenido ni insertar el login dentro de un fragmento. La página de login explica que la sesión expiró cuando el servidor puede determinarlo.
- Un 5xx en un fragmento muestra un aviso no bloqueante; un 5xx en una navegación de página muestra la página 500. Los 4xx de fragmentos conservan el contrato propio de su flujo. “Recargar” recarga la página sin repetir el POST.
- La raíz `/` redirige a `accounts:dashboard`, que conserva el despacho por rol: anónimo al login, Vendedor y Administrador a `/panel/`, superusuario técnico a `/admin/`.
- Especificación de interfaz: `docs/ui-specs/error-pages.md`.

---

## 13. Integraciones

No se identificaron integraciones externas requeridas para el MVP. Específicamente:

- **DIAN / facturación electrónica:** fuera de alcance (el comprobante es interno, sin validez fiscal).
- **WhatsApp / correo electrónico para envío de comprobantes:** Post-MVP, no confirmado como requisito actual.
- **Pagos / bancos:** no aplica (pago siempre en efectivo e inmediato, fuera del sistema).
- **Proveedor de correo saliente** (para recuperación de contraseña): requerido, pero el proveedor específico queda como decisión técnica abierta.
- **Sistemas contables externos:** no mencionados como requisito.

---

## 14. Seguridad

- Autenticación obligatoria por correo y contraseña para todos los usuarios del sistema.
- Contraseñas deben almacenarse con hash seguro (recomendación, ver NFR-001).
- Acceso a funcionalidades controlado por el sistema de permisos (base por rol + ajustes individuales).
- El Administrador puede desactivar el acceso de un usuario sin eliminar su historial.
- No se identificaron requisitos de seguridad adicionales más allá de lo básico (confirmado explícitamente en la entrevista: "no hay preocupaciones de backups y otras cuestiones" más allá de lo elemental). Se documentan recomendaciones estándar como NFR, no como requisitos exigidos por el negocio.
- Dado que el sistema maneja datos de contacto de negocios (clientes), se recomienda limitar el acceso de lectura/escritura de esta información según el sistema de permisos ya definido.
- La copia local de recuperación del carrito no almacena credenciales, tokens, nombres, NIT, teléfonos, direcciones ni otros datos personales; solo identificadores, cantidades, clave de idempotencia, precios de referencia y marcas de tiempo. Todos esos valores son manipulables por el cliente y el servidor los revalida.
- La carga del logo valida el contenido real, el tamaño, las dimensiones, la animación y la transparencia; el SVG se inspecciona estructuralmente en el navegador y nunca se almacena ni se sirve. El servidor re-codifica el PNG recibido. Solo `company.manage_logo` permite escribir; la vista pública sirve versiones sin sesión y el maestro exige permiso. *(Enmienda datada 2026-11-15, ADR 0019.)*
- Las páginas de error no revelan rutas internas, excepciones, identificadores ni razones técnicas de CSRF. Se renderizan sin consultar la base de datos, para que una caída de base no sustituya el error por un segundo fallo. El Site icon de error se sirve por una ruta pública estable que no expone el maestro del logo ni una ruta genérica de media de empresa. *(Enmienda datada 2026-11-23, ADR 0022.)*

---

## 15. Auditoría

- El sistema debe registrar de forma transversal las operaciones sensibles sobre: ventas (creación, modificación, anulación), listas de precios (creación, cambios de precio, activación/desactivación, cambio de la predeterminada), permisos de usuario (activación/desactivación), datos de clientes/productos (creación, edición, activación/reactivación y desactivación), existencias (activación/desactivación del control, entradas físicas, mermas, ajustes por conteo o corrección, devoluciones de venta y comprobaciones de consistencia entre saldo y libro) y mínimo de existencias por producto (cambio del nivel mínimo, con acción propia). *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11.)*
- Cada registro de auditoría debe incluir: usuario que ejecutó la acción, fecha/hora, entidad y campo afectado, valor anterior y valor nuevo.
- El registro de auditoría debe ser de solo lectura para los usuarios de la aplicación (no editable ni eliminable desde la interfaz).
- Los intentos de confirmación son estado operativo de recuperación, no eventos de negocio: no generan filas de auditoría. La venta y sus eventos semánticos (`SALE_REGISTERED`, `SALE_MODIFIED`, `SALE_CANCELLED`) siguen siendo la fuente de trazabilidad.
- La identidad de la empresa se audita en sus cambios reales de logo y forma como `COMPANY_LOGO_UPDATED`, con el actor y una fila por campo (`logo`, `shape`); no se almacenan imágenes en la auditoría. El nombre comercial es configuración de despliegue y no se audita. El Site icon no genera una fila propia: se deriva del cambio de logo/forma ya auditado; el backfill de mantenimiento no escribe auditoría ni sube la versión. *(Enmienda datada 2026-11-15, ADR 0019; precisión datada 2026-11-23, ADR 0022.)*
- El nivel de detalle exacto de qué constituye "operación sensible" en cada módulo es una decisión pendiente a refinar durante el diseño técnico.

---

## 16. Reportes

### MVP
- Listado de ventas con filtros por fecha, cliente y vendedor.
- Totales agregados sobre el listado filtrado (monto total vendido en el período/filtro aplicado).
- Consulta del detalle y comprobante de una venta individual.
- *(Enmienda datada 2026-10)* Dashboard del Administrador ampliado: selector de período (Hoy / Últimos 7 días / Este mes), comparación con el período anterior equivalente, valor promedio por venta registrada, tendencia diaria del importe en SVG generado en servidor *(superada por la enmienda 2026-11-18, ADR 0020)* y dos rankings top 5 (vendedores y productos), con autorización por sección según permisos efectivos. Especificación de interfaz: `docs/ui-specs/dashboard-admin.md`; decisiones de implementación: `docs/spec-mvp.md` (Dashboard scope extension). En la redacción original, todas las cifras de ventas incluían ventas anuladas y ninguna representaba ingreso neto ni dinero recaudado. Para la tendencia, la decisión vigente es la enmienda 2026-11-18 y ADR 0020. *(Enmienda datada 2026-11-20, ADR 0021: las cifras de ventas vigentes excluyen las ventas anuladas por su estado actual, de forma retroactiva para el período en que se registraron; el listado administrativo y la exportación conservan todos los estados y el total del listado sigue siendo un subtotal del filtro. Se mantiene que ninguna cifra representa ingreso neto ni dinero recaudado.)*
- *(Enmienda datada 2026-11, ADR 0016)* Sección **Existencias** del Dashboard, visible con `inventory.view`: productos agotados y con existencia baja (control activo y producto comercialmente activo), y el total de productos con control activo **y comercialmente activos** (mismo alcance que los dos contadores de alerta; un producto comercialmente inactivo no suma en ninguno de los tres). Cada contador enlaza a Existencias con el filtro correspondiente; se resuelve con una consulta agrupada y no incluye top-5. Especificación: `docs/ui-specs/inventory-admin.md` y `docs/ui-specs/dashboard-admin.md`.
- *(Enmienda datada 2026-11-18, ADR 0020)* La tendencia diaria del Dashboard evoluciona de SVG generado en servidor a una gráfica interactiva con Chart.js 4.6.1 vendorizado y carga selectiva. Añade la cantidad de ventas registradas del día (mismos estados y mismo conjunto de registros que el importe), selección de un día con lectura fija (fecha, importe, cantidad) y enlace al listado administrativo filtrado por ese día, etiquetas permanentes de máximo/último/seleccionado, tooltip, resumen y tabla accesible. Los rankings continúan como tablas HTML. No se añaden métricas de utilidad, gasto, margen o recaudo, ni comparación de la serie con el período anterior. Especificación: `docs/ui-specs/dashboard-admin.md`; decisión: `docs/adr/0020-chartjs-dashboard-trend.md`. Esta enmienda supera, solo para esta capacidad, la prohibición general de bibliotecas de gráficos de las enmiendas 2026-10.

### Post-MVP
- ~~Dashboards visuales (gráficos de ventas por período, por producto, por cliente, por vendedor).~~ **(Enmienda datada 2026-10:** parcialmente incorporado al MVP como se describe arriba - tendencia diaria del importe y ranking de productos más vendidos del período. Permanecen Post-MVP los desgloses por cliente, los dashboards visuales más allá del Dashboard aprobado y cualquier biblioteca de gráficos fuera de la tendencia aprobada. **Actualización 2026-11-18:** la tendencia del Dashboard adopta Chart.js vendorizado (ADR 0020); la biblioteca de gráficos deja de ser Post-MVP para esa capacidad, no para el resto.**)**
- ~~Reportes de productos más vendidos.~~ **(Enmienda datada 2026-10:** incorporado al MVP como el ranking top 5 de "Productos más vendidos" del Dashboard.**)**
- Reportes de clientes con mayor volumen de compra.
- Reportes orientados a contabilidad más elaborados.

---

## 17. Riesgos

1. **Ambigüedad en el sistema de permisos:** al no estar definido el catálogo completo de permisos, existe riesgo de subestimar la complejidad de un sistema verdaderamente flexible de permisos por usuario. Mitigación: diseñar el mecanismo de permisos de forma extensible desde el inicio, aunque el catálogo inicial sea reducido.
2. **Control de existencias (enmienda datada 2026-10, ADR 0016):** el riesgo original -vendedor registrando ventas de producto ya no disponible- fue aceptado conscientemente cuando no existía control de inventario; la aprobación del control central de existencias lo mitiga **una vez implementado**, mientras tanto el riesgo sigue vigente. Riesgos residuales del nuevo diseño: la disponibilidad mostrada al vendedor es informativa y la validación definitiva ocurre al confirmar en el servidor; la calidad del saldo depende de que los conteos iniciales y de reactivación reflejen la realidad física; y la reparación de un saldo divergente es una acción manual y auditada (una cadena corrupta se informa como incidente, nunca se repara en silencio).
3. **Dependencia total de conectividad:** al no existir modo offline, una falla de red impide registrar ventas en el momento. El negocio aceptó este riesgo explícitamente por ser menos grave que los problemas de sincronización.
4. **Sin backups confirmados:** al ser el comprobante digital la única fuente de verdad de las ventas, la ausencia de una política de backups representa un riesgo de pérdida de información crítica del negocio. Se recomienda fuertemente definir una política aunque no fue solicitada explícitamente.
5. **Evolución futura no planificada en el modelo de datos:** si el negocio decide comercializar el software a otros negocios más adelante, podría requerir cambios estructurales significativos (aislamiento multi-tenant) no contemplados en el MVP.
6. **Falta de límite de tiempo para modificar/anular ventas:** esto facilita alteraciones tardías de información contable histórica. Es la regla vigente consolidada (BR-008, ADR 0005), no una decisión pendiente; el negocio podría solicitar revisarla en el futuro.

---

## 18. Decisiones pendientes

- Catálogo definitivo de permisos más allá de los identificados para ventas.
- Si el Administrador debería tener alguna restricción en operaciones críticas (no explorado en la entrevista).
- Formato definitivo del campo "código" (prefijos) para clientes, productos y listas de precios.
- Proveedor de correo saliente para recuperación de contraseña y futuras notificaciones.
- Presupuesto e infraestructura de despliegue (aún no definidos por el negocio).
- Servicio de media para fotos de producto en producción y páginas de error 502/503/504/413 del futuro proxy. El diseño de partida está documentado en ADR 0022; no están implementados y no forman parte de la iniciativa de Site icon/páginas de error.
- Política de backups (no solicitada explícitamente, pero recomendada dado el riesgo).
- Alcance exacto de "operación sensible" para fines de auditoría en cada módulo.

---

## 19. Supuestos

- Se asume que el vendedor siempre cuenta con conexión a internet en el momento de la venta (confirmado por el negocio, aunque es un supuesto operativo, no una garantía técnica).
- Se asume que el **nombre comercial** del cliente es suficientemente distintivo para la búsqueda en campo (no se definieron reglas de unicidad de nombre).
- Se asume que "código" en clientes/productos/listas no necesita ser único ni validado en el MVP, al no existir aún un formato definido.
- Se asume que un único negocio operará el sistema durante el MVP y el mediano plazo (sin multi-tenancy).
- Se asume que el negocio dispone de presupuesto limitado, por lo que las recomendaciones técnicas priorizarán bajo coste operativo.

---

## 20. Criterios de aceptación

```text
Given un vendedor autenticado y un cliente activo con lista de precios asignada
When el vendedor selecciona el cliente para iniciar una venta
Then el sistema muestra únicamente los productos activos con precio resoluble para ese cliente

Given un producto sin precio en la lista del cliente y sin precio en la lista predeterminada
When el vendedor consulta los productos disponibles para ese cliente
Then el sistema no muestra ese producto como opción de venta

Given una venta con productos y cantidades seleccionadas
When el vendedor confirma la venta
Then el sistema registra la venta con estado "activa", calcula el total correctamente y genera un comprobante digital asociado

Given una venta registrada por el vendedor A
When el vendedor B intenta modificarla o anularla
Then el sistema deniega la acción

Given una venta registrada y un cliente ya renombrado o desactivado después
When el vendedor o el administrador abre el comprobante de esa venta
Then el comprobante muestra el nombre comercial, el nombre del producto y el nombre del vendedor tal como estaban al momento de la venta

Given una confirmación de venta que ya fue exitosa
When el vendedor reintenta la misma confirmación (doble toque, refresco, conexión inestable)
Then el sistema devuelve la venta ya creada y no genera un segundo número de comprobante

Given dos confirmaciones simultáneas de la misma venta en curso
When ambas llegan al servidor
Then el sistema registra una sola venta y un solo comprobante

Given una confirmación de venta cuya respuesta se perdió y el vendedor cierra sesión
When vuelve a autenticarse
Then el sistema consulta el intento del actor sin depender de la sesión anterior y le muestra si la venta se registró, sin duplicarla

Given un intento de confirmación pendiente
When el vendedor intenta iniciar o confirmar otra venta
Then el sistema lo bloquea hasta resolver el intento

Given un intento de confirmación ya confirmado
When el vendedor vuelve a iniciar sesión o navega a otra sección
Then el sistema no le exige un reconocimiento adicional ni le bloquea el inicio de otra venta; el intento queda disponible solo para consultar el resultado

Given una venta que otro usuario ya modificó
When el vendedor guarda su versión anterior de esa venta
Then el sistema rechaza la acción indicando que la venta cambió, en lugar de sobrescribir el trabajo del otro usuario

Given un intento de modificación rechazado por conflicto de versión
When el vendedor lo revisa y decide reaplicarlo
Then el sistema le muestra el estado actual y su intento, le permite reabrir el formulario con esos datos y exige una confirmación explícita contra la versión actual; no aplica nada automáticamente

Given una venta con líneas y un producto que se debe quitar por error
When el vendedor modifica la venta y deja al menos una línea
Then el sistema guarda la venta sin esa línea, sin alterar los precios de las líneas que permanecen

Given una venta con una única línea
When el vendedor intenta quitarla
Then el sistema rechaza la acción porque una venta no puede quedar sin productos

Given una venta con una línea de 5 unidades a $1.000 y el precio vigente del producto cambió a $1.200
When el vendedor aumenta la línea a 7 unidades y el producto sigue activo con precio vigente
Then las 7 unidades conservan el precio congelado de $1.000 y no se crean líneas ni tramos nuevos

Given una venta con una línea de un producto inactivo o sin precio vigente para el cliente
When el vendedor intenta aumentar su cantidad
Then el sistema rechaza la modificación completa sin escribir la venta, la auditoría ni el inventario

Given una venta de un cliente inactivo
When el vendedor intenta aumentar cantidades o agregar productos
Then el sistema rechaza la modificación completa, pero permite reducir o eliminar líneas

Given una modificación que agrega una línea nueva
When el precio vigente del producto difiere del que se mostró al vendedor
Then el sistema no guarda la modificación, muestra la diferencia y exige una aceptación explícita de los precios actuales

Given una venta a la que el vendedor quiere anular
When no elige un motivo de la lista cerrada
Then el sistema rechaza la acción

Given una venta a la que el vendedor elige el motivo "otro" sin escribir una nota
When intenta anularla
Then el sistema rechaza la acción

Given una venta anulada
When el vendedor o el administrador la consulta
Then aparece de solo lectura y no ofrece ninguna acción de modificación

Given una línea de venta con cantidad 0, 1000 o un valor fraccionario
When el vendedor confirma o modifica la venta
Then el sistema rechaza la acción sin truncar ni redondear el valor

Given una venta registrada por el vendedor A
When el vendedor A la anula
Then el sistema cambia el estado de la venta a "anulada", conserva el registro histórico y genera una entrada de auditoría

# Anulación de ventas e inventario (enmienda datada 2026-11-19, ADR 0021)
Given una venta con control de existencias activo y un pendiente de N unidades en la generación vigente
When el vendedor o el administrador la anula con un motivo válido
Then el sistema restituye exactamente N unidades como un movimiento sale_cancellation, deja el pendiente en 0 y registra la anulación con autor, fecha y motivo en una sola transacción

Given una venta cuya deducción pertenece a una generación cerrada
When se anula en la generación vigente
Then la anulación no escribe movimiento y las unidades solo pueden reingresar por la entrada física ligada, dentro de su cupo

Given una venta con el control de existencias inactivo
When se anula
Then la anulación no escribe movimiento, no crea deuda pendiente y la reactivación sigue dependiendo de un conteo físico nuevo

Given una venta anulada
When se intenta registrar una devolución física de la generación vigente
Then el sistema la rechaza porque el pendiente es 0 y la anulación ya restituyó esas unidades

Given dos solicitudes simultáneas de anulación de la misma venta
When ambas se procesan
Then solo una escribe la restitución y la otra es un no-op idempotente

Given una anulación que no puede tomar los bloqueos de inventario
When se procesa
Then la venta no cambia, no se escribe movimiento ni auditoría y la respuesta 409 muestra el mensaje de reintento en la página completa

Given una venta anulada
When se consulta su comprobante
Then conserva su número y muestra la banda «ANULADA», la fecha y el autor de la anulación, el motivo y la nota cuando corresponde

Given una venta anulada
When se consultan los indicadores de ventas vigentes del período en que fue registrada
Then la venta no contribuye al conteo, al importe, al promedio, a la tendencia ni a los rankings; el listado administrativo y la exportación la conservan con su estado

Given un cliente sin lista de precios especificada al momento de crearlo
When el administrador guarda el nuevo cliente
Then el sistema le asigna automáticamente la lista de precios predeterminada

Given un administrador que desactiva un producto
When el vendedor intenta iniciar una nueva venta
Then ese producto ya no aparece como disponible, pero las ventas históricas que ya lo incluían permanecen inalteradas

Given un usuario con la cuenta desactivada por el administrador
When intenta iniciar sesión con la contraseña correcta
Then el sistema deniega el acceso con el mismo mensaje genérico que ante unas credenciales inválidas, sin revelar que la cuenta existe pero está inactiva

Given un usuario con la cuenta desactivada por el administrador
When intenta iniciar sesión con la contraseña incorrecta
Then el sistema deniega el acceso con ese mismo mensaje genérico, sin distinguir el motivo del fallo

# Pantalla de inicio del Vendedor (enmienda datada 2026-11)
Given un vendedor autenticado en su pantalla de inicio
When consulta el resumen de hoy
Then ve la cantidad de ventas válidas (activas y modificadas) y el monto total vendido del día, sin incluir las canceladas; si existen ventas canceladas creadas ese mismo día, se informan como nota complementaria

Given un administrador que modifica el precio de un producto en una lista
When existe una venta previa ya registrada con ese producto
Then el precio de la venta histórica no cambia (permanece el precio congelado al momento de la venta)

Given una venta modificada
When se consulta o imprime su comprobante
Then el comprobante conserva su número y fecha, muestra el estado actual, indica que fue modificada y referencia la última modificación de la auditoría

Given una venta modificada y luego anulada
When se consulta su comprobante
Then el estado principal es «anulada» y la modificación aparece como referencia histórica

Given un administrador que intenta desactivar la lista de precios predeterminada
When confirma la desactivación
Then el sistema rechaza la acción e informa que la lista predeterminada no puede desactivarse

Given un administrador que intenta desactivar una lista de precios asignada a clientes
When confirma la desactivación
Then el sistema rechaza la acción e indica el número de clientes que deben reasignarse antes de continuar

Given un administrador que desactiva una lista de precios sin clientes asignados y no predeterminada
When confirma la desactivación
Then la lista queda inactiva, conserva su historial, deja de poder asignarse a nuevos clientes y libera un cupo en el máximo de activas

Given un administrador que desactiva una lista y luego la reactiva
When aún quedan menos de 5 listas activas
Then la lista vuelve a estar activa y puede asignarse a clientes nuevamente

Given que ya existen 5 listas de precios activas
When el administrador crea o reactiva una lista adicional
Then el sistema rechaza la operación e informa que se alcanzó el cupo máximo de listas activas

# Nombre del cliente (estructura Opción C)
Given un administrador creando un cliente nuevo
When ingresa nombre comercial, primer nombre y primer apellido obligatorios (segundo nombre y segundo apellido opcionales)
Then el sistema crea el cliente y permite guardarlo

Given un administrador creando un cliente sin nombre comercial
When intenta guardar
Then el sistema rechaza la operación indicando que el nombre comercial es obligatorio

Given un administrador creando un cliente sin primer nombre
When intenta guardar
Then el sistema rechaza la operación indicando que el primer nombre es obligatorio

Given un administrador creando un cliente sin primer apellido
When intenta guardar
Then el sistema rechaza la operación indicando que el primer apellido es obligatorio

Given un administrador editando un cliente
When modifica cualquiera de los cinco campos de nombre
Then el sistema persiste los cambios y elimina espacios en blanco alrededor

# Reasignación explícita de PriceList
Given un administrador que quiere cambiar la PriceList de un cliente
When selecciona una PriceList activa diferente y guarda
Then el sistema reasigna al cliente a la nueva PriceList y la operación queda disponible para auditoría futura

Given un administrador intenta reasignar un cliente a una PriceList inactiva
When confirma la operación
Then el sistema rechaza la operación indicando que la PriceList está inactiva

Given un cliente ya tiene asignada la PriceList X
When el administrador intenta reasignar a la misma PriceList X
Then la operación es idempotente (no ejecuta UPDATE innecesario)

# Control de existencias (Enmienda datada 2026-10, ADR 0016)
Given un producto activo sin control de existencias
When el administrador lo activa con un conteo inicial de N unidades
Then el sistema crea el saldo en N unidades y registra el movimiento inicial puente, y las ventas pasan a descontar existencias en la misma transacción que registran la venta

Given un producto con control activo y saldo físico insuficiente para el carrito confirmado
When el vendedor confirma la venta
Then el sistema rechaza la venta completa indicando por producto cuántas unidades faltan, sin registrar la venta ni descontar existencias

Given una venta de un producto con control activo y un pendiente de N unidades en la generación vigente
When el administrador la anula
Then el sistema restituye N unidades como un movimiento sale_cancellation, deja el pendiente en 0 y conserva la venta anulada y su comprobante

Given una venta anulada con unidades descontadas en la generación vigente
When el administrador intenta registrar después la devolución física de esa mercancía
Then el sistema la rechaza porque la anulación ya restituyó esas unidades y el pendiente es 0; las unidades de generaciones cerradas siguen entrando por la puerta ligada

Given una venta anulada registrada antes de la generación actual de control
When el administrador registra el reingreso físico de esa mercancía
Then el sistema lo registra como entrada física de la generación vigente con la referencia comercial, sin modificar la venta anulada ni su pendiente

Given una venta vigente de la generación actual con unidades sin devolver
When el administrador registra una devolución física de más unidades de las descontadas
Then el sistema rechaza la devolución por exceder el pendiente, y una segunda devolución del mismo producto tampoco puede exceder lo que quede pendiente

Given una venta registrada antes de la activación de la generación actual de control
When el administrador registra el reingreso físico de la mercancía de esa venta
Then el sistema lo registra como una entrada física de la generación vigente que conserva la referencia comercial a la venta de origen, nunca como devolución de venta, sin alterar el pendiente de esa venta ni permitir doble contabilización, y el intento de registrarla como devolución de venta es rechazado

Given una venta mixta con deducciones en una generación cerrada y en la generación vigente
When el administrador registra la entrada de la generación anterior y la devolución de la vigente en cualquier orden, incluida una secuencia entrelazada
Then cada operación consume únicamente su propio cupo, ninguna duplica las unidades de la otra y el saldo final coincide con la suma del libro

Given una venta sin deducciones netas en generaciones anteriores
When el administrador intenta registrar una entrada física asociada a esa venta
Then el sistema la rechaza con un error tipado que indica que esa mercancía se devuelve con la devolución de venta, sin escribir movimiento ni auditoría

Given una venta con deducciones anteriores ya reingresadas por completo
When el administrador intenta registrar otra entrada asociada a esa venta
Then el sistema informa el cupo agotado, un caso distinto del de una venta sin deducciones anteriores

Given una venta cuya modificación en la generación vigente repuso más de lo que había descontado (pendiente negativo)
When el administrador intenta registrar una entrada asociada a una deducción anterior
Then el cupo de la entrada queda limitado por lo que la venta todavía adeuda físicamente y no puede excederlo

Given dos operaciones concurrentes que intentan reingresar las mismas unidades de una generación anterior
When se ejecutan simultáneamente
Then solo una consume el cupo y la otra se rechaza sin duplicar el reingreso

Given un producto con control activo cuyo saldo no coincide con la suma de su libro de movimientos
When el administrador ejecuta la comprobación de consistencia
Then el sistema informa el defecto (sin bloquear el resto de la operación que lo desencadenó) y la reparación solo procede como acción explícita y auditada cuando la cadena de movimientos es coherente; una cadena corrupta se informa como incidente y el sistema no la repara

Given un conteo por lote de varios productos donde uno de ellos tiene un conflicto
When el administrador lo envía
Then los productos sin conflicto quedan aplicados, el conflicto se informa por producto y no revierte los ya aplicados

# Mínimo de existencias, estados y módulo de inventario (Enmienda datada 2026-11, ADR 0016)
Given un producto con control de existencias activo y existencia 12
When el administrador define un mínimo de 15
Then el producto queda en estado «Existencia baja», el saldo no cambia y se registra una auditoría de cambio de mínimo con el valor anterior y el nuevo

Given un producto con control de existencias activo y mínimo 15
When el administrador cambia el mínimo al mismo valor
Then el sistema no escribe cambios ni auditoría e informa que el mínimo no cambió

Given un producto sin control de existencias
When el administrador intenta definir un mínimo
Then el sistema rechaza la operación sin crear un saldo y explica que debe activar el control primero

Given un producto con mínimo 10 y control activo
When el administrador desactiva el control y después lo reactiva con un conteo físico
Then el mínimo se conserva en 10 y la reactivación mantiene el valor anterior

Given un producto con control activo, existencia mayor que 0 y mínimo 0
When el sistema clasifica su estado
Then el estado es «Normal»: un mínimo de 0 nunca produce existencia baja

Given un producto sin control de existencias
When el administrador consulta Existencias y los contadores de alerta
Then el producto aparece como «Sin control» con existencia vacía, nunca como agotado, y no suma al badge, a las alertas ni a la disponibilidad de venta

Given un producto comercialmente inactivo con control activo y existencia 0
When el administrador consulta Existencias, el badge y el flujo de venta
Then el producto sigue visible en Existencias con su estado e historial, pero no participa en contadores, badge ni disponibilidad de venta

Given un administrador abriendo el conteo individual de un producto con existencia del sistema 12
When registra un conteo físico de 10
Then el sistema aplica el conteo como verdad física, informa la diferencia -2 contra el saldo que el servidor tenía y conserva el movimiento aunque la diferencia sea 0

Given un conteo masivo con productos con y sin control activo
When el administrador lo envía
Then los productos sin control se muestran deshabilitados con su explicación, el conteo nunca activa el control y cada producto se procesa de forma independiente

Given un vendedor consultando el catálogo de venta de un producto con control activo
When el saldo mostrado cambia antes de confirmar la venta
Then la disponibilidad mostrada era informativa y no reservó unidades; el servidor revalida al confirmar y rechaza la venta completa indicando la falta por producto

Given un movimiento de existencias con referencia a una venta
When el administrador consulta Movimientos sin autorización sobre esa venta concreta
Then el número de venta se muestra como texto plano, sin un enlace que termine en 404; con autorización sobre la venta, se muestra como enlace a su detalle

Given un usuario sin el permiso `inventory.view`
When navega por la interfaz de negocio
Then no ve la entrada de Inventario ni el badge de alertas, y el badge no ejecuta consultas para él

Given un cambio real del mínimo de existencias
When la actualización se confirma
Then la actualización del saldo y la fila de auditoría `STOCK_MINIMUM_LEVEL_CHANGED` se escriben en la misma transacción, o no se escribe ninguna de las dos

# Identidad de la empresa (Enmienda datada 2026-11-15, ADR 0019)
Given un despliegue sin COMPANY_NAME
When se abre el inicio de sesión, la barra lateral o un comprobante
Then se muestra «Snacksales» como nombre comercial y nunca «SnackSales» como identidad visible

Given COMPANY_NAME=Snacho's y la aplicación reiniciada
When se abre el inicio de sesión, la barra lateral o un comprobante
Then se muestra «Snacho's» en todos ellos y en el título de la página

Given un valor de COMPANY_NAME vacío, con salto de línea o de más de 60 caracteres
When arranca la aplicación
Then el arranque falla con un error de configuración claro y no se muestra un encabezado vacío

Given un Administrador con company.manage_logo
When carga una imagen válida, la recorta y guarda el logo
Then el servidor valida y recodifica la imagen, genera el maestro y las versiones display/small con la forma elegida, sube la versión y audita COMPANY_LOGO_UPDATED

Given un logo existente
When el Administrador cambia solo la forma sin subir otra imagen
Then se regeneran las versiones desde el maestro, se audita el cambio de forma y no se duplica la imagen

Given un logo existente
When el Administrador confirma quitarlo
Then la identidad vigente queda sin logo y muestra la inicial, la forma vuelve a circular,
la versión sube y las versiones anteriores se conservan hasta cumplir la retención;
las URL antiguas siguen funcionando hasta entonces y la auditoría permanece

Given una venta histórica
When se abre su comprobante en cualquiera de las cuatro superficies
Then se muestra la identidad vigente de la empresa, no una copia congelada por venta,
con el logo a la izquierda, el número a la derecha y la fila del cliente rotulada «Cliente:»

Given una venta histórica
When se imprime el comprobante
Then el logo mide 24 mm, el nombre y el número son legibles
y el resultado es usable en color y en blanco y negro

Given un logo ausente
When se abre la barra lateral, el inicio de sesión o el comprobante
Then la barra lateral muestra la inicial en un círculo, el inicio de sesión solo el nombre
y el comprobante solo el nombre, sin cambios de dimensiones

Given un Vendedor
When navega por la interfaz
Then no ve la entrada Empresa y no puede abrir la página, el maestro ni los endpoints de escritura

Given un Administrador sin company.manage_logo
When intenta abrir el editor o guardar
Then recibe 403 y no se escribe nada

Given un cambio de logo
When se consulta Auditoría con el módulo Empresa
Then se ven las filas COMPANY_LOGO_UPDATED con campo logo/forma, valores anterior/nuevo y autor,
sin imágenes ni bytes en la auditoría

Given una exportación CSV o XLSX
When se genera
Then el encabezado sigue en la primera fila y no se añade logo ni título

Given un logo guardado
When se abre una página normal o una página de error
Then la pestaña muestra el Site icon vigente (o el monograma si no hay logo),
con la variante y la caché acotada por la retención

Given un logo heredado sin Site icon
When se ejecuta el backfill
Then se generan las tres variantes sin volver a subir la imagen, sin subir la versión
y sin cambiar la fecha de actualización

Given una solicitud inválida, un permiso insuficiente gestionado por el mecanismo de error, un recurso inexistente o un fallo del servidor
When el flujo responde 400, 403, 404 o 500
Then se muestra una página propia en español, sin shell y sin datos técnicos,
con el nombre comercial y una acción para volver al inicio;
los 403 directos que hoy devuelven texto plano no se normalizan en esta iniciativa

Given una caída de la base de datos
When se produce un error 404 o 500
Then la página de error se renderiza sin consultar la base y el favicon usa su fallback

Given una sesión expirada o un fallo de CSRF
When la acción viaja por HTMX
Then el usuario termina en una navegación completa al login o en una recarga segura,
sin vaciar el contenido ni insertar el login dentro de un fragmento

Given un usuario que abre `/`
When no hay sesión, o es Vendedor, Administrador, sin rol o superusuario técnico
Then el despacho existente lo lleva al login, `/panel/` o `/admin/` según corresponda
```

---

## 21. MVP

El MVP debe permitir que el negocio opere completamente su ciclo de venta digitalizado:

- Administrador puede dar de alta usuarios, clientes, productos y listas de precios, y asignar precios y listas a clientes.
- Vendedor puede iniciar sesión desde su celular, seleccionar un cliente, ver productos con el precio correcto ya resuelto, registrar una venta y obtener un comprobante digital.
- Ventas pueden consultarse, filtrarse y (según el rol) modificarse o anularse, quedando todo respaldado por auditoría.
- Con el control de existencias activo en un producto, registrar o modificar una venta descuenta o acredita existencias en la misma operación, anular restituye el pendiente de la generación vigente, y el Administrador puede activar/desactivar el control, contar, registrar entradas/mermas/devoluciones, definir mínimos, consultar la disponibilidad y comprobar la consistencia del libro. *(Enmienda datada 2026-10, ADR 0016; precisión datada 2026-11; enmienda datada 2026-11-19, ADR 0021; implementado; pendiente de revisión final del responsable del producto.)*
- La interfaz es utilizable cómodamente tanto en celular como en escritorio.
- La identidad de la empresa (nombre comercial configurable y logo opcional) se muestra de forma consistente en la navegación, el inicio de sesión, el restablecimiento y los comprobantes, con fallback de inicial cuando no hay logo; el logo también se usa como Site icon de la pestaña, con monograma/fallback y backfill para logos existentes. *(Enmienda datada 2026-11-15, ADR 0019; enmienda datada 2026-11-23, ADR 0022.)*
- El sistema presenta páginas propias 400/403/404/500 y CSRF, resuelve la sesión expirada en HTMX sin romper el contenido y redirige `/` según el rol. *(Enmienda datada 2026-11-23, ADR 0022.)*

No se considera completo el MVP si falta cualquiera de los elementos marcados como "Incluido en MVP" en la sección 4.

---

## 22. Roadmap

### MVP (fase actual)
Ver secciones 4 y 21.

### Versión posterior (corto/mediano plazo)
- Precios especiales por cliente y producto (overrides).
- Envío automático de comprobantes por WhatsApp/correo.
- Revisión de política de tiempo límite para modificar/anular ventas.
- Ampliación del catálogo de permisos según necesidades reales de operación.

### Posibles funcionalidades futuras (largo plazo, sin compromiso actual)
- Dashboards visuales y reportes avanzados de negocio. *(Enmienda datada 2026-10: una primera ampliación del Dashboard -períodos, comparación, tendencia y rankings- ya está en el MVP; ver sección 16.)*
- Manejo de crédito/fiado y cuentas por cobrar.
- Evolución hacia arquitectura multi-tenant para comercializar el software a otros negocios similares.
- Formato de codificación con prefijos para clientes, productos y listas de precios.
- Posible facturación electrónica con validez fiscal, si el negocio decide formalizarse tributariamente en ese aspecto.

