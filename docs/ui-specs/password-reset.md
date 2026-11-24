# Restablecimiento de contraseña: solicitud, establecimiento y política

**Estado:** implementada y aceptada el 2026-11-21 (UIX-121, UIX-122,
BUG-114 / SEC-001, BUG-115 / UIX-123 y UIX-124).
**Autoridad:** este documento es la referencia consolidada del flujo de
restablecimiento y de la política de contraseñas que lo alimenta.
`docs/spec-mvp.md` conserva las enmiendas fechadas como historial.
**Origen:** consolida las decisiones de UIX-121, UIX-122, BUG-114 / SEC-001,
BUG-115 / UIX-123 y la reutilización de UIX-124 en Mi perfil; los tickets
locales correspondientes se retiraron al no mantenerse como tickets de
desarrollo.
**Referencias:** NIST SP 800-63B-4, OWASP, `apps/accounts/password_policy.py`,
`apps/accounts/password_validation.py`, `apps/accounts/forms.py`,
`apps/accounts/views.py`, `templates/components/password_field.html`,
`templates/components/password_inline_validation.html`.

## 1. Propósito y alcance

El flujo cubre dos pantallas públicas y el enlace de activación que comparte
la segunda:

| Pantalla | URL | Vista |
|---|---|---|
| Solicitud de enlace | `/restablecer-contrasena/` | `accounts:password_reset` |
| Establecimiento de contraseña | `/restablecer-contrasena/<uid>/<token>/set-password/` | `accounts:password_reset_confirm` |
| Activación de invitación | El mismo `password_reset_confirm` con el token del usuario | `accounts:password_reset_confirm` |

Las pantallas son documentos independientes, fuera del Application Shell,
con la identidad de empresa en la cabecera. La política de contraseñas se
aplica a cualquier formulario que use `AUTH_PASSWORD_VALIDATORS`, pero este
documento fija el contrato visual y de validación de este flujo.

## 2. Política de contraseñas

La política sigue NIST SP 800-63B-4 y OWASP para un despliegue sin MFA
obligatoria:

| Regla | Decisión |
|---|---|
| Longitud mínima | 15 caracteres, contados como puntos de código Unicode. |
| Longitud máxima | Ninguna. Se aceptan contraseñas de 64, 256 o más caracteres sin truncarlas. |
| Contraseñas comunes | Se rechazan las incluidas en la lista de 20.000 contraseñas comunes de Django. |
| Datos de la cuenta | Se rechaza una contraseña igual o muy similar al correo, nombre o apellido del User. |
| Repetición y secuencias | Se rechazan formas evidentes como `aaaaaaaaaaaaaaa`, `123456789012345`, `abcdefghijklmno`, `qwertyuiopasdfg` y unidades cortas repetidas. Una ráfaga de 4 o más caracteres iguales consecutivos también se rechaza; una de 3 se acepta. |
| Teclado invertido | La secuencia inversa de una fila de teclado también se rechaza (`mnbvcxzlkjhgfdsa`). |
| Solo números | Permitido si es largo, no común y no predecible. No existe `NumericPasswordValidator`. |
| Composición | No se exigen mayúsculas, minúsculas, números ni símbolos. |
| Caducidad | No existe caducidad periódica. |
| Espacios | Se conservan los espacios iniciales y finales; no hay `strip`. |
| Mayúsculas | No se convierte la contraseña a minúsculas ni se altera su valor. |
| Pegado | Permitido; no hay `onpaste` ni bloqueo de gestores de contraseñas. |
| Almacenamiento | Solo mediante el hasher fuerte configurado en Django; la contraseña en texto plano nunca se registra, se muestra ni se audita. `AuditLog` guarda el evento con valores nulos. |

### 2.1 Mensajes visibles

| Caso | Mensaje |
|---|---|
| Campo vacío | `Este campo es obligatorio.` |
| Longitud insuficiente | `La contraseña debe tener al menos 15 caracteres.` |
| Contraseña común | `Esta contraseña es muy común o fácil de adivinar; elige otra.` |
| Contraseña parecida a la cuenta | `No puedes utilizar tu correo electrónico o nombre de usuario como contraseña.` |
| Contraseña repetitiva o predecible | `Esta contraseña es demasiado repetitiva o predecible; elige otra.` |
| Confirmación distinta | `Los dos campos de contraseña no coinciden.` |

