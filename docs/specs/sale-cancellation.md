# Anulación de ventas con restitución de inventario

**Estado:** especificación aprobada (2026-11-19). Implementación completa: tickets 01-06 implementados y verificados (2026-11-20).
**Autoridad de la decisión:** `docs/adr/0021-sale-cancellation-restores-stock.md`.
**Reglas de negocio:** `docs/PRD.md` FR-038, BR-029 y sus enmiendas datadas 2026-11-19.
**Regla histórica sustituida:** `docs/adr/0016-inventory-stock-control.md` (2026-10). `docs/spec-mvp.md` está congelado y no se modifica.

## 1. Propósito

Definir el comportamiento funcional y técnico de la anulación de una venta y su integración con el inventario: qué se restituye, cuándo, cómo se evita una doble restitución, cómo se audita, cómo se muestra en el comprobante y cómo se refleja en los reportes.

La decisión sustituye la regla anterior de "anular no repone existencias". Desde 2026-11-19, anular una venta restituye exactamente las unidades que esa venta descontó y todavía no había restituido en la generación de control vigente.

## 2. Diagnóstico

- `cancel_sale` cambia el estado a `cancelled`, valida el motivo y escribe `SALE_CANCELLED`; hoy no escribe inventario.
- No existe `stock_applied`. La fuente de verdad es el libro de movimientos: `pending_deduction = -SUM(delta)` sobre los tipos de ciclo de vida de la venta en la generación vigente.
- `modify_sale` ajusta existencias con la cantidad comercial de las líneas editadas. Eso puede restituir unidades que la venta nunca descontó (por ejemplo, una venta registrada antes de activar el control). La decisión corrige también ese comportamiento.
- El modelo de generaciones impide restituir automáticamente deducciones de generaciones cerradas: el conteo de reactivación ya fijó la realidad física. Esas unidades solo entran por la puerta ligada existente.
- Los reportes del dashboard incluyen hoy `active`, `modified` y `cancelled` en todas las cifras. La decisión los separa: las anuladas salen de los KPI de ventas vigentes y se conservan en listados y exportaciones.
- El formulario de anulación está boosteado por `hx-boost="true"` del shell. Un `400` o un `409` no se intercambiaría en htmx y el usuario no vería el error. Se corrige con `hx-boost="false"` en el formulario.

## 3. Reglas de negocio

| ID | Regla |
|---|---|
| RC-01 | La anulación restituye, por cada Product, `max(0, pending_deduction)` de la generación de control vigente. |
| RC-02 | No restituye deducciones de generaciones cerradas. Esas unidades solo pueden reingresar por `register_entry(origin="sale_return")`, con su cupo, su nota y `inventory.adjust`. |
| RC-03 | Si el control está inactivo al anular, no se escribe movimiento ni se crea deuda pendiente. La reactivación sigue dependiendo de un conteo físico nuevo. |
| RC-04 | La restitución ocurre una sola vez por venta y producto, durante toda la vida de la venta. La respalda un constraint parcial único. |
| RC-05 | La anulación es terminal: la venta no se reactiva, no se modifica y conserva su número de comprobante. |
| RC-06 | El motivo es obligatorio y pertenece al vocabulario cerrado existente; `otro` exige nota. No se añaden motivos de calidad. |
| RC-07 | Permisos: `sales.cancel_own` para las ventas propias y `sales.cancel_all` para cualquiera. La restitución automática no exige `inventory.adjust`; la puerta ligada sí. |
| RC-08 | Venta, inventario y auditoría son atómicos. Si la restitución no puede completarse, la anulación falla completa y no deja la venta anulada sin restitución. |
| RC-09 | La anulación deja evidencia en `AuditLog` con autor, fecha, motivo y nota. |
| RC-10 | El comprobante conserva su número, se identifica como ANULADA y muestra fecha, autor, motivo y nota. No se emite un comprobante nuevo. |
| RC-11 | Los KPI de ventas vigentes excluyen las anuladas por su estado actual, incluso retroactivamente. El listado administrativo y la exportación las conservan. |
| RC-12 | La modificación topa sus deltas positivos en `max(0, min(R, P_g))`. Los deltas negativos mantienen su comportamiento y su validación de disponibilidad. |
| RC-13 | Tras la anulación, la puerta de devolución de la generación vigente queda cerrada por pendiente 0. La puerta ligada de generaciones cerradas se conserva. |
| RC-14 | La merma posterior es una operación explícita del Administrador; no hay aprobación previa ni flujo automático de calidad. |

