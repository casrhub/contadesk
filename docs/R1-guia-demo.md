# Contadesk R1 · Descarga de CFDI

Guía para la demostración y las pruebas con el despacho.

## Qué hace

- **Todos los clientes en un solo clic.** Elige el mes y presiona *Descargar todos los clientes*. Contadesk pide al SAT los CFDI emitidos y recibidos de cada cliente, usando la e.firma de cada uno.
- **Descarga oficial del SAT.** Usa el servicio de Descarga Masiva del SAT, el mismo canal oficial, sin "raspar" el portal. Por eso no se traba como las herramientas actuales.
- **e.firmas guardadas de forma segura.** Cada e.firma (.cer, .key y contraseña) se carga una sola vez y se guarda cifrada en la computadora del despacho. Nunca sale a internet salvo hacia el SAT.
- **Validación de la e.firma al cargarla:**
  - avisa si la contraseña es incorrecta;
  - avisa si la e.firma es de otro RFC;
  - avisa si es un CSD (sello para facturar) en lugar de la e.firma.
- **Aviso de vencimiento.** Marca las e.firmas *por vencer* (30 días antes) y *vencidas*.
- **No se pierde el trabajo.** Si el SAT falla, se reintenta solo. Si se cierra la app, la descarga continúa al volver a abrirla.
- **Vigentes y cancelados.** Además de los XML, consulta el estatus de cada CFDI y marca los cancelados.
- **Avisa cuando se cancela una factura después de descargarla.** Un proveedor o cliente puede cancelar una factura semanas o meses después. Contadesk vuelve a verificar con el SAT, cada semana, las facturas que todavía pueden cancelarse. Si alguna se canceló, lo avisa en el Resumen hasta que alguien la marque como revisada.
- **Verificar estatus en cualquier momento.** En CFDIs, el botón *Verificar estatus* consulta al SAT todas las facturas del mes, por ejemplo antes de cerrar un periodo.
- **Detecta faltantes.** Señala los CFDI vigentes que el SAT reporta pero cuyo XML no se ha descargado.
- **Carpetas ordenadas:** `RFC / año / mes / emitidos | recibidos / UUID.xml`.
- **Sin duplicados.** Descargar el mismo mes dos veces no repite CFDI.
- **Resumen del mes.** Una tabla con todos los clientes: emitidos, recibidos, cancelados, faltantes y estado de la descarga.
- **Consulta de CFDI:**
  - búsqueda por UUID, RFC o nombre;
  - totales de subtotal, IVA y total, sin contar cancelados.
- **Exportar a Excel.** Un libro por cliente y mes, con una hoja de emitidos y otra de recibidos, y totales que excluyen cancelados.
- **Importación manual.** Si el SAT no está disponible, se pueden arrastrar XML sueltos o un .zip.
- **Soporte.** Muestra la versión y las carpetas de datos y de registros, para enviarlas si algo falla.

> **Modo demostración:** los datos son de prueba y no se conecta al SAT real. Cualquier cliente puede "descargar" sin e.firma. El aviso aparece en la esquina inferior izquierda.

## Demo con e.firma real

**Antes de la demo (de preferencia un día antes):**

1. Inicia el servicio en modo real: `cd backend && CFDI_SAT_MODE=real uv run python -m app`. Después abre la app: `cd desktop && npm run tauri dev`. En *Soporte*, "Modo SAT" debe decir **SAT real**.
2. En *Clientes*, da de alta el RFC exacto de la e.firma y carga el .cer, el .key y la contraseña.
3. Presiona **Probar con el SAT**. Debe decir "El SAT aceptó la e.firma". Si no, el mensaje explica la causa: revocada, caducada, de otro RFC…
4. Descarga el mes anterior y espera a que termine. El SAT suele tardar minutos, pero a veces tarda horas. Así llegas a la demo con datos listos.

**Durante la demo:**

- Muestra los datos ya descargados: Resumen, CFDIs, Excel y carpetas.
- Lanza una descarga en vivo de otro mes para mostrar el seguimiento en *Descargas SAT*. Si el SAT tarda, deja que siga sola: aunque se cierre la app, continúa al volver a abrirla.

**Cosas a tener en cuenta:**

- No se pierde nada en el despacho: los XML que ya existen no se duplican.
- Cada descarga es una solicitud oficial ante el SAT. Hay límites por periodo, así que conviene no repetir el mismo mes muchas veces.
- *Simular una cancelación* solo existe en modo demostración. Con datos reales, usa *Verificar estatus*.
- Los datos reales y los de demostración se guardan en carpetas separadas y nunca se mezclan.

## Casos de prueba

Marca cada caso al terminarlo y anota lo que no salga como se espera.