**Un solo mensaje por campo (UIX-126).** `PASSWORD_VALIDATORS` evalúa primero
la longitud y después similitud, lista de comunes y repetición. Cuando una
contraseña incumple varias reglas, `components/password_field.html` muestra
solo `errors.0`, la primera frase de ese orden. Nunca concatena mensajes en un
mismo campo; corregir la primera regla puede revelar la siguiente en un nuevo
envío.

### 2.2 Dónde vive la política

- `apps/accounts/password_policy.py`: mínimo, textos, mensaje de longitud y
  la lista efectiva `PASSWORD_VALIDATORS`. Es un módulo hoja que
  `config/settings/base.py` importa sin depender del registro de apps.
- `apps/accounts/password_validation.py`: subclases con mensajes en español
  de los validadores de Django y `RepetitionValidator`.
- `config/settings/base.py`: único punto de cableado de
  `AUTH_PASSWORD_VALIDATORS`.
- `config/settings/dev.py` y `config/settings/test.py`: no desactivan la
  política; las pruebas HTTP ejercitan las mismas reglas que producción.

## 3. Pantalla de solicitud (`/restablecer-contrasena/`)

- Tarjeta centrada con la identidad de empresa, título
  `Restablecer contraseña`, una frase explicativa, el campo de correo, el
  botón `Enviar enlace` y el enlace `Volver al inicio de sesión`.
- El formulario lleva `novalidate`: los errores se muestran en línea, no en
  el globo nativo del navegador.
- El campo conserva el correo enviado y declara
  `aria-invalid`/`aria-describedby` cuando hay error.
- Microcopy de correo:
  - vacío: `El correo electrónico es obligatorio.`;
  - formato inválido: `Ingresa un correo electrónico válido.`
- `components/password_inline_validation.html` responde sin recarga
  los casos de correo vacío o mal formado. El servidor sigue siendo la
  autoridad.
- Ritmo vertical de la tarjeta: `leading-relaxed mb-6` en la descripción,
  `space-y-5` en el formulario y `mt-6` en el enlace inferior.

## 4. Pantalla de establecimiento de contraseña

### 4.1 Estructura

La tarjeta muestra, en este orden:

1. Identidad de empresa.
2. Título `Establezca su nueva contraseña`.
3. Campo `Nueva contraseña`.
4. Indicador condicional `Caps Lock activado` cuando ese campo tiene foco.
5. Mensaje de error del campo, si existe.
6. Línea única de ayuda.
7. Campo `Confirmar contraseña`, con su propio mensaje de error si existe.
8. Botón `Restablecer contraseña`.

Los campos usan `autocomplete="new-password"`, son de tipo `password` y
tienen el botón compartido para mostrar u ocultar la contraseña.

### 4.2 Línea de ayuda

Debajo de Nueva contraseña se muestra exactamente una línea:

> Usa al menos 15 caracteres. Evita contraseñas comunes o datos de tu cuenta.

- Estilo: `text-xs text-gray-500 leading-relaxed mt-1.5`.
- No se muestra bajo Confirmar contraseña.
- El input de Nueva contraseña apunta a `#id_new_password1-help` y, cuando
  existe slot de error, también a `#id_new_password1-error`.
- La línea se oculta mientras Nueva contraseña tenga cualquier error propio:
  obligatorio, longitud, contraseña común, similitud o repetición. El mensaje
  rojo reemplaza a la guía gris, no convive con ella.
- El servidor oculta la ayuda cuando `new_password1` tiene cualquier error;
  no depende del texto ni del código de error concreto.
- Un mismatch puro no oculta la ayuda: Nueva contraseña es válida y el error
  pertenece a Confirmar contraseña.
- Al primer carácter en Nueva contraseña, el script limpia su error y vuelve
  a mostrar la ayuda, sin transición ni parpadeo.
- Si el usuario edita solo Confirmar contraseña mientras Nueva conserva un
  error propio, la ayuda sigue oculta hasta que edite Nueva contraseña.

### 4.3 Estados visuales y de error

| Estado | Comportamiento |
|---|---|
| Reposo | Borde `border-gray-300`, sin mensaje rojo, ayuda gris visible. |
| Foco | Borde azul `focus:border-blue-500` y anillo azul en el wrapper. |
| Error | Borde rojo `border-red-500`, `aria-invalid="true"`, halo rojo y mensaje `text-xs text-red-600 mt-1.5`. Nunca mezcla halo azul con borde rojo. |
| Primer carácter | Se retira el borde rojo, el mensaje y `aria-invalid`; el campo enfocado recupera el azul y la ayuda reaparece cuando corresponde. |
| Mismatch | Ambos inputs quedan rojos e inválidos, con un solo mensaje bajo Confirmar contraseña. |
| Edición tras mismatch | Editar cualquiera de los dos limpia el estado del par completo. |

