# Mi perfil: datos personales y cambio de contraseña

**Estado:** implementada; contratos UIX-124 y UIX-125 aceptados el 2026-11-21.
**Autoridad:** este documento consolida la pantalla `accounts:my_profile`
(`/mi-perfil/`) en lo que respecta a su ergonomía, orden de validación,
mensajes y conservación del desplazamiento. La decisión de producto y los
límites de seguridad siguen en ADR 0013; la política de contraseñas y el flujo
de restablecimiento viven en `docs/ui-specs/password-reset.md`.
**Referencias:** `apps/accounts/views.py`, `apps/accounts/forms.py`,
`templates/accounts/my_profile.html`, `templates/components/password_field.html`,
`templates/components/password_inline_validation.html`,
`templates/components/profile_scroll.html` y `templates/components/messages.html`.

## 1. Alcance

La pantalla tiene tres bloques dentro del Application Shell:

1. **Datos personales** de solo lectura: Nombre, Apellido, Correo y Rol.
2. **Editar datos personales**: solo Nombre y Apellido, ambos obligatorios. El
   correo, el rol, el estado y los privilegios no se editan aquí.
3. **Cambio de contraseña**: Contraseña actual, Nueva contraseña y Confirmar
   nueva contraseña.

El correo y el rol no son campos del formulario. El objetivo del guardado es
siempre el User en sesión; un `pk` enviado en el POST no cambia el destino. La
pantalla no depende del catálogo de permisos y no añade ningún codename.

## 2. Marcas de obligatoriedad

Nombre y Apellido ya llevaban un asterisco rojo. Desde UIX-124 los tres campos
de contraseña llevan el mismo marcador:

```html
<span class="text-red-500" aria-hidden="true">*</span>
```

El asterisco es decorativo para lectores de pantalla; el `required` nativo del
input sigue siendo la señal semántica. El marcador es opt-in en
`components/password_field.html` (`required_marker=True`), de modo que el login
y las pantallas de restablecimiento conservan sus etiquetas actuales.

## 3. Reglas a considerar

Los requisitos se toman de los validadores efectivos del entorno con
`password_validators_help_texts()` y se renderizan en un bloque propio y
estable, con encabezado "Reglas a considerar" y viñetas:

- `list-disc pl-4 space-y-0.5 text-xs text-gray-500`
- `mt-1.5` para el ritmo vertical dentro de la tarjeta
- un `<li>` por validador, sin HTML de validador intercalado
- orden fijo: longitud mínima, similitud con la cuenta, contraseñas comunes y
  repetición o secuencias

El bloque es independiente del slot de error de Nueva contraseña: se muestra
siempre, también mientras ese campo tiene un error, y no desaparece ni se
reacomoda. No usa `id_new_password1-help` ni `data-password-help`; su id es
`password-rules` y el input de Nueva contraseña lo referencia en
`aria-describedby` junto con su propio slot de error. No se codifican reglas en
la plantilla. Los textos y las reglas siguen viviendo en
`apps/accounts/password_policy.py` y `apps/accounts/password_validation.py`.

## 4. Orden de validación

El orden es obligatorio en servidor y en cliente:

1. **Contraseña actual**: obligatoria y comprobada contra el hash del User.
2. **Nueva contraseña**: obligatoria y sujeta a la política efectiva (15
   caracteres, lista de comunes, similitud con la cuenta y repetición o
   secuencias).
3. **Confirmar nueva contraseña**: solo se inspecciona cuando Nueva es válida.
   Entonces se exige su contenido y se comprueba la igualdad.

Consecuencias visibles:

- Nueva vacía o corta no produce ningún error de Confirmar.
- Un error de política se muestra bajo Nueva, no bajo Confirmar.
- Si una contraseña incumple varias reglas, bajo el campo se muestra **una sola
  frase**: la primera del orden de validadores (longitud primero). Nunca se
  concatenan mensajes.
- Un mismatch marca ambos campos nuevos en rojo (`aria-invalid="true"` y
  `data-password-mismatch="true"`) y muestra una sola frase bajo Confirmar.
- El primer `input` en cualquiera de los dos campos nuevos retira el estado del
  par completo; editar un campo con su propio error retira ese error, su rojo y
  el foco vuelve al azul.
- Confirmar vacía solo reclama su obligatoriedad cuando Nueva ya es válida.

`ProfilePasswordChangeForm` aplica este orden en servidor y adjunta los errores
de política a `new_password1`. El formulario relaja el `required` nativo de
`new_password2` y añade la misma frase después de validar Nueva, de modo que un
POST directo o sin JavaScript tampoco mezcla ambos estados.

