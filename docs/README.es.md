# IR Pro

<img src="../brand/icon.svg" alt="IR Pro" width="96" height="96">

**Crea mandos infrarrojos que funcionen como tu aparato.**

[English](../README.md) · [Español](README.es.md) · [Última versión estable](https://github.com/K320X/ir-pro/releases/latest)

IR Pro es un editor visual de mandos para Home Assistant. Permite aprender órdenes sencillas, grabar configuraciones completas de un aire acondicionado y combinar ambos comportamientos en un mismo mando. Los botones, las pantallas, las carpetas y sus entidades de Home Assistant se gestionan en un solo sitio.

<img src="images/remote-states-en.jpg" alt="Mando de aire acondicionado de ejemplo con pantalla, temperatura, modo, ventilador y oscilación, junto con sus estados aprendidos y entidades" width="720">

*Mando de aire acondicionado con ajustes estimados y estados aprendidos. Las capturas muestran dispositivos y lecturas ficticios, con la interfaz en inglés; también está disponible en español.*

## El problema: una señal no siempre equivale a una sola acción

En algunos protocolos de aire acondicionado, una señal incluye modo, temperatura y ventilador a la vez. Si grabas **subir temperatura** cuando el mando indica **Calor · 24 °C · Ventilador 3**, al reproducirla puedes enviar esa combinación completa, aunque el split esté en frío. Cambiar el nombre de la grabación no cambia lo que contiene. La [implementación de LG en ESPHome](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp) muestra mensajes combinados, órdenes independientes de oscilación y mensajes de encendido distintos.

Una lista de códigos aprendidos puede resultar confusa si todos se presentan como pulsaciones simples. Crear un script o un botón para cada combinación también genera una lista cada vez mayor que mantener. Una integración de climatización específica puede generar las combinaciones admitidas, pero necesita un protocolo compatible con el aparato; [ESPHome documenta sus plataformas de climatización por IR](https://esphome.io/components/climate/climate_ir/).

IR Pro permite definir qué hace realmente cada orden:

| Qué hace la señal física | Cómo se configura | Qué envía IR Pro |
| --- | --- | --- |
| Una acción independiente, como silenciar o encender la luz | Botón aprendido o **Acción independiente** | Su propia señal grabada |
| Varios ajustes a la vez, como encendido, modo, temperatura y ventilador | **Ajustes del mando** | La grabación que corresponde a esa combinación |
| Algunos ajustes combinados y otros por separado | Ambos comportamientos dentro del mismo mando | Un estado para los ajustes vinculados y señales propias para los independientes |

Por ejemplo, puedes vincular modo, temperatura, ventilador y encendido a los **Ajustes del mando**, dejando oscilación y luz como **Acciones independientes**. La oscilación usa entonces su propia orden y queda fuera del nombre y la búsqueda del estado combinado. No necesitas multiplicar las grabaciones completas por cada posición de oscilación.

**Aprendizaje guiado** analiza las señales. Si reconoce una de las variantes compatibles, IR Pro puede generar combinaciones nuevas. Con otros mandos puedes conservar las capturas exactas y aprender las que necesites.

## Un mando editable para cada uso

<img src="images/state-actions-en.jpg" alt="Editor de función con la elección entre ajustes del mando y acción independiente" width="720">

*Cada control puede formar parte de los ajustes combinados o aprender una señal independiente.*

- **Botones:** envían una señal aprendida o modifican un ajuste vinculado.
- **Botones de doble acción:** reúnen dos acciones en una tarjeta, cada una con su nombre, icono y color. Un par de señales aprendidas de encendido y apagado se expone como un único interruptor de Home Assistant.
- **Carpetas:** despliegan modos, velocidades, posiciones de oscilación o controles propios. Puedes configurar de dos a cinco velocidades, ventilador automático opcional, hasta seis posiciones fijas, oscilación y desactivado.
- **Pantallas:** muestran los ajustes estimados y permiten adaptar su tamaño. Si el dispositivo de Home Assistant del emisor publica temperatura o humedad, aparecen también sus lecturas disponibles como mediciones de ambiente. Si no hay una lectura válida, se omite.
- **Diseños iniciales:** proporcionan mandos de aire acondicionado y televisión que puedes modificar o eliminar. Solo se aplican al crear el dispositivo; cambiar después su icono no reemplaza sus controles.

En **Emisores**, abre los tres puntos del mando y elige **Cambiar nombre, icono y color**. Elige por separado el color del icono y el de la fila. La vista previa muestra el fondo de la fila con un tono más suave que el de la cabecera del emisor. Pulsa **Guardar** para aplicar los cambios. Si duplicas el mando, la copia conserva los colores y puedes cambiarlos por separado.

En los tres puntos del emisor, elige **Cambiar nombre y color** para ajustar por separado el icono y la cabecera. Tanto en emisores como en mandos, **Como el icono** hace que el fondo siga el color del icono. **Neutro** recupera el fondo original. **Color del tema** usa el color de Home Assistant.

La interfaz sigue el idioma del usuario de Home Assistant. Está disponible en **español e inglés**, con inglés como alternativa para los idiomas aún no traducidos. Los números se adaptan al idioma. Tus nombres, etiquetas e identificadores de entidad no se traducen ni se renombran automáticamente.

### Configurar un aire acondicionado nuevo

En **Añadir dispositivo**, elige cualquiera de los dos iconos de aire acondicionado. **Crear mando** abre la plantilla habitual. **Aprender mando** permite configurarlo con el mando físico antes de crearlo. Los mandos que ya utilizas conservan sus perfiles y sus identificadores.

1. Indica los modos, los límites, las velocidades y las posiciones reales. Para empezar, selecciona Frío o Calor. Desactiva los temporizadores y las funciones especiales del mando original.
2. Prepara el mando apuntando hacia otro lado. Después apunta al receptor indicado y pulsa una sola vez. Por ejemplo, para grabar la velocidad 5, deja el ventilador en 4 y apunta al receptor solo al pasar a 5. Con **Paso anterior** puedes repetir una captura. Usa **Omitir paso** si tu mando no tiene esa función. Si omites la primera comprobación de una tecla, se omite también la segunda.
3. Revisa las combinaciones y las acciones independientes. Cada posición se incluye en el estado si el mando la envía junto con el resto de ajustes. Las teclas adicionales que no se hayan podido aislar quedan pendientes. Puedes editar o quitar cualquier tecla después.
4. Pulsa **Crear mando**. IR Pro comprueba cuántas entidades se han registrado y cuántas están disponibles para automatizaciones. La comprobación también se hace al duplicar un mando guiado. Si falta alguna, espera a que termine el registro y pulsa **Volver a comprobar**.

<img src="images/setup-review-es.png" alt="Vista previa de un ejemplo de mando Gree con 245 estados y oscilación integrada" width="320">

El ejemplo utiliza señales sintéticas. La [tabla de protocolos y límites](protocols.md) recoge 38 perfiles de captura, incluidas variantes y señales repetidas. La guía identifica formatos concretos de LG, Gree, Midea, Haier, AUX/Electra, Daikin, Mitsubishi Electric, TCL, Panasonic, Samsung, Mitsubishi Heavy, Fujitsu/General, Toshiba, Carrier, Hisense/Kelon, Whirlpool, Hitachi, Sharp, Kelvinator y Coolix. Los Electrolux YAL1F compatibles usan el perfil Gree. Si las señales no coinciden, revisa el resultado parcial antes de guardarlo. La guía no genera combinaciones para protocolos desconocidos. Comprueba la respuesta física del equipo antes de usarlo en automatizaciones.

### Programar el encendido o el apagado

Los horarios se configuran en Home Assistant. La guía no pide grabar el reloj ni el temporizador del mando. Si ya tenías una tecla de temporizador, conserva su señal y su entidad.

Por ejemplo, para calentar la habitación a las 06:00, crea una automatización con esa hora y pulsa la entidad del estado que quieras, como Calor a 24 °C. Para apagar el equipo a las 08:00, usa la entidad **Apagado** a esa hora. Elige estados que hayas probado en el equipo. Si el mando solo permite alternar el encendido, comprueba primero si el equipo está encendido.

### Botón según modo

En **Editar función**, elige **Botón según modo**. Por ejemplo, para Jet Mode selecciona **Una acción**, aprende una señal en Frío y otra en Calor y deja el resto en **Sin acción**. Cada pulsación repite la señal del modo actual. El botón queda en gris en los demás modos. Si tu equipo admite la misma señal en varios modos, puedes compartirla de forma explícita.

**Doble acción** permite grabar la activación y la desactivación por separado en cada modo. Una acción crea una entidad `button` por señal propia. Una pareja crea una entidad `switch` y necesita ambas grabaciones para funcionar. Solo están disponibles las entidades que corresponden al modo que muestra IR Pro. Cada pulsación reproduce lo grabado, incluidos los ajustes de temperatura o ventilación que el mando físico haya enviado. IR Pro no puede confirmar cómo queda el equipo después.

### Aprendizaje guiado de un mando LG existente

En **Estado actual**, abre **Aprendizaje guiado**. Antes de iniciar la escucha puedes revisar **Configurar mando** o pulsar **Empezar**. Configura encendido, modo, temperatura y ventilador como ajustes del mando. Para la prueba LG2 usa oscilación independiente. No hace falta escribir la marca.

1. Para detectar LG2 elige Frío o Calor con pasos de 1 °C y tres o cinco velocidades. Indica si el ventilador tiene automático, cuántas posiciones fijas hay y si admite oscilación continua y parada. Verás el total de pasos antes de empezar.
2. Pulsa **Empezar**. Prepara los cambios apuntando hacia otro lado y apunta al receptor solo en la última pulsación. Puedes repetir **Paso anterior** tantas veces como quieras. El destello verde indica que se ha recibido una señal.
3. Revisa el resultado y pulsa **Guardar**. Podrás desactivar el perfil después. Los estados y entidades anteriores se conservan. La oscilación independiente solo se rellena en opciones sin señal.

**Protocolo LG reconocido** significa que han coincidido los tiempos, los códigos y la suma de comprobación, incluido el encendido y el ajuste a la misma temperatura. IR Pro genera las órdenes compatibles al usarlas, entre 16 y 30 °C en grados enteros. Con el mando apagado, cambiar la temperatura solo prepara el próximo encendido. Prueba la respuesta del equipo antes de usarlo en automatizaciones.

**Aprendizaje parcial** permite guardar las acciones capturadas sin adivinar las que faltan. Usa **Aprender estado** al encender y **Aprender ajuste** con el mando ya encendido. Pueden coexistir a la misma temperatura. Repite los pasos incompatibles antes de guardar o se omitirán. Las entidades de estados manuales siguen reproduciendo su grabación individual.

Los receptores nativos entregan la señal directamente a IR Pro. Para las grabaciones de Broadlink, la detección consulta en local los [códigos aprendidos por Broadlink](https://www.home-assistant.io/integrations/broadlink/#learned-codes-storage-location) del receptor y las muestras elegidas. IR Pro nunca escribe en el archivo de Broadlink. Si el archivo no está disponible, utiliza únicamente las capturas nativas. Puedes consultar el protocolo en [ESPHome](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp).

### Automatizar una combinación

Con un perfil compatible activo y verificado, abre **Estados y entidades** debajo de **Estado actual**. Busca por modo, temperatura, ventilador o identificador. Copia la entidad y usa la acción **Botón → Pulsar** (`button.press`) en una automatización de Home Assistant. Pulsar sobre el nombre de una fila solo previsualiza los ajustes. La lista se abre bajo demanda y muestra diez resultados por página. Las acciones de aprendizaje del estado actual quedan a la vista.

<img src="images/state-entities-es.png" alt="Seis opciones de calor a 26 °C con sus entidades de Home Assistant, el buscador y el icono para copiar" width="720">

En los perfiles con encendido directo, cada botón generado envía una orden de encendido con todos los ajustes, incluso si la pantalla ya indica Encendido. Por ejemplo, pide Calor a 26 °C con ventilador 3. Pasados 30 minutos, comprueba de nuevo el sensor de temperatura ambiente y pide 28 °C solo si la habitación sigue fría. Usa **Apagado** para detener el equipo. Deshumidificar y Ventilación funcionan sin temperatura objetivo. En LG2, la oscilación y la luz se controlan por separado.

En los perfiles de Hisense/Kelon y Whirlpool con encendido alterno, la guía crea una entidad **Alternar encendido** y una de **Ajuste** para cada combinación compatible. Los ajustes se envían sin pulsar la tecla de encendido. Si el aparato está apagado, puede ignorarlos. Comprueba el encendido real con un sensor antes de automatizar la tecla que lo alterna. La pantalla del mando muestra una estimación.

**Aprendido** identifica tus grabaciones. Conservan sus entidades y señales. Si ya hay una grabación de encendido para la misma combinación, se aprovecha ese botón. **Generado** identifica los botones que aporta el perfil sin grabarlos uno a uno. Con tres modos de 16 a 30 °C, dos sin temperatura y seis opciones de ventilador tendrás 282 combinaciones de encendido y un apagado. El aprendizaje guiado comprueba una muestra. Prueba en tu equipo los modos y velocidades que vayas a automatizar.

### Aprender un estado completo

El intervalo inicial en Calor, Frío y Automático es de **16 a 30 °C**. En **Configurar mando → Guardar límites** puedes cambiarlo, usar medios grados y definir límites por modo sin repetir el aprendizaje. Deshumidificar y Ventilación funcionan sin temperatura objetivo. Elige valores que admita tu mando físico. Los estados que ya guardaste conservan sus señales e identificadores.

1. Prepara la combinación en IR Pro, por ejemplo **Calor · 24 °C · Ventilador 3**, y configura lo mismo en el mando original.
2. Pulsa **Aprender estado**. El nombre sugerido se puede modificar.
3. Para grabar un estado de encendido, empieza con el mando original apagado, apunta al receptor elegido y pulsa **Encender** con los ajustes previstos. Para el estado apagado, pulsa **Apagar**. Una tecla de temperatura o ventilador puede no incluir la orden de encendido.
4. Guarda cuando llegue la señal. Probarla es opcional.
5. Los estados nuevos aparecen al principio de la tabla junto a su entidad de tipo `button`. Copia el identificador de la entidad para utilizarlo en automatizaciones o scripts.

En **Reaprender señal**, pulsa **Cancelar** para detener la escucha y volver a intentarlo. Si ya recibiste la señal, puedes descartarla con **Cancelar**. Solo **Guardar señal** sustituye la grabación anterior y conserva la misma entidad.

<img src="images/state-learning-en.jpg" alt="Ventana de aprendizaje con nombre del estado editable, entidad que se creará e indicador de escucha activa" width="720">

*Prepara el mando original, inicia la escucha y captura la orden exacta para esos ajustes.*

**Apagado es un único estado.** No necesitas una grabación de apagado por cada temperatura, modo o velocidad. Preparar otros ajustes mientras el mando está apagado no enciende el aparato.

**Enviar señal de ajustes del mando** utiliza la configuración actual. Con un perfil guiado activo, solicita un ajuste si el mando está encendido o la señal de apagado si está apagado. Si falta la orden correspondiente, IR Pro no emite nada. Las acciones independientes conservan su propia señal.

Las órdenes independientes se aprenden en el editor de su función o carpeta. Tienen sus propias señales y entidades, y no generan filas en la tabla de estados completos. Tras un envío correcto, solo se actualiza su ajuste declarado en la pantalla estimada. Esto también permite configurar encendido o temperatura como independientes cuando el protocolo físico funciona así.

Cada grabación conserva los campos que controla. Si conviertes una carpeta en independiente, una grabación antigua más amplia no se reutiliza con otro significado: IR Pro solo envía estados cuyo conjunto de campos coincide con la configuración actual. Si todos los ajustes son independientes, no hay un estado combinado que aprender.

### El mando de televisión sigue siendo sencillo

<img src="images/tv-remote-en.jpg" alt="Diseño editable de televisión con encendido y apagado de doble acción, volumen, canales, entrada y teclado numérico compacto" width="420">

*El diseño de televisión utiliza órdenes individuales y no muestra el panel de estados de un aire acondicionado.*

Al elegir el icono de televisión se crea una disposición de tres columnas con botones de altura mínima: encendido/apagado de doble acción, volumen, silencio, canales, entrada y números del 1 al 9, con el 0 centrado debajo. Los dos iconos de aire acondicionado crean el mismo diseño con pantalla y carpetas configurables. Todos los controles iniciales se pueden editar, sustituir o eliminar.

## Instalación

Necesitas **Home Assistant 2026.10 o posterior** y permisos de administrador para crear y editar mandos. Configura primero un [adaptador de infrarrojos de Home Assistant](https://www.home-assistant.io/connectivity/infrared/), un [Broadlink](https://www.home-assistant.io/integrations/broadlink/#remote) o un [adaptador Wi-Fi compatible](#adaptadores-wi-fi). Comprueba que el emisor está disponible en Home Assistant.

<!-- ha-marketplace:exclude-start -->

1. Busca **IR Pro** en **Marketplace** (Home Assistant 2026.11 o posterior) o en **HACS** (2026.10).
2. Si no aparece, pulsa el botón inferior y acepta añadir el repositorio personalizado. También puedes abrir **Repositorios personalizados** en el menú y añadir `https://github.com/K320X/ir-pro` como **Integración**.
3. Descarga la última versión estable. Reinicia Home Assistant si te lo pide.

[![Abrir IR Pro en Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=K320X&repository=ir-pro&category=integration)

<!-- ha-marketplace:exclude-end -->

### Primera configuración

Entra en **Ajustes → Dispositivos y servicios → Añadir integración → IR Pro**. Abre **IR Pro** en la barra lateral y pulsa **Añadir emisor**. Una sola instalación gestiona todas las habitaciones. El panel empieza vacío. Los mandos de las capturas son ejemplos.

[![Configurar IR Pro](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ir_pro)

### Elegir dónde enviar y dónde aprender

1. En **Añadir emisor**, elige el adaptador de la habitación donde está el aparato. Si ya tenías un Broadlink, sigue usando el mismo. Conserva sus mandos y entidades.
2. En **Receptor para aprender**, elige a qué aparato vas a apuntar con el mando original. Si el emisor tiene un único receptor disponible, IR Pro lo propone. También puedes elegir otro receptor, incluso un Broadlink de otra habitación.
3. Si no tienes receptor, elige **Solo emitir**. Abre **⋮ → Duplicar dispositivo** en un mando ya configurado y selecciona el nuevo emisor. Para aprender más señales después, entra en **⋮ → Receptor para aprender** del emisor. Puedes cambiarlo sin perder grabaciones ni entidades.

Por ejemplo, puedes aprender una tecla con el Broadlink del despacho y enviarla desde un emisor del salón. Al grabar, apunta al Broadlink del despacho. Al pulsar la tecla guardada, la señal saldrá del salón. La temperatura y la humedad seguirán siendo las del dispositivo emisor.

IR Pro no necesita YAML, tokens del navegador ni una cuenta del fabricante. Algunos adaptadores requieren ajustes en su integración o en su firmware.

### Adaptadores Wi-Fi

Configura el equipo en Home Assistant y entra en **IR Pro → Añadir emisor**. Con cualquiera de estos emisores puedes aprender las señales usando otro receptor.

| Adaptador | Configuración y límites |
| --- | --- |
| Tuya Wi-Fi / Smart Life | Usa [Tuya Local](https://github.com/make-all/tuya-local#irrf-blasters) o una [versión de LocalTuya con raw_b64](https://github.com/xZetsubou/hass-localtuya/blob/master/custom_components/localtuya/remote.py). Para aprender, activa la entidad `remote` de infrarrojos. IR Pro la asocia con la emisora `infrared` del mismo equipo cuando está disponible. Quedan fuera los equipos que solo funcionan por la nube y los comandos de radiofrecuencia. |
| Tasmota-IR | Activa el [descubrimiento de Tasmota](https://www.home-assistant.io/integrations/tasmota/) por MQTT con `SetOption19 0`. Usa [Tasmota-IR](https://tasmota.github.io/docs/Tasmota-IR/) con `IRSend` y un tema MQTT exclusivo del equipo. Para aprender, configura `IRrecv` y ejecuta `SetOption58 1` en la consola del dispositivo. Despliega **Dispositivos Tasmota** y elige el de infrarrojos. También pueden aparecer equipos sin infrarrojos. |
| Xiaomi Mi IR | Configura [Xiaomi IR Remote](https://www.home-assistant.io/integrations/xiaomi_miio/#xiaomi-ir-remote) con `xiaomi_miio`. Se reconocen `chuangmi.ir.v2`, `chuangmi.remote.v2`, `chuangmi.remote.h102a03` y `chuangmi.remote.h102c01`. Al aprender se reutiliza la posición de memoria configurada en el equipo. Si necesitas la captura anterior de esa posición, guárdala antes. IR Pro conserva una copia propia de cada señal aprendida. |

Prueba primero un botón. Tuya usa 38 kHz. Xiaomi admite hasta 16 duraciones de pulso distintas tras agrupar pequeñas variaciones de medida. Algunas señales de aire acondicionado pueden superar la memoria del receptor. Si Tasmota no confirma el envío, comprueba el aparato antes de volver a pulsar. IR Pro evita repetir la orden automáticamente.

## Editar, aprender y automatizar

1. Añade un emisor reconocido y crea un dispositivo con nombre e icono.
2. Entra en **Editar mando** para modificar el diseño inicial o añadir funciones.
3. Para una acción aprendida sencilla, pulsa **Aprender del mando original**, apunta al receptor elegido y pulsa la tecla que quieras grabar.
4. Tras recibirla, pulsa **Guardar cambios**. **Probar señal** es opcional y solo transmite cuando lo seleccionas.
5. Utiliza la entidad de la función o del estado aprendido en las automatizaciones y scripts de Home Assistant.

Un botón doble con dos señales aprendidas utiliza **una sola entidad `switch`**. `switch.turn_on` ejecuta la acción 1 y `switch.turn_off`, la acción 2, ambas sobre la misma entidad. Cada llamada envía su señal una vez: el interruptor no transmite continuamente. Su estado es estimado. Un botón doble también puede combinar un ajuste del mando con una acción aprendida; esa acción aprendida tiene su propia entidad `button`.

El lápiz situado junto a **Entidad** permite editar su identificador. El dominio (`button.` o `switch.`) se mantiene. Un cambio confirmado conserva su identidad y sus señales; revisa las automatizaciones, scripts y paneles que utilicen el identificador antiguo.

Los controles que vienen en un diseño inicial también se pueden modificar. Los cambios de aspecto conservan entidades y grabaciones. Si cambiar el tipo de función o el significado de una orden exige sustituirla, el editor muestra las entidades afectadas antes de guardar. Las funciones de sustitución deben aprender sus propias señales. Cancelar conserva el mando guardado.

La configuración se almacena en Home Assistant, no en el almacenamiento del navegador. El emisor se identifica mediante referencias estables del registro de entidades. Cambiar el nombre de un mando o una función no renombra automáticamente sus entidades.

## Compatibilidad y límites reales

- **Compatibilidad de adaptadores**. Comprueba qué entidades expone Home Assistant. Necesitas una emisora y, para aprender, una receptora. Hay adaptadores de ESPHome, Shelly, SMLIGHT, ZHA y [MQTT](https://www.home-assistant.io/integrations/infrared.mqtt/) que las ofrecen. Una entidad `remote` genérica, un tema MQTT o el emparejamiento Zigbee por sí solos son insuficientes. Algunos equipos solo emiten. En el aire acondicionado es importante que el receptor entregue cada señal completa.
- **Señales**. Si falta la frecuencia, IR Pro usa 38 kHz. Las capturas nativas conservan los tiempos y la frecuencia recibidos. El análisis guiado y la conversión a Broadlink requieren 38 kHz. Si una señal necesaria falta o es incompatible, se detiene la copia completa. Prueba una tecla con el aparato antes de usarla en una automatización.
- **Estado estimado:** el envío IR habitual no confirma la recepción. La pantalla refleja los ajustes estimados de IR Pro, no una medición del aparato. Usar el mando original fuera de una sesión de aprendizaje no sincroniza IR Pro automáticamente. Esta limitación también existe en el [control de climatización IR sin un receptor compatible](https://esphome.io/components/climate/climate_ir/).
- Las combinaciones generadas requieren un perfil verificado y compatible. Al desactivar el perfil o reducir los límites, los botones generados afectados dejan de estar disponibles. Sus identificadores se reservan para cuando vuelvan a estar activos mientras el mando conserve el perfil.
- **Envíos explícitos:** cargar, guardar, duplicar o reiniciar no envía señales por sí solo. Una captura se puede guardar al recibirla. Durante el aprendizaje, IR Pro escucha solo al receptor elegido y puede activar la tecla de aprendizaje asociada de Zigbee2MQTT. Comprueba las capturas de Broadlink con cero repeticiones. La prueba física es opcional.
- **Sensores de ambiente:** temperatura y humedad se detectan en el dispositivo de Home Assistant del emisor. No dependen de nombres de entidad fijados a mano ni seleccionan cualquier termómetro de la habitación. Solo aparecen las lecturas disponibles.
- Abre **⋮ → Duplicar dispositivo**, elige el emisor y escribe el nombre del nuevo mando. La copia incluye el diseño, los ajustes, las señales aprendidas, las acciones independientes y el perfil guiado con todas sus combinaciones compatibles. Cada entidad nueva usa el emisor y el nombre de destino. Las automatizaciones del original siguen apuntando al original. Si falta alguna grabación necesaria, IR Pro detiene la copia antes de crear el mando.
- **Eliminación:** borrar una función o un mando elimina sus datos y entidades de IR Pro. Revisa las automatizaciones que los usen. La integración física de Broadlink y sus códigos aprendidos permanecen. **Borrar estados aprendidos** (o **Borrar todos los estados** en mandos manuales) elimina las grabaciones combinadas y sus entidades. Se conservan el diseño, las acciones independientes y el perfil guiado. Una combinación compatible puede seguir disponible como botón generado.
- Solo los administradores pueden usar el panel y sus comandos WebSocket. Home Assistant gestiona los permisos para usar los botones e interruptores en paneles, scripts y automatizaciones.
- Un mando con pasos de medio grado y oscilación integrada puede generar miles de entidades. Revisa la vista previa y elige los modos y límites que admite tu aparato. El registro se realiza por grupos. Despliega **Estados y entidades** para buscar y copiar un identificador.

### Datos locales y resolución de problemas

Home Assistant guarda el diseño, las referencias a las señales y los perfiles calibrados. IR Pro guarda las capturas nativas en su almacenamiento privado de Home Assistant. Broadlink conserva sus códigos originales. Para analizar las señales, aprender con un Broadlink externo o copiar entre emisores, IR Pro lee en segundo plano los códigos necesarios del almacenamiento local de Broadlink. La copia en otro emisor guarda sus propias señales. Protege las copias de seguridad y evita incluir códigos IR, archivos de almacenamiento o tokens de acceso al pedir ayuda.

Si cambia el formato de almacenamiento de Broadlink o falta una grabación, la guía puede quedar limitada a las capturas manuales. Si falta alguna señal necesaria para copiar a otro emisor, IR Pro detiene la copia. Comprueba que el emisor original está disponible y que sus grabaciones siguen funcionando. Para [comunicar un fallo](https://github.com/K320X/ir-pro/issues), indica las versiones de Home Assistant e IR Pro, el modelo del emisor, los pasos y el mensaje de error sin datos privados.

## Actualizaciones y recuperación

Antes de instalar o actualizar IR Pro, crea una copia de seguridad de Home Assistant que incluya los datos de IR Pro y de Broadlink. Deja que Home Assistant gestione los archivos de `.storage`.

Al actualizar desde una versión anterior a 1.2.1, IR Pro recupera automáticamente las copias de otro emisor que quedaron sin perfil ni señales propias cuando puede identificar un único original guiado. Comprueba el diseño, las funciones, los ajustes y las fechas de al menos dos estados. Conserva los nombres de entidad existentes y la configuración actual del mando. Si la coincidencia es dudosa, deja el mando intacto.

1. Instala la actualización estable de IR Pro desde **Ajustes → Sistema → Actualizaciones**, Marketplace o HACS. Las versiones nuevas pueden tardar en aparecer.
2. Reinicia Home Assistant y recarga el navegador o la aplicación para cargar el panel actualizado.
3. Abre un mando existente y comprueba los estados guardados y sus identificadores. Conserva la entrada de la integración al actualizar. Si necesitas volver atrás, restaura la copia de seguridad.

Para desinstalar, elimina la entrada de integración de IR Pro, desinstálala en Marketplace o HACS y reinicia Home Assistant. Los dispositivos Broadlink y los demás scripts permanecen configurados. IR Pro conserva sus datos para futuras reinstalaciones. Si quieres descartarlos, elimina antes los mandos desde el panel.

## Desarrollo y licencia

Los comandos de desarrollo y comprobación están en el [README en inglés](../README.md#development). GitHub Actions ejecuta las pruebas, las comprobaciones del frontend, la validación de HACS y Hassfest. El comportamiento infrarrojo físico requiere pruebas con hardware real.

Licencia MIT. IR Pro es un proyecto comunitario independiente para Home Assistant.