Los errores de política se muestran bajo Nueva contraseña. Django los
asociaría por defecto a Confirmar contraseña; `AccountSetPasswordForm`
mueve la validación a `new_password1` para respetar este contrato. El
mismatch sigue perteneciendo a `new_password2`.

**El orden de validación es obligatorio: Nueva contraseña primero.** Si el
campo está vacío o no cumple la política, no se emite ningún error de
Confirmar contraseña. Solo cuando Nueva contraseña es válida se exige su
contenido y se evalúa la coincidencia. El servidor relaja el `required`
nativo de Confirmar contraseña y añade ese mismo mensaje en el `clean` del
formulario después de validar Nueva contraseña; así un POST directo o sin
JavaScript tampoco mezcla ambos estados.

### 4.4 Validación en cliente

- El cliente solo valida lo que puede decidir sin duplicar el servidor:
  campo vacío, longitud mínima y coincidencia.
- La longitud se lee de `data-password-min-length` y el mensaje de
  `data-password-length-message`, ambos provistos por el servidor.
- Cuenta puntos de código con `Array.from(value).length`, igual que `len()`
  en Python; `String.length` contaría dos veces los pares subrogados.
- El orden es: Nueva vacía, longitud de Nueva, error de política ya
  renderizado por el servidor, Confirmar vacía y, por último, mismatch. Un
  error de política del servidor en Nueva bloquea el envío y enfoca Nueva
  hasta que el usuario la edite.
- La lista de contraseñas comunes, la similitud con la cuenta y la
  repetición se validan solo en el servidor. El cliente no intenta
  replicarlas.
- Los mensajes de cliente y servidor comparten el mismo slot, así que un
  campo rechazado nunca muestra dos mensajes a la vez.
- Si el JavaScript falla o está deshabilitado, el formulario nativo se envía
  y el servidor renderiza el mismo estado con el mismo orden.

### 4.5 Caps Lock, foco y accesibilidad

- El botón de mostrar/ocultar es un `<button type="button">` real, con
  `aria-label`, `aria-pressed`, objetivo táctil de 44 x 44 px y sin anillo
  propio; el anillo pertenece al wrapper completo.
- El indicador de Caps Lock se lee de `keydown`/`keyup` y solo se pinta en el
  campo que tiene foco. Nunca aparece en ambos campos a la vez.
- El indicador es `aria-live="polite"` y no es focusable; no roba el cursor.
- Las páginas incluyen `components/password_field_styles.html` en el
  `<head>`: suprime los adornos nativos del navegador y declara `[x-cloak]`
  para que el ojo y el aviso no parpadeen antes de que Alpine arranque.
- Los controles inválidos declaran `aria-invalid`; sus mensajes usan
  `role="alert"` y `aria-describedby`.
- El contraste y el estado no dependen solo del color: el mensaje textual y
  `aria-invalid` acompañan siempre al rojo.

### 4.6 Sin JavaScript

- El formulario conserva `method="post"` y el token CSRF; el POST nativo
  renderiza la página completa.
- El servidor vuelve a mostrar los errores y la ayuda, ocultando esta última
  mientras Nueva contraseña tenga cualquier error propio.
- Un envío válido termina en el flujo normal de éxito; la validación en
  cliente es una mejora progresiva, nunca la autoridad.

## 5. Mapa de implementación

| Archivo | Responsabilidad |
|---|---|
| `apps/accounts/password_policy.py` | Mínimo, textos y lista efectiva de validadores. |
| `apps/accounts/password_validation.py` | Validadores con mensajes en español y detector de repetición/secuencia. |
| `config/settings/base.py` | `AUTH_PASSWORD_VALIDATORS` desde la política única. |
| `apps/accounts/forms.py` | `PasswordResetRequestForm` y `AccountSetPasswordForm`. |
| `apps/accounts/views.py` | `PasswordResetView` y `PasswordResetConfirmView`; contexto de ayuda, mínimo, mensajes de longitud, mismatch y supresión de ayuda. |
| `templates/accounts/password_reset.html` | Tarjeta de solicitud, `novalidate`, slot de error de correo y microcopy. |
| `templates/accounts/password_reset_confirm.html` | Tarjeta de establecimiento, atributos de longitud y ayuda. |
| `templates/components/password_field.html` | Input, toggle, Caps Lock, errores (solo el primero), ayuda y `aria-describedby` combinado, incluido `describedby_extra` para el bloque de reglas de Mi perfil. |
| `templates/components/password_field_styles.html` | Supresión de adornos nativos, `[x-cloak]` y anillo rojo del estado inválido. |
| `templates/components/password_inline_validation.html` | Validación de cliente compartida por solicitud, establecimiento y la tarjeta de contraseña de Mi perfil. |
| `templates/components/form_validation.html` | Limpieza transversal del estado de error en el primer `input`/`change`. |
| `templates/components/form_validation_styles.html` | Borde, fondo y foco rojo antes de JavaScript. |