| # | Caso | Pasos | Resultado esperado |
|---|------|-------|--------------------|
| 1 | Alta de cliente | *Clientes → Agregar cliente*. RFC `EKU9003173C9`, nombre "Escuela Kemper Urgate", régimen Persona moral. | El cliente aparece en la lista con e.firma "Sin e.firma". Se abre la ventana para cargar la e.firma (puedes cancelar). |
| 2 | RFC inválido | Agregar un cliente con RFC `ABC123`. | Mensaje "RFC inválido" y el cliente no se guarda. |
| 3 | RFC duplicado | Agregar otra vez `EKU9003173C9`. | Mensaje "Ya existe un cliente con RFC…". |
| 4 | Varios clientes | Agregar también `CACX7605101P8` (persona física) y `URE180429TM6`. | Tres clientes en la lista. |
| 5 | Descarga masiva | *Resumen del mes*, elegir el mes anterior y presionar *Descargar todos los clientes*. | Aviso "N solicitudes enviadas al SAT". En unos segundos cada cliente pasa a "Listo". |
| 6 | Seguimiento | Abrir *Descargas SAT* mientras corre la descarga. | 4 solicitudes por cliente (emitidos/recibidos × XML/estatus) que avanzan de "En cola" a "Listo". |
| 7 | Sin duplicados | Repetir el caso 5 con el mismo mes. | Las nuevas solicitudes terminan con "0 nuevos" y los conteos del resumen no cambian. |
| 8 | Consulta | Clic en un cliente del resumen. Revisar las pestañas Emitidos y Recibidos. | Lista de CFDI con fecha, contraparte, método de pago, importes y estatus. |
| 9 | Cancelados | En la lista del caso 8, buscar filas tachadas. | Aparecen con estatus "cancelado" y no se suman en los totales del pie de tabla. |
| 10 | Búsqueda | Escribir `PUBLICO` o parte de un UUID en el buscador. | La lista se filtra al instante. |
| 11 | Ver XML | Clic en *XML* de cualquier CFDI. | Se abre la carpeta con ese archivo seleccionado (en el navegador, se descarga). |
| 12 | Carpetas | Clic en *Abrir carpeta*. | Se abre la carpeta del cliente con subcarpetas año/mes/emitidos y recibidos. |
| 13 | Excel | Clic en *Exportar a Excel*. | Se abre un Excel con hojas "Emitidos" y "Recibidos". La fila "Total vigentes" coincide con los totales de la app. |
| 14 | Importación manual | Clic en *Importar XML/ZIP* y elegir algunos XML del caso 12, más uno donde el cliente no sea emisor ni receptor. | Los XML del cliente se importan sin duplicarse ("0 nuevos"). El XML ajeno se rechaza con "no es de [RFC]". |
| 15 | Otro mes | Cambiar el mes en el selector y descargar. | Los datos de cada mes se muestran por separado. |
| 16 | Cerrar a la mitad | Iniciar una descarga y cerrar la app de inmediato. Volver a abrirla. | Las descargas continúan y terminan sin intervención. |
| 17 | e.firma incorrecta | *Clientes → Cargar e.firma* con archivos de otro RFC o con una contraseña equivocada. | Mensaje claro del problema; la e.firma no se guarda. |
| 17b | Probar e.firma (modo real) | *Clientes → Probar con el SAT* en un cliente con e.firma. | "El SAT aceptó la e.firma de [RFC]". Con una e.firma revocada o caducada, el mensaje del SAT explica por qué. |
| 18 | Servicio detenido | Con la app abierta, detener el servicio local (solo en desarrollo). | El indicador cambia a "Servicio local desconectado". Al reabrir la app aparece "No se pudo iniciar el servicio local" con el botón *Reintentar*. |
| 19a | Cancelación posterior (aviso automático) | *Soporte → Simular una cancelación*. Volver al *Resumen del mes* y esperar uno o dos minutos. | Aparece el aviso "1 factura se canceló desde tu última revisión" con el cliente, la contraparte y el total. |
| 19b | Verificar estatus | Repetir *Simular una cancelación*. Ir a *CFDIs* (mismo cliente y mes) y presionar *Verificar estatus*. | Las facturas muestran "verificando" y en segundos se actualizan. La factura simulada queda "cancelado" y aparece en el aviso del Resumen. |
| 19c | Marcar como revisadas | En el aviso del Resumen, presionar *Marcar como revisadas*. | El aviso desaparece. Las facturas siguen como canceladas en CFDIs. |
| 20 | Soporte | Abrir *Soporte → Abrir carpeta de registros*. | Se abre la carpeta con `contadesk.log`. |

## Preguntas para el despacho después de la demo

1. ¿Cuántas horas al mes dedican hoy a descargar CFDI por cliente? (Es la métrica de éxito.)
2. ¿El Excel tiene las columnas que usan? ¿Falta alguna, como UUID relacionado, régimen o concepto?
3. ¿Les sirve la estructura de carpetas o usan otra?
4. ¿Quién cargará las e.firmas, y en qué computadora o servidor se instalará la app?
5. ¿Quieren que la descarga se programe sola (por ejemplo, el día 1 de cada mes)?