### 3.1. Precisión de RC-12 y RC-13

Un `sale_modification` positivo `R` en la generación `g` solo puede aplicarse si `P_g > 0` antes del movimiento. `P_g` solo es positivo si la venta descontó en `g`: se registró en `g`, o un aumento/agregado en `g` descontó unidades. Un `sale_modification` positivo en una generación posterior sin deducción previa en esa generación **no puede existir bajo la fórmula nueva**; si existe, es un movimiento histórico de la implementación anterior.

Los movimientos históricos positivos pueden dejar `P_g < 0`. No se reescriben. La anulación escribe `max(0, P_g)` y la entrada ligada se acota por `outstanding`, de modo que el total restituido coincide con el total descontado sin una segunda restitución automática.

## 4. Flujo funcional

1. El Vendedor, desde el detalle de su venta, o el Administrador, desde el detalle administrativo, abre **Anular**.
2. El diálogo compartido advierte que se anula la **venta completa**, que es irreversible y que las unidades con control activo vuelven al inventario.
3. La pantalla muestra cliente, fecha y total, y pide motivo y nota.
4. Al enviar:
   - Se valida el permiso y la pertenencia.
   - Se bloquea la venta.
   - Si ya está anulada, se redirige al detalle sin escribir nada.
   - Se valida el motivo bajo el lock.
   - Se calcula y escribe la restitución.
   - Se cambia el estado, se incrementa la versión y se audita.
   - Se redirige al detalle con «La venta fue anulada.».
5. Si hay contención de inventario, se re-renderiza la pantalla con `409` y el mensaje de reintento; la venta queda intacta.
6. La venta anulada se muestra en solo lectura, con el comprobante disponible.

## 5. Diseño técnico

### 5.1. Tipo de movimiento

Nuevo `StockMovement.Kind.SALE_CANCELLATION = "sale_cancellation"`, etiqueta «Anulación de venta», delta positivo.

Clasificación:
- `POSITIVE_DELTA_KINDS`: sí, delta > 0.
- `SALE_REFERENCE_KINDS`: sí.
- `PENDING_DEDUCTION_KINDS`: sí, por derivación (`SALE_REFERENCE_KINDS - {RECEIPT}`).
- `NEGATIVE_DELTA_KINDS`: no.
- No es una entrada física: no usa `EntryOrigin`, no exige nota, no emite `STOCK_ENTRY_REGISTERED`.

La inclusión en el conjunto de ciclo de vida es una invariante. Al cerrarse la generación, el movimiento de anulación reduce `prior_deduction`; sin esa membresía, la puerta ligada podría reingresar unidades ya restituidas.

### 5.2. Escritor compartido

Un solo núcleo interno de conciliación, invocado por modificación y anulación:

```
_apply_sale_stock_movements(sale, requested_deltas, kind, actor)
    -> list[StockMovement]
```

Pasos:
1. Agregar deltas por Product y descartar los netos cero.
2. Bloquear los `StockLevel` activos en orden ascendente con `_acquire_stock_locks` (lock_timeout y traducción de `55P03`/`40P01` a `StockContentionError`).
3. Calcular `P` bajo el lock, en una lectura agrupada, no una por Product.
4. Por Product:
   - delta positivo: `aplicado = max(0, min(delta, P))`.
   - delta negativo: `aplicado = delta`, con la validación de disponibilidad actual.
   - `aplicado == 0`: no se escribe fila.
5. Escribir `StockMovement` con `kind`, `sale`, `actor`, `control_generation = level.control_generation`, `balance_after`, `seq = _next_seq`, `note=""`.
6. Actualizar `level.quantity`.
7. No emitir fila `STOCK_*`; la evidencia es `SALE_CANCELLED` y el propio movimiento.

`modify_sale` pasa sus deltas comerciales (eliminación `+quantity`, reducción `old-new`, aumento `-delta`, agregado `-quantity`) y obtiene el tope.

`cancel_sale` usa `restitute_stock_for_sale_cancellation(sale, actor)`:
- Lee los Products candidatos del libro (los que tienen movimientos de ciclo de vida de esa venta).
- Bloquea sus niveles.
- Recalcula `P` bajo el lock.
- Escribe `+max(0, P)` por Product.

El conjunto de candidatos es estable antes del lock porque la venta está bloqueada (ninguna modificación puede añadir Products) y las devoluciones/entradas solo escriben para Products que ya tienen movimientos de esa venta.

