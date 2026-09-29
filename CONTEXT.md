# SnackSales

Sistema de gestión de ventas para una microempresa de snacks. Digitaliza el proceso de venta en campo y la gestión administrativa (clientes, productos, precios, usuarios), estableciendo el comprobante digital como fuente de verdad de las ventas.

## Language

### Users and Access

**User**:
Persona con acceso al sistema (Administrador o Vendedor). Se autentica con correo y contraseña. Puede estar activa o inactiva; desactivar un usuario revoca acceso sin eliminar historial.
_Avoid_: usuario, cuenta, empleado

**Vendor**:
User con permisos para registrar ventas en campo desde su celular. Su nombre completo es obligatorio y se muestra en los comprobantes.
_Avoid_: vendedor, vendedora

**Administrator**:
User con control total del sistema: gestiona usuarios, clientes, productos, listas de precios, permisos y consulta ventas y auditoría.
_Avoid_: admin, administrador (en código usar `admin`)

**Group**:
Conjunto de permisos asignado a un User. Representa el rol del usuario. Los dos Groups semilla son `Administrador` (todos los permisos del catálogo) y `Usuario general` (conjunto base). Los permisos efectivos de un User son la unión de los permisos de sus Groups y sus concesiones directas, menos las revocaciones explícitas.
_Avoid_: role, rol

**Permission**:
Acción concreta que puede activarse o desactivarse por usuario, representada como un codename (ej: `sales.create`). El catálogo se define en código (`apps/accounts/permissions.py`, 21 codenames) y se siembra en la base por la migración `accounts.0003` (idempotente, nunca borra asignaciones existentes). Es extensible.
_Avoid_: permiso, derecho

**PermissionOverride**:
Marcador que revoca un Permission concreto para un User, de forma que permanece revocado aunque un Group lo conceda. Una revocación explícita siempre vence a una concesión (incluso directa); el código de resolución estatal es `PermissionState` (`effective` + `source`) en `apps/accounts/permissions.py`.
_Avoid_: override (en español), excepción de permiso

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

### Sales

**Sale**:
Transacción registrada por un Vendor para un Client. Tiene estados: `active`, `modified`, `cancelled`. Se crea inmediatamente como `active` (sin borradores). El número de comprobante se genera atómicamente al crearla. El precio unitario de cada línea queda congelado al momento de la venta.
_Avoid_: venta, factur

**SaleItem**:
Línea de producto dentro de una Sale. Contiene product, quantity, unit_price (congelado) y subtotal. Los productos inactivos permanecen intactos en el historial.
_Avoid_: detalle de venta, línea de venta

**Receipt**:
Documento digital interno generado automáticamente al confirmar una Sale. Es HTML renderizado (Django Template), accesible por URL, optimizado para pantalla e impresión. Número secuencial inmutable por año (YYYY-NNNNN). Se crea en la misma transacción atómica que la Sale.
_Avoid_: comprobante, factura

**ReceiptSequence**:
Control de secuencia de números de comprobante por año. Una fila por año con `last_number`. Se usa `SELECT ... FOR UPDATE` para seguridad ante concurrencia.
_Avoid_: secuencia, numeración

### Operations

**AuditLog**:
Registro inmutable de operaciones sensibles. Un registro por campo modificado en UPDATE. Almacena: user, timestamp, action, entity_type, entity_id, field, old_value, new_value. Soporta acciones semánticas (ej: `SALE_CANCELLED`).
_Avoid_: auditoría, log de auditoría

**Price Resolution**:
Proceso de determinar el precio aplicable a un Product para un Client en el momento de una Sale. Busca en la PriceList del Client; si no existe, busca en la PriceList predeterminada; si tampoco, el producto no está disponible para ese Client.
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
Página post-login del Administrator (`/panel/`). Es el hub por rol: la ruta y el URL name (`accounts:dashboard`) son únicos para todos los Users; el contenido divide en Dashboard (superusers o membresía del Group `Administrador`) y Workspace (el resto). El acceso al Dashboard es una decisión de rol, no de permiso: un Vendor con un permiso adicional nunca ve métricas agregadas. Se implementa en `apps/accounts/navigation.py` + `views.py`; la agregación de métricas vive en `apps/reports/services.py`.
_Avoid_: home, inicio, home del admin