## 6. Pruebas y aceptación

### 6.1 Suites

- `apps/accounts/tests/test_password_policy.py`: matriz unitaria de los
  cuatro validadores, longitud Unicode, 64+ caracteres, aceptación de
  números impredecibles, teclado invertido, ráfagas de 4+ frente a ráfagas
  de 3, cableado de settings y ausencia de un validador numérico global.
- `apps/accounts/tests/test_password_reset_validation.py`: matriz HTTP de
  contraseñas cortas, comunes, repetitivas, secuenciales, iguales al correo
  y numéricas impredecibles; aceptación de espacios, Unicode y 64+;
  visibilidad de la ayuda para cualquier error propio y para un mismatch;
  orden Nueva antes que Confirmar en POST directos; `aria-describedby`,
  ausencia de `maxlength` y bloqueo de pegado, configuración del cliente y
  ausencia de eco/auditoría.
- `apps/accounts/tests/test_users_activation_views.py`: el enlace de
  activación comparte la política y rechaza una contraseña corta.
- `apps/accounts/tests/test_auth.py`: contrato del componente para ayuda,
  supresión, `aria-describedby` y escala del error.
- `apps/accounts/tests/test_my_profile_password.py`: el cambio de contraseña
  de Mi perfil sigue usando los validadores efectivos.
- Suite completa: `5101 passed` con PostgreSQL. `ruff check .`,
  `ruff format --check .` y `mypy .` pasan.

### 6.2 Pase de navegador (Chromium, stack local)

- La ayuda aparece bajo Nueva contraseña y antes de Confirmar contraseña.
- Catorce caracteres muestran el error de longitud y ocultan la ayuda.
- Al escribir, la ayuda reaparece, el rojo desaparece y el borde enfocado
  vuelve a `rgb(59, 130, 246)`.
- Un mismatch marca ambos campos como inválidos, muestra una sola frase bajo
  Confirmar contraseña y enfoca ese campo.
- Al editar cualquiera de los dos campos, ambos pierden el estado inválido.
- Nueva `aod`, Confirmar vacía: solo aparece el error de longitud bajo
  Nueva; Confirmar no se marca y la ayuda queda oculta.
- Nueva vacía, Confirmar `aod`: solo aparece el error obligatorio bajo Nueva;
  Confirmar no se marca y la ayuda queda oculta.
- Un error de contraseña común renderizado por el servidor queda bajo Nueva
  contraseña y oculta la ayuda.
- Un POST directo con contraseña común y Confirmar vacía deja el error bajo
  Nueva y oculta la ayuda; Confirmar no añade su propio error.
- Una contraseña con una ráfaga larga (`ana` + 30 `a`) se rechaza como
  repetitiva y oculta la ayuda.
- La secuencia inversa `mnbvcxzlkjhgfdsa` se rechaza como repetitiva y
  oculta la ayuda.
- Un mismatch puro mantiene la ayuda visible porque Nueva es válida; ambos
  campos quedan rojos y el único mensaje está bajo Confirmar.
- Una frase con espacios iniciales/finales, acentos y `ñ` se acepta y
  redirige a la pantalla de completado.
- La tarjeta de solicitud muestra errores de correo en línea sin recarga.
- El aviso de Caps Lock solo se pinta en el campo con foco.

## 7. Decisiones y racional

1. **15 caracteres y no 8.** El despliegue no exige MFA para todos los
   usuarios; NIST reserva el mínimo de 8 para autenticación multifactor.
2. **Sin reglas de composición ni caducidad.** La longitud, la lista de
   contraseñas comunes, la similitud con la cuenta y la repetición cubren el
   riesgo sin empujar a los usuarios hacia patrones predecibles.
3. **Sin prohibición global de números.** Una cadena numérica larga e
   impredecible es aceptable; solo se rechazan las secuencias y los valores
   comunes.
4. **Errores de política bajo Nueva contraseña.** Es el campo que el usuario
   debe corregir; el mismatch pertenece a la confirmación.