### 5.3. Algoritmo de `cancel_sale`

```
_require_sale_authorization(sale, actor, "cancel")
transaction.atomic():
    locked = Sale.objects.select_for_update().get(pk=sale.pk)
    if locked.status == CANCELLED: refresh y return   # idempotente
    validar motivo/nota
    restitute_stock_for_sale_cancellation(locked, actor)  # locks StockLevel
    locked.status = CANCELLED
    locked.cancel_reason / cancel_notes
    locked.version += 1
    locked.save(...)
    log_action(SALE_CANCELLED, status)
    log_action(SALE_CANCELLED, cancel_reason)
    if nota: log_action(SALE_CANCELLED, cancel_notes)
```

La restitución va antes del cambio de estado, pero todo comparte transacción. El motivo se valida antes de tocar stock.

### 5.4. Constraints y migración

Una migración `apps/inventory/migrations/0002_sale_cancellation_kind.py`:
1. `AlterField` de `StockMovement.kind` con el nuevo choice.
2. `RemoveConstraint`/`AddConstraint` de `stock_movement_positive_kind_delta` para incluir `sale_cancellation`.
3. `RemoveConstraint`/`AddConstraint` de `stock_movement_sale_reference_kind` para incluir `sale_cancellation`.
4. `AddConstraint` `stock_movement_cancellation_requires_sale`:
   `~Q(kind="sale_cancellation") | Q(sale__isnull=False)`.
5. `AddConstraint` `unique_stock_movement_sale_cancellation`:
   `UniqueConstraint(fields=["sale", "product"], condition=Q(kind="sale_cancellation"), name=...)`.

Sin migración de datos y sin SQL crudo. El delta positivo ya queda cubierto por el punto 2.

### 5.5. Concurrencia

Orden global: `SaleConfirmationAttempt -> Client -> Sale -> StockLevel (Product ascendente) -> ReceiptSequence`.

- La anulación bloquea la venta y luego los niveles, en orden ascendente.
- La devolución y la entrada ligada bloquean un solo nivel y nunca la venta. No hay ciclo.
- La modificación bloquea venta y niveles; se serializa con la anulación en la venta.
- El pendiente se recalcula **después** de tomar los locks, para que una devolución concurrente no se cuele.
- Dos anulaciones: la segunda ve `cancelled` y no escribe.
- Anulación vs. devolución: si la devolución gana, la anulación restituye el pendiente reducido; si la anulación gana, la devolución ve pendiente 0 y se rechaza.
- Anulación vs. desactivación/reactivación: serializan en el nivel; si el control se congeló, no se escribe; si se reactivó, el pendiente de la nueva generación es 0.
- Anulación vs. reparación: serializan; la reparación siempre ve el libro completo.
- Contención: `409 Conflict`, rollback total, reintento seguro.

### 5.6. Idempotencia

- Una venta ya anulada devuelve sin escribir. El motivo guardado prevalece.
- La restitución y el cambio de estado comparten transacción: un fallo no deja la venta anulada sin restitución.
- El constraint parcial único es la segunda barrera contra una segunda restitución.

## 6. Interacción con devoluciones físicas

```
P  = pending_deduction = -SUM(delta de sale, sale_modification, sale_return,
                              sale_cancellation en la generación vigente)
PD = prior_deduction   = -SUM(los mismos tipos en generaciones < vigente)
PR = PD - reentered     # reentered = SUM(receipt ligados a la venta, todas las generaciones)
OUT = P + PR
cupo ligado = max(0, min(PR, OUT))
```

- `record_sale_return` sigue siendo la devolución física de la generación vigente.
- Tras una anulación, su pendiente es 0 y rechaza cualquier cantidad positiva.
- Se mejora el mensaje cuando el pendiente es 0, sin cambiar el tipo de error ni la regla: «La venta no tiene unidades pendientes de devolución en la generación vigente. Si la venta fue anulada, la anulación ya restituyó sus unidades.».
- La entrada ligada de generaciones cerradas se conserva con sus condiciones actuales: control activo, `inventory.adjust`, nota obligatoria, referencia a la venta, cupo `max(0, min(PR, OUT))`.

### 6.1. Matriz de implementación nueva

Todo `M` positivo cumple `aplicado <= P`.