## 5. Validación en cliente

`components/password_inline_validation.html` es el script compartido por el
restablecimiento y esta tarjeta. Sobre `data-password-change`:

- Lee la longitud mínima y su mensaje de atributos servidos por el servidor
  (`data-password-min-length`, `data-password-length-message`).
- En la tarjeta de Mi perfil **no bloquea el envío**: el servidor valida en un
  solo ciclo Contraseña actual, Nueva (obligatoriedad y política) y Confirmar.
  Así el error de Contraseña actual y el de Nueva aparecen juntos, y la
  limpieza de Contraseña actual ocurre en el mismo render (UIX-130). Solo el
  servidor conoce la lista de comunes, la similitud y la repetición.
- El flujo de restablecimiento conserva sus comprobaciones locales de vacío,
  longitud, confirmación y mismatch; no se ha cambiado su contrato.
- Cuenta puntos de código con `Array.from`, igual que `len()` en Python.
- No replica la lista de comunes, la similitud ni la repetición: esas reglas
  siguen siendo del servidor.
- Los mensajes de cliente y servidor comparten el slot `#<input id>-error`, así
  que un campo rechazado nunca muestra dos mensajes.

Sin JavaScript el formulario nativo se envía y el servidor renderiza el mismo
estado con el mismo orden.

### 5.1 Conservación y limpieza del borrador (UIX-126)

El servidor nunca repuebla una contraseña y nunca la guarda en HTML, sesión,
`sessionStorage` ni auditoría. Para no obligar a reescribir la nueva clave tras
un error de política, `components/profile_password_draft.html` conserva el
borrador **solo en memoria del navegador** durante el swap de htmx:

- `htmx:beforeRequest` guarda Nueva y Confirmar únicamente para la tarjeta de
  contraseña. Una validación de cliente que cancela el envío no genera borrador.
- `htmx:afterSwap` restaura Nueva y Confirmar cuando la respuesta trae al menos
  un error de contraseña.
- Contraseña actual no se restaura nunca tras un envío fallido: el servidor ya
  la entrega vacía y el campo queda oculto en ese mismo render (UIX-130), para
  que el usuario la reescriba.
- Si la respuesta no trae errores de contraseña (cambio exitoso), no se
  restaura nada y el borrador se descarta: los campos quedan vacíos.
- `htmx:responseError` y `htmx:sendError` descartan el borrador. El borrador de
  valores nunca usa `sessionStorage` ni `localStorage`.
- El singleton es `window.SnacksalesProfilePasswordDraft`; el script viaja con
  el contenido y no duplica listeners entre swaps.

Sin JavaScript el formulario nativo sigue funcionando y el servidor no
repuebla secretos: se pierde solo la comodidad de conservar el borrador.

### 5.2 Visibilidad efímera de los ojos (UIX-128)

Los campos vuelven a `type="password"` por defecto. Si el usuario había
revelado Nueva contraseña y/o Confirmar al enviar y la respuesta trae errores
de validación, `components/profile_password_visibility.html` restaura solo ese
estado:

- Guarda booleanos en `sessionStorage` bajo `profile_password_visible` al
  iniciar la petición. Nunca guarda valores.
- Tras el swap, aplica el estado mediante la reactividad de Alpine
  (`Alpine.$data(root).show = true`) cuando el formulario tiene errores y
  elimina la clave inmediatamente.
- Un éxito, un error de petición, un `DOMContentLoaded` (F5 o visita nueva) o
  una respuesta sin errores descartan la clave; la página queda oculta.
- Contraseña actual nunca se revela por esta vía.

## 6. Banner y guardado sin cambios

La pantalla usa el banner transitorio compartido
(`messages_auto_dismiss_ms=4000`):

- Toda confirmación incluye el control de cierre con `aria-label="Cerrar aviso"`.
- La fila usa `items-center`, el icono a la izquierda, el texto flexible y el
  cierre táctil de 44 x 44 px a la derecha.
- Un éxito y un aviso informativo se desvanecen a los cuatro segundos, con
  pausa al pasar el cursor o al enfocar; solo los errores y advertencias
  permanecen hasta que se cierran.

El guardado de identidad distingue dos resultados:

| Caso | Resultado |
|---|---|
| Nombre o Apellido cambian | PRG y `messages.success("Datos personales actualizados correctamente.")`. Cada campo cambiado deja su fila `USER_UPDATED`. |
| Valores idénticos a los persistidos | PRG y `messages.info("No hubo cambios en tus datos personales.")`. No hay escritura ni auditoría. |

