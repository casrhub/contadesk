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
- **Avisa cuando se cancela una factura después de descargarla.** Un proveedor o cliente puede cancelar una factura semanas o meses después. Contadesk vuelve a verificar con el SAT, cada semana, las facturas que todavía pueden cancelarse. Si alguna se canceló, lo avisa al inicio de Clientes hasta que alguien la marque como revisada.
- **Verificar estatus en cualquier momento.** En CFDIs, el botón *Verificar estatus* consulta al SAT todas las facturas del mes, por ejemplo antes de cerrar un periodo.
- **Detecta faltantes.** Señala los CFDI vigentes que el SAT reporta pero cuyo XML no se ha descargado.
- **Carpetas ordenadas:** `RFC / año / mes / emitidos | recibidos / UUID.xml`.
- **Sin duplicados.** Descargar el mismo mes dos veces no repite CFDI.
- **Tres secciones: Clientes, Avisos y Configuración.** *Clientes* es la pantalla principal: todos los clientes con el estado del mes elegido (descargado, descargando, error, sin descargar), un botón para descargar a cada uno y otro para *Descargar todos*. Al hacer clic en un cliente se abre su página: una tira con los 12 meses del año que muestra cuáles ya están descargados, y los CFDI del mes elegido. Desde ahí se descarga un mes o varios (*Descargar del SAT*) y se exporta a Excel. *Configuración* tiene las descargas automáticas, el historial de descargas y soporte.
- **Consulta de CFDI:**
  - búsqueda por UUID, RFC o nombre;
  - totales de subtotal, IVA y total, sin contar cancelados.
- **Exportar a Excel.** Un libro por cliente y mes, con una hoja de emitidos y otra de recibidos, y totales que excluyen cancelados. Las columnas siguen el orden del reporte "CFDI desglose general" de CONTPAQi: régimen fiscal de emisor y receptor, descripciones de uso CFDI y forma de pago, e impuestos locales (por ejemplo, ISH de hospedaje).
- **Sin pagos ni nóminas.** En CFDIs, la casilla *Sin pagos ni nóminas* oculta los complementos de pago y los recibos de nómina, en la tabla y en el Excel.
- **Descargas automáticas.** Los días 1, 6 y 12 de cada mes, a partir de las 7:00, Contadesk descarga a todos los clientes con e.firma vigente: el día 1 el mes anterior, el día 6 el mes anterior y el mes en curso (ya llegaron los complementos de pago, que vencen el día 5), y el día 12 el mes anterior otra vez, antes de declarar el 17. Si la computadora estuvo apagada, la descarga se hace al abrir Contadesk. Los días se cambian o se apagan en Configuración; hay una descarga semanal opcional.
- **Descargar uno o varios meses de un cliente.** En la página del cliente, *Descargar del SAT* (o *Otras fechas…* para todos los clientes) ofrece *Un mes* o *Fechas exactas*, escritas como 20/11/2026 o elegidas en el calendario, con atajos para este año, el anterior y los últimos 12 meses. Un mes descargado solo en parte queda como «Parcial» en la tira de meses. Llega un solo aviso al terminar.
- **Fallas del SAT.** Cuando el SAT responde «Error no controlado», Contadesk vuelve a pedir la descarga sola durante hasta día y medio (a los 30 min, 1 h, 2 h, 4 h, 8 h, 12 h y 12 h) y solo la marca con error si sigue fallando.
- **Avisos.** Una pestaña con lo que pasó: un aviso al iniciar y otro al terminar cada descarga (no uno por cliente), uno si el SAT está fallando, uno por cada e.firma por vencer o vencida, y uno cuando el SAT reporta cancelada una factura ya descargada. El menú muestra cuántos avisos faltan por leer.
 Contadesk lee cada complemento de pago y lo liga a la factura que paga, aunque sean de meses distintos. En CFDIs, cada factura PPD dice *pagada*, *pago parcial* o *sin pago*. El Excel trae dos hojas más: *Pagos* (los pagos hechos en el mes, por fecha de pago, con su IVA) y *PPD* (las facturas PPD del mes con lo pagado y el saldo). Los pagos de un mes quedan completos al descargar el mes siguiente, porque el complemento se puede emitir hasta el día 5.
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