| # | Secuencia | `P` antes del `M` positivo | `M` aplicado | `C` | `record_sale_return` después | Cupo ligado | Cuadre |
|---|---|---|---|---|---|---|---|
| N1 | `V -10` g1 → `M +5` g1 (reduce) → anular g1 | 10 | `+5` (`5 <= 10`) | `+5` | Rechaza (P=0) | 0 | 10 = 5 + 5 |
| N2 | `V -10` g1 → `M -5` g1 (aumenta) → anular g1 | N/A (delta negativo) | `-5` | `+15` | Rechaza (P=0) | 0 | 15 = 15 |
| N3 | `V -10` g1 → `M -5` g2 (aumenta) → anular g2 | N/A (delta negativo) | `-5` | `+5` | Rechaza (P=0) | `PD=10, OUT=10` → 10 | 15 = 5 + 10 |
| N4 | `V -10` g1 → `M -5` g2 (aumenta) → `M +3` g2 (reduce) → anular g2 | 5 | `+3` (`3 <= 5`) | `+2` | Rechaza (P=0) | `PD=10, OUT=10` → 10 | 15 = 3 + 2 + 10 |
| N5 | `V -10` → `R +4` → `M +10` (reducir a 0) → anular | 6 | `+6` (tope `10 -> 6`) | 0 | Rechaza (P=0) | 0 | 10 = 4 + 6 |
| N6 | Venta sin control → activar control → `M +5` (reduce) → anular | 0 | `0` (tope `5 -> 0`) | 0 | Rechaza (P=0) | 0 | 0 movimientos |
| N7 | `V -10` g1 → desactivar → anular → reactivar g2 → `E` | N/A | N/A | 0 | Rechaza (inactivo / gen cerrada) | `PD=10, OUT=10` → 10 | 10 = 10 |
| N8 | `V -10` → `R +3` → anular | N/A | N/A | `+7` | Rechaza (P=0) | 0 | 10 = 3 + 7 |

Aclaraciones:
- **N3** es un aumento, no una reducción: el `-5` descuenta unidades nuevas en g2, por eso `P_2 = 5` y la anulación sí escribe `+5`.
- **N4** muestra que un `M` positivo en g2 sí es posible bajo la fórmula nueva, pero solo porque un aumento previo en g2 creó el pendiente.
- **N5** muestra el tope: la línea se reduce de 10 a 0, pero el pendiente antes era 6 (por la devolución de 4), así que el movimiento es `+6`.
- **N6** muestra el caso "control activado después del registro": la reducción no escribe nada.

### 6.2. Matriz de movimientos históricos heredados

Un `M` positivo que viola `aplicado <= P` solo pudo crearlo la implementación anterior.

| # | Secuencia heredada | `P` antes del `M` positivo | ¿Compatible con la fórmula nueva? | `M` real | `C` | `record_sale_return` después | Cupo ligado | Cuadre |
|---|---|---|---|---|---|---|---|---|
| H1 | `V -10` g1 → `M +5` g2 (histórico) → anular g2 | 0 | **No**: la nueva escribiría 0 | `+5` | 0 | Rechaza (P=-5) | `PD=10, OUT=-5+10=5` → 5 | 10 = 5 (M) + 5 (E) |
| H2 | `V -10` g1 → `M +4` g2 (histórico) → `M -3` g2 (aumento, válido) → anular g2 | 0 | **No** para `+4`; el `-3` sí | `+4`, `-3` | 0 | Rechaza (P=-1) | `PD=10, OUT=-1+10=9` → 9 | 13 = 4 + 9; descontadas 10 + 3 = 13 |
| H3 | Venta 15 sin control → activar → `M +15` g1 (histórico) → anular | 0 | **No**: sobre-restitución histórica | `+15` | 0 | Rechaza (P=-15) | `PD=0, OUT=-15` → 0 | 15 restituidas por el M; saldo inflado en 15; sin reparación |
| H4 | H1 → desactivar/reactivar g3 → `E` | N/A | N/A | N/A | 0 | Rechaza (gen cerrada) | `PD=5, OUT=5` → 5 | 10 = 5 + 5 |

### 6.3. Limitación de generaciones cerradas

Reducir o eliminar una línea de una venta cuya deducción vive en una generación cerrada no escribe movimiento bajo la fórmula nueva y no reduce el cupo de la entrada ligada, porque el cupo sigue siendo `prior_quota` acotado por `outstanding`. El operador debe declarar la cantidad físicamente devuelta. Es la contrapartida de no reescribir generaciones cerradas.

## 7. Auditoría