5. **La ayuda se oculta para cualquier error propio de Nueva contraseña.**
   El mensaje rojo reemplaza a la guía gris en lugar de convivir con ella.
   Un mismatch puro no la oculta porque Nueva es válida y el error pertenece
   a Confirmar.
6. **Nueva contraseña se valida antes que Confirmar.** Un campo Nuevo vacío,
   corto, común, similar o repetitivo no dispara el error de Confirmar. El
   servidor suprime el `required` nativo de Confirmar hasta que Nueva sea
   válida; el cliente respeta el mismo orden y bloquea un error de política
   ya renderizado.
7. **Cliente limitado a longitud, vacío y mismatch.** El servidor conserva
   la autoridad sobre listas, similitud y patrones; la UI no duplica reglas
   que no puede conocer.
8. **Ráfagas de 4 o más caracteres iguales se rechazan.** Una ráfaga de 3 se
   mantiene válida para no bloquear frases normales. Esto cubre el caso
   `anaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`, que antes pasaba.
9. **Las filas de teclado se comprueban en ambos sentidos.** La comparación
   inversa usa `repeated[::-1]`, no un iterador `reversed`, para que una
   secuencia como `mnbvcxzlkjhgfdsa` también se rechace.
10. **Se conservan espacios, mayúsculas y Unicode.** La contraseña se trata
    como una cadena opaca, compatible con gestores de contraseñas y frases
    largas.
11. **La política es una sola fuente.** `password_policy.py` alimenta
    settings y pruebas; `dev` y `test` no la desactivan.
12. **El enlace de activación comparte el flujo.** Evita una segunda pantalla
    y garantiza que una cuenta nueva cumpla la misma política.

## 8. Historial

- **UIX-121 (2026-11-21):** errores en línea en ambas pantallas, microcopy
  de correo, validación de vacío/mismatch, Caps Lock limitado al campo con
  foco, `[x-cloak]` en las páginas standalone y ritmo vertical de la
  tarjeta de solicitud.
- **UIX-122 (2026-11-21):** un solo color de error, anillo rojo sin mezcla
  azul, mismatch marcado en ambos campos y limpieza del par al primer
  cambio.
- **BUG-114 / SEC-001 (2026-11-21):** política NIST/OWASP de 15 caracteres,
  lista de comunes, similitud con la cuenta, detector de repetición,
  errores de política bajo Nueva contraseña, línea de ayuda con
  anti-redundancia y validación de longitud en cliente.
- **BUG-115 / UIX-123 (2026-11-21):** Nueva contraseña se valida antes que
  Confirmar, la ayuda se oculta para cualquier error propio de Nueva, el
  `required` de Confirmar se suprime mientras Nueva sea inválida, la
  secuencia inversa de teclado se detecta con `repeated[::-1]` y las
  ráfagas de 4 o más caracteres iguales se rechazan.
- **UIX-124 (2026-11-21):** el script de validación en cliente se generaliza
  como `components/password_inline_validation.html` y también sirve la
  tarjeta de contraseña de Mi perfil; la validación del par y el orden Nueva
  antes que Confirmar siguen siendo los mismos. La pantalla de Mi perfil
  añade el chequeo de Contraseña actual antes de Nueva y conserva este flujo
  para el restablecimiento y la activación.
- **UIX-126 (2026-11-21):** el componente muestra solo el primer error de un
  campo y la política ordena la longitud antes que similitud, comunes y
  repetición, de modo que un password corto y común reporta una sola frase.
  Mi perfil mueve sus reglas a un bloque independiente siempre visible y
  conserva el borrador de Nueva/Confirmar en memoria tras un error de
  validación; el flujo de restablecimiento mantiene su línea de ayuda única y
  no repuebla contraseñas.
- **UIX-128 (2026-11-23):** el formulario de Mi perfil deja de validar
  Confirmar en cliente y delega obligatoriedad/coincidencia al servidor,
  porque solo el servidor conoce las reglas de política; así Nueva contraseña
  produce su error en el primer estado visible y el restablecimiento conserva
  su validación local de confirmación. Mi perfil conserva Nueva/Confirmar,
  vacía siempre Contraseña actual y restaura de forma efímera el estado de los
  ojos solo durante el error.
- **UIX-130 (2026-11-23):** Mi perfil deja de bloquear también el envío por
  Nueva vacía o corta: una sola petición devuelve juntos el error de
  Contraseña actual y el de Nueva, y el campo actual se limpia y vuelve a
  `type="password"` en ese mismo render. El restablecimiento no cambia.