**Workspace**:
Página post-login del Vendor (`/panel/`). Lista de acciones operativas (Nueva venta, Mis ventas, Cartera de clientes, Productos) resuelta por permisos efectivos del catálogo. Un User sin permisos ve un mensaje de cuenta sin permisos. Se mantiene como landing page con tarjetas de acceso rápido; la sidebar complementa la navegación, no la reemplaza.
_Avoid_: escritorio del vendedor, home del vendedor

**Gestión de clientes (Client Management)**:
Superficie administrativa de gestión de Clients dentro del Application Shell (ADR 0007): listado (`customers:admin_list` → `/clientes/gestion/`), detalle, creación y edición como páginas completas, y toggle de estado Activo/Inactivo mediante un modal HTMX (`customers:toggle_status`). Independiente de la Cartera de clientes; es la interfaz principal que reemplazó el CRUD de Django Admin para Clients (que sigue registrado solo como superficie secundaria).
_Avoid_: crm de clientes, panel de clientes, clients admin

**Cartera de clientes (Client Cartera)**:
Superficie de consulta de Clients orientada al Vendor (`customers:list` → `/clientes/`). Mobile-first y enfocada a la venta: solo la información necesaria para vender, sin exponer la estructura de PriceLists. Independiente de la Gestión de clientes, aunque ambas representan la misma entidad Client.
_Avoid_: listado de clientes, agenda de clientes

**Gestión de productos (Product Management)**:
Superficie administrativa de gestión de Products dentro del Application Shell (ADR 0008): listado en cuadrícula de tarjetas (`products:admin_list` → `/productos/gestion/`), detalle, creación y edición como páginas completas, y toggle de estado Activo/Inactivo mediante el modal de estado compartido (`products:toggle_status`). Independiente del Catálogo de productos; es la interfaz principal que reemplazó el CRUD de Django Admin para Products (que sigue registrado solo como superficie secundaria). No muestra precios: pertenecen al dominio de Pricing.
_Avoid_: admin de productos, catálogo admin, products admin

**Catálogo de productos (Product Catalog)**:
Superficie de consulta de Products orientada al Vendor (`products:list` → `/productos/`). Lectura de productos activos sin administrar el catálogo. Independiente de la Gestión de productos, aunque ambas representan la misma entidad Product.
_Avoid_: listado de productos, gestor de productos

## Rules

- A Client always has exactly one PriceList assigned (never null).
- The unit_price in a SaleItem is frozen at the moment of sale; it does not change if PriceLists are modified later.
- A Sale cannot be created without an associated Client.
- A Product without a resolvable price (neither in the Client's list nor in the default list) cannot be included in a Sale for that Client.
- A Vendor can only modify or cancel Sales where they are the registered vendor.
- Deactivating a Product or Client preserves all historical Sale data intact.
- The default PriceList is always active and can never be deactivated or deleted; it stops being default only by explicit promotion through set_default_pricelist.
- A PriceList assigned to one or more Clients cannot be deactivated; Clients are never reassigned automatically.
- At most 5 PriceLists can be active at once (the default counts toward the cap); reactivating a deactivated PriceList requires an available slot.
- Deactivating a User does not invalidate existing sessions.
- A Sale always generates a Receipt atomically in the same transaction; a Sale without a Receipt cannot exist.
- The effective permissions of a User are (Group permissions union direct grants) minus explicit revokes; a revoke always wins, even over a direct grant.
- Explicitly granting a permission clears any standing revoke; restoring removes both the direct grant and the revoke.
- A non-superuser Administrator can never revoke their own `users.permissions` (management would strand the account).
- A Client's NIT and phone are optional; when provided, each must be valid (NIT: correct verification digit; phone: valid Colombian number). An invalid value rejects the save; there is no "save with warning".
- A Client's Department and Municipality are optional but not independent: a Municipality requires a Department, and the pair must exist in DIVIPOLA. Both are stored with the catalog's own spelling.
- A Municipality is never resolved on its own; 67 municipality names in DIVIPOLA belong to more than one Department.