- `SALE_CANCELLED` con tres filas: `status`, `cancel_reason`, `cancel_notes` (esta última solo si hay nota).
- Cada fila lleva `user` y `created_at`.
- No se añade una acción de stock: los movimientos derivados de venta se evidencian con la acción de la venta y con el `actor` y el `sale` del movimiento.
- La pantalla Auditoría identifica una anulación con `otro`: filtrar por «Venta cancelada» y leer `cancel_reason`/`cancel_notes`. No hay mecanismo nuevo de notificaciones.
- El comprobante toma fecha y autor de la misma fuente (`_sale_transitions`), sin columnas nuevas.

## 8. Reportes

- Constante única `VALID_SALE_STATUSES = (ACTIVE, MODIFIED)` en `apps/sales/models.py`; `VENDOR_DAY_STATUSES` pasa a ser un alias.
- Se aplica a `sales_section`, `trend_section`, `vendor_ranking_section` y `product_ranking_section`.
- Etiquetas: «Ventas vigentes», «Importe de ventas vigentes», «Valor promedio por venta vigente», «Importe diario de ventas vigentes», columna «Ventas vigentes», rankings «... de ventas vigentes». Nunca «Ingresos» ni «Recaudo».
- Leyenda única: «No incluye ventas anuladas · Variación vs. período anterior equivalente».
- Estados vacíos: «No hay ventas vigentes en este período...».
- Lectura de la barra: «Ventas vigentes: N».
- Listado administrativo y exportación: sin cambios; siguen mostrando todos los estados con su columna/filtro. El «Total» del listado es un subtotal del filtro, no un KPI.
- Sin KPI nuevo de anulaciones; queda diferido.
- Presupuesto de consultas sin cambio: el filtro de estado no añade lecturas.
- Semántica retroactiva aceptada: una venta de un período anterior anulada hoy deja de contribuir a ese período.

## 9. Comprobantes

- Número conservado y nunca reutilizado.
- Banda «ANULADA» visible en pantalla e impresión, bajo la identidad de la empresa, con borde rojo simple, sin rotaciones ni CSS complejo.
- Bloque de anulación con «Anulada el [fecha] por [autor]», motivo y nota.
- El badge «Venta anulada» se conserva como estado principal.
- La modificación previa se conserva como referencia histórica.
- Las cuatro superficies comparten `receipt_body.html`; el cambio es uno.
- Si `transitions.cancelled` no existe, se muestran motivo y nota sin la línea de fecha/autor.

## 10. UI y HTMX/409

- `ventas/<uuid>/cancelar/` (`sales:admin_cancel`) como espejo de `sales:admin_modify`, con `active_nav` y enlace de vuelta administrativos.
- La vista sigue siendo una sola; el contexto de superficie decide navegación y destino de vuelta.
- Mismos decoradores y mismas reglas de autorización. Sin permisos nuevos.
- El formulario de anulación declara `hx-boost="false"`.
- Copia del diálogo (UIX-111, 2026-11-20): una frase breve con la consecuencia irreversible y el aviso de que el motivo se elige en el siguiente paso. La pantalla de anulación conserva la explicación completa: anulación de la venta completa, restitución al inventario cuando hay control activo y la merma como operación posterior para problemas de calidad.
- UIX-111: el banner transitorio que confirma la anulación centra verticalmente el icono y el texto (`flex items-center gap-3`).
- UIX-111: el campo Nota comparte el lenguaje visual de la nota de Existencias: borde neutro, padding interno `px-3.5 py-2.5`, límite de 500 caracteres con contador alineado a la derecha y limpieza del estado de error al escribir (controlador compartido UIX-088).
- UIX-112: esta pantalla usa el ancho amplio del shell (`mx-auto w-full max-w-6xl`). Desde `xl`, «Resumen de la venta» ocupa una columna izquierda y el formulario de motivo dos tercios; por debajo de `xl` ambos se apilan en una sola columna fluida para móvil y tablet. El campo Nota y los botones quedan dentro del formulario; desde `lg` las acciones usan ancho natural y se alinean a la derecha, y en móvil/tablet conservan el ancho completo.
- UIX-114: el error de Nota se anuncia directamente bajo el campo con `role="alert"` y `text-sm font-medium text-red-600`; el textarea conserva `aria-invalid="true"` y un `aria-describedby` que incluye la ayuda y el error. El controlador compartido UIX-088 retira el borde rojo, el atributo y el mensaje al primer input. El valor Total del resumen usa `font-semibold text-gray-900` con `tabular-nums`.
- UIX-115: la etiqueta «Total:» comparte `font-semibold text-gray-900` con su importe; Cliente y Fecha siguen como metadatos secundarios. Los controles `<select>` de la aplicación usan la flecha propia del shell (`appearance: none`, chevron a 12 px del borde y `padding-right: 2.5rem`), definida una sola vez en `templates/base.html`.
- `400` y `409` se renderizan como páginas completas con sus mensajes visibles. No se introduce un `responseHandling` global.
- El `409` usa el mensaje «No se pudo anular la venta porque el inventario está siendo modificado. Intenta de nuevo.».
- La venta permanece sin cambios y el reintento es seguro.