- Muestra los datos ya descargados: la lista de Clientes, la página de un cliente con su tira de meses, el Excel y las carpetas.
- Lanza una descarga en vivo de otro mes para mostrar cómo cambia el estado en la lista de Clientes. Si el SAT tarda, deja que siga sola: aunque se cierre la app, continúa al volver a abrirla.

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
| 5 | Descarga masiva | En *Clientes*, elegir el mes anterior y presionar *Descargar todos*. | Mensaje "Descargando … de todos los clientes". Cada cliente pasa de "Descargando…" a "Descargado". |
| 6 | Seguimiento | Mientras corre, abrir *Configuración → Historial de descargas* y *Ver solicitudes* en un cliente. | 4 solicitudes por cliente (emitidos/recibidos × XML/estatus) que avanzan hasta "Listo". |
| 7 | Sin duplicados | Repetir el caso 5 con el mismo mes. | Las nuevas solicitudes terminan con "0 nuevos" y los conteos de la lista de Clientes no cambian. |
| 8 | Consulta | Clic en un cliente de la lista. Elegir un mes en la tira y revisar las pestañas Emitidos y Recibidos. | Lista de CFDI con fecha, contraparte, método de pago, importes y estatus. |
| 9 | Cancelados | En la lista del caso 8, buscar filas tachadas. | Aparecen con estatus "cancelado" y no se suman en los totales del pie de tabla. |
| 10 | Búsqueda | Escribir `PUBLICO` o parte de un UUID en el buscador. | La lista se filtra al instante. |
| 11 | Ver XML | Clic en *XML* de cualquier CFDI. | Se abre la carpeta con ese archivo seleccionado (en el navegador, se descarga). |
| 12 | Carpetas | En la página del cliente, *⋯ → Abrir carpeta de XML*. | Se abre la carpeta del cliente con subcarpetas año/mes/emitidos y recibidos. |
| 13 | Excel | Clic en *Exportar a Excel*. | Se abre un Excel con hojas "Emitidos" y "Recibidos". La fila "Total vigentes" coincide con los totales de la app. |
| 13b | Sin pagos ni nóminas | En la página del cliente, marcar *Sin pagos ni nóminas* y exportar a Excel. | La tabla y el Excel solo muestran ingresos y egresos. El archivo termina en `_sin_pagos_nomina.xlsx`. |
| 13d | Avisos | En modo demostración, descargar un mes y abrir Avisos. Para simular una falla del SAT: `curl -X POST "http://127.0.0.1:8765/demo/sat-outage?requests=10"` antes de descargar. | Aparece «El SAT está fallando», luego la descarga termina sola y aparece «Descarga terminada». El menú muestra el número de avisos sin leer. |
| 13c | Pagos de facturas PPD | Descargar dos meses seguidos. En la página del cliente, ver la columna Método de las facturas PPD y exportar a Excel. | Las facturas PPD con complemento dicen *pagada* o *pago parcial*. El Excel trae las hojas *Pagos* y *PPD*. |
| 14 | Importación manual | *⋯ → Importar XML o ZIP* y elegir algunos XML del caso 12, más uno donde el cliente no sea emisor ni receptor. | Los XML del cliente se importan sin duplicarse ("0 nuevos"). El XML ajeno se rechaza con "no es de [RFC]". |
| 15 | Otro mes | En la tira de meses, elegir un mes sin descargar y presionar *Descargar [mes]*. Luego *Descargar del SAT → Varios meses → Este año*. | El mes pasa a "Descargando…" y luego muestra sus CFDI. La tira marca cada mes descargado con un punto verde. |
| 16 | Cerrar a la mitad | Iniciar una descarga y cerrar la app de inmediato. Volver a abrirla. | Las descargas continúan y terminan sin intervención. |
| 17 | e.firma incorrecta | En la página del cliente, *Cargar e.firma* con archivos de otro RFC o con una contraseña equivocada. | Mensaje claro del problema; la e.firma no se guarda. |
| 17b | Probar e.firma (modo real) | En la página de un cliente con e.firma, *⋯ → Probar e.firma con el SAT*. | "El SAT aceptó la e.firma de [RFC]". Con una e.firma revocada o caducada, el mensaje del SAT explica por qué. |
| 18 | Servicio detenido | Con la app abierta, detener el servicio local (solo en desarrollo). | El indicador cambia a "Servicio local desconectado". Al reabrir la app aparece "No se pudo iniciar el servicio local" con el botón *Reintentar*. |
| 19a | Cancelación posterior (aviso automático) | *Configuración → Soporte → Simular una cancelación*. Volver a *Clientes* y esperar uno o dos minutos. | Aparece el aviso "1 factura se canceló desde tu última revisión" con el cliente, la contraparte y el total. |
| 19b | Verificar estatus | Repetir *Simular una cancelación*. Abrir el cliente (mismo mes) y presionar *Verificar estatus*. | Las facturas muestran "verificando" y en segundos se actualizan. La factura simulada queda "cancelado" y aparece en el aviso al inicio de Clientes. |
| 19c | Marcar como revisadas | En el aviso al inicio de Clientes, presionar *Marcar como revisadas*. | El aviso desaparece. Las facturas siguen como canceladas en la página del cliente. |
| 20 | Soporte | Abrir *Configuración → Soporte → Abrir carpeta de registros*. | Se abre la carpeta con `contadesk.log`. |

## Preguntas para el despacho después de la demo

1. ¿Cuántas horas al mes dedican hoy a descargar CFDI por cliente? (Es la métrica de éxito.)
2. ¿El Excel tiene las columnas que usan? ¿Falta alguna, como UUID relacionado, régimen o concepto?
3. ¿Les sirve la estructura de carpetas o usan otra?
4. ¿Quién cargará las e.firmas, y en qué computadora o servidor se instalará la app?
5. ¿Quieren que la descarga se programe sola (por ejemplo, el día 1 de cada mes)?
