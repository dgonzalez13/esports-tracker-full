# Recuperación de EADRIATIC

En Chrome para Android abre [Recuperar EADRIATIC](https://github.com/dgonzalez13/esports-tracker-full/actions/workflows/eadriatic-recovery.yml) con la cuenta que tiene permiso de escritura. Pulsa **Run workflow**, deja la rama main y confirma. Sin fechas revisa ayer y hoy en Madrid. Para consultar un único día escribe la misma fecha YYYY-MM-DD en ambos campos. Desmarca Guardar si solo quieres revisar. No hay un horario adicional.

## Fuentes

- **official** envía el formulario de fecha a LeagueRepublic. Una respuesta del día equivocado se descarta y se vuelve a intentar. Si una fecha no aparece en los resultados, consulta el campo no_source_results. Un día con algunos marcadores puede seguir incompleto. Para revisar varios meses usa intervalos de una semana o un mes y repite únicamente los pendientes. Si el servidor falla antes de guardar se puede volver a ejecutar el mismo intervalo.
- **local** compara los resultados individuales disponibles con los TXT y solo reconstruye si conserva los recuentos anteriores de victorias, empates y derrotas por jugador. El caso comprobado de los resúmenes repetidos del 16 de diciembre se trata por separado.
- **mobile** acepta el lote del marcador de Chrome disponible en [la página auxiliar](docs/eadriatic.html). Solo lee la tabla que ya has abierto. Mantén el mismo dominio mientras acumulas páginas. El lote se guarda en el almacenamiento local de ese dominio hasta que lo borres. Pega solo resultados, nunca claves ni cookies.
- **betsapi** es opcional y requiere configurar BETSAPI_TOKEN como secreto de Actions. Consulta la liga 33440, recorre las páginas por día UTC y filtra por hora de Madrid. No se ha comprobado la cobertura comercial. Prueba una fecha conocida sin aplicar antes de importar.

## Comprobaciones

El resumen de Actions muestra los partidos recibidos, nuevos y totales por día. Los conflictos se indican por ID. No se deduce el resultado a partir de una estadística. Se conservan los datos existentes ante un cambio de nombre o marcador, o un horario ambiguo. Los resultados incluyen a todos los participantes, con independencia de tracked_players.txt.

El 22 de diciembre de 2026 se incorporaron 972 partidos con marcador oficial. Los 48 cruces de los días 16, 17 y 21 con Beckham en LeagueRepublic y Spiderman en la importación previa se mantienen con el nombre anterior, sin contar dos veces el mismo enfrentamiento. El rival, el minuto y el signo del resultado coinciden en los 48 casos. No se ha establecido una equivalencia general entre los dos nombres.

La portada sigue mostrando FC27 SEASON 1. El recolector selecciona la temporada que ofrece cada fecha y mantiene la sesión para cambiar de jornada. Los días de transición se revisan en ambas temporadas. Si falla una ejecución anterior a esta mejora, inicia una nueva desde main con Run workflow.

En una segunda consulta del 22 de diciembre se recuperaron 2.696 partidos oficiales del 28 de junio, el 2 y 3 de julio y del 15 al 19 de julio. Se reconstruyeron los TXT con los partidos fechados y se conservaron los ocho resúmenes anteriores en `eadriatic/previous_summaries/2026-12-22/`. El 2 de julio se obtuvieron 356 resultados, sin suponer que la jornada estuviera completa.

## Almacenamiento mensual

Desde el 22 de diciembre de 2026 cada mes de Madrid vive en `eadriatic/data/history/YYYY-MM.jsonl`. El fichero `index.json` contiene las huellas SHA-256 de los meses. Los lectores verifican el conjunto antes de cargarlo. Para restaurar una copia de Git usa la carpeta completa de un mismo commit. No edites meses individuales a mano. Los scripts siguen usando la ruta lógica anterior mediante `load_records` o `load_history`. Los lectores externos que abran el archivo directamente deben leer los meses en orden. GT conserva el formato anterior.