## 11. Matriz de aceptación

| ID | Caso | Resultado esperado |
|---|---|---|
| AC-01 | Anular venta de una línea controlada | Un `sale_cancellation` con `+pendiente`; saldo restituido; `SALE_CANCELLED`; versión +1 |
| AC-02 | Anular venta de varias líneas | Una fila por Product con pendiente > 0; los de pendiente 0 no generan fila |
| AC-03 | Anular venta modificada | Restituye el pendiente neto; la auditoría de modificación se conserva |
| AC-04 | Anular venta con cantidades distintas de las originales | Restituye el pendiente actual, no la cantidad original |
| AC-05 | Venta registrada antes de activar el control | Pendiente 0; no escribe movimiento |
| AC-06 | Anular una venta ya anulada | No-op; sin movimiento, sin auditoría nueva; el motivo guardado prevalece |
| AC-07 | Dos anulaciones simultáneas | Una sola restitución; la segunda no escribe; el constraint parcial no se viola |
| AC-08 | Reintento tras error o respuesta perdida | Sin movimiento duplicado; la venta ya anulada responde idempotente |
| AC-09 | Vendedor anula venta ajena | 404; sin movimiento |
| AC-10 | Administrador anula cualquier venta | Permitido; movimiento con su actor |
| AC-11 | Anular sin motivo | 400; sin movimiento |
| AC-12 | `otro` sin nota | 400; sin movimiento |
| AC-13 | Inventario cambió desde el registro | Restituye el pendiente actual; el saldo se actualiza desde el nivel bloqueado |
| AC-14 | Verificar ausencia de movimientos duplicados | Una fila por venta/Product; constraint activo |
| AC-15 | Equivalencia con retirar todas las líneas | Mismo saldo final cuando el pendiente es la cantidad de la línea; con tope, ambos restituyen el pendiente |
| AC-16 | Venta con deducción en generación cerrada | Sin restitución automática; la puerta ligada conserva su cupo |
| AC-17 | Control inactivo al anular | Sin movimiento y sin deuda; tras reactivar, solo puerta ligada |
| AC-18 | Contención de locks | 409 con el mensaje visible; venta, libro y auditoría intactos; reintento seguro; formulario con `hx-boost="false"` |
| AC-19 | Comprobante anulado | Número conservado, banda ANULADA, fecha/autor/motivo/nota, modificación histórica visible |
| AC-20 | Reportes | Anuladas excluidas de tarjetas, tendencia y rankings; listado y exportación las conservan |
| AC-21 | Integridad | `check_stock_consistency` coherente tras la anulación; la reparación no requiere cambios |
| AC-22 | Modificación de línea nunca descontada | Reducir o eliminar no escribe movimiento |
| AC-23 | Modificación que reduce más que el pendiente | Escribe solo el pendiente; no lo deja negativo |
| AC-24 | Anulación tras una reducción en la generación vigente | No escribe (pendiente <= 0); el cupo ligado se ajusta |
| AC-25 | Anulación tras un aumento en la generación vigente | Restituye el aumento |
| AC-26 | Devolución física tras la anulación | Rechazada por pendiente 0, con mensaje explicativo |
| AC-27 | Entrada ligada tras la anulación | Solo si hay cupo previo; nunca toca la venta anulada |
| AC-28 | Reactivación tras una anulación | `prior_deduction` netea la anulación; el cupo no se infla |
| AC-29 | Anulación tras varias modificaciones | Restituye el neto; una fila por Product con pendiente positivo |
| AC-30 | Auditoría de `otro` | Filtrable por «Venta cancelada»; motivo y nota visibles; sin mecanismo nuevo |
| AC-31 | `M` positivo de la implementación nueva | Nunca excede `P` antes del movimiento; el pendiente no queda negativo por una modificación de la generación vigente |
| AC-32 | `M` positivo histórico | Puede dejar `P < 0`; la anulación escribe 0 y el cupo ligado se ajusta por `outstanding`; el total restituido coincide con el descontado |
| AC-33 | Formulario nativo | `hx-boost="false"`; `400` y `409` se muestran como página completa con el mensaje; no se prueba un POST boosted contra el formulario real |
| AC-34 | Inflación histórica | No se repara; el libro permanece coherente y la limitación queda documentada |
| AC-35 | Reducción de una venta de generación cerrada | No escribe movimiento; el cupo ligado sigue dependiendo de `prior_quota`/`outstanding` y el operador declara la cantidad física |