La comparación se hace después del recorte del formulario, contra el User en
sesión. El servicio `update_own_profile` sigue siendo la barrera que evita la
escritura; la vista solo elige el mensaje que corresponde.

## 7. Posición de desplazamiento (UIX-125)

Los tres bloques forman una página larga y ambos formularios se envían desde
más abajo del primer viewport. El contrato es:

- Ambos formularios declaran `data-profile-form` y
  `hx-swap="outerHTML show:none"`. La segunda parte desactiva el
  `scrollIntoViewOnBoost` de htmx para esa petición; sin ella, el swap de
  `#main-content` volvería a la parte superior aunque el script restaurara
  después.
- Antes de una petición real, `components/profile_scroll.html` guarda
  `window.scrollY` en `sessionStorage` bajo `profile_scroll_y`. La señal es
  `htmx:beforeRequest`, no un `submit` genérico: si la validación de cliente
  cancela el envío, no queda una posición almacenada sin respuesta. Cuando
  htmx no está disponible (fallback nativo) se usa el `submit` normal.
- La restauración ocurre en `DOMContentLoaded` para una carga completa y en
  `htmx:afterSwap` para una respuesta dentro del shell. El script decide:
  - si la respuesta trae un error de validación (`input[aria-invalid="true"]`
    o un `[data-field-error]` visible), vuelve a `profile_scroll_y` para dejar
    al usuario frente al formulario y sus mensajes;
  - si no hay error y hay un banner (`[data-messages]`), lleva la vista al
    inicio de la página para que la confirmación sea visible (UIX-127);
  - en cualquier otro caso, usa la posición guardada como respaldo.
  Todos los desplazamientos usan
  `window.scrollTo({ top, left: 0, behavior: "instant" })`, sin animación.
  `profile_scroll_y` se elimina inmediatamente después de leerlo.
- `htmx:responseError` y `htmx:sendError` borran la clave; también se borra
  cuando una página posterior no lleva el marcador `data-profile-page`, para
  que un envío fallido no afecte una visita futura.
- El script es un singleton en `window` (`SnacksalesProfileScroll`), porque el
  contenido y el script viajan juntos en cada swap y los listeners de
  documento deben instalarse una sola vez.
- `autocomplete="current-password"` en Contraseña actual y
  `autocomplete="new-password"` en Nueva y Confirmar se conservan. El diálogo
  del gestor de contraseñas es interfaz nativa del navegador y no se intenta
  suprimir ni sustituir.
- Si la operación de identidad termina con éxito, el banner compartido sigue
  siendo la fuente de confirmación y la vista sube hasta él; si falla la
  validación, la vista permanece en la sección editada.

## 8. Pruebas

- `apps/accounts/tests/test_my_profile.py`: acceso, bloque de solo lectura,
  guardado con y sin cambios, banner transitorio y auditoría.
- `apps/accounts/tests/test_my_profile_password.py`: asteriscos, bloque
  independiente de reglas, prioridad de un solo mensaje, orden de validación,
  mismatch en ambos campos, borrador en memoria, contraseña actual,
  validación completa en un solo ciclo del servidor y visibilidad efímera.
- `apps/accounts/tests/test_my_profile_scroll.py`: marcador de página, ambos
  formularios con `show:none`, guardado en `sessionStorage`, restauración en
  error, subida al banner en éxito y consumo de la clave, rutas de error y
  ausencia del contrato en otras pantallas.
- `apps/accounts/tests/test_password_reset_validation.py`: el script
  compartido conserva el contrato del restablecimiento.
- `apps/accounts/tests/test_auth.py`: `required_marker`, `help_items` y el
  resto del componente de contraseña.
- `tests/test_form_error_standard.py`: el estado rojo y su limpieza siguen el
  contrato transversal.

No hay un arnés de JavaScript en la suite: lo que se fija es el marcado
renderizado y el comportamiento explícito del script. La comprobación manual
en navegador verificó que las reglas permanecen visibles en error, que un
password que incumple longitud y lista común muestra solo la frase de longitud,
que Nueva y Confirmar se conservan tras un error y Contraseña actual queda
vacía y oculta, que el primer `input` limpia el rojo y el mensaje, que un cambio
exitoso deja los tres campos vacíos, que un error conserva la posición y que un
éxito sube al banner visible. También verificó que una Contraseña actual
incorrecta y una Nueva inválida producen ambos errores en una sola petición y
un solo render, que el banner azul se desvanece a los cuatro segundos con
cierre manual, y que la visibilidad de los ojos se restaura solo en el error y
no sobrevive a un refresco.