## 12. Riesgos y limitaciones conocidos

1. **Generaciones cerradas:** la restitución automática no alcanza deducciones históricas. Si el conteo de reactivación no refleja la mercancía y nadie registra la entrada ligada, el saldo queda bajo. Es inherente al modelo de generaciones.
2. **Ambigüedad del conteo de reactivación:** la entrada ligada puede duplicar si el conteo ya incluyó las unidades. La nota obligatoria y `inventory.adjust` son la salvaguarda; el sistema no puede decidirlo.
3. **Inflaciones históricas:** las ventas ya infladas por la lógica anterior de modificación no se reparan. El libro no se reescribe.
4. **Sobreestimación temporal:** entre la anulación y la merma, el saldo incluye mercancía que puede estar dañada. Aceptado; el Vendedor podría verla disponible.
5. **Sin UI de devoluciones:** las dos puertas `record_sale_return` y la entrada ligada no tienen pantalla en v1; los mensajes mejorados son para servicios y pruebas.
6. **Integridad vs. completitud:** `check_stock_consistency` prueba saldo/libro, no que toda anulación haya escrito su movimiento. La garantía de una sola restitución es el constraint.
7. **Contención:** la anulación puede fallar por locks; no es un fallo silencioso, pero requiere reintento.
8. **Noveno tipo (resuelto 2026-11-19):** el libro de movimientos y su filtro incorporan `sale_cancellation`; las pruebas que fijaban ocho tipos se actualizaron sin debilitar sus demás aserciones.
9. **Reportes retroactivos:** el dashboard es una vista actual; anular hoy cambia las cifras de ayer. Aceptado.
10. **Puerta vigente cerrada:** una devolución física de una venta anulada en la misma generación ya no es posible. Es la consecuencia buscada, no un defecto.
11. **Cambio de modificación:** reducir una línea nunca descontada deja de escribir movimiento; es un cambio de comportamiento acotado.
12. **`stock_applied` no existe:** cualquier implementación debe usar el libro, no una columna de cantidad aplicada.
13. **La anulación no certifica estado físico:** restituye saldo, no calidad. La merma sigue siendo explícita.

## 13. Fuera de alcance

Devoluciones parciales como flujo, sustituciones parciales, aprobación administrativa previa, estados intermedios de anulación pendiente, notificaciones de autorización, notas de crédito, módulo nuevo, KPI de anulaciones, cambios retroactivos del libro, UI de devoluciones y cualquier modificación de `docs/spec-mvp.md`.

## 14. Trazabilidad

| Requisito | Documento | Criterios |
|---|---|---|
| Restitución automática de la generación vigente | PRD FR-038 / BR-029; ADR 0021 | AC-01..AC-05, AC-13, AC-15, AC-24, AC-25 |
| Motivo obligatorio y `otro` con nota | PRD BR-023; ADR 0021 | AC-11, AC-12 |
| Permisos existentes | PRD FR-020/FR-021; `AGENTS.md` §10 | AC-09, AC-10 |
| Terminalidad e idempotencia | PRD BR-023; ADR 0021 | AC-06, AC-07, AC-08 |
| Tipo `sale_cancellation` y constraints | ADR 0021; `docs/ui-specs/inventory-admin.md` | AC-02, AC-14, AC-31, AC-32 |
| Generaciones y puertas de devolución | PRD FR-040/FR-041; ADR 0016; ADR 0021 | AC-16, AC-17, AC-26, AC-27, AC-28, AC-35 |
| Auditoría | PRD FR-023; ADR 0002; ADR 0021 | AC-09, AC-19, AC-30 |
| Comprobante | PRD FR-019; ADR 0010; ADR 0021 | AC-19 |
| Reportes | `docs/ui-specs/dashboard-admin.md`; ADR 0021 | AC-20 |
| Integridad | PRD FR-042; ADR 0016 | AC-21 |
| Contención y HTMX | ADR 0021; `AGENTS.md` §18 | AC-18, AC-33 |
| Limitaciones | ADR 0021; este documento | AC-34, AC-35 |

## 15. Estado

Especificación documental aprobada. Los tickets derivados viven en
`.scratch/sale-cancellation/issues`.

**Ticket 01 implementado (2026-11-19):** el noveno tipo `sale_cancellation` con
su constraint parcial único `(venta, producto)` y su check de referencia a una
venta, la restitución atómica en `cancel_sale` (`max(0, pendiente)` de la
generación vigente, sin generaciones cerradas ni deuda con control inactivo),
el rechazo explicativo de `record_sale_return`, y el tipo en el libro y su
filtro.

**Ticket 02 implementado (2026-11-20):** el tope `max(0, min(R, P))` en los
deltas positivos de la modificación y el escritor de conciliación compartido
con la anulación. Una reducción que supera el pendiente aplica solo el
pendiente, una línea nunca descontada no escribe movimiento, los aumentos y
agregados conservan la validación de disponibilidad, y los movimientos
positivos históricos quedan intactos y se netean por `outstanding`.

**Ticket 03 implementado (2026-11-20):** el formulario de anulación es un POST
nativo con `hx-boost="false"`; el `400` por motivo inválido o `otro` sin nota
conserva la página completa con el error visible en su campo, y el `409` por
contención de inventario se renderiza como página completa con el mensaje
exacto en los errores no asociados del formulario. La ruta
`sales:admin_cancel` (`/ventas/<uuid>/cancelar/`) comparte la vista y el
formulario con `sales:cancel`, pero conserva la navegación administrativa y el
regreso al detalle administrativo; el Vendedor conserva la navegación de Mis
ventas y su detalle. El diálogo y la pantalla declaran que se anula la venta
completa, que las unidades con control activo vuelven a las existencias y que
un problema de calidad posterior se registra como merma. Las pruebas cubren la
marca `hx-boost="false"`, la navegación y el regreso por superficie, el `404`
de una venta ajena, el `409` con venta, libro y auditoría intactos, y el
reintento seguro con una sola restitución.

**Ticket 04 implementado (2026-11-20):** el comprobante anulado conserva su
número y el badge «Venta anulada» como estado principal, y añade bajo la
identidad de la empresa una banda «ANULADA» de borde rojo simple, visible en
pantalla e impresión. El bloque de anulación muestra «Anulada el [fecha] por
[autor]» leído del `AuditLog` -nunca de `Sale.updated_at` ni de columnas
nuevas-, seguido del motivo y la nota cuando existe. La modificación previa se
conserva como referencia histórica. Las cuatro superficies comparten
`receipt_body.html`; si falta la transición `SALE_CANCELLED`, el motivo y la
nota siguen renderizando sin inventar fecha ni autor.

**Ticket 05 implementado (2026-11-20):** las tarjetas, la tendencia diaria y
ambos rankings del dashboard usan solo `active` + `modified`. La exclusión es
retroactiva por el estado actual, la copia dice «Ventas vigentes» y la leyenda
única «No incluye ventas anuladas · Variación vs. período anterior
equivalente»; el listado administrativo y la exportación conservan todos los
estados. `VALID_SALE_STATUSES` es la única definición compartida con el
Resumen de hoy y el presupuesto de consultas no crece.

**Ticket 06 implementado (2026-11-20):** la verificación de aceptación cierra
AC-01..AC-35 y las matrices N1-N8/H1-H4. El módulo
`apps/sales/tests/test_sale_cancellation_acceptance.py` recorre las secuencias
de la implementación nueva y las heredadas, prueba la equivalencia entre
retirar todas las líneas y anular con los servicios públicos, la reactivación
que no infla el cupo ligado, el rechazo de la devolución vigente en cada fila y
el rechazo de la entrada ligada cuando el cupo se agota. `ACCEPTANCE_COVERAGE`
reúne, para cada fila de la tabla §11, las pruebas que la demuestran,
incluidas las suites de los tickets anteriores para el constraint parcial
único, la doble anulación real contra PostgreSQL, el comprobante en sus cuatro
superficies, la exclusión retroactiva del dashboard y el contrato nativo
`400`/`409`. `test_acceptance_matrix_when_read_from_the_spec_should_cover_every_row`
parsea esa tabla, importa cada test referenciado y falla si una fila
desaparece o una referencia deja de existir. La suite completa, `ruff check`,
`ruff format --check` y `mypy` strict pasan sin errores.
