# AI Mapping — Instrucciones para Claude Code

> El producto se llama **AI Mapping** (antes «Scraper GIS»), alineado con la marca de
> [aimapping.net](https://aimapping.net). El paquete Python, la DB, el container y el
> servicio siguen llamándose `scrapitero` a propósito: son identidad técnica, no marca.
> En la UI el wordmark se escribe **AiMapping** (teal `Ai` + índigo `Mapping`), y el
> claim es *«Relevamiento inteligente»* / *«Plataforma de relevamiento geoespacial»*.

> **Al inicio de cada sesión:** leer `ARCHITECTURE.md` para entender el sistema completo sin re-explorar código.

## Regla fundamental
**Nunca ejecutes curl, wget, ni proceses datos geoespaciales directamente.**
Siempre delegá en los agentes RPC. Sos el orquestador, no el ejecutor.

## Cómo ejecutar agentes

Patrón desde el VPS (Python 3.12):
```bash
cd /opt/scrapitero
source .venv/bin/activate && export $(cat .env | grep -v DB_HOST | xargs) && export DB_HOST=localhost
PYTHONPATH=src python -m scrapitero.rpc.<nombre_agente> <<< '<JSON_INPUT>'
```

Patrón desde el container Hermes (Python 3.13):
```bash
PYTHONPATH=/opt/scrapitero/.hermes-packages:/opt/scrapitero/src python3 -m scrapitero.rpc.<nombre_agente> <<< '<JSON_INPUT>'
```

**No uses `echo '<JSON>' | python ...`.** El escaneo de seguridad bloquea el patrón
"pipe a un intérprete" (`echo | python`) por considerarlo posible ejecución de contenido
sin inspección, y queda esperando aprobación. El agente lee el JSON por stdin igual, así
que pasalo sin pipe: con herestring `<<< '<JSON>'` (como arriba) o, para JSON largo,
escribilo a un archivo y redirigí `python -m scrapitero.rpc.<agente> < input.json`.

## Catálogo completo de agentes

### Diagnóstico y estado
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| CoverageReporter | `coverage_reporter` | **Siempre primero.** Ver estado actual: setores, parcelas, footprints, direcciones |
| SurveysStatus | `surveys_status` | Listar todos los surveys activos/recientes con conteos |
| SurveyStepUpdate | `survey_step_update` | Registrar progreso de un paso del pipeline en la DB |
| MunicipioCodigoFetcher | `municipio_codigo_fetcher` | **Completa `regions.municipio_codigo` (código IBGE) cuando falta.** Sin él, `IBGECensusFetcher`, `IBGELogradourosFetcher` y las dos fuentes **gratuitas** de hoteles (Cadastur local y Receita hospedagem) se saltean con `'solo Brasil con municipio_codigo IBGE'`. Ese salto **cuesta plata**: medido en `zona-version-piloto-varzea-grande-1` el 31-ago-2026, las dos gratuitas quedaron afuera por eso y —con OSM caído por el 406 de Overpass— **Google Places quedó como única fuente y se pagó**. El código ya se detectaba al crear la zona, pero si esa detección fallaba la región quedaba en NULL **para siempre y en silencio**. **Escalera de resolución:** (1) **`vecino`** — otra región que ya tiene código y cuyo polígono contiene al punto de ésta: **offline, gratis y exacto**, y es el caso normal (32 regiones de esta base ya están selladas 5108402); (2) **`reverse`** — Nominatim da (nombre, UF) y el nombre se busca en la lista oficial del IBGE, ahora **con fuzzy** (≥0,90) además del match exacto: ahí es donde `geo.detect_municipio_br` devolvía None sin explicar nada, porque Nominatim escribe «Santana do Livramento» y el IBGE «Sant'Ana do Livramento» — un apóstrofo costaba el código (verificado, también con `Mogi-Mirim`→`Mogi Mirim`); (3) **`nombre`** — para la región **sin polígono y sin parcelas**, donde no hay punto que geocodificar, se busca el `name` de la región en la lista del IBGE, exigiendo **match único en todo Brasil** o una UF que desambigüe (la UF puede venir en el propio nombre: «Várzea Grande, Mato Grosso»). ⚠ **El homónimo es real:** *Várzea Grande* es **5108402 (MT)** y también **2211407 (PI)**; sin UF devuelve los dos y **no elige ninguno**. **Nunca escribe un código que no esté en la lista oficial** (`/api/v1/localidades/municipios`, 5.571 filas, bajada una vez por corrida y usada como validador y como índice de búsqueda): un código inválido no falla acá, rompe el censo y los logradouros mucho más adelante. Sólo Brasil — la columna es `IBGE/INDEC` y hay una región argentina con `'136'`, que es INDEC y no se toca. `region_id` opcional (sin él barre todas las brasileras en NULL), `dry_run` para ver qué haría, `sobrescribir` para corregir uno mal puesto. Idempotente. Reusable desde otro agente sin RPC: `resolver_codigo(conn, region_id)`. Resultado del barrido: **3 de 14 resueltas** (2 por vecino, 1 por nombre) y **0 regiones que tengan con qué ubicarse quedan sin código** — las 11 restantes son cascarones de prueba sin polígono, sin parcelas y con nombres tipo `dsadas` |

### Fuentes de parcelas — Brasil
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| VGPipelineRunner | `vg_pipeline_runner` | **VG: PREFERIDO.** Happy path compilado: SmartGIS→BCI(parse inline)→Parser→Agrupador→**ShoppingFetcher**(OSM)→**ParcelaCategoria**→**EstablecimientosObservados**→CountryFetcher→**HotelFetcher**→**HotelHabitacionesLLM**→**FootprintFetcher**→**AlturaFetcher** en UNA llamada determinista. Las dos últimas son las **capas de revisión de edificios** y van al final porque necesitan las parcelas ya cargadas con dirección/áreas del BCI para poder contrastar: la huella 2D sola no distingue una casa de una torre con la misma huella, así que la **altura** es la que delata al edificio y a la construcción no declarada. Ambas opcionales/best-effort (Open Buildings es gratis; Solar tiene 10.000 llamadas/mes gratis y el paso es resumible). Los pasos de shoppings/categorías/hoteles son **opcionales/best-effort** (no tumban el relevamiento si fallan); usan fuentes gratis (sin Google). El survey **no se marca `completed`** hasta terminar TODOS los pasos. Registra pasos en `surveys.notes`, honra stop. `parcial:true` ⇒ re-invocar (continúa). Los agentes de abajo quedan para correr pasos sueltos/debug |
| SmartGISFetcher | `smartgis_fetcher` | **VG: SIEMPRE primero.** Parcelas Várzea Grande: inscripción+geometría desde SmartGIS. Su `LOTE_ENDERECO` trae el logradouro **sin el tipo de vía** ("DA FEB"), así que **no pisa** `calle`/`barrio`/`codigo_postal` si ya vinieron del BCI (`AVENIDA - DA FEB`, el que llena `NOME_TIPO_LOGR` del CSV de operadora) ni si el operador los corrigió a mano — ver **precedencia de fuentes** más abajo |
| VGBCIFetcher | `varzea_bci_fetcher` | VG: Después de SmartGIS. Descarga PDFs BCI (reutiliza existentes en `pdf_downloads/`) **y parsea cada uno apenas baja** (`parse_inline`=true: uso/UF/dirección a DB de a uno). Presupuesto de tiempo (`max_runtime_s`=840): frena con gracia antes del timeout de Hermes (~900s) y devuelve `parcial:true` + `pdfs_pendientes` — re-ejecutar continúa donde quedó (NO es error) |
| BCIParser | `bci_parser` | VG: Después de VGBCIFetcher, como **red de seguridad** (idempotente): re-parsea PDFs con inline fallido o preexistentes sin parsear. Extrae uso/UF/dirección de PDFs sin LLM. ⚠ **El BCI enumera CONSTRUCCIONES, no hogares, y contarlas una por una infla el relevamiento** (9-sep-2026). La cochera, el lavadero y el galpón del fondo son «unidades» con su código, área y año. Verificado en la calle por el operador, **ocho casos verificados en la calle** (los seis del 9-sep más `SEN. VICENTE VUOLO 151` y la segunda parcela de `JOÃO LIBÂNIO 118`): `GENEROSO TAVARES 174` decía 2 · `GENEROSO TAVARES 134` decía 3 · `SÃO BENTO 86` decía 3 · `SÃO BENTO 95` decía 2 · `JOÃO LIBÂNIO 118` decía 3 (en sus **dos** inscrições, 102565 y 634305: son lotes 0035 y 0135 de la misma cuadra, distintos, con el mismo número de puerta) · `PEDRO PEDROSSIAN 234` decía 3 · `SEN. VICENTE VUOLO 151` decía 3 — **todos son 1 vivienda**, y el criterio los acierta a los ocho. ⚠ **La proporción sola NO alcanza y el catastro ya dice la respuesta** (9-sep-2026, caso `SEN. VICENTE VUOLO 151`: el operador ve 1 vivienda y el BCI declaraba 3, con una CASA de fondo de 111 m² que es el **61%** de la del frente — ningún umbral de área la iba a descartar). El BCI trae por unidad **`TIPOLOGIA`** (qué es la construcción) y **`DISPOSICAO`** (cómo está implantada), y `_viviendas_reales` las lee **antes** de medir nada: (1) las `TIPOLOGIA` de `_TIPOLOGIA_NO_HABITABLE` —PISCINA, TELHEIRO (cobertizo), GARAGEM, GALPAO, PARQUE— **nunca** son vivienda, midan lo que midan: en VAZ049 hay **162 construcciones marcadas `USO RESIDENCIAL`** que son eso, y `DA LIBERDADE 350` salía con **6 viviendas contando dos piscinas y dos telheiros**. Antes se descartaban sólo por CHICAS, así que una piscina de 58 m² pasaba por casa. `SALA` y `APARTAMENTO` quedan afuera de la lista a propósito. (2) Sobre las habitables decide la **cantidad**: con ≥`_VILA_MIN_UNIDADES` (3) el lote es una **vila de kitnets** y manda la proporción `_ANEXO_PCT` (30%) como siempre, con el mínimo de `_ANEXO_MIN_CHICAS` (3); con **una o dos** es una casa y a lo sumo su **ampliación del fondo**, y ahí manda `DISPOSICAO`: sólo la **CONJUGADA** (fila de unidades pegadas entre sí) cuenta aparte, la ISOLADA/GEMINADA al lado de la principal es ampliación. Las viviendas reales verificadas son todas CONJUGADA (Da Liberdade, Filinto Müller) y las cuatro ampliaciones verificadas son ISOLADA/GEMINADA. ⚠ **Puede devolver 0**: si todo lo «residencial» del lote era cobertizo no hay vivienda que contar (10 casos en VAZ049, p.ej. `JOAO LIBANIO 204`, un PARQUE de 1.179 m²), y con construcción a la vista el lote sale por `uf_sin_declarar` del panel de incidencias en vez de irse a 0 en silencio. Las descartadas quedan marcadas **`uso='anexo'`** en `parcela_unidades` — el CSV por unidad tiene que contarlas **0**, porque su rama daba por vivienda todo lo que no empezara con «comerc». Sin unidades enumeradas se cuenta por secciones `USO`, salteando las que no tienen techo **ni** aberturas (`COBERTURA SEM` + `ESQUADRIAS SEM`). ⚠ **Dos defectos del parseo corregidos el 9-sep-2026, los dos encontrados desde la calle** (caso `JOÃO LIBÂNIO 220`, que declaraba 2 comercios y es 1 vivienda): (1) **la `TIPOLOGIA` se leía cortada en la primera palabra** — `PARQUE INDUSTRIAL`, que es un galpón industrial, entraba como `PARQUE`, y en `_TIPOLOGIA_NO_HABITABLE` esa palabra significaba «plaza»: dos cosas opuestas bajo el mismo rótulo. El vocabulario completo del catastro de VG es CASA 702 · SALA 250 · TELHEIRO 212 · PISCINA 73 · GALPAO 57 · GARAGEM 22 · APARTAMENTO 18 · CONJUNTO 12 · **PARQUE INDUSTRIAL 2**, y esa última es la única compuesta — pero la lista es del municipio, así que ahora se lee entera y las tipologías se escriben en la constante **tal como las escribe el municipio**, nunca por su primera palabra. (2) **`uf_comercio` contaba apariciones de la palabra `USO` en el texto, no construcciones**: el formulario del BCI repite la sección de características y cada repetición sumaba un comercio inexistente. Medido en la región vigente: **404 UF en la base contra 393 construcciones reales**, con la escuela `EMEB MARILCE` declarando **11 y teniendo 7**, la `SECRETARIA DE ESPORTES` **10 y teniendo 7** y `PONCE DE ARRUDA 1016` **3 con una sola construcción**. Ahora es una UF por `UNIDADE` declarada, y sólo se cae al conteo por secciones cuando el PDF no enumera unidades — el mismo camino que `_viviendas_reales`. ⚠ **El comercio filtra por tipología con SU PROPIA lista** (`_TIPOLOGIA_NO_LOCAL`: PISCINA, TELHEIRO, GARAGEM), que **no es la de vivienda**: nadie atiende un negocio en una pileta ni en una cochera, pero **un galpón sí puede ser el comercio** —un depósito, una distribuidora, el taller— y no un agregado de otro local, así que `GALPAO` y `PARQUE INDUSTRIAL` quedan afuera de esta lista y adentro de la de vivienda (criterio del operador, 9-sep-2026, sobre `COUTO MAGALHAES 290`: galpón + cobertizo + oficina son UN taller, el Vidrocar que se ve en Google). Medido en VG: **259 unidades comerciales** eran de ese tipo (237 TELHEIRO, 12 PISCINA, 8 GARAGEM) y en **8 parcelas de la región vigente eran el ÚNICO «comercio» declarado** — `CLÓVIS HUGNEY 63` figuraba **mixta por tener pileta**, y ahora es residencial. Las descartadas quedan `uso='anexo'`, igual que en vivienda, así que el CSV por unidad tampoco las emite. Región vigente: comercio **1.230 → 1.132**. ⚠ **Lo que sigue pendiente de decisión** es si las construcciones de un MISMO negocio se cuentan una sola vez: hoy `COUTO MAGALHAES 290` da 2 (galpón + oficina) y el `300` da 4 (sus cuatro salas), y el operador sostiene que los dos son 1. Medido: con esa regla la región vigente pasaría a ~249 UF de comercio del BCI, y hay 22 parcelas con galpón + otra construcción. ⚠ **El área NO sirve como criterio, ni absoluta ni relativa**: São Bento 95 tiene un anexo de 46 m², Filinto Müller 326 tiene kitnets de 18 m² que **sí** son viviendas, y la ampliación de Vuolo 151 mide el 61% de la casa principal. **Descartados por medición:** `TIPO DE OCUPACAO` dice `UNICA` en **510 de 511** parcelas (constante del formulario); y el conteo de huellas satelitales acuerda sólo el **47%** porque Open Buildings **fusiona** construcciones pegadas — justo el caso a separar (huellas únicas de 457 y 559 m²). Control que la regla **conserva**: `FILINTO MÜLLER 326` (10 kitnets CONJUGADA). ⚠ **Control abierto: `DA LIBERDADE 109`** — figuraba con 25 y la regla da **24**, porque entre las 24 kitnets el BCI lista una `GARAGEM` de 16 m² sin aberturas; falta que el operador cuente las puertas en la calle para saber si son 24 o 25. Resultado en VAZ049: **714 → 565 → 465 UF de vivienda** (−100 al leer tipología y disposición), 265 unidades marcadas anexo, comercio intacto en 1.174. El corte del 30% ya sólo decide dentro de una vila; **`_VILA_MIN_UNIDADES` (3) es ahora el número frágil**, porque es lo que separa «casa + ampliación» de «vila»: entre 2 y 10 (Filinto Müller) no hay ningún caso verificado. Medido sobre la célula: **103 fichas tienen exactamente 2 construcciones habitables** y en 17 la secundaria es CONJUGADA, así que ahí es donde más pesa esta regla — es el primer lugar a mirar si aparece un caso nuevo. Como se re-corre sobre regiones **ya terminadas**, respeta lo que aportaron los pasos posteriores: no pisa `uf_*`/`uso_*` cuando la fuente es `manual`/`cadastur`/`google`/`shopping_min` (el BCI cuenta unidades del inmueble, no habitaciones de hotel: sin la guarda un re-parseo tiraba Filinto Müller 62 de 146 UF a 1) ni la dirección `manual` — ver **precedencia de fuentes** más abajo |
| ONRLotesFetcher | `onr_lotes_fetcher` | Lotes urbanos Brasil (ciudades con cobertura ONR) |
| ONRSigefFetcher | `onr_sigef_fetcher` | Predios rurales Brasil (SIGEF/INCRA, todo el país) |
| ONRCartoIdentify | `onr_carto_identify` | Identificar cartório responsable de un punto (CNS/nombre) |
| IBGECensusFetcher | `ibge_census_fetcher` | Cuando `setores == 0`. Descarga setores censitários IBGE 2022 |
| IBGELogradourosFetcher | `ibge_logradouros_fetcher` | Antes de AddressResolver en Brasil. Geocoding gratis por interpolación |

### Fuentes de parcelas — Argentina
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| ARBACartoFetcher | `arba_carto_fetcher` | **PBA: SIEMPRE primero.** Requiere JSESSIONID. Si falla login → Telegram al usuario. Si no hay parcelas en DB las baja de IDERA por **filtro espacial** (polígono de la zona) o por nomenclatura si se pasa completa. Cuenta las subparcelas (≥25 m² → UF, menores → cochera) y carga la **UF total** en `uf_vivienda` **y en `uf_catastro`** (mig. 056), con `uf_fuente='arba_carto'`: ARBA **no dice el destino** (el campo `sp` es el número de subparcela, no el uso), así que el reparto vivienda/comercio lo hacen después las fuentes de POI **descontando** de ese total — ver **Regla PBA**. ⚠ La diferencia entre las dos columnas es lo que hace que el descuento sea idempotente: **`uf_vivienda` es una interpretación** que las fuentes de comercio corrigen, **`uf_catastro` es el crudo** que no toca nadie más. Y ojo con lo que NO arregla: donde no hay ninguna señal de comercio, la unidad sin destino se sigue contando como vivienda — medido en Malvinas, **1.875 de 1.974 parcelas con exactamente "1 vivienda"** puesta por default. Es la decisión que falta acordar con el cliente: contarla como vivienda o dejarla sin clasificar. |
| ARBACadastralFetcher | `arba_cadastral_fetcher` | PBA alternativo: WFS público de IDERA, sin autenticación. **Filtra por el polígono de la zona (`zone_geojson`) por default** — no requiere nomenclatura catastral; pasarla (partido/circ/secc/manzana) es opcional para bajar una manzana puntual. |
| SaltaCatastroFetcher | `salta_catastro_fetcher` | **Salta: SIEMPRE primero.** WFS público sin autenticación. Capital → IDEMSA (~125k parcelas). Interior → IDESA provincial. Selección automática por centroide de zona. ⚠ **La identidad de una parcela al re-correr es survey + nomenclatura + centroide (±0,00005°)**, no región + nomenclatura (corregido el 7-oct-2026, Rosario de Lerma). Con la clave vieja un survey nuevo de la misma región **actualizaba las filas del survey anterior** en vez de insertar las suyas (quedó con 334 de 6.112 parcelas) y dos polígonos con la misma nomenclatura **se pisaban** (23 lotes perdidos). Mismo criterio que ARBA. ⚠ **DXF de Salta:** `geo.epsg_dxf` clava Argentina en POSGAR 98 **faja 5** (EPSG:22175, pedido del cliente de PBA), pero Salta cae sobre el meridiano de la **faja 3** (−66°, EPSG:22173): en faja 5 queda a 5,6° del central (~0,4% de escala). Para Salta pasar `epsg` explícito hasta confirmar con el cliente. |
| SaltaZonificacionFetcher | `salta_zonificacion_fetcher` | Después de SaltaCatastroFetcher. Clasifica uso_principal por CPUA 2019 (residencial/comercial/mixto/industrial/equipamiento/vacante). Cubre ciudad de Salta Capital. |
| SaltaRegistroFetcher | `salta_registro_fetcher` | Después de SaltaCatastroFetcher. Registro SIGSA público (toda la provincia). TIPO: RURAL→vacante, CLUB DE CAMPO→residencial, URBANO→defer a CPUA. Única señal de uso para el interior. |
| SaltaRentasFetcher | `salta_rentas_fetcher` | Después de SaltaZonificacionFetcher. DGRM rentas (Capital, vía Playwright por reCAPTCHA). valorEdificado≈0 → vacante. Detecta baldíos por parcela; corrige al CPUA. Lento + Telegram. |

### Enriquecimiento y resolución
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| OSMBuildingFetcher | `osm_building_fetcher` | Footprints OSM (cualquier país) cuando `footprints == 0`. Captura tags (tipo/pisos/viviendas) y **vincula cada edificio a su parcela** (`parcela_id`). Insumo de UnidadesEstimator |
| UnidadesEstimator | `unidades_estimator` | Estima **cantidad de unidades de vivienda/comercio** (`uf_vivienda`/`uf_comercio`) por parcela. OSM tags first + proxy geométrico + fallback por uso. Último paso de uso/UF. **NO** usar en Brasil (BCIParser ya da UF exacto) |
| DireccionAR | `direccion_ar` | **Calle y altura de las parcelas argentinas SIN pagar geocoding — usarlo en PBA en lugar de `AddressResolver`.** ARBA/IDERA entrega la geometría catastral pero **no la dirección**: en Merlo, **41.825 de 42.025 parcelas sin calle**, y `AddressResolver` fuera de Brasil va derecho a Google (~**USD 210** para esa zona; se frenó a los USD 3). Dos fuentes públicas que el proyecto ya usa: **la calle del eje de OSM** (una consulta Overpass por zona; medido en Merlo: 3.688 vías, 946 nombres, **98,5% de las parcelas con una calle a ≤40 m**, mediana 22 m) y **el número del callejero oficial `georef-ar`** (`apis.datos.gob.ar/georef/api/calles`, gratis y sin token, publica por partido el **rango de alturas y por vereda**: 1.443 calles en Merlo, 84% con rango utilizable). Resultado sobre 41.225 parcelas: **98,3% con calle · 84,4% con número**. ⚠ **El número se interpola contra la CUADRA, no contra la calle entera** (16-sep-2026, `georef_cuadras.py`, sello `numero_estimado_metodo='georef_cuadra'`): el rango de `/calles` es de **toda** la vía y una calle de Merlo tiene **9 cuadras de mediana**, así que estirarlo sobre el eje daba cualquier cosa — medido contra dos verdades independientes, ese método daba **mediana 564-852 de error** y en Mariano Acosta ponía **5892** a 58 m de una parcela cuyo número real es **1364**. El dataset de cuadras (bulk `infra.datos.gob.ar/georef/cuadras.ndjson`, 1,12 GB, CC-BY) trae el rango **por cuadra y por vereda con su geometría**, y baja el error a **mediana 9-19 · p90 28-46 · ≤50 en el 92-94%**. En Merlo: de 4.183 parcelas con número al CSV (4,4%) a **61.122 (65%)**, y los `S/N` del CSV de entrega pasan de **95,4% a 33,2%**. ⚠ **La geometría existe SÓLO en el bulk** (la API `/v2.0/cuadras` da los rangos pero no la polilínea) y **el bulk no está ordenado por partido**, así que se filtra en UNA pasada para todos los partidos de la zona y se cachea en `GEOREF_DUMP_DIR` (`/opt/scrapitero/georef_dump/cuadras_<código INDEC>.ndjson`; Merlo+Moreno+Morón+La Matanza = 45 MB). El `0` de altura es **sentinela de «no publicado»**, no una altura, y cada cuadra se orienta por sus propias alturas porque el sentido de la polilínea no está declarado (222 cuadras de Merlo van al revés). ⚠ **El método viejo `georef_osm` NO sale al entregable** (`_NUMERO_METODOS_EXCLUIDOS` en `web/app.py`, 16-sep-2026). Medido contra el reverse de Google sobre 1.000 parcelas de Merlo: da **mediana 998 de error** y el **77,7% cae en la cuadra equivocada**, contra 3,4% de `georef_cuadra` y 10,3% de `eje_osm`. No es «menos preciso», es **ruido con formato de número**: el corte de confianza ya filtraba 14.828 de sus 15.788 filas, pero **960 seguían saliendo al CSV del cliente**. El filtro es explícito por método, no por confianza. ⚠ **La confianza NO correlaciona con acertar** (Spearman ≈ 0,01): sirve para separar métodos —`georef_cuadra` da 0,29-0,80 y el viejo `georef_osm` 0,15-0,56, así que el piso `_NUMERO_CONF_MIN`=0,4 del CSV deja pasar las cuadras y frena al viejo— pero **NO para filtrar dentro de un método**; subirlo a 0,5 recorta 17% de cobertura sin bajar el error. ⚠ **Lo que queda mal y hay que mirar:** los rangos de georef pueden estar **corridos** (Av. Eva Perón: las cuadras declaran 1201-1249 donde el número real es 3931, ~2.700 de corrimiento) y **35.150 parcelas (37%) quedan sin número** porque su calle no tiene cuadras publicadas (22.484) o la cuadra cae a más de 40 m (10.051). ⚠ **Las anclas de POI se probaron y NO se escriben** (`NumeroEstimator.anclas_poi`, default **False**): la dirección que declara cada comercio da 1.898 anclas en Merlo, pero **no mejora** el error contra las verdades independientes, cubre 4× menos y confunde calles homónimas (Beruti tiene 4 `calle_id`: declara 229 donde la cuadra dice 1722). Quedan como **detector**: las **1.946 parcelas donde cuadra y ancla difieren en más de 300** son el filtro barato para revisión humana, y es lo que destapó el corrimiento de Eva Perón. ⚠ **La columna `numero_estimado` la comparten dos agentes** —`NumeroEstimator` escribe ahí con métodos `eje_*` y en Brasil es el bueno— así que cada uno respeta el sello del otro: sin esa guarda gana el último que corre, y una corrida se llevó puestas **75.656 estimaciones** de Merlo. ⚠ **La zona puede cruzar partidos y el callejero se pide por partido**: los 63 km² de Merlo tienen esquinas en Moreno e Ituzaingó, y pidiendo sólo Merlo un tercio de los nombres quedaba sin rango — el agente los resuelve por reverse-geocoding de las esquinas. ⚠ **Precisión medida contra las 800 direcciones que Google alcanzó a resolver: 78,6%** (`_misma_calle`; la comparación estricta da 74,8% porque `Sullivan` y `Alejandro Sullivan` son la misma calle). El resto son **esquinas**: los nombres salen cruzados entre parcelas vecinas, o sea el lote da a dos calles y cada fuente elige una — ninguna está mal. Dos hipótesis descartadas, para no repetirlas: Google **no** devolvía calles de Capital (Achega/Pepirí/Altolaguirre existen también ahí) y medir desde el polígono en vez del centroide **no cambia nada** (73,9% vs 74,8%). ⚠ **El lote se BUSCA por su polígono y se PROYECTA por su centroide** (`usar_poligono`, 16-sep-2026): el centro de un fondo de manzana o de un baldío grande queda a más de `max_dist_m` del eje aunque su **frente** dé a la calle, y esas parcelas salían sin calle. Medido en Merlo: de **2.615 sin calle se rescataron 1.155 (44%)**, 983 con número. Las **1.460 restantes no tienen ninguna vía a 40 m ni desde el borde** — son interiores y se dejan sin calle antes que inventarles una. Cuesta traer la geometría completa, así que para barrer una zona entera de 94.000 parcelas conviene apagarlo. ⚠ **El nombre de la calle NO se aparea por texto exacto, y esto valía 12.000 lotes** (17-sep-2026, `_cuadras_de`): el callejero oficial escribe la MISMA vía de otra forma, y con el match exacto la parcela caía al rango de la calle entera (`georef_osm`) — el método que el CSV descarta — o sea salía S/N **teniendo su cuadra publicada**. Medido en Merlo: **10.990 parcelas sin número estaban en 303 calles con cuadras publicadas y rango utilizable**. Tres formas reales de escribir lo mismo: otra **abreviatura del título** (`alm brown` vs `almte brown`, 531 lotes), una **inicial en el medio** (`leandro alem` vs `leandro n alem`, 445) y el **nombre de pila omitido** (`jose terry` vs `terry`, 329; `jose marmol`, que el dump escribe de **tres** maneras —`marmol`, `j marmol`, `marmol j`— y son la misma calle). El apareo es por **CONJUNTO de tokens distintivos**, no por texto: así el orden no importa (`alberdi juan bautista`) y las tres grafías unen sus cuadras. Cuando ni así coincide se admite **contención**, con dos guardas: el candidato tiene que ser **ÚNICO** —si el nombre está contenido en varias calles distintas no identifica a ninguna, *la ambigüedad es la señal*, igual que en `OsmPoiFetcher`— y el conjunto corto tiene que aportar un token **propio** (ni tipo de vía ni título), o `avenida` solo aparearía cualquier avenida. La **tercera guarda ya estaba y es la que descarta al homónimo**: el dump cubre 4 partidos, así que *Leandro N Alem* aparea a 5,5 km y *Ricardo Balbín* a 14 km — no escriben nada porque la cuadra tiene que caer a ≤`max_dist_m`. Validado contra las alturas oficiales de ARBA y los números reales del survey: por alias **mediana 6 · p90 22 · 98% ≤50**, igual o mejor que el match exacto (mediana 6, p90 125). Resultado: **134 calles apareadas, 12.146 parcelas numeradas** por esa vía. Las abreviaturas del callejero que faltaban se agregaron a `TITULOS` (`grl`, `cnl`, `almte`, `gdor`, `igr`, `int`, `cjal`), de donde salen las dos primeras familias. ⚠ **`georef_cuadra` sí reemplaza una extrapolación `eje_*_extrap` que no llega al piso de confianza del CSV**: el export ya la descartaba, así que no era un dato que proteger y la cuadra entra donde no había nada utilizable (1.977 parcelas más en Merlo). Sólo la reemplaza la cuadra: el rango de la calle entera es peor que la extrapolación y no la toca. ⚠ La calle se sella **`direccion_source='osm_georef'`** —es inferencia por cercanía, no catastro, y el CSV y la ficha de procedencia tienen que poder decirlo— y el número va a **`numero_estimado`**, nunca a `parcelas.numero`, igual que `NumeroEstimator`. No pisa la dirección `manual`. ⚠ La **paridad** no se puede atar al lado real: georef numera respecto del sentido en que crece la altura, que no tiene por qué ser el del `LineString` de OSM; lo garantizado es que las dos veredas queden con paridades distintas y consistentes. |
| ARBACallesFetcher | `arba_calles_fetcher` | **Alturas oficiales del callejero de ARBA → anclas para numerar las parcelas de PBA.** ⚠ **ARBA NO publica el domicilio de la parcela**, y eso está cerrado: se probaron `getInfo`, `getPdoPda`, `getNomencla`, `getNomenclaAprox`, `getQuery` y la tabla de capas (`getTableConfig` da 500), en Merlo **y en La Plata** — el bloque «Dirección» viene vacío siempre; el campo existe en el parser pero la fuente no lo llena (medido: **0 domicilios en 76.113 parcelas** consultadas). Lo que sí tiene es un **callejero propio con rangos de altura** y un geocodificador oficial, gratis y en la MISMA sesión que ya usa `ARBACartoFetcher`: `partido/loadStreetsByPartido?pdo=72` (1.193 calles de Merlo, con un flag `altura` que dice si conoce la numeración: **240**) y `partido/getDireccion?idcalle=&altura=&epsg=EPSG:4326` → `POINT(...)`. ⚠ **Valida contra rangos reales, no interpola a ciegas**: «Palmar 100» devuelve `found:false` y «Palmar 1700» resuelve, porque esa calle arranca en 1622 — por eso sirve de ancla. Pero **`found:false` NO prueba que la altura no exista**: puede ser un hueco del callejero (8 de 20 en la prueba). El partido se deduce solo del prefijo del `cca_code` (`072`→72). ⚠ **El número va a `numero_estimado` con sello `arba_calles`, NUNCA a `parcelas.numero` ni con el sello `catastro`**: es interpolación sobre tramos oficiales, la misma naturaleza que georef, no el domicilio declarado del lote. ⚠ **El punto sólo ancla la parcela si la calle coincide**: el de esquina cae en el lote del frente transversal (medido: «Palmar 2100» en un lote que el catastro rotula *Av. Hipólito Yrigoyen*), y ahí el número es de otra numeración. Medido en Merlo: de las 453 calles sin número utilizable, **88 tienen altura en ARBA (5.225 parcelas)**, y otras 183 calles (32.532 parcelas) sirven para **validar** lo estimado — el cruce contra `DireccionAR` dio Mariano Acosta 1050/1150/1250/1350 contra 1045/1151/1253/1345, o sea que la interpolación propia está bien calibrada y esto la ancla y le caza los desvíos. Barrido de a `paso`=50 números, un hilo, `delay_ms`=1300 (es un organismo público), tope `max_requests` y corte por 6 fallos seguidos para no gastar 100 consultas en una calle corta |
| AddressResolver | `address_resolver` | Cuando falta `calle` OR `numero` en parcelas. ⚠ **MODO ANCLA: comprar anclas, no lotes** (`anclas_por_calle`, 17-sep-2026). Preguntarle a Google el número de cada lote que falta es pagar por algo que la calle ya contiene: las alturas crecen ordenadas sobre el eje, así que alcanza con conocer unas pocas y **`NumeroEstimator` interpola el resto** —lo mismo que ya hace con las alturas de ARBA y las cuadras de georef—. Elige una parcela cada `anclas_cada` (15, mín. 3, tope 60) y pide sólo ésas. Medido en Merlo sobre las 18.546 parcelas sin altura: **1.806 consultas en vez de 18.546**, o sea **entra en el tramo gratuito mensual de Google (10.000 llamadas por SKU) en vez de costar ~USD 93**. ⚠ **Las anclas se reparten sobre el EJE** (orden por componente principal de las parcelas de la calle, **no** por lat/lng, que falla en las diagonales del conurbano): lo que gobierna el error es la **distancia al ancla más cercana**, así que tres anclas juntas en una punta no sirven de nada — en `Domingo Faustino Sarmiento` quedaron 29 anclas a 163 m de mediana, ~1,5 cuadras. Las calles de 1-2 parcelas se preguntan enteras (interpolar entre dos puntos no ahorra). Validado con un **test independiente** —124 parcelas interpoladas que NO fueron ancla, contra el número que Google da para ellas—: **mediana 10 · p90 89 · 85% ≤50**, a la altura de las cuadras. De 200 sorteadas, 76 quedaron fuera de la medición porque **Google devuelve otra calle**: son esquinas, el modo de falla ya conocido, no errores de número. **Se itera**: cada ronda numera parcelas, las que siguen sin número piden anclas nuevas y la densidad sube donde hace falta (Merlo: 1.806 → 862 → 664). Las parcelas **sin calle** no entran acá —no hay eje donde interpolar— y se resuelven con el reverse directo (`fill_partial:false`): 1.257 de 1.437 en Merlo. Resultado: **78,9% → 94,0% con número, 99,8% con calle**, sin salir del tramo gratuito. ⚠ **No le pregunta a Google lo que una fuente gratuita ya contestó** (`saltear_con_numero_util`, default on, 17-sep-2026): el selector busca `numero IS NULL` y en PBA eso es CASI TODO el relevamiento, porque **ARBA no publica el domicilio** y `parcelas.numero` queda vacío incluso donde el número ya lo puso el callejero de georef o las alturas de ARBA en `numero_estimado`. Medido en Merlo: **94.370 parcelas entraban al filtro y 74.060 ya tenían número utilizable**, así que una muestra de 500 consultas se gastaba entera preguntando lo que ya sabíamos. El corte usa el criterio del export (piso de confianza + método excluido); con `False` vuelve el barrido completo, que sirve para contrastar una estimación contra Google. `orden_aleatorio` es para **medir antes de gastar**: el `LIMIT` seguía el orden físico de la tabla y las parcelas se insertaron por calle, así que la muestra salía toda de una cuadra. Medido en Merlo (500 consultas, **USD 2,50**): **497 resueltas** y los números **coherentes en el espacio** —pares de la misma calle a <60 m difieren **18 de mediana** (p90 50) y sólo el **3%** pasa de 100—, o sea el reverse de Google sirve, pero a ~USD 0,005 por lote es la última opción y no la primera. Cualquier país. Idioma automático. Brasil: IBGE gratis primero, Google Maps fallback. ARG: directo a Google (`es-AR`) |
| GooglePlacesFetcher | `google_places_fetcher` | Comercios de Google Maps (cualquier país). **Después de UnidadesEstimator.** Baja POIs comerciales por teselas adaptativas, los vincula a parcela (`ST_Contains`) y aporta el **conteo real de `uf_comercio`** (cada comercio = +1 UF, `uf_fuente='google'`) + señal de uso (parcela con comercio → comercial/mixto, `uso_fuente='google'`). Caro (~USD 0,032/req): tope `max_requests` + Telegram. **Fuera de Brasil preferir `OverturePlacesFetcher`, que da lo mismo gratis** |
| OverturePlacesFetcher | `overture_places_fetcher` | **Comercios y equipamiento GRATIS (Overture Maps Places).** La alternativa libre a GooglePlaces y **la fuente de comercios fuera de Brasil**, donde no hay padrón fiscal descargable (ARCA sólo consulta por CUIT con clave fiscal ⇒ `ReceitaEstabFetcher` no tiene equivalente). GeoParquet sobre **S3 público consultado con DuckDB — sin token, sin credenciales y sin costo por request** (mismo patrón que `FootprintFetcher`). Licencias **CDLA-Permissive-2.0** (Meta/Microsoft) y **Apache-2.0** (Foursquare): uso comercial permitido. Recorta al polígono de la zona, escribe `comercios` (`source='overture'`), vincula por `ST_Contains`, aporta **`uf_comercio` = conteo real** (`uf_fuente='overture'`) + señal de uso, y carga en `establecimientos_poi` los que mapean a la taxonomía del cliente (ESCOLA/HOSPITAL/SHOPPING/SUPERMERCADO…) para que **`ParcelaCategoria`** los aterrice y el tipo de edificación sea específico. Lee **`basic_category`**, no `categories` (deprecada, **se elimina en el release 2026-09**). ⚠ **`operating_status` viene NULL** ⇒ no sirve como señal de abierto/cerrado, no se filtra por él. El bucket **no permite listar releases** (`glob` devuelve 0 filas incluso **dentro** de un release que sí existe, verificado 3-sep-2026), así que la versión es un parámetro (`release`, default **`2026-08-19.0`**, adoptado el 5-sep-2026). ⚠ Eso **no** quiere decir que no se pueda saber cuál es el último: **`release_mas_nuevo()`** lo **sondea** — pregunta por un release concreto, que contesta en ~1,4 s si existe y falla en ~0,3 s si no, y barre día por día desde el pin hasta hoy (43 días = 13 s). Fuerza bruta a propósito: Overture publica una vez por mes pero **el día cambia** (15, 17, 18, 19, 20, 21 y 22 en lo que va de 2026), así que no hay fecha que predecir, y raspar su página de release notes ataría esto a un HTML ajeno — el bucket es la misma fuente que después lee el fetcher. El **cron mensual** lo corre y **avisa por Telegram**, pero **NO mueve el pin**: adoptar un release cambia los comercios que salen al CSV y al plano del cliente, así que es decisión de una persona (elegido por el operador el 3-sep-2026). Sin esto no se notaba: estábamos en el de julio con el de agosto publicado hacía dos semanas.

⚠ **Qué se midió al adoptar `2026-08-19.0` (5-sep-2026), porque un release nuevo NO es estrictamente mejor.** Comparados los dos releases sobre las MISMAS parcelas, sin tocar la DB:

| | POIs | dentro de parcela | con etiqueta | con etiqueta **y** dentro |
|---|---|---|---|---|
| Hurlingham `07-22` | 215 | 54 | 115 | **31** |
| Hurlingham `08-19` | 216 | 55 | 108 | **26** |
| Malvinas `07-22` | 523 | 167 | 260 | **83** |
| Malvinas `08-19` | 510 | 159 | 245 | **74** |

O sea: el release nuevo **aporta más UF de comercio** (Malvinas +8, Hurlingham +7 sobre las parcelas) pero **aterriza MENOS etiquetas** (−9 y −5 POIs con etiqueta dentro de una parcela), porque cambian coordenadas y `basic_category` de POIs existentes. Es la razón por la que este pin no se mueve solo: la mejora no es monótona y hay que mirarla. **Al adoptar uno nuevo, correr esta misma comparación antes** — el script vive en el historial de esta sesión y son ~40 líneas: consultar los dos releases con `_consultar_overture`, contar cuántos POIs caen dentro de las parcelas del survey (`STRtree`) y cuántos pasan `_clasificar`. Guarda de precedencia contra otras fuentes pero **no contra sí mismo** (si no, no podría refrescar su conteo con un release nuevo). **Guarda de huella (`exigir_huella`, default on)**: el punto de Overture viene corrido unos metros, así que un POI que cae en un lote **sin ninguna construcción** se reasigna al lote **construido** más cercano (≤ `reasignar_max_m`=40 m) y, si no hay ninguno, queda sin parcela — un lote vacío no puede tener un comercio adentro. Necesita `FootprintFetcher` corrido antes; sin footprints la guarda se saltea con WARNING (*"no hay edificio" ≠ "no se bajaron los edificios"*). Caso que la motivó (Malvinas, ago-2026): un «Burger King» que en su propia ficha dice *BK Terrazas de Mayo Shopping* quedó dentro de una **plaza de 8.022 m² sin un edificio**, a 27 m del lote del shopping, aportándole una UF de comercio que salió al CSV del cliente. **Guarda de número (`exigir_numero`, default on)**: la de huella sólo rescata al POI que cayó en un lote **vacío**; cuando el lote equivocado también tiene edificios, el único testigo es **la dirección que el POI declara en su propia ficha** (ver `candidatos_numero_ajeno`, la implementación única que comparten el fetcher y el reporter). Se mueve solo **un caso y uno solo**: misma calle (`_misma_calle`, estricto sobre `normalizar_calle` + tolerancia para el nombre de pila omitido —`José Darragueira` ⊃ `Darragueira`—, **nunca `nucleo_calle`**, que fusiona vías distintas) y **salto de `salto_min`=300 números** contra el de su parcela, habiendo una parcela **construida** que sí lleve ese número a ≤ `numero_max_m`=60 m. Una cuadra argentina son 100 números: un punto corrido unos metros no puede explicar un salto de 300. Caso testigo (Malvinas, ago-2026): *Questa Pizza* declara **Illia 3770** y estaba parada en **Illia 30** —el lote del McDonald's—, a 7 m del lote 3770 de 131.620 m² que es el shopping. ⚠ **Todo lo demás NO se toca y va al panel como `poi_numero_ajeno`**, porque medirlo dio vuelta la intuición: de 137 POIs con dirección, 65 declaran un número distinto al de su parcela, 14 tienen una parcela cercana con ese número y **sólo 1 llega a moverse**. Los dos grupos que quedan para ojo humano: (1) **esquina** — calle declarada ≠ calle del catastro; parece el señalón más fuerte y es el más traicionero, **3 de 4 tenían una parcela de la calle declarada pegada (≤5 m)**, o sea un lote de dos frentes que el catastro rotula por uno y el comercio publicita por el otro (mismo modo de falla que las etiquetas de calle del BCI); (2) **vecino** — misma calle, número contiguo (Artigas 171 declarando Artigas 161, con la 161 a 4 m): no se puede saber si el punto está corrido o si el número del catastro está mal, y moverlo hace bailar filas del CSV del cliente sin ganancia verificable. Los saltos del grupo `vecino` van de **7 a 57** y el de Questa Pizza es **3.740**: el umbral cae en una banda vacía enorme, no está calibrado contra un caso único. ⚠ Esta guarda corrige **de qué lote cuelga el comercio, no la dirección del lote**: Illia 30 sigue saliendo al CSV con ese número, que en una calle numerada 3770-4651 es casi seguro un rótulo malo del catastro. Y **no cubre al POI sin número parseable**: *Starbucks* declara «Cruce Ruta 8 Y 202 San Miguel» y se queda donde está. **Las dos guardas necesitan `FootprintFetcher`** corrido antes; sin footprints se saltean con WARNING. ⚠ **`_agregar_uf` DESCUENTA, no suma, y cuenta TODAS las fuentes de POI** (`FUENTES_POI` = Overture + OSM), sellando **`uf_fuente='poi'`** (el sello `'overture'` quedó como histórico; seguir usándolo declaraba mal el origen en el CSV, el mismo modo de falla que las parcelas argentinas selladas `'cadastur'`). **Descuento**: donde el catastro dio un conteo **sin destino** (`parcelas.uf_catastro`, mig. 056 — ARBA no publica el uso de la subparcela), los comercios confirmados **no son unidades nuevas**: son parte de ese mismo total mal rotulado como vivienda ⇒ `uf_vivienda = max(uf_catastro − comercios, 0)` y `UF total = max(uf_catastro, comercios)`. Es lo que `UsoClassifier` documenta desde el principio (*"lo que confirma se DESCUENTA del total de ARBA, no se suma encima"*) y esta ruta hacía **al revés**: el shopping Terrazas de Mayo salía con **«1 vivienda + 32 comercios»** y el lote del McDonald's con «1 vivienda + 2 comercios». Medido en Malvinas al aplicarlo: mixtas **77 → 11**, comerciales **2 → 68**, y el edificio real de José León Suárez 1800 conserva sus 82 UF repartidas (77 viv + 5 com) en vez de inflarse a 87. **La resta se calcula siempre desde `uf_catastro`, nunca desde el `uf_vivienda` ya restado** — si no, cada corrida restaría de nuevo; verificado idempotente en 4 pasadas. En Brasil `uf_catastro` queda **NULL** (el BCI sí declara el destino de cada unidad) y ahí el comportamiento no cambia. Además **barre las parcelas que dejaron de tener comercios** (release nuevo o POI desvinculado): vuelven a `uf_comercio=0`, la vivienda **vuelve al crudo de `uf_catastro`** (la otra mitad de la idempotencia) y el uso al que corresponde sin comercio, para que el sello no firme una UF sin nada detrás. Medido en Hurlingham: **299 POIs en el bbox, 100% con dirección**; 137 dentro de la zona → 53 UF de comercio en 28 parcelas y 78 con etiqueta del cliente |
| HotelFetcher | `hotel_fetcher` | **Hoteles del relevamiento (multi-fuente, `fuentes=['cadastur','receita','osm','google']` por default).** **Cadastur** (oficial Brasil: nombre, CNPJ, **habitaciones/UHs**, leitos, tipo, situação; **lee primero la tabla local `cadastur_hospedagem`** que carga [[project_cadastur_local]] (`CadasturLocalFetcher`) y solo cae al portal CKAN si esa ciudad no está cacheada) + **Receita** (universo CNPJ de hospedagem + **situação cadastral**, dedupe por CNPJ con Cadastur, **mucha más cobertura**, sin habitaciones; coordenadas gratis vía `GeocodebrFetcher`/CNEFE, fallback a nominatim/Google para las que falten) + **OSM** (`tourism=hotel…`, gratis y siempre arriba; `rooms`/`stars` cuando están tageados) + **Google Places** (`lodging`, **descubrimiento PAGO** ~USD 0,032/req, hasta 80 teselas adaptativas; aporta ubicación + abierto/cerrado vía `businessStatus`, **no** trae habitaciones/UHs). El botón "🏨 Hoteles" de la web corre con este default (incluye Google) — para evitar el costo, invocar el agente con `fuentes=['cadastur','osm']`. Geocodifica los sin coords (Cadastur/Receita) con **geocodebr primero** (CNEFE/IBGE, gratis, en lote vía `geocode_forward`; tope de desvío `geocodebr_max_desvio_m`=300 m), y solo lo que no ubique cae a **Nominatim→Mapbox→Google** (Mapbox pago barato si hay `MAPBOX_TOKEN`); recorta a la zona, dedupe entre fuentes y **vincula a parcela** (`ST_Contains`). Enriquece **abierto/cerrado** con el `business_status` de Google (de `comercios`): `cerrado_def` = situação Inativo/Cancelado (Cadastur) **o** Receita `BAIXADA`/`NULA` **o** `CLOSED_PERMANENTLY` (Google). Para hoteles **abiertos**, suma sus **habitaciones como `uf_comercio`**, los cerrados no cuentan. ⚠ **El sello depende de si el número es un CONTEO o un PISO** (mig. 061): `uf_fuente='cadastur'` sólo cuando TODOS los hoteles de la parcela traen habitaciones reales (padrón/OSM `rooms`/carga manual); si alguno no las trae, su aporte es el `GREATEST(COALESCE(habitaciones,1),1)` —«hay un hotel acá», sin saber cuántos cuartos— y va **`hotel_min`**. Antes sellaba siempre `cadastur`, que **fuera de Brasil es directamente falso**: Cadastur es el padrón brasilero, en Argentina no existe y el pipeline nunca lo consultó ni podía. Medido: 4 parcelas de Malvinas (y **18 de Várzea Grande**, así que no era sólo un problema argentino) declaraban un origen imposible. El daño no es el rótulo: `cadastur` está en `UF_FUENTES_PROTEGIDAS` porque significa *conteo oficial exacto*, así que el piso quedaba blindado con la autoridad de un registro estatal y ninguna fuente mejor podía corregirlo. Mismo modo de falla que `'overture'` → `'poi'`. La migración **no cambia ningún número**, sólo el sello. ⚠ **Y el UPDATE final ya no pisa `manual`**: el uso sí lo respetaba, la UF **no**, así que una parcela con hotel corregida a mano volvía al conteo automático en la corrida siguiente sin aviso (2 casos en Malvinas, entre ellos la escuela militar de Lemos). ⚠ `bci_parser` tiene la lista de precedencia **copiada a mano**: se le agregó `hotel_min`, pero sigue sin proteger `overture`/`poi` — no se unificó con la constante porque incluye `'bci'` y el parser se auto-bloquearía. **Habitaciones — prioridad:** exacto de Cadastur (UHs) > OSM (`rooms`) > **manual** (asistencia humana, `hotel_habitaciones_manual`, mig. 030 + **059**) > **IA Gemini** (`HotelHabitacionesLLM`) > **estimación por área del BCI** (`area_m2_construida ÷ m2_por_habitacion`, default 35) — la estimación BCI está **DESACTIVADA por default** (`estimar_habitaciones=False`; daba disparates) y tiene tope/guarda de área. El origen queda en `habitaciones_fuente` (`cadastur`/`osm` exacto, `manual`, `llm`, `bci_proxy` estimado); la UI marca **"(IA)"** / **"≈ N (estimado)"**. Dedupe cross-fuente sin CNPJ por **dirección normalizada o nombre + proximidad escalonada** (Google no trae CNPJ): la **puntuación se saca al comparar** (Google devuelve `Hotel "El Mesidor"` y OSM `El Mesidor`: venía pegada al token —`{'"el','mesidor"'}`— y el mismo hotel entraba dos veces; `_norm` NO se toca, que también normaliza headers de CSV de Cadastur y nombres de município); nombre FUERTE (igual/núcleo distintivo idéntico) permite radio amplio (`merge_dist_fuerte_m`=2500 m — las coords de Cadastur/Receita son la dirección fiscal geocodificada, lejos del pin real), nombre débil exige ≤`merge_dist_m`=200 m; compartir UNA palabra ya NO matchea (bug "Amazon"). **CNPJs distintos ya no separa** (re-registro del mismo hotel): fusiona si misma dirección o mismo nombre fuerte ≤200 m. **Dedupe cross-run**: las filas ya en DB de fuentes que no corren (p.ej. Google paga de una corrida anterior) entran como semillas y se fusionan en vez de duplicarse. En el merge, la **coordenada y dirección física del pin Google/OSM pisan la geocodificada** (la dirección fiscal de Receita confundía a la asistencia). El enriquecimiento de `business_status` por comercios cercanos (60 m) ahora exige además **nombre similar**. El `cerrado_def` de la fusión **sigue a la fuente ganadora** (ya no es un OR acumulativo: si quedó cerrado por un falso positivo viejo de Google, Cadastur/Receita más nuevo y confiable lo puede reabrir). El `DELETE` previo al reinsert y el `INSERT` (con `ON CONFLICT` sobre `uq_hoteles_region_cnpj`) respetan el mismo scope de survey que las semillas, para no robarle hoteles a otro survey de la región ni romper la corrida si dos surveys comparten un CNPJ. El `uf_comercio` que aporta un hotel a su parcela se **resetea** cuando el hotel cerró o se reubicó a otra parcela entre corridas (si no, quedaba pegado con el valor viejo, y un hotel reubicado terminaba contado en dos parcelas a la vez). ⚠ **El respaldo manual de habitaciones no servía FUERA de Brasil** (arreglado el 14-ago-2026, mig. 059). `hotel_habitaciones_manual` tenía PK `(region_id, cnpj)` con `cnpj NOT NULL`, y el re-apply aparejaba con `h.cnpj = m.cnpj`. En Argentina **no existe identificador fiscal del hotel** —no hay padrón hotelero descargable y ni Google ni OSM lo publican—, así que los dos lados quedaban NULL y `NULL = NULL` no es TRUE: el apareo no matcheaba nunca y el override ni siquiera se podía guardar. Como `run` **borra y reinserta** las filas de `hoteles` en cada corrida, el número que el operador cargaba a mano se perdía **en silencio** — sin error, sin warning, sin nada en el log; la tarjeta volvía a decir «sin habitaciones» y parecía que no se había guardado. Medido en Malvinas: **7 hoteles, los 7 sin CNPJ, 0 overrides recuperables**. Ahora `cnpj` es nullable con **dos índices únicos parciales** —`(region_id, cnpj)` donde hay CNPJ (**Brasil idéntico a antes**) y `(region_id, nombre_norm)` donde no— y el re-apply son dos pasos: los CON CNPJ en SQL como siempre, los SIN CNPJ en **Python** (`_reaplicar_habitaciones_sin_cnpj`), por **nombre normalizado + ≤200 m**, el mismo criterio que `_esta_descartado`. Se resuelve en Python y no en SQL a propósito: así el nombre pasa por `_norm`, la única implementación, en vez de una traducción de acentos escrita a mano en SQL que se desincronizaría y rompería el match sin avisar. Las tres copias del INSERT que había en `app.py` quedaron unificadas en `_guardar_habitaciones_manual`. ⚠ **`hotel_cerrado_manual` tenía el MISMO bug y se arregló igual** (mig. 060, `_reaplicar_cerrado_sin_cnpj`). Ahí perder el override es **peor que perder un dato**: un hotel que el operador cerró y que la fuente sigue dando ATIVA **revive en cada corrida y vuelve a aportar `uf_comercio` a su parcela**, o sea se mete solo en el entregable. El apareo sin CNPJ lo comparten las dos tablas en **`_parear_overrides_sin_cnpj`** — un solo lugar donde vive el criterio (nombre normalizado + ≤200 m). Al sumar un override nuevo de hotel: **si la clave es el CNPJ, fuera de Brasil no existe**; usar ese helper. Capta **teléfono** (Receita) para la asistencia humana. Cuando Cadastur vuelva, el dato exacto pisa la estimación al re-correr. Escribe `hoteles` (mig. 025-026), idempotente (borra+reinserta por fuente; conserva `fuente='demo'`). Si una fuente falla (Cadastur 502) sigue con las otras; solo falla si **todas** caen. Un **cron de Hermes** (`hermes cron`, job `cadastur-watch`, cada 4 h, script `scripts/cadastur_watch_hermes.py`) chequea el portal CKAN y avisa por Telegram en cada **transición** (caído→disponible y disponible→caído, con el código HTTP: 502 backend caído, 403/451 bloqueo por IP, timeout); deja historial en `/opt/data/cadastur_watch.log`. Ver memoria [[project_hermes_cron]]. |
| ReceitaCNPJFetcher | `receita_cnpj_fetcher` | **Universo de hospedagem de Brasil (CNPJ — dados abertos da Receita Federal).** Carga `receita_estabelecimentos_hospedagem` (mig. 027) con TODOS los establecimientos CNAE **5510-8** (hotéis/apart/motéis) + **5590-6** (albergues/campings/pensões/outros): razão social, nome fantasia, endereço, **situação cadastral** (señal **gratis** de abierto/cerrado) — **no** trae habitaciones (eso sigue siendo Cadastur). Complementa a Cadastur (mucha más cobertura), mergea por CNPJ. Descarga+filtra+carga, idempotente (TRUNCATE+reload por dump mensual). Fuente: **share público de Nextcloud en `arquivos.receitafederal.gov.br`** (Receita migró los dados abertos del viejo `dadosabertos.rfb.gov.br`/SERPRO, que bloquea por **ASN de datacenter** — ni un VPS en Brasil lo atraviesa). El Nextcloud es **global ⇒ SIN proxy**: baja por **WebDAV** con el token del share (`RECEITA_SHARE_TOKEN`, default seteado); `RECEITA_PROXY` quedó **opcional** (override). Guarda+reusa los `.zip` en `RECEITA_DUMP_DIR` (`/opt/scrapitero/receita_dump/<AAAA-MM>/`, reuso por tamaño → **re-filtrar otros rubros sin re-descargar**), con **reintentos** ante cortes. El período se resuelve por **PROPFIND** del listado; el layout/token pueden cambiar (validar con `Municipios.zip`, ~KB). **Ya está wired en HotelFetcher como `fuente='receita'`**; las coordenadas las pone gratis `GeocodebrFetcher`. **Refresco mensual automático:** cron de Hermes `refresco-mensual-fuentes` (`0 4 18 * *`, `--no-agent`, script `scripts/refresco_mensual_hermes.py`) — ver **Refresco mensual de fuentes descargadas** más abajo. Ver memoria [[project_receita_cnpj]]. |
| CadasturLocalFetcher | `cadastur_local` | **Cache local de Cadastur (hoteles con UH/leitos) por município.** Descarga TODOS los trimestres parseables del package CKAN `meios-de-hospedagem` (CSV `...cadasturpj.csv` 2006→Q3 2021 + **`.xlsx` 2022→2026 parseados con stdlib**, zipfile+xml, sin openpyxl; los `.xls` BIFF 2022-24 no se parsean), filtra por `municipios`/`uf`, **consolida por CNPJ** (registro del trimestre más reciente + UH/leitos coalescidos del más reciente que los traiga) y carga `cadastur_hospedagem` (mig. 039, upsert por CNPJ, idempotente). Guarda los crudos en `CADASTUR_DUMP_DIR` (`/opt/scrapitero/cadastur_dump/`, reuso). `HotelFetcher` lee esta tabla **primero** (portal solo si falta la ciudad). El portal es intermitente (502) → así un relevamiento futuro no depende de él. VG: **39 hoteles, 38 con UH**. Ojo: el CSV cadasturpj llama **`Localidade`** al município (no `Município`). Ver memoria [[project_cadastur_local]]. |
| GeocodebrFetcher | `geocodebr_fetcher` | **Geocoding offline y GRATIS de direcciones brasileñas** (paquete R **{geocodebr}** de IPEA sobre el **CNEFE del IBGE**; requiere R+`geocodebr` en el host). Geocoder **batch** (un subproceso `Rscript` carga el CNEFE una vez): geocodifica en lote las filas sin coordenadas de `receita_estabelecimentos_hospedagem` y escribe `lat/lng/geocode_source` de vuelta (idempotente/resumible: solo `lat IS NULL AND geocode_source IS NULL`). Cada match trae **`precisao`** (numero/numero_aproximado/logradouro/cep/localidade/municipio) + **`desvio_metros`**; solo escribe coords con desvío ≤ `max_desvio_m` (default 300 m) y **sella** las gruesas (`geocode_source='g:…'`, lat NULL) para no reprocesarlas (candidatas a fallback pago). ⚠ **`resultado_completo` va en FALSE en el worker R; con TRUE se cae TODO** (12-sep-2026): el paquete arma un SELECT con columnas que la release de datos instalada no tiene y cada consulta muere con `Binder Error: Table "output_db" does not have a column named "empate"`. Como el worker degrada con gracia por diseño, **el geocoding gratuito se caía en silencio y todo terminaba en Nominatim/Mapbox/Google, que se paga** — el mismo agujero que el refresco mensual vino a tapar, entrando por otra puerta. ⚠ **Corrige un diagnóstico anterior**: esto estaba anotado como «geocodebr crashea con estado vacío» y **no es el estado** — probadas las cuatro combinaciones, con `TRUE` crashea con estado y sin él, y con `FALSE` anda en los dos casos. Con `FALSE` vienen igual `precisao`, `tipo_resultado`, `desvio_metros` y `endereco_encontrado`; lo único que falta es `cod_setor`, que no se persiste en ninguna tabla. **Calidad medida** contra el catastro de VG —80 direcciones oficiales con geometría, que son la verdad de referencia—: resuelve **80/80** y con `max_desvio_m`=300 acepta 78 con **mediana 29 m · p90 303 m** (mejor mediana que los 44 m de Mapbox en la misma ciudad, y gratis). ⚠ **El sello `g:` NO es homogéneo**: `g:numero` mide **21 m de mediana (p90 42)**, `g:numero_aproximado` **175 m (p90 472)** y `g:cep` **más de 1 km** — sólo el exacto sirve de ancla, que es justo lo que `baseline_interp` ya asume al respetar `g:numero` y reinterpolar el resto sobre el eje de la calle. Capa **gratuita previa a Google** para Brasil. **Es la PRIMERA opción de TODO geocoding forward** (dirección→coordenada) vía el helper compartido `agents/geocode_forward.py` (`geocodebr_lote()`): lo usan **BaselineGeocoder** (relevamiento anterior) y **HotelFetcher** (hoteles Cadastur/Receita sin coords) antes de Nominatim/Google. geocodebr es **batch** por el arranque del CNEFE (~4 s) → se geocodifica en lote, NO por dirección en un loop. Ver memoria [[project_geocodebr]]. |
| ReceitaEstabFetcher | `receita_estab_fetcher` | **Universo CNPJ amplio clasificado por categoría** (escuelas/hospitales/comercios, no solo hospedagem). Re-escanea los `.zip` del dump de Receita **ya guardados** (sin re-descargar) y carga `receita_estabelecimentos` (mig. 028) con los establecimientos cuyo CNAE mapea a la taxonomía R/C/E del cliente (`agents/receita_categorias.py`: BAR, RESTAURANTE, ESCOLA, HOSPITAL, SHOPPING, SUPERMERCADO, etc.). Trae `natureza_juridica` (público/particular). Filtra por **UF** (`ufs=['MT']`) para no cargar millones nacionales. Idempotente por UF. Se geocodifica con `GeocodebrFetcher` (`tabla='receita_estabelecimentos'`) y se aterriza con `parcela_categoria`. Ver memoria [[project_receita_cnpj]]. |
| ParcelaCategoria | `parcela_categoria` | **Aterriza los establecimientos CNPJ + POIs sobre las parcelas relevadas.** Para una región: ubica los establecimientos geocodificados de `receita_estabelecimentos` **union** los POIs de `establecimientos_poi` (shoppings de OSM/Google) dentro de cada parcela (`ST_Contains`, acotado al bbox de las parcelas) y **sella** `parcelas.categoria_uso` (R/C/E) + `descripcion_uso` (BAR, ESCOLA, HOSPITAL PÚBLICO, SHOPPING…, mig. 029). ⚠ **Sólo empresas que siguen en pie** (20-ago-2026): se descartan las `situacao` **BAIXADA y NULA**, que son cierre definitivo — `INAPTA`/`SUSPENSA` NO lo son y siguen sellando, mismo corte que `HotelFetcher`. El sello nació como **clasificador de uso de suelo**, donde daba igual si el CNAE seguía activo; después `_tipo_edificacion` le dio prioridad sobre todo (es la etiqueta del mapa) y `DXFEntrega` lo copió en `TIPOIMOVEL`: un clasificador ascendido a evidencia sin revisar el supuesto. Medido en VG: **74 de 239 parcelas selladas lo estaban sólo por empresas dadas de baja** (102 sumando inaptas/suspensas), y **BAIXADA es el 49% del dump de MT**. Verificado en la calle en Av. Couto Magalhães 352, que salía `LANCHONETE` por un bar dado de baja **declarado en el 374** —el geocoding lo corrió 12 m al lote vecino— mientras la verdulería que sí está ahí no figura en ninguna fuente. Una parcela con varios lista todas; la categoría es la de mayor peso (E>C>R). Idempotente (resetea los sellos `receita_cnae` de la región antes de re-aplicar). Insumo del **tipo de edificación unificado** de la web. ⚠ **Cómo aterriza depende de la fuente, y esto fue un bug grande.** Los POIs de un fetcher **con guardas** (`OverturePlacesFetcher`, `OsmPoiFetcher`) traen el vínculo **ya resuelto** en `establecimientos_poi.parcela_id` (mig. 057) y **manda ése, no la geometría**. Antes se aterrizaba TODO por `ST_Contains` sobre la coordenada cruda, así que las guardas de huella y de número corregían `comercios.parcela_id` y **`ParcelaCategoria` las deshacía en silencio** volviendo a poner la etiqueta donde el POI caía. Medido en Malvinas (12-ago-2026): **38 parcelas con etiqueta de comercio y `uf_comercio=0`** —el popup decía «🏢 RESTAURANTE» y abajo «Com: 0»—, entre ellas «**Calle Juan» rotulada LANCHONETE por el Burger King** que ya vivía en el lote del shopping: *el fantasma que la guarda de huella daba por corregido seguía saliendo al CSV por esta puerta*. Otras enganchaban por la **tolerancia de 5 m** a la parcela vecina teniendo el comercio bien puesto al lado, y otras etiquetaban lotes cuyo comercio la guarda había dejado **sin parcela** por no tener una sola construcción. Con el fix: **38 → 0**, 87 etiquetas → 66 (las 21 que se fueron eran todas falsas). `vinculo_resuelto=true` con `parcela_id` NULL significa "una guarda lo desvinculó a propósito" y **no aterriza en ningún lado** — sin esa bandera el fallback geométrico lo volvía a poner justo donde la guarda lo sacó. Los POIs sin guardas (Receita, shoppings de `ShoppingFetcher`) siguen por geometría. ⚠ **El sello `manual` de `categoria_uso_fuente` se respeta en el UPDATE, no sólo en el reset** (13-ago-2026). El reset de idempotencia borraba únicamente lo sellado `receita_cnae` —bien— pero el UPDATE final **no filtraba por fuente** y pisaba igual la corrección del operador. Medido en Malvinas: la parcela del **Círculo de Suboficiales** (…3700C), corregida a mano a `INSTITUICAO ESPORTIVA` después de verla en campo, volvió a salir **LANCHONETE** por el buffet del club — el mismísimo POI que había motivado la corrección. El 🏢 del popup no se notaba porque `parcela_tipo_manual` tiene prioridad 0, pero el 🏷️ y el `descripcion_uso` del CSV sí salían mal. Al tocar este agente: **el reset y el UPDATE tienen que filtrar por la MISMA condición de fuente**. |
| EstablecimientosObservados | `establecimientos_observados` | **Qué negocio está HOY en cada lote, sólo para el NOMBRE del inmueble (gratis).** Carga el **CNEFE del censo 2022** (IBGE, zip por município cacheado en `SCRAPITERO_CACHE`, sólo Brasil con `municipio_codigo`) y **Overture Places** (reusa `_consultar_overture`) en `establecimientos_observados` (mig. 067) y los ata a su parcela. **No toca `comercios`, `establecimientos_poi` ni `parcelas`: no mueve ninguna cantidad.** Lo consume `nombre_inmueble.componer_nombre`, que arma `DSC_NOME_DO_IMOVEL` en los dos CSV: primero lo que se ve hoy (hoteles, comercios, censo, Overture, shoppings) y **el complemento de la ficha y el titular del grupo de lotes sólo si no hay nada actual** — el complemento es el negocio de cuando se registró el lote (16-sep-2026: Ponce de Arruda 962 decía «ESTACIONAMENTO AEROPARKING» y hoy es la locadora Loca10; en VAZ049, 10 de 36 nombres comparables ya no estaban, y uno salía con «(FECHADO)»). ⚠ **El censo anota descripciones** («VAGO», «SEM NOME», «LAVA JATO»): una palabra en 10+ negocios del município es rubro y no se guarda lo que es una sola palabra de rubro o una descripción que se repite tal cual; a Overture ese filtro NO se le aplica (se llevaba «Banco do Brasil»). **Vínculo**: el censo va al lote de esa calle con su **número de puerta** (≤60 m; su punto cae seguido en el lote de al lado), si no por el punto; Overture sólo por el punto (declara mal la puerta). Medido contra la caché de Google: censo por número 86 %, Overture adentro del lote 88 %. **Probado y descartado**: mover Overture al lote del censo con nombre parecido (23 %, se llevaba Localiza al lote del Pit Stop Localiza) y soltar el punto del censo cuando el número no coincide (el número mal puesto solía ser el de la FICHA). Paso opcional del runner VG, después de ParcelaCategoria. |
| IncidenciasReporter | `incidencias_reporter` | **Junta en un solo lugar los casos que sólo un humano puede resolver** y los carga en `incidencias` (mig. 046), que alimenta la página **`/incidencias/{survey_id}`**. Antes cada señal moría en un log, un aviso de Telegram o una página de un solo tipo — **la asistencia de hoteles quedó absorbida** como el tipo `hotel_sin_habitaciones`. Tipos: **`geocoding_dudoso`** (dirección del relevamiento anterior mal ubicada — **el más urgente**: con esos puntos se define la zona, así que un error ahí hace que se releven las parcelas equivocadas. Dos señales por geometría: `parcela_ajena` = la coordenada cae dentro de una parcela de otra calle · `lejos_de_su_calle` = está a más de `lejos_calle_m` (150 m) de **toda** parcela de su propia calle. **No** marca caer *entre* parcelas: `catastro_interp` interpola entre anclas y aterrizar en la vía es normal — con el criterio ingenuo salían 163 casos en VG de los cuales 144 eran eso; midiendo distancia a su calle quedan **44** reales. Excluye las fuentes exactas `catastro`/`g:numero`) · **`numero_faltante`** (el catastro no trae el número de puerta y `NumeroEstimator` **se negó a estimarlo** —calle con numeración incoherente o sin anclas—: en VG 26 casos, casi todos en `CLOVIS HUGNEY` 0,42 · `JOAO LIBANIO` 0,41 · `MAL RONDON` 0,55 · `SÃO BERNARDO` 0,56. La tarjeta trae los **vecinos con número** como referencia y el operador carga la altura mirando el frente en Street View; queda en **`parcela_direccion_manual`** (mig. 052, clave `(region_id, cca_code)` para **sobrevivir al re-scrape** — el `parcela_id` cambia entre surveys, la inscrição no) y se escribe en `parcelas.numero` con `direccion_source='manual'`) · **`hotel_sin_habitaciones`** (hotel abierto sin UHs en ninguna fuente) · **`altura_sin_declarar`** (el catastro no declara construcción y el satélite ve un edificio — el más valioso) · **`altura_mas_alta`** (satélite ve más pisos que el proxy del catastro) · **`uf_imposible`** (la UF declarada no cabe en el volumen visible: `(huella × pisos) / uf_vivienda < m2_por_uf_min`, default 25 m²/UF; detecta errores de carga del **baseline Y del BCI** — el umbral vive en el reporter, no en `altura_fetcher`, para no tocar el criterio de una capa ya corrida. ⚠ **El filtro de `numero_faltante` espeja las DOS condiciones del export, confianza y MÉTODO** (17-sep-2026): miraba sólo la confianza, y la parcela con un `georef_osm` de confianza ≥0,4 caía entre los dos criterios — salía S/N del CSV **y** no generaba tarjeta, así que nadie podía cargarle la altura porque nadie sabía que le faltaba (**717 parcelas** en Merlo). `numero_metodos_excluidos` es espejo de `_NUMERO_METODOS_EXCLUIDOS`: si se cambia allá, cambiar acá) · **`uf_sin_declarar`** (el **espejo** del anterior: hay construcción y **CERO** unidades declaradas, o sea la parcela sale del relevamiento aportando 0 UF. **Dos vías de evidencia, según qué publique el catastro:** (1) **área construida** —Brasil/BCI—, donde **no necesita satélite** porque la contradicción está dentro del propio dato y no depende de la imagen (en VG es de 2014 en el 89% de los puntos): **13 casos**, el peor `SAO BENTO 156` con **703 m² construidos sobre 519 m² de terreno** —ratio 1,36, o sea más de una planta— y `uso='vacante'`; (2) **huella de `footprints_revision`** donde el catastro NO publica superficie construida —**ARBA la deja en NULL**, así que fuera de Brasil el caso era invisible aunque estuviera a la vista—: en Malvinas Argentinas **23 casos**, el mayor con 9 edificios dentro del lote. La huella se **recorta a la parcela** (`ST_Intersection`, solape mín. 10 m²) y **no** se atribuye por centroide: un galpón que cubre varios lotes le daba sus 901 m² enteros a una parcela de 206 m² (ratio 4,37, un imposible que hace desconfiar del caso), y además los lotes vecinos que ese mismo galpón cubre quedaban afuera. Filtro `area_construida_min` = 30 m² para descartar galpón/garaje sin unidad propia, aplicado a las dos vías. Cuando hay medición de altura se adjunta a la tarjeta como corroboración, pero no hace falta para detectar) · **`poi_numero_ajeno`** (el comercio está parado en una parcela cuyo número **no es el que él mismo declara**, y a pocos metros hay otra construida que sí lo lleva. La detección la comparte con `OverturePlacesFetcher.candidatos_numero_ajeno` —una sola implementación— y **acá llegan sólo los casos que la guarda automática NO se anima a mover**: `esquina` (lote de dos frentes, lo más probable es que esté bien donde está) y `vecino` (número contiguo, indistinguible de un punto corrido). Prioridad 3 y `descartar` como acción de primera clase: en Malvinas son **11 casos** y la lectura es que la mayoría está correcta. Mientras la incidencia esté pendiente **el dato no se toca** y el POI sigue aportando su UF donde está). **Idempotente preservando el trabajo humano**: upsert por `(survey_id, tipo, clave)` con **clave natural** estable entre corridas. ⚠ **Y estable entre re-scrapes, que no es lo mismo** (mig. 065): la clave de un caso de parcela es **`<tipo>:cca:<inscrição>`**, no `<tipo>:<parcela_id>`. El `parcela_id` es un UUID que **se regenera cuando la parcela se vuelve a bajar del catastro**, así que con la clave vieja cada re-scrape huerfanaba lo que el operador ya había cerrado y el caso volvía a la lista como nuevo — medido en VAZ049, que se creó portando el relevamiento: **118 casos apuntando a parcelas que ya no existían en su survey, 5 de ellos resueltos**. La inscrição la asigna el municipio y sobrevive, igual que en `parcela_direccion_manual` (mig. 052). **Dos ramas caen al `parcela_id`**, que ahí es lo único que identifica: la parcela **sin inscrição** (las que no salen del catastro — `shopping_poi`, baseline) y la **inscrição repetida dentro del survey** (`_ccas_ambiguos`: hay catastros que reparten una inscrição en varios polígonos — José León Suárez 1397 y 1466 comparten CCA a 70 m, y en `zona-salta-centro-t1` hay una en nueve parcelas; sin esa guarda dos casos distintos colapsan en uno). ⚠ **Al medir orfandad de claves hay que separar por tipo**: la primera medición dio 35 resueltas huérfanas y estaba mal, porque contaba las `geocoding_dudoso`, cuya clave es el id de una fila de `baseline_direcciones` y nunca aparece en `parcelas` (sus 29 resueltas están sanas). Para hoteles la clave es `hotel:<cnpj|nombre_norm>` — el `hotel_id` NO sirve, `HotelFetcher` borra+reinserta —, para POIs el `place_id` y para el geocoding el id de la dirección. El `ON CONFLICT` refresca el contenido del caso pero **nunca** pisa `estado`/`resolucion`/`nota`/`autor`, así re-correr 🏨 o 📏 no reabre lo resuelto; las pendientes cuya condición ya no se cumple pasan a **`obsoleta`** (y si reaparecen se reabren). Botón **"🧾 Incidencias"** (`POST /api/surveys/{sid}/incidencias/generar`) + banner en la tarjeta del survey con el desglose por tipo. Ver memoria [[project_incidencias]]. |
| AlturaFetcher | `altura_fetcher` | **Altura satelital del edificio por parcela → capa de REVISIÓN 📏 (no toca `parcelas` ni el relevamiento).** Responde lo que ninguna fuente del pipeline da: **el BCI NO trae cantidad de pisos** (verificado en los PDFs: `PISO CERAMICA` es el material, `PAVIMENTAÇÃO` el de la calle, `NIVEL 1,00` un coeficiente) y el footprint 2D no distingue una casa de un edificio con la misma huella. Fuente: **Google Solar API** `buildingInsights:findClosest` → `planeHeightAtCenterMeters` (que es **elevación msnm, NO altura**) menos el terreno de **Elevation API** (pedido en **lote**, hasta 250 coords/request ⇒ costo despreciable). Pisos = `floor(altura / metros_por_piso)` (3 m default) — **floor, no round**: `techo_msnm` es la cumbrera, así que una casa de 1 planta mide 4-5 m y con `round` toda casa pasaba a "2 pisos" (4 de 5 falsas marcas en la primera prueba). Marca dos tipos de **discrepancia** (siempre en el sentido "hay MÁS de lo declarado"; el inverso suele ser el anexo que devuelve `findClosest` o ruido de SRTM): **`sin_declarar`** = el catastro no declara construcción pero el satélite ve un edificio con huella ≥ `huella_min_m2` (20 m²) — **el caso más valioso**; **`mas_alto`** = ve ≥ `delta_pisos` más que el proxy `ceil(area_constr/(0,6·terreno))`. **GUARDA DE PERTENENCIA (mig. 047, imprescindible):** `findClosest` devuelve el edificio **más cercano al punto**, no el de la parcela — en un lote **vacío** mide *siempre* la construcción del vecino, y como `sin_declarar` se dispara justo cuando no hay construcción declarada, el sesgo se concentra ahí (medido: **56-69%** de los `sin_declarar` eran falsos; caso «DA LIBERDADE 144», BCI vacante y Street View vacío, medía la casa de DA LIBERDADE 350 a 20,3 m). Por eso se persiste el `center` del edificio (`edificio_lat/lng`), `dentro_parcela` (`ST_Contains`), `edificio_dist_m` y `footprints_dentro`, y `sin_declarar` exige **el edificio dentro de la parcela Y ≥1 footprint de Open Buildings dentro** (doble fuente satelital; la 2ª guarda se omite si el survey no corrió footprints, para no anular la capa). `mas_alto` es mucho más robusto (6-9%) y solo se descarta si `dentro_parcela=false`. Regla general: una API que devuelve "lo más cercano" no puede usarse como "lo que hay acá" sin validar pertenencia geométrica. Escribe `parcela_altura` (mig. 045, upsert por parcela), **idempotente y resumible** (`solo_faltantes`: un corte por cuota se reanuda sin re-pagar). Costo: free tier **10.000 buildingInsights/mes**; tope `max_requests` + avisos Telegram. **Throttle obligatorio** (`throttle_s`=0,7): Solar limita por minuto y sin esperar corta a mitad con 429 (reintenta 20/40/60 s; si nada se procesó devuelve `ok=false` para que el error sea visible). Persiste **`imagery_year`** y la UI lo muestra **a propósito**: en VG la imagen es **2014 en el 89%** de los puntos (2025 en 38, 2024 en 1) ⇒ el dato NO es "estado actual". Botón **"📏 Altura (revisión)"** (`POST /api/surveys/{sid}/altura`) + capa toggleable (`GET .../altura`; rojo=sin declarar, ámbar=más alto, gris=coincide). Resultado VG: 346 medidas, **72 discrepancias** (40 sin declarar, 32 más alto). Ver memoria [[project_fuentes_altura_edificios]]. |
| FootprintFetcher | `footprint_fetcher` | **Capa de REVISIÓN visual de footprints de edificios — NO toca `parcelas`/`edificios` ni el relevamiento.** Objetivo: comparar contra lo que dice el catastro (BCI en Brasil, exacto pero puede quedar desactualizado si hubo una construcción no declarada) un footprint independiente derivado de imagen satelital. Prioridad de fuente por bbox: **1) Google Open Buildings** — vía el mirror de **VIDA** en FlatGeobuf (`source.coop/vida/google-microsoft-open-buildings/flageobuf/by_country/country_iso=<ISO3>/<ISO3>.fgb`, republica el dataset de Google partido por país con columna `bf_source` que permite filtrar solo `'google'`), consultado con **DuckDB** (`httpfs`+`spatial`, ya dependencias del proyecto; requiere `s3_region='us-west-2'` + `s3_url_style='path'` — el estilo virtual-host rompe TLS por los puntos del bucket) usando el **índice espacial de FlatGeobuf** (no descarga el país completo, ~5-15 s por bbox). País (ISO-3) autodetectado del centroide del bbox con `geo.detect_country` — genérico para cualquier región del mundo, no hardcodeado a Brasil. **2) OSM (fallback)** si el archivo no existe para ese país o no hay resultados en el bbox — reusa los helpers de `osm_building_fetcher.py` (Overpass). Escribe `footprints_revision` (mig. 044, tabla separada de `edificios` para no contaminar `UnidadesEstimator` en Salta/PBA) idempotente por survey (borra+reinserta) y vincula a parcela por `ST_Contains` **filtrando por `region_id`** (necesario: varias regiones de VG se superponen geográficamente). **Además materializa `parcelas.huella_m2`** (mig. 058, `_calcular_huella_m2`): m² de solape parcela↔footprint, `ST_Union` antes de medir (dos huellas de la misma fuente pueden pisarse) y umbral de **25 m² por huella** para descartar el roce de digitalización del edificio del vecino — mismo criterio que las guardas de `OverturePlacesFetcher`. Es la única excepción al "no toca `parcelas`", y es deliberada: el cálculo espacial cuesta ~700 ms por relevamiento y `_tipo_edificacion` lo pide desde el mapa, el panel, el DXF y el CSV. **Escribe 0, no NULL, en la parcela sin huella** — el NULL queda reservado para "este survey no bajó footprints", que es otra afirmación. **No es paso de `VGPipelineRunner`** — queda standalone a propósito, para revisar antes de decidir si hace falta actuar. Botón **"🏗️ Footprints (revisión)"** (in-process, `POST /api/surveys/{sid}/footprints`) + capa toggleable del mapa (`GET .../footprints` → GeoJSON, solo footprints vinculados a parcela; popup compara área/confidence del footprint vs. `uf_vivienda`/tipo de edificación del catastro). Ver memoria [[project_footprint_fetcher]]. |
| CountryFetcher | `country_fetcher` | **Barrios cerrados / condomínios (loteamentos fechados) desde OSM.** No salen del catastro/CNPJ (son un ÁREA que contiene muchas parcelas, no un POI). Una consulta Overpass por áreas con `residential=gated` o **nombre** de condomínio/loteamento fechado dentro de la zona (`COALESCE(subzona, zone_geojson)`); construye los polígonos de los **anillos cerrados** (una vía abierta "Rua Condomínio X" no forma polígono → se descarta, así mantiene precisión) y **estampa `parcelas.es_country`** (mig. 042) de las parcelas cuyo centroide cae adentro (shapely). Idempotente por survey/región (resetea el flag antes), best-effort (si Overpass cae no rompe, re-ejecutable). ⚠ **El `name_regex` era sólo brasilero y fuera de Brasil no encontraba NADA** (13-ago-2026): en Argentina lo mismo se llama *country*, *barrio cerrado*, *barrio privado* o *complejo cerrado*, no *condomínio*. Medido en Malvinas: **0 áreas con `residential=gated` y 0 nombres brasileros** en todo el polígono — y sin embargo el **Complejo Las Horquetas** estaba ahí, con seguridad 24 h, 3 piletas y dos torres, metido en la tabla `hoteles` porque **Google publica los barrios cerrados con `primaryType=lodging`**. Ése es un modo de falla nuevo y caro: no es un comercio mal tagueado (el caso «Casa Cortina»), es una urbanización entera contada como hotel y con sus parcelas rotuladas comercial. ⚠ Y **ni con el regex arreglado sale solo**: OSM no tiene mapeado el complejo como área, así que sus dos parcelas se marcaron a mano. Fuera de Brasil, `es_country` hay que mirarlo a ojo — el agente evita el próximo caso, no rescata éste. Alimenta la **capa 🏘 Country** del mapa. Botón "🏘 Country" (in-process, `POST /api/surveys/{sid}/country`) + paso del `VGPipelineRunner` tras `parcela_categoria`. |
| OsmPoiFetcher | `osm_poi_fetcher` | **La SEGUNDA fuente de comercios, gratis (OSM).** Completa —no reemplaza— a `OverturePlacesFetcher`: los `tags` son un parámetro para que el próximo rubro vacío se sume acá y no en otro agente. **Desde ago-2026 el default son los ~88 tags de `_TAGS`** (shop/amenity/office/craft → taxonomía del cliente), no sólo las estaciones. Por qué: Overture **no veía 32 negocios que OSM sí** —Supermercado Luna, Autoservicio Nelly, 3 carnicerías, 4 restaurantes, ferreterías, Maderera Burger…— y esas parcelas salían al CSV como `residencial` con `uf_comercio=0`, que es exactamente lo que el operador nota al comparar contra Google Maps. Aplicado en Malvinas: **26 parcelas cambiaron de uso** (22 residencial→comercial), comerciales **68 → 91**. Aporta `uf_comercio` con la MISMA `_agregar_uf` de Overture (que cuenta las dos fuentes). ⚠ **Dedupe contra las otras fuentes ANTES de insertar** (`_descartar_duplicados`), o el mismo negocio cuenta dos veces: **sólo por NOMBRE, nunca por cercanía sola** — medido, hay **21 pares de negocios DISTINTOS a menos de 20 m** («Il Cappo» a 5 m de «Kiosko San Miguel»), que es lo normal en una tira de locales, y deduplicar por proximidad tiraría 21 comercios reales. Radio **escalonado por lo distintivo del nombre**: 600 m con 2+ tokens significativos (el mismo criterio y valor que `shopping_fetcher.merge_dist_fuerte_m` — *Terrazas de Mayo Shopping* aparece a 175 m entre fuentes porque OSM apunta al centro del polígono y Overture a una tienda ancla) y **250 m con un solo token**, porque un nombre de pila no identifica un negocio (*«Elizabeth»*, dos peluquerías **distintas** a 675 m). Los 10 pares reales de Malvinas resuelven bien con esa regla. También **barre los POI de OSM que ya no corresponden** (desaparecieron del mapa, o una corrida vieja los guardó y el dedupe de hoy los descarta): sin eso un duplicado colado queda inflando `uf_comercio` para siempre. ⚠ **El dedupe también matchea por CONTENCIÓN, no sólo por núcleo idéntico** (13-ago-2026). `_nombre_fuerte` exige que los conjuntos de tokens distintivos sean **iguales**, y eso dejaba pasar el mismo negocio escrito con una palabra de más: «Terrazas de Mayo» (OSM) vs «Terrazas de Mayo Shopping» (Overture) a 157 m, y «Clínica Neuropsiquiatrica San Miguel» vs «Clínica Privada Neuropsiquiátrica Día San Miguel» **a 0 m** — dos veces la misma UF en el CSV. Se arregló en dos capas, y **medir cambió el diseño dos veces**: (1) las palabras que no distinguen se agregaron a `_GENERICOS_NOMBRE` (`shopping`, `srl`, `sas`, `sac`, `scs`), con lo que *Terrazas de Mayo Shopping* y *Maderera Burger SRL* caen solas por la vía de igualdad que ya existía — **`sa` NO se agregó: se come el apellido «Sá»**, y `S.A.` con puntos ya caía por el filtro de longitud; (2) `_nombre_contenido` (señal DÉBIL) para el resto. Pedir sólo contención es **peligroso**: medido, un POI de OSM llamado literalmente **«San Miguel»** —el partido vecino— se comía *Carrefour Hipermercado San Miguel*, *Kiosko San Miguel*, *Frávega san miguel 2* y 5 más. Por eso la contención exige además **≤ 25 m** y **match ÚNICO en todo el radio**: si el nombre está contenido en VARIOS negocios distintos no identifica a ninguno — *la ambigüedad es la señal*, y evita necesitar un padrón de topónimos (no serviría: `localidad`/`municipio` vienen **vacíos** en PBA y el partido vecino tampoco sale del nombre de la región). Sin el tope de 25 m «Terrazas de Mayo» se comía a sus propios locales —*LOCAL 47*, *Destel*, el *Patio de comidas*, a 109-153 m—. Resultado sobre los datos reales: **5 fusiones correctas, 0 falsas**, y 0 hoteles afectados. Antecedente que originó el agente: **`amenity=fuel`**, medido en Malvinas el 12-ago-2026 — Overture devolvió **0 en 218 POIs** (ni un `gas_station`, ni un YPF/Shell/Axion/Puma por nombre) en una zona cruzada por las rutas 8 y 202, y **OSM tenía 3 en el bbox, 2 dentro del polígono**, una de ellas la que el operador ve al lado del McDonald's de Illia. Pide **nodos Y ways** (el playón suele ser un `way`; `out center` da el centroide) y recorta al polígono exacto. Escribe `comercios` (`source='osm'`, `place_id='osm:way/123'`) con el **rubro nombrado igual que en Overture** (`gas_station`) para que los filtros por rubro sigan valiendo, y `establecimientos_poi` con **`fuente='osm_poi'`** — NO `'osm'`: `ShoppingFetcher` borra sus POIs por fuente y se los llevaría puestos. Un tag **sin equivalente claro** en la taxonomía (p.ej. `shop=yes`, "acá hay un negocio y no sé de qué") **cuenta la UF pero NO sella** `establecimientos_poi`: mismo criterio que `_clasificar` en Overture, no se le inventa una etiqueta. **Reusa las guardas de `OverturePlacesFetcher._link_to_parcelas`** (importadas, no copiadas). La consulta a Overpass **agrupa los tags por clave con regex**: con un `node`+`way` por tag el set completo son ~180 sentencias y devuelve **504** (medido, dos mirrors seguidos); agrupado son 10 y contesta en segundos. Si Overpass no contesta confiable devuelve **`ok:false`**, nunca 0 POIs: en la corrida real hicieron falta 4 mirrors (406 + 504 + un 200-vacío rechazado + el cuarto con los datos). ⚠ **El último recurso es Tor y estaba muerto** (arreglado el 13-ago-2026): `_try_mirrors` en `osm_building_fetcher` —el helper que usan TODOS los agentes de Overpass— pasaba `proxies=` a `httpx.Client`, argumento que httpx 0.28 renombró a `proxy=`. Como el proxy sólo se usa cuando los mirrors directos fallan, en vez de rescatar la corrida la reventaba con un `TypeError` justo en el momento en que era la única salida, y nadie lo notaba porque el camino feliz nunca lo toca. Después correr `ParcelaCategoria`, que le pone el **piso de UF=1** al lote sin conteo |
| ShoppingFetcher | `shopping_fetcher` | **Shoppings reales (no salen del CNPJ).** Receita NO identifica shopping centers (el CNAE 6822 es "administração de propriedade imobiliária" = todas las inmobiliarias → remapeado a IMOBILIÁRIA). Los trae de **OSM `shop=mall`** (gratis) + **Google Places `shopping_mall`** (pago) + **`shoppings_ar`** (directorio curado [shoppings.com.ar](https://shoppings.com.ar/provincia-de-buenos-aires.html), **gratis, solo Argentina**, fuera del default para no pegarle al sitio en corridas brasileras). El directorio aporta el **nombre comercial real**, que OSM/Google suelen tener incompleto o mal tageado, y **no cuesta nada**: la ubicación sale de geocodificar con **georef-ar**, y lo que no tiene dirección postal —muchos están sobre accesos de ruta ("Panamericana Km 50")— se busca **por nombre en OSM validando con el reverse de georef que el punto caiga en el partido declarado**; si no cae, se descarta en vez de inventarle una coordenada. Su `robots.txt` permite el crawleo (`Disallow:` vacío) y se baja **una página por corrida**. Gotchas del parseo (Weebly): hay que preservar los `<br>` como saltos o todo queda en un renglón; la primera línea del bloque **no** es la dirección sino una variante del nombre comercial; y el ámbito se busca **excluyendo la línea de dirección**, porque muchas calles se llaman igual que un partido (*Norcenter, «Esteban Echeverria 3750»* en Vicente López daba el partido Esteban Echeverría, a 60 km). La validación compara contra el **partido**, no la localidad (Unicenter está en «Martínez», partido San Isidro). Medido: **16 de 23 ubicados**, el resto son accesos de ruta sin dirección postal. **No trae la cantidad de locales** — ese dato sigue sin resolverse en ninguna fuente. Recorta a la zona, dedupe por **nombre + proximidad ESCALONADA** como el de hoteles: nombre **fuerte** (idéntico o mismos tokens significativos) permite `merge_dist_fuerte_m`=600 m, porque un shopping ocupa una manzana y cada fuente lo apunta donde quiere (OSM el centro del polígono, Overture el POI de una tienda ancla) — *Terrazas de Mayo Shopping* entró dos veces con el nombre **idéntico** y a **175 m**, 25 m por encima del corte viejo; nombre apenas parecido exige `merge_dist_m`=150 m (así *Plaza Oeste* no se come a *Plaza Norte*); sin nombre en alguna fuente —típico de un nodo OSM sin tag `name`— cae a sola distancia con el radio corto. La **puntuación se saca al comparar** (`Shopping "Norcenter"` ≡ `Norcenter`): venía pegada al token y ni el núcleo ni difflib matcheaban. Carga `establecimientos_poi` (mig. 031) con categoria='E'/descripcion='SHOPPING'. **Dedupe cross-run**: las filas ya en DB de fuentes que no corren hoy (p.ej. Google de una corrida anterior) entran como semillas y se fusionan en vez de duplicarse — antes correr OSM y Google por separado (el patrón recomendado para el paso gratis del pipeline VG) duplicaba el mismo shopping. `ParcelaCategoria` los aterriza junto a los CNPJ, con **tolerancia de borde** (`ST_DWithin` 5 m como fallback de `ST_Contains`) para no perder un shopping cuyo punto cae unos metros afuera del polígono. Idempotente por región. **Paso del pipeline VG** (solo OSM gratis; para Google correrlo aparte con `fuentes=['google']`). **Ningún fuente gratuita da la cantidad de locales de un shopping real** (Receita no distingue, OSM/Google tampoco) — `ParcelaCategoria` le pone un **piso de UF=1** (`uf_fuente='shopping_min'`) a la parcela sellada SHOPPING para que no quede en 0, pero NO es el conteo real (un mall de 40 locales sigue mostrando 1). Sin solución gratuita conocida; requeriría una fuente paga o carga manual (candidato a un flujo de asistencia humana como el de habitaciones de hotel). |
| HotelHabitacionesLLM | `hotel_habitaciones_llm` | **Completa con IA las habitaciones faltantes de hoteles.** Para cada hotel **abierto sin habitaciones** (Cadastur caído / sin dato), le pregunta a **Gemini con grounding de Google Search** ("¿cuántas habitaciones tiene el hotel X de Várzea Grande?") y registra el número en `hoteles.habitaciones` con `habitaciones_fuente='llm'` **solo si lo encuentra** (si no, lo deja NULL; los desconocidos van a asistencia humana). Rellena solo huecos (Cadastur/OSM/manual mandan). **Pago** (1 llamada con búsqueda por hotel) → tope `max_hoteles` (default 40) + throttle. Lee `GEMINI_API_KEY`/`GOOGLE_API_KEY` (Hermes la tiene). Es **paso del pipeline VG** (tras hoteles) y **botón "🛏️ Habitaciones IA"** de la web. En el mapa el número sale marcado **"(IA)"**. |
| NumeroEstimator | `numero_estimator` | **Estima el NÚMERO DE PUERTA de las parcelas que el catastro dejó sin altura.** El BCI de VG trae la dirección (código de logradouro, calle, CEP, bairro) pero en el **12,8%** de las parcelas el campo NÚMERO viene literal **`0`** (típico de `TIPO IMÓVEL: Territorial`, lote não construído) o **en blanco** — verificado contra los PDFs, **no es un fallo del parser**. Sin altura esas parcelas no aparean por dirección contra el relevamiento anterior y salen con `NUMERO` vacío en el CSV de operadora. Método (el inverso de `baseline_interp`: ahí es número→posición, acá **posición→número**): **eje de la calle** de OSM (`_osm_geometrias` + `_stitch`, una consulta Overpass cacheada en `calle_geometria`; respaldo **eje sintético por PCA** si OSM no tiene la vía) → proyecta las parcelas **con** número como **anclas** → interpola. Tres guardas que salieron de medir: (1) **`_sin_absurdos`** descarta anclas disparatadas por MAD (VG tiene una parcela cargada con el número **51000** entre vecinas de 2 cifras; como ancla mandaba a una vecina real de 58 a estimar 2271); (2) modelo **local** (`_estimar`): ancla **más cercana** + pendiente Theil-Sen de su entorno, contrastado con la interpolación entre las anclas que rodean — si discrepan manda el local, porque su error queda acotado por la distancia al ancla (las avenidas reinician la numeración al cambiar de bairro); (3) **coherencia por calle** = fracción de anclas que respeta el orden espacial: **por debajo de 0,6 NO se estima** y la calle se reporta en `calles_descartadas`. **Paridad por vereda** (signo del producto cruzado contra el eje) y sin colisiones con números ya usados. Validado por **leave-one-out** sobre las 469 parcelas CON número de VG: en calles coherentes **mediana 7 · p90 71 · ≤20 en el 80%**, y sobre targets cuyo número real es a su vez coherente con sus vecinos **mediana 6 · p90 21 · ≤20 en el 90%**. Los peores casos del LOO son **todos** parcelas cuyo número declarado contradice a sus linderos → el error es del catastro, no del método. Escribe **sólo** `parcelas.numero_estimado` / `numero_estimado_metodo` (`eje_osm`/`eje_pca`, sufijo `_extrap`) / `numero_estimado_confianza` (mig. 050): **`parcelas.numero` nunca se toca**. Idempotente por survey/región. Las calles donde **se niega a estimar** quedan en `calles_descartadas` y sus parcelas van al panel de incidencias como **`numero_faltante`**, para carga manual; las correcciones humanas (`parcela_direccion_manual`, mig. 052) se **re-aplican** al arrancar —así un re-scrape del BCI no las pisa— y, como quedan en `parcelas.numero`, entran solas como **anclas**: cada número que carga el operador mejora la estimación de sus vecinas. Botón **"🔢 Nº estimado"** (`POST /api/surveys/{sid}/numeros`); el popup del mapa lo muestra **"≈ N est."** en ámbar con tooltip del método, y el CSV en las columnas **Número estimado / método / confianza**. **Toda dirección sale con número** (regla del cliente, 2026-07-28): cuando el municipio no lo declaró, la dirección de los DOS CSV usa el estimado si su confianza llega a `_NUMERO_CONF_MIN` (0,4 — el corte deja afuera justo las extrapolaciones más allá del último ancla, que es donde el estimador mide peor); por debajo, la parcela va al panel como `numero_faltante`. `parcelas.numero` **sigue sin tocarse**: la elección de cuál sale es del export, y el crudo queda visible en `DSC_LOGRADOURO_NO` + las columnas de método y confianza, así se audita cuál se usó. En VG: 493 con número del municipio · **39 con estimado** · 33 a incidencias (suman las 565). |
| UsoClassifier | `uso_classifier` | Clasificar `uso_principal` (residencial/comercial/mixto) por parcela |
| EstablecimientoAgrupador | `establecimiento_agrupador` | **Después de uso/UF.** Agrupa parcelas que son UN solo establecimiento (fábrica/colegio/iglesia/galpón). La UF de la entidad = la del **miembro más desarrollado** (mín. 1), no la suma: una fábrica sobre 6 lotes de 1 UF → 1; pero una parcela con `uf_comercio=5` NO se colapsa (la entidad hereda esas 5). Regla: mismo `propietario_documento` real (CNPJ priorizado, sin sentinelas) + parcelas **contiguas** (componente conexa, `ST_DWithin`) + **uso no enteramente residencial**. CPF: solo agrupa sus parcelas con actividad (comercial/industrial/mixto/equipamiento), nunca sus viviendas; CNPJ: agrupa todo el bloque contiguo (incl. vivienda/baldío del predio). Escribe `establecimientos` + estampa `parcelas.establecimiento_id`. Idempotente por survey |

### Estimaciones adicionales (opcional — fuera del relevamiento principal)
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| DasymetricPopulation | `dasymetric_population` | **Habitantes por manzana** (desagregación dasimétrica). Estimación **secundaria** (menos exacta), se guarda y muestra aparte con su fecha. Reparte `setores_censitarios.pop_total` entre parcelas por peso de ocupación (uf_vivienda → volumen → área) y agrega por manzana catastral. Genérico para cualquier país con censo + parcelas. Necesita: censo que cubra la zona + fuente con parser de manzana (`manzana_catastral.py`). Correr **después** de uso/UF para mejor reparto. NO toca `parcelas`; escribe en `manzanas_habitantes`. |

### Creación de zonas
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| GeoJSONZoneFetcher | `geojson_zone_fetcher` | Crear región+survey desde archivo GeoJSON de polígonos. **País autodetectado** del centroide (cualquier país); `country_code` es override opcional |
| ZonaFetcher | `zona_fetcher` | Crear zona desde coordenada central + radio en metros. **País autodetectado** del centro |

**Genericidad / multi-país:** el sistema debe poder relevar **cualquier región del mundo**.
- El **país se autodetecta** (reverse-geocoding) al crear la zona, tanto en la web como en
  los agentes de creación — no se hardcodea ni se pide a mano (la web igual deja forzarlo).
- En **Brasil además se autodetecta y guarda el `municipio_codigo` IBGE** del centroide al
  crear la zona (`GeoJSONZoneFetcher`/`ZonaFetcher` → `geo.detect_municipio_br`). Es clave:
  IBGECensusFetcher/IBGELogradourosFetcher lo necesitan, y si la región lo tiene en NULL el
  orquestador puede adivinar un código inválido (rompe esos pasos). **Si está en NULL, completarlo con `MunicipioCodigoFetcher`** (`municipio_codigo_fetcher`) — ver su fila arriba; sin RPC, `resolver_codigo(conn, region_id)`.
- Las utilidades geográficas comunes están en `src/scrapitero/agents/geo.py`:
  `area_m2`/`area_km2` (proyectan al **huso UTM correcto según la posición**, válido en
  todo el planeta — no usar husos fijos como 21S/20S), `utm_epsg`, `detect_country` (ISO-3),
  `country_iso2` y `detect_municipio_br` (código IBGE de un punto en Brasil). Cualquier
  cálculo de área nuevo debe usar `geo`, no un EPSG fijo.
- Las **fuentes** sí son por-zona (abaco=VG, IDEMSA/IDESA=Salta, ARBA=PBA): se agregan con
  el patrón **registry por fuente/región** (como `manzana_catastral.py`), y el orquestador
  elige la fuente según país/región.

### Reportes y exportación
| Agente | RPC | Cuándo usarlo |
|--------|-----|---------------|
| RelevamientoReporter | `relevamiento_reporter` | Reporte completo: dirección, UF, nomenclatura por parcela |
| RelevamientoCSV | `relevamiento_csv` | Exportar a CSV compatible Google Sheets |
| DXFExport | `dxf_export` | **Exporta el relevamiento a DXF (AutoCAD) con las UF de vivienda.** **DXF y no DWG a propósito:** el `.dwg` es formato cerrado de Autodesk y ninguna librería libre lo escribe; el DXF es el formato de intercambio del propio AutoCAD, que lo abre nativo y lo guarda como `.dwg` con "Guardar como" (si alguna vez piden el `.dwg` literal, el paso que falta es ODA File Converter sobre este mismo archivo). **Usa `ezdxf`, NO el driver DXF de GDAL** aunque GDAL ya esté instalado: el driver de OGR **no escribe atributos** (falla con `FieldError` al agregar un campo) ni textos — daría polígonos mudos, sin la UF, que es justo el dato a entregar. Capas separadas para prender/apagar: `PARCELAS` (polilínea cerrada del lote) · `UF_VIVIENDA` · `UF_COMERCIO` · `DIRECCION` (**sólo el número**: el nombre de calle se repite en toda la cuadra y no entra en un lote de 10 m de frente — la dirección completa viaja en los atributos) · `TIPO_EDIFICACION` (taxonomía del cliente, reusa `_tipo_edificacion` de la web) · `DATOS` (bloque `PARCELA_INFO` con **atributos invisibles** — 16 campos consultables desde la ventana de propiedades de AutoCAD sin ensuciar el dibujo) · `_METADATOS` (EPSG + survey + fecha + totales, para que el archivo se pueda auditar). **Coordenadas:** la DB está en 4326 (grados) y un CAD trabaja en metros ⇒ proyecta a UTM sobre **WGS 84** con `geo.utm_epsg` (huso autodetectado, válido en todo el planeta). Es el **«UTM84-21S»** que pide el cliente: para Várzea Grande **EPSG:32721**, ⚠ **Argentina NO va en UTM** (pedido del cliente, 15-sep-2026): sus DXF salen en **«PGA98.Argentina-5»** —el código de AutoCAD Map/Civil 3D para POSGAR 98 / Argentina faja 5, **EPSG:22175**; ojo, **no 22185**, que es POSGAR 94—. La tabla país→CRS vive en `geo.epsg_dxf` (`_CRS_DXF_POR_PAIS`) y la usan **los dos** DXF; la faja va **fija**, no por longitud, porque es la base de sus planos (lejos del meridiano −60, p.ej. Salta, habría que preguntar). Sin entrada en la tabla sigue el huso UTM WGS 84 autodetectado. ⚠ Antes, en Brasil, se re-rotulaba a **SIRGAS 2000** (319xx) suponiendo que era la etiqueta que espera un proyectista brasilero; la suposición era nuestra y el cliente pidió UTM84 explícitamente. El cambio es **sólo de etiqueta**: medido sobre las esquinas de VG, Malvinas y Hurlingham, la diferencia entre EPSG:31981 y EPSG:32721 es de **0,0 cm** (pyproj no aplica desplazamiento de datum), así que ningún plano ya entregado se mueve. El huso **se sigue autodetectando y no se clava en 21S** — clavarlo rompe cualquier zona fuera de esa franja; `epsg` en el input fuerza otro. El nombre corto (`UTM84-21S`) lo arma **`geo.nombre_crs`, una sola implementación** que comparten los dos DXF: un DXF no tiene dónde declarar el CRS, así que la nota de auditoría de `_METADATOS` es el único lugar donde el dato viaja y no puede decir cosas distintas en cada archivo. El número **estimado** de `NumeroEstimator` sale **entre paréntesis**, no con `≈`: las fuentes SHX de AutoCAD no traen ese glifo. Altura de texto **escalada al ancho real del lote** (piso 0,35) y paso entre renglones sobre la altura real de cada uno — con altura fija los rótulos de los lotes angostos de VG se montaban entre sí. **El TOTAL sigue el criterio de la web/CSV, no la suma cruda**: las parcelas agrupadas en un `establecimiento` (fábrica/colegio sobre N lotes) NO se suman una por una — la entidad cuenta una vez, por la UF de su miembro más desarrollado (`SUM` de `establecimientos`). Sin esa guarda el DXF decía 885/1223 contra los 875/999 del KPI de la web, o sea el entregable contradecía a la app. El **rótulo de cada parcela sí muestra su propia UF** (es el dato de esa parcela) y el bloque trae el atributo `ESTABLECIMIENTO` para que se entienda por qué sumar los rótulos no cierra. Con `max_parcelas` (muestras) el ajuste **no** se aplica: el recorte no tiene por qué contener a todos los miembros. Sólo lectura: no toca la DB. Es **el DXF de los países cuyo cliente NO tiene estándar de planos propio** (hoy Argentina): `GET /api/surveys/{sid}/export/dxf` despacha a este agente sólo si el perfil del país no define `plano`, y si lo define sale `DXFEntrega` en su lugar — **un solo botón, el formato lo decide el perfil** (antes convivían dos y había que saber cuál pedir). Botón **"⬇ DXF (AutoCAD)"** en el detalle del survey, **visible también en la vista cliente** junto a "⬇ CSV Operadora"; genera on-the-fly en un temporal que se borra al terminar de servirse. **Qué contiene lo elige quien descarga** (`capas` + `solo_con_uf`, sep-2026): el botón DXF abre **un solo diálogo** (`descargarDxf`, reemplaza al `prompt` de célula). Si el país tiene `plano` —**hoy Brasil y Argentina**, así que en la práctica siempre— primero ofrece el formato: el **entregable del cliente** (`DXFEntrega`, contenido fijo, con el campo de célula donde `pide_celula`) o el dibujo **por capas**. El por capas manda `capas` al endpoint y **eso solo ya lo manda a este agente aunque haya plano** (y saltea el `dxf_fijado`, que reemplaza al entregable). Ahí se eligen las 6 capas (`CAPAS_ELEGIBLES`: `PARCELAS`, `UF_VIVIENDA`, `UF_COMERCIO`, `DIRECCION`, `TIPO_EDIFICACION`, `DATOS`) y el tilde «sólo parcelas con UF»; `_METADATOS` sale siempre. Motivo: en una zona grande el archivo completo no se puede usar — Merlo, 93.073 parcelas, **537 MB**, casi todo texto y atributos; sólo los contornos son **31 MB** (5,4 MB en zip). La lista vive en dos lugares, `CAPAS_ELEGIBLES` y `DXF_CAPAS` de `index.html`: si se suma una capa, sumarla en los dos. ⚠ **La vista inicial se encuadra sobre el dibujo** (`msp.dxf.extmin/extmax` + `set_modelspace_vport`, igual que `DXFEntrega`): sin eso el CAD abría mirando el (0,0), a 6.000 km de las parcelas, y el archivo parecía vacío. Sigue disponible para cualquier país desde la CLI (`python -m scrapitero.rpc.dxf_export`), que es la herramienta interna de mirar un relevamiento. VG: 567 parcelas, 875 UF vivienda / 999 UF comercio, EPSG:32721 (UTM84-21S). |
| DXFEntrega | `dxf_entrega` | **DXF con el estándar de planos del cliente (BL).** **Es el DXF que sale en Brasil**: desde el 20-ago-2026 `GET /api/surveys/{sid}/export/dxf` despacha acá cuando el perfil del país define `plano` (`_EXPORT_PERFILES_CLIENTE`, hoy sólo `BRA`), y a `DXFExport` cuando no. Aquél dibuja para nosotros (polígono de parcela + textos legibles al lado), éste dibuja **para ellos**, replicando `plano ejemplo de entrega.dwg` (recibido 18-ago-2026, carpeta Drive `BL_Compartido`). **Cómo plasma la info, que es lo opuesto a lo nuestro:** un **INSERT de bloque por inmueble** (`SDU` unifamiliar / `MDU` edificio), no un polígono con textos; **una sola etiqueta visible** por inmueble (`N_C1_3_TP_QT`: `350R` = nº 350 residencial 1 HP · `25R-2` = 2 HPs · `S/NC` sin número comercial · `VAZ` lote vacío) y los otros 14 atributos **invisibles**, consultables desde propiedades de AutoCAD; el tipo **además** en la capa (`SDU_RES`/`SDU_COM`/`SDU_ESP`/`SDU_VAZ`, `MDU_*`). **El mapa base es del cliente**: `QUADRA` y `MEIOFIO` salen del MUB municipal en `mapa_base_cliente` (mig. 062), no de nuestro catastro — con nuestros polígonos las manzanas no calzan contra el resto de sus planos. Recorte con `ST_Intersection` y no sólo `&&`: el operador de bbox traía enteras avenidas de 2,7 km que apenas rozaban la esquina. **Escala:** modelspace 1:1, **1 unidad = 1 metro**, UTM absoluto, sin paperspace ni cajetín (los dos `Layout` del ejemplo están vacíos). Alturas en metros del propio ejemplo: 1,5 etiqueta · 2,0 datos · 1,0 secundarios · 25–30 títulos. **R2000**, la versión de ellos. **Los bloques se importan de una plantilla** (`assets/plantilla_entrega_bl.dxf`, 53 KB, generada por `scripts/generar_plantilla_entrega.py`) y no se definen en código: sus símbolos traen geometría dibujada (la ficha del MDU es marco con ARC+LINE+LWPOLYLINE+3 TEXT) que redibujada a mano no daría lo mismo. **El estándar se extrajo del DWG con `dwgread -O JSON`, NO del DXF convertido**: `dwg2dxf` de LibreDWG es fiel con geometría (19.831 de 19.831 polilíneas del mapa base) pero **pierde INSERTs** (24 SDU donde el DWG tiene 391) y **descarta el bit de invisibilidad** — un estándar leído del DXF habría salido con los 15 atributos dibujados encima del plano. **Un bloque por EDIFICACIÓN, no por lote** (20-ago-2026): la parcela con vivienda y comercio sale como **dos** bloques, uno `SDU_COM` y otro `SDU_RES`, con el comercio en la mitad del lote más cercana al eje de la calle (`_puntos_para_dos` parte el polígono por su eje corto y toma un punto representativo de cada mitad, nunca el centroide). Es la convención del propio cliente, leída del DWG con `dwgread -O JSON`: **46 de sus 186 números aparecen repetidos**, con tipos distintos en el mismo número (`78` → `C,R,R,R` · `114` → `R,C,R-2`). Antes, con un bloque por lote, VG entregaba **78 comercios rotulados como residenciales y 30 viviendas como comerciales**. **El desglose sale de `uf_vivienda`/`uf_comercio` de la parcela y NO de `parcela_unidades`** — guarda contra perder HPs: el Hotel Portal da Amazônia tiene 72 UF de Cadastur y 2 unidades en el BCI, repartir por unidades le borraría 70 habitaciones. **Sólo se parte a nivel SDU**: la ficha `MDU` describe un edificio (lleva `HP_TOTAL`/`QTD_ANDARES`, no `TP`) y su tipo sigue viajando en la capa. VG: 534 → **602 SDU** + 33 MDU, con los 2.108 HP intactos. **Corte SDU/MDU sobre UF TOTAL (viv+com), no vivienda**: con vivienda sola el Shopping Várzea Grande (385 UF de comercio) y un hotel de 72 unidades salían como SDU con etiquetas tipo `(388)C-72`. Default `mdu_min_uf=6` → VG da 534 SDU + 33 MDU. **La hoja se dimensiona por los puntos de rotulado, no por los polígonos**: una parcela de `AV. GOV. JOAO PONCE DE ARRUDA` sin número tiene **4.606.312 m²** (190× la siguiente) y estiraba el dibujo a 3.845×5.244 m para un relevamiento de 1.708×1.619, con un triángulo cruzando el plano y `LIMITE` de 5,31 km². Se avisa por `geometrias_rotas` pero **no se descarta**: el dato de la parcela es real, lo roto es el polígono. `LIMITE` = envolvente **cóncava** (`ratio=0.12`, +30 m) — la convexa encerraba kilómetros no relevados. **Los rótulos de calle salen de las parcelas, no de `logradouros`**: esa tabla tiene geometría pero 49 de 3.522 filas con nombre y **ninguna** con CEP; el eje se deduce por componente principal de las parcelas de cada calle. Y **no se filtra por `region_id`** (el survey es `zona-varzea-grande-actualizacion` y los logradouros `vg-mt-br`: filtrar daba 0 calles — el mismo modo de falla que hace que los overrides no se hereden). **`TIPOIMOVEL` sale VACÍO** (20-ago-2026), como en el plano del cliente: leído del DWG original viene presente pero vacío en **0/388** SDU, igual que `NOME`/`CLASSE_SOCIAL`/`CODGED`. Llenarlo con `_tipo_edificacion` contradecía la etiqueta visible en **92 de los 534 bloques** de VG. **`NumeroEstimator` no es la última opción para el número**: si el lote sale sin numerar (`0`) y un **lindero comparte el nombre del establecimiento** (`_numeros_de_lindero`: se tocan a ≤5 m, los dos con `complemento`, nombre significativo de ≥10 caracteres sacando la jerga catastral tipo `AREA REMANESCENTE`, y si dos linderos discrepan no se elige ninguno), se usa **el número real del lindero**, sin paréntesis — el hotel de 72 habitaciones salía rotulado `(388)` teniendo el 400 al lado. **Lo que NO se llena, a propósito:** `CODLOG` (viene de un CSV del cliente vía `codlog_csv`; sin él, vacío — en su ejemplo está **383/388** lleno, o sea que lo exigen) · `ID` de célula (parámetro `celula_id`, p.ej. `VAZ049`) · `CODGED`/`NOME`/`CLASSE_SOCIAL`/`TIPOIMOVEL` vacíos, **como en su propio ejemplo** (0/24 los cuatro) · `QTD_ANDARES` del MDU: manda `pisos_estimados_max` y, como está **vacío en las 567 parcelas de VG**, cae a **`parcela_altura.pisos_satelital`** (AlturaFetcher) — cubre 26 de las 33 fichas; sin ninguno de los dos sale vacío, no se inventa altura · `POSTE`/`DROP`/`FLY_TAP`/`HCSDU`/`HCMDU` son diseño de red, no los relevamos y no se inventan (capas y bloques quedan definidos, vacíos). Botón **"⬇ DXF Entrega (cliente)"** — el único botón DXF del survey, etiquetado con la `etiqueta` del perfil (`GET /api/surveys/{sid}/export/dxf?celula_id=&codlog_csv=`, los dos parámetros se ignoran si el país no tiene `plano`); pide el ID de célula porque lo asigna el cliente por zona. Sólo lectura. VG: 534 SDU + 33 MDU, 2.108 HPs, 31 logradouros, 112 manzanas + 136 cordones, EPSG:32721 (**UTM84-21S**, el CRS que pidió el cliente; ver `DXFExport` arriba). |
| ProcedenciaPDF | `procedencia_pdf` | **La ficha de procedencia que acompaña a la entrega: de dónde sale cada dato.** El relevamiento guarda el origen campo por campo (`fuente_parcela`, `direccion_source`, `uf_fuente`, `uso_fuente`, `categoria_uso_fuente`) **y nada de eso llegaba al cliente**: el CSV Operadora lleva las columnas de su contrato y el DXF los atributos de su estándar de planos. Cuatro secciones: (1) **el relevamiento en números**, con la **MISMA consulta que el tablero** —no una equivalente: escrita a ojo daba 579/1.111 contra 578/921 de la web, y una ficha que contradice la pantalla hace dudar de las dos—; (2) **de dónde sale cada dato**, campo → origen → lotes → %; (3) **las fuentes y su fecha**, que es la mitad que más preguntan y no está en ninguna columna (vive en el trimestre del padrón, el mes del dump, el pin del release, el `imagery_year`); (4) **lo que conviene saber**, derivado de los datos y no de una plantilla — los pisos que no son conteos (`shopping_min`, `hotel_min`), las alturas estimadas, que la imagen satelital es de 2014, los casos abiertos. ⚠ **Los sellos se traducen** (`_ETIQUETAS`): `bci` no le dice nada a nadie y **`manual` leído por el cliente puede sonar a «inventado»** cuando significa lo contrario —que una persona fue a mirarlo—; un sello mal rotulado hace más daño que la falta de trazabilidad. Lo que no está en el diccionario sale tal cual, que es preferible a inventarle un nombre. **No se versiona ni se guarda**: se genera al pedirlo y lo dice en su encabezado, para que nadie archive una ficha que dejó de coincidir con los números que tiene al lado. En **español** (decisión del operador), aunque el cliente del relevamiento sea brasilero. Botón **"⬇ Procedencia (PDF)"** (`GET /api/surveys/{sid}/export/procedencia-pdf`), visible también en la vista cliente; on-the-fly en un temporal que se borra al servirse, igual que el DXF. Sólo lectura. |
| ComparativaReporter | `comparativa_reporter` | Comparar un survey contra un relevamiento ANTERIOR: otro survey de la región (match por `cca_code` + dirección) o un baseline importado (CSV externo del cliente, match por dirección normalizada exacta + fuzzy). Clasifica cada dirección en nueva/cambio/igual/desaparecida + ΔUF + Δhabitantes estimado. On-the-fly, no persiste |
| CatastroGeocoder — reverse | (módulo, no RPC) | **coordenada → dirección oficial** (`reverse` / `reverse_lote` en `catastro_geocoder.py`). Es el sentido **más confiable**: no hay texto que interpretar, es `ST_Contains` puro — si el punto cae dentro del lote, la dirección de ese lote es la del punto, y la puso el municipio. En lote resuelve todos los puntos en **una sola query** (índice GiST). Respeta `FUENTES_AUTORITATIVAS` (no usa direcciones que salieron de geocodificar). **Enchufado en dos lugares:** (1) **`HotelFetcher`** — tras vincular el hotel a su parcela, su dirección catastral **pisa** la que traía la fuente, porque Cadastur/Receita dan la dirección **fiscal**, que puede estar a cientos de metros (caso Amazon Aeroporto: fiscal «Ponce de Arruda 50» vs física «Filinto Müller 62», 909 m — verificado: el reverse del pin devuelve `AVENIDA - FILINTO MULLER 62`, cca 102829); (2) **`AddressResolver`** como **paso 0** (`usar_catastro`, antes de IBGE y de Google) — antes le preguntaba a Google, pagando, la dirección de un punto cuya dirección el municipio ya publicó; `direccion_source='catastro'` con confianza 0,99. |
| CatastroGeocoder | (módulo, no RPC) | **El geocoder MÁS preciso: el catastro.** Invierte el problema — en vez de `dirección → API → coordenada → ¿en qué parcela cayó?` (que acumula error: la API devuelve el centro de la calle y el punto cae en una parcela cualquiera), matchea la dirección contra la **dirección oficial de la parcela** y usa el centroide de ESA parcela: `dirección → parcela`. Medido en VG: el error de "cae en una parcela de otra calle" pasó de **19,3% → 4,9%** (el match exacto da **2,6%**, y lo que queda son en buena parte esquinas —una parcela de esquina se cataloga por una sola de sus dos calles—). Resuelve el **86%** de las direcciones sin pegarle a ninguna API. Dos niveles: **`catastro`** (match exacto calle+número → devuelve también el `parcela_id`, sin necesidad de join espacial) y **`catastro_interp`** (la calle existe pero ese número no → interpola entre los números **reales** del catastro, mejor que sobre el eje OSM porque las anclas son direcciones oficiales). Matchea con `direccion_norm.nucleo_calle` (tolerante: el CSV del cliente y el catastro rotulan distinto la misma vía) + `limpiar_calle_anotacion`. **Solo usa direcciones de origen autoritativo** (`FUENTES_AUTORITATIVAS`: `bci_pdf`, `smartgis_vg`, catastros de Salta/PBA…) — quedan afuera a propósito las que vinieron de geocodificar (`google_maps`/`mapbox`/`nominatim`) y del `baseline`, porque usarlas para validar un geocoder sería **circular**. Genérico: funciona en cualquier región cuyas parcelas tengan dirección + geometría. Lo usa `BaselineGeocoder` como **paso 0a**; `baseline_interp` lo respeta (`_INTOCABLES`) y lo usa como ancla. |
| BaselineGeocoder | `baseline_geocoder` | Geocodifica (dirección→coordenada) las direcciones de un **baseline** (relevamiento anterior del cliente, CSV sin coordenadas). Necesario para **graficar el relevamiento anterior en el mapa** al crear una *actualización* y dibujar encima el polígono de la nueva zona. **Paso 0a: `CatastroGeocoder`** (ver fila de arriba — lo más preciso y gratis, resuelve ~86% y baja el error de parcela de 19,3% a 4,9%). **Saneo de la entrada** antes de consultar cualquier API (medido: sin esto el 25% de las consultas iba **sin número** y el 16,5% llevaba el loteamento pegado al nombre de la vía —`AV DA FEB(RES ALAMEDA)`—, y el geocoder devolvía el centro de la calle): `limpiar_calle_anotacion` saca el paréntesis y lo usa como bairro, y `_limpio` descarta sentinelas (`none`/`null`/`s/d`). **Google: solo se aceptan `ROOFTOP` y `RANGE_INTERPOLATED`** — `GEOMETRIC_CENTER` (centro de la vía) y `APPROXIMATE` (centro del barrio) **se descartan** en vez de guardarse como si fueran la dirección (eran el **65%** de lo que Google resolvía en VG, y caían en parcelas arbitrarias); `partial_match` resta confianza. Después del catastro, **el geocoder oficial y gratuito del país va SIEMPRE primero**: **geocodebr** en Brasil (CNEFE/IBGE, en lote vía `geocode_forward`, Paso 0) y **`georef-ar`** en Argentina (`apis.datos.gob.ar/georef`, oficial, **sin token**, batch por HTTP: **1.000 direcciones en ~3 s**; medido en Hurlingham **88% resuelto, mediana 57 m, p90 144 m, ninguna a más de 372 m**). ⚠ georef-ar **no se consulta sin ámbito administrativo**: filtrando sólo por provincia, «Arturo Jauretche 1401» resuelve en **Olavarría, a 350 km** de la Hurlingham buscada, así que una fila sin partido/localidad se saltea y cae a las fuentes de abajo; el helper reintenta por **localidad** si el nombre no es el del partido (el CSV suele traer «Villa Tesei», no «Hurlingham»). Después → **Nominatim forward gratis** (sesgo por país, ~1 req/s) → **Mapbox** (capa **paga barata**, Geocoding v6 forward; requiere `MAPBOX_TOKEN`/`MAPBOX_ACCESS_TOKEN`; `usar_mapbox=True` por default, con **tope `mapbox_max_requests`=1000** para no pasar el tramo gratis — al alcanzarlo avisa por Telegram y el resto cae a Google). **Mapbox es SÓLO Brasil**: en Argentina midió **mediana 810 m y un caso a 398 km** —peor que Nominatim, que es gratis— así que se omite solo (`iso2 != 'br'`), pagarlo ahí sería pagar por empeorar. → **Google Geocoding fallback** (el más caro, red final). Escribe `baseline_direcciones.lat/lng/geocode_source/geocode_confidence` (migración 019). **Caché de geocoding** (`geocode_cache`, migración 021): antes de pegarle a la API reusa coordenadas ya resueltas por **dirección normalizada + país** (`<iso2>|<calle_norm>|<numero_norm>`) — ahorra costo de Google en direcciones repetidas (varias unidades del mismo edificio), re-runs y futuras actualizaciones de la misma zona; también deduplica dentro del mismo run. Idempotente/resumible (solo filas sin `lat`), throttle + Telegram. Lo lanza la Web UI en background; también por RPC |
| GeocodeCheck | `geocode_check` | **Control de calidad del geocoding de un baseline (cross-check de 2 fuentes gratis).** Para cada dirección con coordenada guardada, la cruza contra una **segunda fuente independiente y gratis** (`geocodebr`/CNEFE) y, si difieren más de `threshold_m` (default **50 m**), la marca para **revisar**. **Solo lectura/reporte** (NO toca la DB): devuelve conteos (`comparadas`/`coinciden`/`revisar`/`no_verificable`/`sin_segunda_fuente`) + el detalle ordenado por distancia, con ambas coordenadas y la fuente guardada (Google/Nominatim) para ver cuál falla más. **Brasil-only** (geocodebr cubre Brasil; fuera no hay 2ª fuente gratis). Solo marca cuando geocodebr resolvió a **nivel de número** (`solo_numero=True`); más grueso → "no verificable". Necesita la **UF** (estado vacío crashea geocodebr): la toma del `municipio_codigo` de la región o, si está en NULL, del **centroide** de las coords guardadas. Por RPC; candidato a botón en la web |
| BaselineConsistenciaCheck | `baseline_consistencia_check` | **QA del geocoding de un baseline por consistencia de NÚMERO** (complementa la guarda de `baseline_interp` para calles con pocas direcciones). En una misma calle, dos direcciones con **números cercanos** (Δ ≤ `delta_num`=30) tienen que estar **cerca** en el espacio (casas contiguas son adyacentes en cualquier calle, sin importar la densidad de numeración); si están **lejos** (> `dist_m`=400 m), una está mal geocodificada. **Solo lectura/reporte** (NO toca la DB): lista los pares sospechosos con la fuente de cada uno y la distancia, marcando como `sospechoso` el de la fuente **menos confiable** (`g:numero`=geocodebr exacto manda). Excluye las `ciudad` (aproximadas). Bajo ruido: no marca extensiones legítimas de avenidas (números lejanos), solo "números cercanos lejos en el espacio". Por RPC; candidato a botón en la web. Ver [[project_scope_calles]] / guarda de `baseline_interp`. |
| BaselineInterp | `baseline_interp` | **Ubica las direcciones NO-exactas del relevamiento anterior interpolando el número sobre el EJE REAL de la calle (OSM) — método PRIMARIO.** El problema de fondo: el geocoder por-dirección (Mapbox/geocodebr) **apila y desordena** (en VG, 12/21 calles con ≥4 dirs estaban fuera de secuencia). Como una calle es una línea y las alturas crecen monótonas sobre ella, interpolar sobre la geometría OSM da posiciones **secuenciales por construcción**. Orden por confiabilidad: (1) **geocodebr `g:numero` exacto** se respeta y sirve de **ancla**; (2) **eje OSM (primario para el resto)**: `_osm_geometrias` baja **UNA** consulta Overpass de todas las vías con nombre del bbox (sin regex → barata) y matchea local por núcleo fuzzy ≥0.82, **cacheada por ciudad/calle en `calle_geometria` (mig. 041, incl. negativo)** → re-runs y otras zonas de la ciudad la reusan (run ~4 s en caliente vs ~260 s en frío); `_stitch` cose los tramos en un eje continuo y **deduplica carriles de avenidas de doble mano** (sin esto la cadena vuelve sobre sí misma y altura baja/alta caen juntas — era el bug de Arthur Bernardes); `_colocar_en_eje` desambigua el homónimo por **consenso de anclas** (g:numero peso 3, geocodebr 2, mapbox 1), orienta el eje y mapea número→arclength (piecewise por anclas exactas o proporcional); fuente `osm_interp`; (3) **Mapbox por número SOLO para calles que OSM no tiene**; (4) **Gemini** canoniza el nombre no matcheado (`calle_canonica` mig. 038) y reintenta OSM/Mapbox; (5) lo que nada ubica → punto aproximado de **geocodebr/CNEFE** (apilado, ubicación oficial) o **centro de la ciudad, marcado** `ciudad`. Respeta las exactas `g:numero`; no pisa un `osm_interp`/`interp` previo bueno si Overpass flakea. **Corre solo** como pase final de **BaselineGeocoder** y por RPC. Resultado VG: **21/21 calles secuenciales** (era 9/21), Arthur Bernardes 13↔251 868 m (era 30 m). Ver [[project_geocoding_osm_arbitro]]. Mirrors Overpass: overpass-api.de/kumi primero, osm.ch/private.coffee al final (200-vacío / timeout), `_try_mirrors` rechaza el 200-vacío sin `remark`. |

## Flujo para Várzea Grande (Brasil)

```
1. GeoJSONZoneFetcher  → crear región con zone_geojson (via Web UI o RPC)
2. VGPipelineRunner    → TODO el resto en una llamada determinista:
   SmartGIS → BCI (parseo inline por PDF) → Parser (red de seguridad) → Agrupador
   → marca completed. parcial:true ⇒ re-invocar con el mismo input (continúa).
3. CoverageReporter    → verificar estado
→ Desde Web UI: botón "▶ Iniciar" delega en Hermes, que invoca `vg-pipeline-runner`
  (skill preferida para BRA/VG; los pasos sueltos quedan como fallback/debug).
```

Pasos individuales (fallback/debug — el runner los ejecuta en este orden):
SmartGISFetcher → VGBCIFetcher → BCIParser → EstablecimientoAgrupador.

**Regla VG:** SmartGISFetcher SIEMPRE primero. El `CODIGO_IMOVEL_AGRUPADO` de SmartGIS = `cca_code` en DB = número para descargar BCI en `vg.abaco.com.br`. La zona se respeta automáticamente desde `regions.zone_geojson`.

**Regla `pdf_dir` (VGBCIFetcher ↔ BCIParser):** ambos deben usar el **MISMO `pdf_dir` absoluto**
(default `/opt/scrapitero/pdf_downloads`, o setear `SCRAPITERO_PDF_DIR` que ambos respetan).
Si el fetcher escribe en una carpeta (p.ej. el CWD del container Hermes con un `pdf_dir`
relativo) y el parser lee otra, BCIParser reporta "PDFs faltantes" aunque ya estén descargados.
BCIParser ahora detecta este desajuste y avisa en qué carpeta SÍ están — no hace falta re-descargar.

**Carpeta por ciudad (reuso entre relevamientos):** los PDFs NO se guardan en `pdf_dir/` plano
sino en una **subcarpeta por ciudad**: `pdf_dir/<ciudad>/reporte_*.pdf`. Tanto VGBCIFetcher
(escribe) como BCIParser (lee) resuelven la subcarpeta automáticamente desde el `region_id`
con `resolve_city_pdf_dir()` — no hay que pasar nada extra. La ciudad se deriva del
`municipio_codigo` de la región (`5108402`→`varzea-grande`); como `vg.abaco.com.br` es exclusivo
de Várzea Grande, el default es `varzea-grande` aunque la región no tenga `municipio_codigo`.
Así, al relevar una zona nueva de una ciudad ya relevada, los PDFs de parcelas compartidas se
**reutilizan** sin re-descargar. Para soportar otra ciudad de ábaco, agregar su código a
`_MUNICIPIO_SLUG` en `varzea_bci_fetcher.py`.

## Flujo para Salta (Argentina)

```
1. GeoJSONZoneFetcher           → crear región con zone_geojson (Web UI o RPC)
2. SaltaCatastroFetcher         → parcelas con geometría desde WFS público (capital o interior)
3. OSMBuildingFetcher           → footprints + tags OSM, vinculados a parcela (insumo de UF)
4. AddressResolver              → completar direcciones (directo Google Maps, es-AR)
5. SaltaRegistroFetcher         → TIPO provincial (rural/club de campo → uso)
6. SaltaZonificacionFetcher     → clasificar uso_principal urbano por CPUA 2019 (Capital)
7. SaltaRentasFetcher           → corregir baldíos por valorEdificado (Capital)
8. UnidadesEstimator            → estimar uf_vivienda/uf_comercio por parcela (último de uso/UF)
9. GooglePlacesFetcher          → comercios reales: uf_comercio exacto por conteo (opcional, pago)
10. RelevamientoCSV             → exportar resultado
```

**GooglePlacesFetcher (comercios de Google):** corre **después** de UnidadesEstimator.
Cada comercio que cae dentro de una parcela suma **+1 a `uf_comercio`** (sin agrupar; un
shopping de 20 locales = 20 UF). Es la **fuente autoritativa** de `uf_comercio` (pisa el
proxy geométrico, `uf_fuente='google'`) y señal de uso (parcela con comercio → comercial,
o mixto si ya era residencial, `uso_fuente='google'`). Busca por **teselas adaptativas**
(no por parcela) con tope `max_requests` y avisos de costo por Telegram — Places es caro
(~USD 0,032/req vs USD 0,005 del geocoding). Es **opcional/pago**: agregalo cuando el
conteo de comercios justifique el gasto.

**Objetivo de UF en Salta:** lo que importa es la **cantidad de unidades de vivienda y
de comercio** por parcela, no el conteo de edificios. El conteo exacto de UF no existe
gratis (ver memoria `project_salta_fuentes_uso_uf` y `project_salta_estimacion_uf`).
`OSMBuildingFetcher` + `UnidadesEstimator` lo **estiman**: tags OSM (`building:flats`,
`building:levels`, tipo) cuando existen, proxy geométrico (área×pisos/tamaño_típico)
**solo para edificios en altura** (`building:levels ≥ 2` o `apartments`), y fallback al
mínimo por uso para parcelas sin edificios OSM (común en el interior). Un edificio de
**1 sola planta** sin tag multi-unidad cuenta como **1 UF** (no se subdivide la huella;
evita sobrestimar — antes una casa/local grande de 2300 m² daba 30 viviendas).
**Toda la lógica está documentada en `docs/ESTIMACION_UF.md`.**

**`mixto` = vivienda O comercio (excluyente):** cada UF de una parcela mixto es vivienda
**o** comercio, nunca ambas a la vez. Cada edificio se asigna a una sola categoría por su
tag; los no tipados y el fallback sin edificios → vivienda por defecto. NO se cuentan
1 vivienda + 1 comercio en mixto.

**UF mínimas por uso (Salta):** al clasificar se computan `unidades_funcionales_estimadas`
**y `uf_vivienda`**:
**residencial → SIEMPRE al menos 1 UF de vivienda** (una vivienda mínima por parcela; se
setea tanto `unidades_funcionales_estimadas` como `uf_vivienda` con `GREATEST(…,1)`, sin
pisar un conteo real mayor); vacante/baldío → 0 UF (terreno vacío, sin unidad). Lo aplican
SaltaZonificacionFetcher (uso urbano CPUA) y SaltaRegistroFetcher (CLUB DE CAMPO → residencial);
SaltaRentasFetcher corrige a 0 cuando detecta baldío por `valorEdificado`.

**Uso/UF exactos por parcela:** no hay fuente gratuita con cobertura completa. Ver
memoria `project_salta_fuentes_uso_uf`. Lo gratuito: uso por zona (CPUA) + TIPO
provincial (registro SIGSA) + baldío/edificado por parcela (rentas DGRM).
**Número de UF/PH: ninguna fuente gratuita lo da** — el catastro modela cada UF como
clave independiente; el agrupamiento solo está en la cédula paga de inmuebles.gov.ar.

**Regla Salta:** SaltaCatastroFetcher detecta automáticamente la fuente según el centroide de la zona:
- Ciudad de Salta Capital → IDEMSA (geocloud.municipalidadsalta.gob.ar), ~125k parcelas, EPSG:4326, sin auth
- Interior provincial → IDESA (geoportal.idesa.gob.ar), cobertura provincial, puede ser más lento

---

## Flujo para Buenos Aires Province (Argentina)

```
1. ARBACartoFetcher    → parcelas con geometría + UF/cocheras (requiere JSESSIONID vigente)
   └─ Si falla login  → notificar al usuario por Telegram y detener
   Es REANUDABLE (`rehacer=false` por default): saltea las que ya tienen nomenclatura, así
   un corte se retoma sin re-pagarle a Google el reverse. `rehacer=true` re-barre TODO.
2. FootprintFetcher    → footprints (Google Open Buildings, GRATIS; OSM es inservible en el
                         conurbano: 2.872 vs 4 edificios medidos en Hurlingham)
3. AddressResolver     → completar direcciones faltantes
4. OverturePlacesFetcher + **OsmPoiFetcher** + ParcelaCategoria → comercios reales y tipo de
                         edificación (GRATIS). `OsmPoiFetcher` va en el medio: trae las
                         **estaciones de servicio**, que Overture NO publica en Argentina
                         (0 en 218 POIs de Malvinas; OSM tenía 2 en la zona).
5. NumeroEstimator     → número de puerta donde el catastro no lo trae (eje OSM; gratis)
6. ShoppingFetcher     → `fuentes=['osm','shoppings_ar']` (GRATIS). `shoppings_ar` NO está en
                         el default y es la fuente buena en AR: da el nombre comercial real.
7. HotelFetcher        → `fuentes=['google']` (PAGO, ~USD 2 en una zona chica). Es la ÚNICA
                         fuente de descubrimiento en el conurbano: no hay Cadastur argentino
                         y Overture no trae alojamientos en AR (0 en 355 POIs medidos).
                         Sumar `'osm'` es gratis pero aporta poco.
8. IncidenciasReporter → lo que sólo un humano cierra (UF sin declarar, hoteles sin
                         habitaciones, números faltantes)
9. RelevamientoCSV / CSV Operadora (perfil ARG) / DXF → entregable
```

**No corras `AlturaFetcher` en PBA:** su criterio compara contra el área construida del
catastro y **ARBA no la publica** ⇒ marca `sin_declarar` en TODAS las parcelas. Para "hay
construcción y 0 UF" ya está el tipo `uf_sin_declarar` de `IncidenciasReporter`, que en
Argentina usa la **huella de los footprints** en vez del área construida. Lo mismo hace la
etiqueta de tipo de edificación desde la mig. 058 (`parcelas.huella_m2`): en PBA la huella
satelital es *la* señal de "acá hay algo construido". **Corré `FootprintFetcher` antes que
nada en un relevamiento argentino** — sin él las guardas de POI se saltean con WARNING y
medio relevamiento sale rotulado LOTE VAZIO.

**`UsoClassifier` dejó de ser necesario en PBA** (2026-08-11): su motivo era que el uso
quedaba NULL, y ahora `ARBACartoFetcher` deduce `residencial` de sus propias UF y
`OverturePlacesFetcher` marca `comercial`/`mixto` donde hay comercios reales — gratis y sin
Google Places. Corrélo sólo si querés contrastar con la señal paga de Places; su sello
`clasificador` está en `USO_FUENTES_PROTEGIDAS`, así que no lo pisa un catastro después.

**Regla PBA — uso_principal SIEMPRE se clasifica:** PBA no tiene fuente nativa de uso
(a diferencia de Brasil=BCI y Salta=CPUA/SIGSA). Cómo se reparte hoy:
- **ARBA da el CUÁNTAS, nunca el destino.** `ARBACartoFetcher` cuenta las subparcelas de
  `carto.arba.gov.ar` (≥ `COCHERA_M2`=25 m² → UF; menores → cochera), pero el campo `sp`
  es el **número** de subparcela, **no el uso**: no hay forma de saber por ARBA si una UF
  es vivienda o comercio. Por eso carga la UF **total** en `uf_vivienda` con
  `uf_fuente='arba_carto'` (y `uf_comercio=0`), además de `unidades_funcionales_estimadas`.
- **Con UF > 0 y ningún comercio conocido, ARBACartoFetcher sella `residencial`** (misma
  regla que el BCI en Brasil: la única señal es el conteo). Con **0 UF no infiere nada** —
  puede ser un baldío o un lote que carto no devolvió, y desde ahí no se distinguen. Sin
  esto el uso quedaba NULL en **592 de 619** parcelas de Malvinas (96%): sin color en el
  mapa y sin uso en el CSV, con 628 viviendas ya contadas.
- **`OverturePlacesFetcher` + `OsmPoiFetcher` son los que marcan comercio** (gratis, las dos)
  y **mandan sobre el catastro**: el sello `poi` está en `USO_FUENTES_PROTEGIDAS`, así que un
  `residencial` inferido del conteo nunca degrada el `mixto`/`comercial` que puso quien sí
  vio los comercios. El uso sale de **las dos UF de la fila**, no del `uso_principal` previo
  — con el CASE viejo, que sólo ascendía a `mixto` si la parcela ya venía `residencial`, en
  Hurlingham **27 de 28** parcelas con vivienda Y comercio terminaron `comercial` y ninguna
  mixta. **Correr las dos**: Overture sola dejaba 32 negocios afuera en Malvinas.
- ⚠ **El comercio se DESCUENTA del conteo de ARBA, no se suma encima.** ARBA da el CUÁNTAS
  sin el destino, así que un comercio confirmado no es una unidad nueva: es una de esas
  mismas, mal rotulada como vivienda. `uf_vivienda = max(uf_catastro − comercios, 0)`,
  `UF total = max(uf_catastro, comercios)`. Sumando —como hacía la ruta de Overture hasta
  ago-2026— el shopping Terrazas de Mayo salía con **«1 vivienda + 32 comercios»**.
- ⚠ **Lo que el descuento NO arregla, y es decisión del cliente:** donde no hay ninguna señal
  de comercio, la unidad sin destino se sigue contando como vivienda. En Malvinas son
  **1.875 de 1.974 parcelas con exactamente "1 vivienda"** puesta por default. Hay que
  acordar si eso se cuenta como vivienda o se deja sin clasificar.
- **`UsoClassifier` (Google Places, pago) quedó como opcional** — ver arriba.
- **Todo esto depende de ARBACartoFetcher:** si las parcelas entraron solo por IDERA
  (`arba_idera`, geometría sin UF), no hay UF que repartir. Correrlo (con JSESSIONID) antes.
- Requiere `GOOGLE_MAPS_API_KEY`. Para el **conteo real de comercios** usar
  **`OverturePlacesFetcher`** (gratis) y después `ParcelaCategoria`; `GooglePlacesFetcher`
  queda como opción paga sólo si hace falta contrastar. En Hurlingham Overture aportó 53 UF
  de comercio en 28 parcelas y 78 etiquetas de la taxonomía, sin gastar un peso.
- ⚠ **Modo de falla ya visto (Hurlingham, 2026-08-10):** ARBACartoFetcher escribía la UF
  **sólo** en `unidades_funcionales_estimadas`, y como `UsoClassifier` lee
  `uf_vivienda`/`uf_comercio`, recibía `(0,0)` en todas: el survey terminó con **0 UF** y
  346 `sin_datos` / 95 `comercial` (nunca `residencial` ni `mixto`, porque con
  `uf_vivienda=0` cualquier comercio detectado da `comercial`). Si un relevamiento PBA sale
  con 0 residenciales, es este síntoma. Corregido: ambos agentes escriben el desglose y el
  classifier cae a `unidades_funcionales_estimadas` si el desglose está sin poblar.

**Regla PBA — la zona (GeoJSON) maneja la descarga de parcelas:** como todo relevamiento
parte de un GeoJSON, **no hace falta la nomenclatura catastral** para entrar a ARBA. Tanto
ARBACartoFetcher como ARBACadastralFetcher, si no encuentran parcelas en DB, las bajan de
IDERA por **filtro espacial**: bbox del polígono de la zona (`regions.zone_geojson`) vía el
parámetro WFS `bbox=...,EPSG:4326` (que reproyecta desde el CRS nativo Gauss-Krüger del
layer) + **recorte exacto al polígono con shapely**. La nomenclatura (partido/circ/secc/
manzana) es **opcional**: pasarla completa filtra por prefijo CCA (una manzana puntual).
No se usa CQL `INTERSECTS` porque GeoServer interpreta el WKT en el CRS nativo (metros), no
en lat/lon. Para esto la región debe tener `zone_geojson` (creada con GeoJSONZoneFetcher).

⚠ **IDERA trunca en 1000 features y NO avisa** (ignora `count=50000` y devuelve 1000 con
HTTP 200). Como el chequeo de truncamiento comparaba contra el count **pedido**, nunca
saltaba: en Malvinas Argentinas quedaron **481 parcelas de ~1000**, con el 38% de la
superficie vacía y 2.032 edificios adentro — un relevamiento a medias que se veía completo.
Se pagina con `startIndex` hasta que una página vuelva incompleta. Ver
[[project_fuentes_fallo_silencioso]].

⚠ **La identidad de una parcela al re-correr es la COORDENADA, no el `cca_code`:** hay
inscripciones repartidas en más de un polígono (José León Suárez 1397 y 1466 comparten
`133050J…0160000001000`, "Manzana 16 Parcela 1" las dos, a 70 m). Deduplicar por CCA las
fusionaría y perdería una parcela real. Tampoco sirve filtrar por `fuente_parcela` para
encontrar la existente: el enriquecimiento de carto reescribe ese campo a `arba_carto`, así
que toda parcela ya procesada dejaba de matchear y se re-insertaba (2.678 filas, 620
duplicadas). El match es por `survey_id` + centroide (±0,00005°).

## Refresco mensual de fuentes descargadas

**Toda fuente que se baja a disco se actualiza sola, una vez por mes.** Lo hace el **cron del
host** (`crontab -l`, `0 4 18 * *` → `scripts/refresco_mensual.sh` → `scripts/refresco_mensual.py
--telegram`). El día 18 es a propósito: Receita publica el dump mensual a mitad de mes (los de
esta base se bajaron el 17-jun y el 24-jul), así que antes del 18 el agente sólo encontraría el
dump viejo.

⚠ **En el host y NO en el cron de Hermes**, que es donde vive el resto de los jobs. El paso de
geocoding necesita **R** (`geocodebr` es un paquete de R sobre el CNEFE) y **el container de
Hermes no tiene R** (verificado 3-sep-2026). El host tiene R, el venv y las credenciales de
Telegram, así que el job entero vive ahí y **no queda ningún job de esto en Hermes**: dos
mecanismos para lo mismo es la forma más segura de que uno quede viejo sin que nadie lo note.
El envoltorio `.sh` existe porque `cron` corre con `/bin/sh` y un entorno vacío — hay que
activar el venv y cargar el `.env`, que **no** se puede con `export $(cat .env | xargs)` (los
comentarios con espacios lo rompen). ⚠ Y el script **no** debe agregar `.hermes-packages` al
`sys.path`: son wheels de Python 3.13 y en el venv 3.12 del host revientan con
`ModuleNotFoundError: pydantic_core._pydantic_core` (mismo modo de falla que el `_cffi_backend`
de pdfplumber).

**Por qué hizo falta.** Un dump que nadie refresca queda congelado y nadie se entera. Medido el
3-sep-2026: `receita_estabelecimentos` estaba en el dump de **2026-06** y
`receita_estabelecimentos_hospedagem` en el de **2026-07** — las dos mitades del mismo padrón
en meses distintos, y la que clasifica comercios (la que sella `descripcion_uso` y viaja al CSV
y al plano) era la más vieja. Y **el dump de julio ya estaba en disco**: re-escanearlo no cuesta
ni red ni dinero, simplemente no lo corría nadie. El dato que envejece no es de contexto: es
`situacao` (ATIVA/BAIXADA), que decide si una empresa **sella o no** el uso de una parcela.

Qué hace, en orden y **best-effort** (si una fuente falla, las otras siguen):
1. **`ReceitaCNPJFetcher`** — baja el dump del mes si hay uno nuevo y recarga hospedagem.
   La `TRUNCATE` va **dentro de la misma transacción** que el bulk insert y **después** de la
   descarga, así que un corte de red no deja la tabla vacía.
2. **`ReceitaEstabFetcher`** — re-escanea **ese mismo dump** para las categorías del cliente.
   Sin descarga nueva.
3. **`CadasturLocalFetcher`** — refresca el cache de hoteles con habitaciones (UH).
4. **`GeocodebrFetcher`** — re-geocodifica la tabla de hospedagem. ⚠ **Sin este paso el
   refresco sería contraproducente:** el `TRUNCATE`+reload **borra las coordenadas** que
   geocodebr había escrito, y sin ellas `HotelFetcher` no puede ubicar los hoteles de Receita
   ⇒ vuelve a depender de **Google Places, que es pago**. Es justo el agujero que este trabajo
   vino a tapar. Sólo las UFs relevadas, no las 28 del país.
5. **Purga de dumps viejos** — conserva los **2** períodos más recientes (`_DUMPS_A_CONSERVAR`).
   Un dump pesa **~6,2 GB**: sin purga son ~75 GB al año sobre un disco de 96 GB. Con 2, el
   estado estacionario es **~12,5 GB** y no hace falta comprar disco.

⚠ **`ReceitaCNPJFetcher` va SIN filtro de UF.** La primera versión le pasaba las UFs relevadas
y eso achicó la tabla de hospedagem de **202.087 filas (todo Brasil) a 5.790 (MT)** — una pérdida
de cobertura silenciosa y diferida, que no se nota hasta crear una zona en otro estado y
encontrarla sin un solo hotel. Filtrar ahí tampoco ahorra: los `.zip` se bajan enteros igual y el
filtro es por fila. El filtro por UF **sí** hace falta en `ReceitaEstabFetcher`, donde lo nacional
son millones.

⚠ **El alcance sale de la base, no está hardcodeado.** Las UFs y los municípios se derivan de
`regions.municipio_codigo` de los relevamientos que existen, traducidos con la lista oficial del
IBGE (la **misma** implementación que usa `MunicipioCodigoFetcher`). Hoy da `MT` / `Várzea
Grande`; si mañana se releva otra ciudad entra sola. Corolario: **una región con el código en
NULL no se refresca**, así que `MunicipioCodigoFetcher` es prerrequisito de esto.

⚠ **Siempre imprime**, a diferencia de los watchdogs (`receita-proxy-watch`), que sólo hablan en
la transición: un job mensual en silencio no distingue «todo al día» de «el cron se murió».

⚠ **Ojo si alguna vez se lo mueve al cron de Hermes: mata los scripts a los 120 s** (`_DEFAULT_SCRIPT_TIMEOUT` en
`/opt/hermes/cron/scheduler.py`). Con ese default este job moría a los 2 minutos en mitad de la
descarga **sin decir nada**: el mensaje habría salido igual, con los pasos posteriores marcados
como error de red. Se subió a **6 h** con `cron.script_timeout_seconds: 21600` en el
`config.yaml` de Hermes (se lee en cada corrida, no hace falta reiniciar; backup en
`config.yaml.bak-*`). Medido el 3-sep-2026, el dump baja a **3,3 GB/h** ⇒ ~2 h para los 6,3 GB,
o sea el tope tiene 3× de margen. Si algún día se agrega otro job de descarga larga, este tope es
**global**: revisar que 6 h le alcance.

6. **Overture** — `release_mas_nuevo()` sondea el bucket y el job **avisa** si hay uno nuevo,
   pero **no lo adopta**: mover el pin cambia los comercios que salen al CSV y al plano, así que
   lo decide una persona. Para adoptarlo: `_RELEASE_DEFAULT` en `overture_places_fetcher` y
   re-correr Overture sobre las zonas activas.

Las fuentes que **no** son dumps no entran acá porque no se descargan: Google Open Buildings se
consulta por bbox contra el S3 público en cada corrida, y el censo/CNEFE del IBGE son de 2022 y
no cambian.

## Lo que NO debés hacer
- ❌ `curl https://geoftp.ibge.gov.br/...`
- ❌ `wget ...`
- ❌ Procesar shapefiles directamente
- ❌ Insertar filas en la DB manualmente
- ❌ Instalar paquetes (`pip install`, `uv install`)

## Notificaciones (Telegram + actividad web)

**La audiencia es un operador técnico**, no un usuario final. El operador puede destrabar
el problema (dar una credencial, levantar una fuente caída, reiniciar un servicio) **solo
si el mensaje dice qué falló exactamente**. Por eso, en Telegram y en el cuadro de
actividad de la web:

- **Éxito / progreso:** mensajes cortos con los números clave.
- **Error o problema: SIEMPRE el detalle concreto de la causa.** Prohibido el genérico
  ("hubo un problema" / "reintentando…" sin más). Incluir, textual:
  - el campo `error` del output del agente (copiado tal cual),
  - **qué agente/paso** falló (nombrarlo: SmartGIS, OSM/Overpass, ARBA Carto, SaltaRentas…),
  - la causa técnica exacta: código HTTP + host/URL, credencial/sesión faltante (p.ej.
    `JSESSIONID` vencido), reCAPTCHA que no cargó, `ModuleNotFoundError`, timeout del WFS…,
  - **qué se necesita para resolverlo**, si se sabe.

**Lado código (los logs nacen en el agente, no en las skills):** el decorador
`agent_run` (en `src/scrapitero/agents/_run.py`) envuelve el `run()` de **todos** los
agentes y, ante un fallo (`ok=False`), **sella el campo `error` con el slug de la skill**
(`osm_building_fetcher` → `osm-building-fetcher`) y emite un `logger.error` con `[skill]
detalle`. Por eso el `error` que devuelve cualquier agente **ya incluye qué skill falló +
la causa**; el orquestador sólo tiene que relayarlo tal cual (no reescribir ni resumir).
El cuadro de actividad de la web muestra `surveys.notes.pasos[paso].error`, que ya viene
sellado. Si agregás un agente nuevo, ponele `@agent_run` sobre su `run()`.
Al tocar mensajería, aplicar el cambio en `CLAUDE.md` **y** en las skills `relevar-zona` /
`relevar-region` en el mismo turno (ver memoria `feedback_cambios_hermes`).

## Web UI

Dashboard para gestionar relevamientos. Corre en `http://localhost:8765` (público en
`http://2.25.141.45:8765`, `WEB_BASE_URL` para los links de Telegram). Credenciales de
**Telegram** (`TELEGRAM_BOT_TOKEN`/`TELEGRAM_HOME_CHANNEL`/`TELEGRAM_ALLOWED_USERS`) **también
en el `.env` del host** (no solo en Hermes): el botón 🏨 corre in-process en la web, y sin esas
vars sus avisos por Telegram se descartan en silencio.

**Sistema de diseño — `static/theme.css` (marca AI Mapping):** toda la estética sale de un
único archivo de tokens, espejo del lenguaje visual de [aimapping.net](https://aimapping.net):
**Space Grotesk** para títulos + **DM Sans** para texto (Google Fonts), radio `.75rem`,
**teal `hsl(170 50% 42%)`** primario e **índigo `hsl(235 34% 47%)`** secundario, degradé de marca
`#37bea7 → #7d83bf`, y la firma visual de la marca: **tarjeta con borde izquierdo de acento**
(`.accent-card` / `.survey-card`) que en hover levanta 2 px con un glow teal. Componentes
compartidos: `.btn` (`-primary/-secondary/-outline/-ghost/-green/-danger`, `-sm/-xs`), `.card`,
`.pill-*`, `.alert-*`, `.tbl`, `.form-label`, `.theme-toggle`. Reglas al tocar la UI:
- **Ningún color de chrome se escribe en hex** en los HTML: todo sale de un token, porque cada
  color tiene que resolver en los **dos temas**. Hay tres familias: pares semánticos
  (`--ok-bg/-fg/-br`, `--warn-*`, `--danger-*`, `--info-*`, `--neutral-*`), sólidos de señal
  (`--c-ok/-warn/-danger/-primary`) y acentos de texto sobre tarjeta (`--a-violet/-green/-orange/
  -sky/-amber/-red`, que **cambian de luminancia** entre temas: los tonos del modo claro caían a
  ~2,5:1 sobre la tarjeta oscura).
- **Sí quedan literales los colores SEMÁNTICOS del dato** — `PARCELA_COLOR`, `ALTURA_COLOR`,
  `ESTADO_COLOR`, `CAT_COLOR`, los colores por tipo de incidencia, estilos de polígono/marcador
  de Leaflet: son **leyenda del mapa**, van sobre imagen satelital y no deben cambiar con el tema.
- Dos superficies son **oscuras en los dos temas a propósito**: los controles/leyenda **sobre el
  mapa** (`--overlay-*`; un panel claro no se lee sobre satélite) y la **consola de logs**
  (`--console-*`; es salida de proceso, mismo criterio que una terminal).
- **`theme.css` se carga DESPUÉS de `leaflet.css`.** Sus overrides de tema para los controles del
  mapa (`.leaflet-bar a`, popups, atribución) tienen la misma especificidad que los de Leaflet, así
  que sólo ganan si van después. Con el orden invertido el control de zoom queda blanco en oscuro.

**Tema claro/oscuro (toggle ☾/☀ en el header):** `data-theme="light|dark"` sobre `<html>`, elegido
por un script **en el `<head>`, antes del primer pintado** (sin eso la app aparece en claro y salta
a oscuro). La preferencia se guarda en `localStorage['aim-theme']` y **se comparte entre las
páginas** (dashboard, incidencias, login); si no hay ninguna, sigue a `prefers-color-scheme`.
`toggleTheme()` además hace `invalidateSize()` de los mapas abiertos. El icono del botón va como
**máscara SVG** (`--icon-moon`/`--icon-sun`), no como carácter unicode: ☾/☀ dependen de la fuente
del sistema y rendereaban con tamaños y recortes distintos en cada máquina.

**Idioma español / portugués (toggle `ES·PT` en el header) — `static/i18n.js`:** el cliente del
relevamiento es brasilero, así que el **dashboard** (`index.html`, vistas operador y cliente) y el
**login** se pueden leer en portugués. **El default es español** y la elección se guarda en
`localStorage['aim-lang']`, igual que el tema; `i18n.js` sella `<html lang>` **antes del primer
pintado** y el CSS pinta el toggle desde `:root[lang]`, sin JS.

- **La clave de traducción ES el texto en español**: `t('Parcelas')` → `'Lotes'`. No hay claves
  simbólicas. **Si falta la traducción sale el español**, nunca vacío ni la clave cruda — por eso
  se pudo traducir de a lotes sin romper nada en el medio.
- ⚠ **Si cambiás una frase de la UI, actualizá `static/i18n.js`.** Es el modo de falla número uno:
  la clave deja de matchear y la traducción **desaparece en silencio**, sin error.
  `scripts/i18n_audit.py` lo detecta (chequeo de claves huérfanas) — corrélo al tocar texto.
- **Interpolación con `{nombre}`**: `t('Error: {msg}', {msg: e})`. La clave tiene que ser un
  literal **estático** — `t(\`Error: ${x}\`)` genera una clave distinta por valor, no matchea nunca
  y es imposible de auditar. Dos claves así cubren ~24 call sites de `alert()`.
- **Dentro de un atributo va `tAttr`, no `t`** (escapa `"`/`<`/`&`): una traducción con comillas
  dobles rompería el atributo y con él todo el template literal.
- **Se escapa la variable, nunca la traducción**: `t('… {n} …', {n: escHtml(x)})`, jamás
  `escHtml(t(...))` — varias traducciones llevan HTML a propósito (los párrafos de ayuda con
  `<strong>`/`<br>`, que van en **una sola clave**: partirlas deja el portugués agramatical).
- **Markup estático** → `data-i18n` (texto) · `data-i18n-html` (con HTML adentro) ·
  `data-i18n-attr="title,placeholder"`. El walker es **idempotente y bidireccional** (guarda el
  original en un `WeakMap`), que es lo que le permite al **login traducir en vivo sin recargar** —
  no puede: `_login_page` también es la respuesta de un POST y recargar reenviaría el formulario.
- **Cambiar de idioma en el dashboard recarga la página.** No se re-renderiza en vivo a propósito:
  el 96% del texto se genera dentro de funciones que corren tras un `fetch`, y `loadSurveys()` ya
  se niega a re-renderizar cuando hay una tarjeta abierta o un formulario activo — quedaría media
  UI en cada idioma. `hayTrabajoSinGuardar()` avisa antes si hay algo cargado en el formulario.
- **La taxonomía del cliente (`TIPOS_EDIFICACION`, `descripcion_uso`) NO va por `i18n.js` sino
  por el backend**: se guarda siempre en portugués (es el vocabulario contractual y así la DB
  queda igual en todos los países) y se traduce **al salir**, con `_tipo_localizado` /
  `_descripcion_localizada`. Quién decide el idioma lo resuelve **`_vocabulario(pais, lang)`**:
  manda el **`?lang=` del toggle** si el pedido lo trae, y si no el **país del relevamiento**
  (BRA → portugués, resto → español). El front se lo pasa en `/parcelas`, `/api/parcelas/{id}`
  y `/api/tipos-edificacion` — `toggleLang()` recarga, así que alcanza con leer `LANG` al
  fetchear; `incidencias.html` no carga `i18n.js` y lo lee de `localStorage['aim-lang']`.
  Lo que el operador elige vuelve a la etiqueta canónica con `_tipo_canonico`.
  ⚠ **El CSV Operadora NO lleva `lang`**: el entregable sigue al contrato del cliente, no a una
  preferencia de pantalla.
  ⚠ **La traducción se valida contra QUIÉN cae en la etiqueta, no contra el diccionario.**
  `LANCHONETE` estaba traducida **«ROTISERÍA»** y está mal: una *lanchonete* es el mostrador
  donde se come un sándwich o se toma un café, no el local que vende comida hecha para llevar.
  Los rubros que alimentan la etiqueta —`fast_food_restaurant`, `cafe`, `coffee_shop`,
  `casual_eatery`, `food_service`, `amenity=ice_cream`— dieron en Malvinas Burger King, KFC,
  Starbucks, Havanna, Guapaletas y el patio de comidas del shopping: **ni una rotisería en 15**.
  Corregida a **«CAFETERÍA / COMIDAS RÁPIDAS»** (13-ago-2026). El costo de una traducción mala
  no es cosmético: el operador compara contra Google Maps, ve «ROTISERÍA» en la vereda de un
  McDonald's y da por malo el relevamiento entero. Al sumar una etiqueta nueva, mirar la lista
  real de POIs que cayeron en ella antes de elegir la palabra.
- **NO se traduce**: las columnas `DSC_`/`COD_` del CSV Operadora, `hotelTipoLabel`
  (HOTEL/MOTEL/FLAT/PENSÃO) y el `toLocaleString('pt-BR')` del **valor venal R$ / alíquota del
  IPTU**, que va fijo aunque la UI esté en español (el resto de números y fechas sí sigue a
  `I18N_LOCALE`).
- **Fuera de alcance hoy** (quedan en español): `incidencias.html` y los ~105 mensajes de error del
  backend. Los `alert()` ya llaman `t(data.error)`, que hoy es un no-op seguro pero deja el
  enganche puesto para traducirlos sin tocar un solo call site.
- **Verificación** (no hay tests de la web): `scripts/i18n_audit.py` (lint del fuente + claves
  huérfanas) y `scripts/i18n_coverage.py` (cobertura sobre la página **renderizada**, con
  Playwright). El segundo caza lo que el primero no ve — así aparecieron los resúmenes de avance
  de cada paso del pipeline. Ninguno ve `alert()`/`confirm()` ni las ramas de error.

**Marca:** `logo-mark.svg` es el glifo (la «A» triangular con el pin de mapa, degradé teal→índigo,
pin **calado** con `fill-rule="evenodd"` para que se lea sobre fondo claro y oscuro) — favicon y
header. `logo.svg` es el wordmark horizontal y `logo.png` el lettering original de la marca: un SVG
servido por `<img>` es un documento aislado y **no puede cargar Google Fonts**, así que donde
importa la tipografía exacta el wordmark se arma en HTML (`.brand` / `header h1 .wm`) con Space
Grotesk. Ojo: `Ai` y `Mapping` van dentro de **un solo** `<span>`; como hijos directos de un flex
con `gap`, la marca se parte en «Ai Mapping». Rutas nuevas en `app.py`: `/theme.css` y `/logo.png`,
ambas en `_AUTH_PUBLIC_PATHS` (las usa el login).

**Capas de ítems críticos (mapa):** el control de capas del mapa tiene un overlay toggleable por
cada tipo de propiedad crítico — **🏨 Hoteles · 🏢 Edificios · 🧱 PH · 🛍 Shopping · 🏘 Country** —
para aislar visualmente cada uno (anillo de color propio sobre el marcador base). Una parcela puede
caer en varias (un edificio de deptos es Edificio Y PH). El endpoint `GET /api/surveys/{sid}/parcelas`
devuelve `items[]` por parcela (`_items_criticos` en `web/app.py`): **hotel**=hotel abierto vinculado ·
**edificio**=`uf_vivienda>1` (APARTAMENTO) · **ph**=`>1` unidad en `parcela_unidades` (propiedad
horizontal) · **shopping**=`descripcion_uso` SHOPPING · **country**=`parcelas.es_country` (lo marca
`CountryFetcher` desde OSM). La capa solo aparece si hay ≥1 parcela de ese ítem, con su conteo. Ver
memoria [[project_capas_criticas]].

**Tipo de edificación unificado (taxonomía del cliente):** cada parcela muestra **un solo
label** de la lista fija del cliente (RESIDÊNCIA/APARTAMENTO/LOTE VAZIO/HOTEL/BAR/ESCOLA/
HOSPITAL/SHOPPING/COMÉRCIO EM GERAL/MIXTO/INDÚSTRIA…). Lo calcula `_tipo_edificacion` (en
`web/app.py`) por prioridad: **hotel** vinculado→HOTEL/MOTEL/FLAT/PENSÃO; **establecimiento
CNPJ** (`descripcion_uso`, de `ParcelaCategoria`)→esa descripción; si no, del **catastro/BCI**:
vacante/sin construir→LOTE VAZIO, residencial→RESIDÊNCIA (uf_vivienda=1)/APARTAMENTO (>1),
industrial→INDÚSTRIA, comercial y mixto→COMÉRCIO EM GERAL (la taxonomía del cliente, solo
Brasil, no tiene 'MIXTO'; lista completa en `docs/TIPOS_PROPIEDAD.md`). Se muestra en el popup de la
parcela (línea 🏢) y en el CSV (columna **"Tipo de edificación"**). Para que entren los tipos
CNPJ específicos hay que correr `parcela_categoria` sobre la región.

⚠ **Fuera de Brasil hay etiquetas EXTRA** (`TIPOS_EDIFICACION_EXTRA`, 13-ago-2026). Hoy sólo
**PRAÇA (E) → «PLAZA»**. `TIPOS_EDIFICACION` es contrato del cliente brasilero y no se toca:
agregarle un ítem se lo mete en el desplegable y en el CSV de Várzea Grande, donde nadie lo
pidió. Pero un relevamiento argentino tiene usos que la lista no cubre y forzarlos a la
etiqueta más parecida miente — una plaza pública no es `LOTE VAZIO` (nadie la va a construir,
no tiene dueño) ni `ESTACIONAMENTO`. **El país lo decide el `survey_id`, NO el `?lang=`**:
mirar VG en español es preferencia de pantalla, no habilita etiquetas nuevas. `_TIPO_CATEGORIA`
incluye las extra o los endpoints las rebotan al validar. Tabla en `docs/TIPOS_PROPIEDAD.md`.

⚠ **Los POIs se dibujan en el mapa, iguales a una parcela** (13-ago-2026,
`GET /api/surveys/{sid}/pois` + `loadPois`). `establecimientos_poi` en **su** coordenada,
mismo `circleMarker` que la parcela (radio 7, anillo `#0f172a` 1.5, `fillOpacity` .9), en el
mapa **directamente y no en un overlay**. Existen porque un POI dentro de un lote grande es
invisible: la **estación de servicio Puma** cae adentro de los 131.620 m² de Terrazas de Mayo,
así que el mapa dibujaba un círculo —el del shopping— y la estación, que está pegada al
McDonald's y se ve desde la ruta, no aparecía en ninguna parte aunque estuviera cargada y
contada. Mismo caso: la cancha adentro del predio de un club, la escuela adentro de un campus.
**El estilo es decisión de producto (Jazmín), no accidente**: la primera versión los hacía
chicos, con borde blanco y en una capa apagada, y se leían como otra clase de cosa —
*"un punto es un punto, lo único que cambia es el color, el nombre y la taxonomía"*. Si el
marcador de parcela cambia en `loadParcelasMap`, hay que cambiar éste en el mismo turno.
**Lo único que no llevan es el número de UF al costado**: su UF está contada en la del lote
que los contiene (el popup dice cuál), y ponerles número propio la contaría dos veces a ojo.
**Excluye el POI que una guarda desvinculó a propósito** (`vinculo_resuelto` + `parcela_id`
NULL): ésos están mal ubicados a sabiendas y dibujarlos vuelve a afirmar la coordenada que la
guarda descartó.

⚠ **Un lote con POI CONTENEDOR devuelve UN punto, no N** (`_POI_CONTENEDOR` = SHOPPING ·
UNIVERSIDADE/FACULDADE · HOSPITAL PÚBLICO/PARTICULAR · INSTITUICAO ESPORTIVA, en ese orden).
Sin esto el shopping quedaba con **19 puntos apilados** y el campus de la UNGS con **21**: sus
locales y dependencias no son cosas separadas, están adentro. El contenedor viaja con
`contiene` (los nombres que absorbió) y el popup los lista completos. Malvinas: **111 → 73
puntos, 39 colapsados**. Detalles que costaron una iteración cada uno:

- **El orden de `_POI_CONTENEDOR` importa.** El lote de Terrazas de Mayo tiene un SHOPPING y
  además dos `INSTITUICAO ESPORTIVA` (Flow Sports, LifeCenter Fitness) que son **locales
  adentro** del shopping, no el continente.
- **Con varios candidatos gana el de OSM**, no el más cercano al centroide ni el primero
  alfabético. OSM mapea el shopping y el campus como **polígono** y su punto es el centro del
  predio; Overture pone un punto por local (lo mismo que ya documenta `OsmPoiFetcher` sobre
  por qué *Terrazas de Mayo* aparece a 175 m entre las dos fuentes). Alfabético elegía
  «Cátedra Ecología Huerta Agroecológica UNGS» y por centroide salía «Frente NODOCENTE UNGS».
- **Si todos los candidatos son de Overture NO se elige ninguno**: se arma un punto
  **sintético del lote** (nombre = su dirección, posición = su centroide, etiqueta = la del
  contenedor, `fuente='lote'`). En el campus de la UNGS los 13 `college_university` son
  dependencias sueltas y «Universidad Nacional de General Sarmiento» está entre ellas **sin
  ninguna marca que la distinga**, ni por nombre ni por posición (60 a 142 m del centroide,
  sin orden). Poner una a dedo rotularía el predio entero con un nombre equivocado.
- **`_POI_NO_COLAPSA` (hoy POSTO DE GASOLINA) conserva su punto** y no entra en `contiene`:
  es un edificio aparte sobre el mismo lote, se ve desde la calle y no es inquilino de nadie.
  Es literalmente el caso que el operador reportó como faltante.
- ⚠ **El colapso es por LOTE, no por edificio.** Probado con `footprints_revision` y **no
  sirve**: el punto de Overture apunta al playón, así que Burger King, Starbucks, KFC y Questa
  Pizza dan "fuera del edificio" igual que la Puma. Ese test mide la precisión de la
  coordenada, no si algo está adentro del shopping. No volver a intentarlo por ahí.

⚠ **La lista 🏪 del popup va COMPLETA, sin cortar** (13-ago-2026). Estaba en `slice(0, 8)` +
«…» y eso hacía parecer *faltante* algo que estaba cargado y contado: la **Puma de Terrazas de
Mayo** es la **26ª de 35** en orden alfabético (`array_agg(... ORDER BY c.nombre)`), así que la
estación que se ve desde la ruta no aparecía por ningún lado y el operador la reportó como no
relevada. En un lote catastral grande —el del shopping son 131.620 m² con todo adentro— el
corte esconde justo lo que se va a buscar. El tope ahora es visual: `maxHeight: 360` en el
`bindPopup`, que hace scrollear el globo en vez de estirarlo (sin eso los botones de comentar
y 📌 quedaban fuera de pantalla). ⚠ El rótulo sigue diciendo **"(Google)"** y ya no es cierto
—hoy esos comercios vienen de Overture y OSM—; para arreglarlo hay que subir `comercios.source`
por la API, no basta con cambiar el texto.

⚠ **"Sin construir" son CUATRO señales, no una** (ago-2026). Sale LOTE VAZIO sólo si fallan
todas: `area_m2_construida` (BCI) · `uf_vivienda` · `uf_comercio` · **`parcelas.huella_m2`**
(m² construidos vistos por satélite, mig. 058, materializada por `FootprintFetcher`). Cada una
tapa un agujero de la anterior **en Argentina**, donde ARBA no publica área construida: sin
`uf_comercio` la parcela puramente comercial se contradecía sola en el popup —«🏢 LOTE
BALDÍO» arriba y «Com: ≈ 1» abajo— y sin `huella_m2` la parcela sin uso clasificado y sin UF
—lo normal en PBA— salía baldía teniendo casas adentro. Medido el 13-ago-2026 en Malvinas +
Hurlingham: **59 parcelas rotuladas baldío, 52 con edificios adentro**; el caso testigo es
*José María Márquez 1245*, 4.085 m² con 1.175 m² construidos. **`huella_m2` NULL ≠ 0**: NULL
es "el relevamiento no bajó footprints" y 0 es "los bajó y no hay nada" — la regla pregunta
`> 0`, que es falso para los dos, así que un survey sin footprints conserva el comportamiento
viejo (misma distinción que las guardas de `OverturePlacesFetcher`). **`uso='vacante'` gana
igual**: si el catastro AFIRMA que está vacío se le cree aunque el satélite vea un edificio —
esa discrepancia es `uf_sin_declarar`/`AlturaFetcher`, no de la etiqueta. Quien agregue un
call site de `_tipo_edificacion` tiene que pasar `uf_c` y `huella`, o la parcela argentina
vuelve a salir baldía en silencio.

**Habitaciones de hoteles — IA + asistencia humana:** cuando ninguna fuente trae las
habitaciones (Cadastur 502, estimación BCI desactivada por default), hay dos caminos:
(1) **IA** — botón **"🛏️ Habitaciones IA"** / paso del pipeline (`HotelHabitacionesLLM`): Gemini
busca en la web y completa las que encuentra (marcadas **"(IA)"** en el popup).
(2) **Asistencia humana** — al terminar 🏨, si quedan hoteles **abiertos sin habitaciones**,
HotelFetcher manda un **🆘 aviso por Telegram con un link** al **reporte de incidencias**
(`/incidencias/{survey}?tipo=hotel_sin_habitaciones`; la vieja `/asistencia-hoteles/{survey}`
**redirige** ahí, así los avisos ya enviados siguen funcionando): ficha del hotel
(teléfono/dirección/situação/fuente) + carga manual del número (queda
`habitaciones_fuente='manual'`, persiste por CNPJ a re-cortes). Los que la IA no encuentra
(nombres basura de Google, etc.) caen acá. El popup del hotel muestra dirección completa.

**Reporte de incidencias (`/incidencias/{survey_id}`) — TODO lo que necesita un humano:** una
sola página donde el operador resuelve los casos que ninguna fuente puede cerrar sola. Los carga
`IncidenciasReporter` (botón **"🧾 Incidencias"** o `POST /api/surveys/{sid}/incidencias/generar`)
en la tabla `incidencias` (mig. 046). Layout igual a la ex-asistencia de hoteles (sidebar +
Leaflet, puntos del relevamiento anterior como contexto) más **chips de filtro por tipo** y
selector de estado; el link de Telegram llega con `?tipo=` preseleccionado.
**Mapa con satélite y salida a Google Maps** (estas incidencias se resuelven *mirando* la
construcción): capas base **Google satélite (default) · Esri satélite · OSM · Google mapa** —
las de Google salen sólo si hay `GOOGLE_MAPS_API_KEY` (vía `/api/config` + Leaflet.GoogleMutant)
y `maxZoom` 22 con zoom digital sobre el tile nativo. **Google es el default desde el
9-sep-2026** (pedido del operador: su imagen es más nueva y más nítida, y en z20 la de Esri
directamente no existe). Esri queda en el selector y es el **fallback**: sin API key, o si el
SDK no carga, el mapa se queda con la capa de Esri que ya estaba puesta — verificado bloqueando
`maps.googleapis.com`. ⚠ **Lo que se paga por ese default, que no se ve en el código:** (1) el
**cartel de fecha deja de informar** — Google no publica la fecha de captura por API y dice
«fecha no publicada», así que el pedido de mostrar SIEMPRE de cuándo es la imagen sólo se
cumple cambiando a Esri; (2) **Google factura por carga de mapa**, y antes sólo se instanciaba
si alguien elegía esa capa, mientras que ahora ocurre al abrir cualquier relevamiento. Las
**etiquetas de Esri acompañan sólo a su satélite** (el híbrido de Google ya trae sus rótulos y
encimarlos duplica cada nombre de calle): se apagan con cualquier otra capa y vuelven al
reelegirlo. ⚠ Ese encendido va en un `setTimeout(…, 0)` **a propósito**: mientras el control de
capas procesa su click tiene `_handlingClick` en true y se saltea el refresco de sus casillas,
así que hacerlo dentro dejaba la capa puesta con el tilde sin marcar — el control diciendo lo
contrario de lo que el mapa mostraba. ⚠ **Las capas base de los TRES mapas se crean en un solo lugar** —
`ImageryFecha.capasBase()` en `static/imagery-fecha.js`, junto al cartel de fecha— porque
estaban copiadas y hubo que corregirlas en las tres a la vez: **`maxNativeZoom` estaba en 20 y
Esri no tiene imagen en z20 en ninguna zona que relevamos**, así que pasando de z19 el mapa
quedaba **en blanco con los marcadores flotando** (reportado el 9-sep-2026 sobre el mapa del
relevamiento). No saltaba como error porque Esri responde **HTTP 200 con un tile gris que dice
«Map data not yet available»** — la falla de una fuente que contesta 200, otra vez. Medido con
la desviación estándar de los píxeles del tile del centro de cada zona (foto aérea ≈ 40-77, el
relleno gris **5,4 idéntico en las tres**): Várzea Grande, Malvinas y Hurlingham tienen imagen
hasta **z19** y nada en z20-21. Con `maxNativeZoom: 19` la imagen se ve siempre, borrosa al
final del zoom pero presente, que es lo que hace falta para confirmar una construcción. **La
capa de Google NO tiene el problema** (hace su propio upscaling y a z22 sigue mostrando foto),
por eso se queda como está. Si algún día se releva una ciudad con cobertura más fina, subir
`MAX_NATIVE_ESRI` — midiéndolo, no suponiéndolo. Botón **"🌍 Abrir en Google Maps"** sobre el mapa: abre la **misma vista** (centro +
zoom actuales) en satélite (`/maps/@lat,lng,Nz/data=!3m1!1e3`), y cada tarjeta tiene su propio
**"🌍 Ver en Google Maps"** para ir directo a ese caso (Street View del edificio). Cada tarjeta muestra
el caso y **sólo las acciones de su tipo**, y todas ofrecen **"✖ No es un problema"** (cierra con
nota, sin tocar datos). Las acciones escriben en las **tablas de override durables** para que un
re-scrape no pierda la corrección: `habitaciones` → `hoteles` + `hotel_habitaciones_manual` ·
`no_es_hotel` → helper `_descartar_hotel` (4 tablas, el mismo que usa el botón 🚫) ·
`tipo_edificacion` → `parcela_tipo_manual` · `uf` → `parcelas` (`uf_fuente='manual'`) +
**`parcela_uf_manual`** (mig. 046) · **`direccion`** → `parcelas` (`direccion_source='manual'`) +
**`parcela_direccion_manual`** (mig. 052).

**Editor ÚNICO de la ubicación (✏️ Editar ubicación) — un solo botón de guardar:** cada tarjeta
tiene **un** formulario con todo lo editable y **un** botón «💾 Guardar cambios» al final, en vez
de un mini-form por variable: **calle · número · complemento · bairro · CEP · tipo de edificación ·
UF vivienda · UF comercio · coordenada · habitaciones** (estas últimas sólo si el caso trae hotel).
Viene precargado con los valores actuales (`GET /api/parcelas/{parcela_id}`, que devuelve también
`lat`/`lng`/`ubicacion_source`) y con el origen de cada dato al pie. Los campos que se dejan igual
no se mandan y no se tocan. Un caso de altura o de UF casi siempre destapa además que la dirección
está mal rotulada, y antes no había forma de arreglarla sin entrar a la base.
**La coordenada se marca clickeando en el mapa**: el botón «📍 Marcar en el mapa» entra en modo
selección (cursor de cruz) y el click sobre el satélite planta el punto y llena lat/lng; el pin
queda arrastrable para afinar. Escribir lat/lng a mano queda como ajuste fino, no como entrada
principal — nadie tipea coordenadas mirando una foto aérea. **Gotcha de Leaflet:** el click que
cae sobre una capa interactiva **no** se propaga al mapa, y el mapa está lleno de marcadores
(incidencias + puntos del relevamiento anterior), que son justo los que uno quiere reubicar ⇒ el
modo engancha el mismo handler en cada capa mientras dura y lo desengancha al salir. Va a **tres destinos**
según qué es la ubicación del caso, en ese orden: **hotel** (`_mover_hotel`: mueve el pin,
**re-vincula la parcela** por `ST_Contains` y persiste `hotel_ubicacion_manual`, mig. 049) →
**parcela** (`centroid_lat/lng` + `ubicacion_source='manual'` + `parcela_ubicacion_manual`,
mig. 053; **no toca `geometry`**, que es el polígono del catastro) → **dirección del relevamiento
anterior** (`baseline_direcciones.lat/lng` con `geocode_source='manual'`). Eso le da acción por
primera vez a **`geocoding_dudoso`**, que mostraba el problema —el punto está a cientos de metros
de su calle— y no ofrecía forma de arreglarlo. Ojo: 16 de 20 `hotel_sin_habitaciones` **no tienen
parcela**, así que ese camino también acepta habitaciones + coordenada.
**Etiqueta y UF sin parcela:** las tarjetas que apuntan al relevamiento anterior editan la
etiqueta y las UF **de esa dirección** (`baseline_direcciones`, precargadas con
`GET /api/baseline-direcciones/{id}`). La etiqueta va a la columna propia `tipo_edificacion`
(mig. 054) y **no** a `uso`: `uso` es la clasificación funcional (`residencial`/`comercial`/
`mixto`) que consumen `_agregar_por_direccion`, la comparativa y el CSV, así que se **deriva** de
las UF resultantes con la misma regla de la importación. La corrección se ve sola en el mapa —
`/api/baselines/{id}/puntos` calcula `uf_total` de `uf_vivienda+uf_comercio`.
Cada concepto se guarda en **su** tabla de override (dirección → `parcela_direccion_manual`, tipo →
`parcela_tipo_manual`, UF → `parcela_uf_manual`, coordenada → la de arriba según el objeto,
habitaciones → `hotel_habitaciones_manual`), todo en **una sola transacción**: el "guardar" es uno
solo también del lado de los datos. Las acciones que **no** son edición de campos siguen aparte,
porque son decisiones que borran o cierran un registro: **🔒 Está cerrado · 🚫 No es hotel ·
✖ No es un problema**. La corrección de dirección va a **`parcelas` directamente** con
`direccion_source='manual'`: tiene que llegar al CSV, al CSV Operadora y al apareo contra el
relevamiento anterior — si quedara sólo en una columna secundaria, el trabajo del operador no
llegaría al entregable. `NumeroEstimator` **re-aplica** `parcela_direccion_manual` al
arrancar, así un re-scrape del BCI no la pisa (clave `(region_id, cca_code)`: la inscrição es
estable entre relevamientos, el `parcela_id` no); por el mismo motivo **SmartGIS no pisa el
centroide** cuando `ubicacion_source='manual'`. Endpoints: `GET /api/surveys/{sid}/incidencias?estado=&tipo=`
(lista + `resumen` por tipo/estado), `POST .../incidencias/generar`,
`POST /api/incidencias/{id}/resolver` (`{accion, valor, nota}`; la acción del editor único es
`ubicacion` — `direccion` se acepta como alias histórico). En los tipos de altura la tarjeta muestra **las DOS fechas**: la de la imagen sobre la que se **midió** (Google Solar) y la de la que el operador tiene **en pantalla** (`imagery_base` en el payload, vía `geo.imagery_fecha`). ⚠ No son la misma y la diferencia es enorme: Solar mide sobre **2014** en el 87% de VG y **2013** en Hurlingham, mientras el basemap de Esri que el panel usa por default es **10-sep-2025** sobre VG (0,46 m, GeoEye-1) y **13-ene-2026** sobre el conurbano (0,50 m, WorldView-2). Mostrando sólo la primera, el operador confirmaba o descartaba una construcción sin saber que estaba mirando otra época — y encima **la de pantalla es la buena**, por eso la tarjeta cierra con «mandá lo que ves». ⚠ **La fecha de la imagen se muestra en TODOS los mapas satelitales de la app, no sólo acá** (pedido del cliente, 6-sep-2026: *«siempre que muestres una imagen satelital mostrá la fecha de esa imagen»*). Hay **tres**: el del relevamiento, el del asistente de actualización —donde se **dibuja** la zona mirando el terreno— y el de incidencias. La implementación es **una sola**, `static/imagery-fecha.js` (`ImageryFecha.agregarCartel(map)` + `.refrescar(lat,lng)`), servida en `/imagery-fecha.js`, con el dato de `GET /api/imagery-fecha?lat=&lng=` → `geo.imagery_fecha`. Copiar el control en cada página sería copiarlo en tres y actualizarlo en dos. El CSS (`.imgfecha`) vive en `theme.css` y es **oscuro en los dos temas**, como el resto de los controles sobre el mapa. La fecha va **también sobre el mapa**, en un cartel abajo a la izquierda (`.imgfecha`, «📅 sep-2025 · Esri/Vantor · 0,46 m»): estas incidencias se resuelven mirando la foto, así que de qué época es no puede vivir sólo en la tarjeta. ⚠ **El cartel está atado a la CAPA, no a la zona**, y se re-dibuja con `baselayerchange`: de la capa de **Google no sabemos la fecha** (no la publica por API) y dice «fecha no publicada»; dejar el «sep-2025» fijo mientras alguien mira el satélite de Google sería peor que no poner nada. Se re-renderiza además cuando `load()` recibe `imagery_base`, porque el control se crea al armar el mapa y el dato llega después — sin eso quedaba «fecha desconocida» para siempre. La cobertura de Esri viene en bloques, así que `geo.imagery_fecha` cachea por ~5 km y se consulta **una vez por survey**, no por tarjeta; el endpoint de Esri es público, sin credencial, y ante cualquier fallo la línea simplemente no sale. Resultado VG: **139 incidencias** (55 sin declarar, 45 más alto,
28 UF imposible, 11 hoteles).

**Falsos hoteles → reclasificar a comercio (botón "🚫 No es hotel"):** Google Places a veces
devuelve un comercio con `primaryType=lodging` (dato erróneo; p.ej. "Casa Cortina", tienda de
cortinas — la Receita lo confirma comércio CNAE 4759, y no trae CNPJ para cruzarlo automático).
En el reporte de incidencias, el link **"🚫 No es hotel"** de cada tarjeta abre un selector con la
**taxonomía del cliente** (`GET /api/tipos-edificacion`, constante `TIPOS_EDIFICACION` en
`web/app.py`, espejo de `docs/TIPOS_PROPIEDAD.md`); al elegir la etiqueta (típ. `COMÉRCIO EM
GERAL`) el `POST /api/hoteles/{id}/no-es-hotel`: (1) **borra el hotel** (sale de la asistencia,
no cuenta como hotel); (2) lo guarda en **`hotel_descartado`** (mig. 043) con etiqueta +
coordenada → HotelFetcher lo **filtra** en la próxima corrida (`_cargar_descartados`/
`_esta_descartado`: por CNPJ o nombre+proximidad ≤200 m, no reaparece) y el mapa lo **dibuja
como comercio en su coordenada real** (marcador 🏪 color comercio vía
`GET /api/surveys/{sid}/comercios-marcados` + `loadComerciosMarcados`), **sin** necesitar una
parcela; (3) si tenía parcela, sella `parcela_tipo_manual` (override de máxima prioridad del
"Tipo de edificación", gana a hotel/CNPJ/catastro); (4) corrige el `rubro` `lodging`→`comercio`
del comercio homónimo cercano. Requisito del cliente: "ningún caso es ignorable" — el ex-hotel
queda **visible como comercio en su coordenada**, no solo borrado.

**Botón 🏨 Hoteles:** tilde **"Google (pago)"** para correr con/sin la fuente paga. En la
leyenda del mapa, las líneas de hotel de la taxonomía del cliente (HOTEL/MOTEL/FLAT/PENSÃO)
muestran, además del conteo de parcelas, el **total de habitaciones** de esos hoteles
(abiertos, con dato) — `loadHoteles` suma por tipo (`hotelTipoLabel`, espejo de
`_hotel_tipo_label`) y lo guarda en `map._hotelHabByTipo`, que lee el render de la leyenda.
HotelFetcher tiene un **buffer de borde** (40 m) para no perder hoteles pegados al límite del
polígono.

**Número de puerta estimado (🔢) — toda dirección sale con número:** las parcelas que el catastro
dejó sin altura (`numero` en `0` o vacío) reciben un número **inferido** por `NumeroEstimator`
(ver su fila arriba). Regla del cliente (2026-07-28): *"todas las direcciones tienen que tener
número; si la parcela viene por catastro —que es lo más seguro que tenemos— usá un estimado, y lo
que no se pueda o sea poco confiable, cargalo como incidencia"*. Entonces:
- **La dirección de los dos CSV usa el estimado** cuando el municipio no declaró el número y la
  confianza llega a **`_NUMERO_CONF_MIN` = 0,4** (constante en `web/app.py`, espejada en
  `IncidenciasInput.numero_conf_min`; **si se cambia una hay que cambiar la otra**, o quedan
  parcelas sin número en el CSV y sin incidencia que las reclame). El corte en 0,4 deja afuera
  justo las **extrapolaciones** más allá del último ancla, que es donde el estimador mide peor.
- **`parcelas.numero` sigue sin tocarse**: la elección de cuál sale es del export. El crudo del
  municipio queda visible en `DSC_LOGRADOURO_NO` y el inferido en sus columnas propias
  (**Número estimado / método / confianza**), así se audita cuál se usó en cada fila. En el mapa
  se sigue marcando **"≈ N est."**.
- **Lo que no llega al piso de confianza va al panel** como `numero_faltante`. La tarjeta aclara
  que **la ubicación NO está en duda** —inscrição, polígono, calle y CEP vienen del catastro— y
  que lo único que falta es el rótulo; si hay una estimación floja, la muestra como punto de
  partida con su confianza. Sin esa aclaración el operador sale a verificar una ubicación que ya
  es dato del municipio.
- Reparto en VG: **493** con número del municipio · **39** con estimado · **33** a incidencias.

**CSV del relevamiento:** export único **⬇ CSV** (todas las parcelas del survey; se quitó el
"CSV Consolidado" y el botón "🔁 Sub-zona"). Columnas extra: **`DSC_NOME_DO_IMOVEL`**
(nombre del comercio/hotel) y **`DSC_LOGRADOURO_NO`** (número de la dirección).

**Comentarios del cliente (sugerencias/correcciones sobre direcciones relevadas):** el
cliente (y el operador) puede dejar comentarios sobre **una parcela relevada** — uno de los
círculos de color del mapa. Se crean y se leen en el **mismo popup de detalle de la
parcela** (botón "💬 Comentar" dentro del popup → texto). Se guardan en la tabla
`comentarios_cliente` (migración 015: `parcela_id` obligatorio en la práctica, POINT 4326
en el centroide de la parcela, texto, `autor_rol`, `estado` pendiente/resuelto). Es la
**única escritura permitida al rol cliente** (excepción explícita en el middleware de
auth); el backend valida que la parcela pertenezca al survey. Las parcelas comentadas
muestran un pin 💬 (ámbar=pendiente, verde=resuelto) que al clickearlo abre el popup de la
parcela. Cada comentario nuevo dispara un **aviso por Telegram al operador** (región,
dirección de la parcela, coordenadas y texto). El operador gestiona desde la misma sección
del popup: ✔ resolver / ↩ reabrir / 🗑 eliminar. Endpoints:
`GET|POST /api/surveys/{id}/comentarios` (POST con `parcela_id`+`texto`),
`POST /api/comentarios/{id}/estado`, `DELETE /api/comentarios/{id}`.

**Visibilidad en vista cliente (tilde "👁 Cliente"):** cada tarjeta de la lista del
operador tiene un tilde que controla si ese relevamiento se muestra en la vista
cliente (raíz `/`). `surveys.visible_cliente` (migración 014, default `true`); el rol
cliente solo recibe los visibles (filtro server-side en `GET /api/surveys`; toggle:
`POST /api/surveys/{id}/visibilidad`, solo operador).

**Habitantes por manzana (opción adicional):** en el detalle de cada relevamiento hay una
sección aparte **"👥 Habitantes por manzana"** con un botón **"▶ Estimar habitantes"** que
corre `DasymetricPopulation` in-process y muestra una tabla por manzana (Habitantes ≈ ·
rango · UF Viv · UF Com · Parcelas) con total y **fecha de estimación**. Es **secundaria**
al relevamiento (menos exacta), claramente marcada como tal. Endpoints:
`POST /api/surveys/{id}/dasimetrico` (correr) y `GET /api/surveys/{id}/manzanas` (leer).

**Formato del CSV (web export):** la primera columna es la **Dirección completa**
(calle + número + complemento); siguen **Unidad**, **Código Unidad**, **Uso**,
**UF Vivienda**, **UF Comercio**, y de ahí en adelante el resto de la información de la
parcela. Sin dirección → `(sin dirección)`.

**Expansión por unidad (Brasil/BCI):** para parcelas con **más de una unidad** (edificios
/ lotes con varias casas conjugadas) el CSV **no pone el conteo de UF en una fila**, sino
**una fila por unidad** repitiendo la dirección completa (con su complemento) e
identificándola con **Unidad** = `Unidade N` (1..N del BCI) + **Código Unidad** (código de
unidad único del BCI). Cada fila expandida lleva su propio uso, UF (1 en vivienda o
comercio según el uso de esa unidad), área construida y suma al total de la parcela. Las
parcelas de una sola unidad (incluidos los departamentos reales, que en el catastro de VG
son cada uno su propia inscrição con su complemento `ED/BLOCO/APTO`) quedan como **una fila
normal** (columnas Unidad/Código vacías). Las unidades se guardan en `parcela_unidades`
(migración 020) que llena `BCIParser` — sólo persiste parcelas con >1 unidad; **NO** cambia
`parcelas` (la web/KPIs/mapa siguen mostrando el conteo). La expansión es **sólo de este
CSV** (no del CSV Operadora ni del consolidado).

**El entregable es POR CLIENTE, no por país:** Brasil y Argentina van a clientes distintos,
así que el formato de entrega no puede estar clavado en el código. Dos registries en
`web/app.py`, y sumar un cliente nuevo es agregarles una entrada — no tocar lógica:
- **`_BASELINE_PERFILES`** (import del relevamiento anterior): cada cliente entrega su CSV
  con SUS nombres de columna. El perfil **no se pide al operador ni se deduce del país** —al
  importar el país todavía no se conoce, se detecta geocodificando la ciudad, que sale de ese
  mismo CSV— sino que **se detecta de los headers**, eligiendo el que más obligatorias
  matchea. Definidos: `BRA` (operadora, `DSC_ENDERECO_COMPLETO`/`COD_UF`/`NUM_CEP`…) y `ARG`
  (`DIRECCION`/`PROVINCIA`/`CODIGO_POSTAL`… — en Argentina no hay UF ni CEP). `_norm_header`
  trata `_`/`-` como espacio, así `CODIGO_POSTAL` y `Código Postal` son la misma columna.
  Ojo: **`sigla_uf` sólo conoce estados brasileros** y devuelve `''` para el resto; fuera de
  Brasil se conserva el valor original o la provincia se pierde (y el geocoding la necesita).
- **`_EXPORT_PERFILES_CLIENTE`** (salida): formato de entrega propio de cada cliente. Definidos
  `BRA` (base de logradouros) y `ARG` (base de calles). Cada entrada trae, además de las dos
  claves de UI (`etiqueta`/`descripcion`, **las únicas que viajan al front** — las filtra
  `_perfil_cliente_ui`), tres internas: **`layout`** (qué generador se usa cuando el survey NO
  tiene baseline), **`tipos_uso`** (cómo se rotula una unidad de vivienda/comercio en el idioma
  del cliente: `RESIDENCIAL`/`COMERCIO EM GERAL` vs `RESIDENCIAL`/`COMERCIAL`) y
  **`cod_operadora`**, y una cuarta **opcional `plano`** (hoy sólo `BRA`): el estándar de planos
  del cliente. Con `plano` definido, `GET /export/dxf` sale en **su** formato (`DXFEntrega`,
  bloques SDU/MDU sobre su mapa base) y el front pide antes el ID de célula; sin `plano`, sale el
  dibujo interno de `DXFExport`. **Es un solo botón en los dos casos.** El front decide con
  `export_cliente` / `export_plano` del payload del survey (no con `country_code === 'BRA'`), y
  `GET /api/surveys/{id}/export/perfiles` dice qué aplica. **El CSV genérico no depende del país.**

**CSV Operadora (perfil de cliente `ARG`):** mismo botón "⬇ CSV Operadora" y mismo endpoint que
Brasil; cambia el layout. Columnas: `COD_OPERADORA`, `LOCALIDAD`, `PROVINCIA`, `BARRIO`,
`TIPO_CALLE`/`NOMBRE_CALLE` (descomposición de `calle` — `agents/calle_ar.py`, el equivalente
argentino de `logradouro_br.py`: en AR la vía casi nunca trae tipo —"Arturo Jauretche"— y cuando
lo trae viene abreviado —"Av. Vergara", "Pje. San Martín"—; si el primer token no es un tipo
reconocido, `TIPO_CALLE` queda vacío y el texto va **entero** a `NOMBRE_CALLE`), `CODIGO_POSTAL`,
`NUMERO`, `DIRECCION`, `TIPO_INMUEBLE`, `UF_VIVIENDA`, `UF_COMERCIO`. ⚠ **Una fila por UNIDAD
FUNCIONAL** (pedido del cliente, 16-sep-2026), no por dirección: es un inventario de unidades, así
que un lote con 3 viviendas sale en **3 filas** con la misma dirección y `UF_VIVIENDA=1` cada una,
y la parcela **sin UF declarada emite igual su fila** (0/0 y el `uso_principal` del catastro). De
ahí la invariante: **el archivo nunca tiene menos filas que parcelas relevadas**. Antes agrupaba
por dirección y sumaba la UF, y como el 78% de las parcelas de PBA sale `S/N` —ARBA no publica el
número y el estimado no llega al piso de confianza— **todas las de una misma calle colapsaban en
UNA fila**: Merlo daba **4.486 filas para 94.540 parcelas**; ahora da 102.284. El layout brasilero
no lleva UF y sigue siendo una fila por dirección.
- **Los nombres de columna son los del contrato de import `ARG`** (`_BASELINE_PERFILES`) a
  propósito: así el entregable se puede **volver a importar como baseline** del relevamiento
  siguiente sin traducir nada. Por eso `TIPO_INMUEBLE` sigue la MISMA regla que
  `_agregar_por_direccion` al importar (residencial → vivienda, resto → comercio):
  `MIXTO` si hay UF de las dos, si no `COMERCIAL`/`RESIDENCIAL`; **sin UF** no hay unidad que
  clasificar y sale el `uso_principal` del catastro (vacío si es `sin_datos`).
- **`LOCALIDAD`/`PROVINCIA` se completan desde la REGIÓN**: ARBA/IDERA no las publican por
  parcela (en Hurlingham las 441 vienen en NULL) y el entregable no puede salir con esas columnas
  vacías. `_localidad_provincia_region` las resuelve **una sola vez por región** por
  reverse-geocoding del centroide (`geo.detect_localidad_provincia`, Nominatim gratis) y las
  cachea en memoria; el respaldo si el reverse falla es el nombre de la región. El reverse **sólo
  se dispara si falta alguna** — donde el catastro sí las trae (el BCI) no se paga, y es lo único
  de este export que sale a la red. `BARRIO` y `CODIGO_POSTAL` quedan **vacíos**: no hay fuente.
- Medido en Hurlingham: 441 parcelas → **327 filas**, UF 570/53 (idéntico al KPI de la web), 39
  filas con `TIPO_CALLE` (todas "Avenida Gobernador Vergara"), 4 sin `TIPO_INMUEBLE` (UF 0/0).

**CSV Operadora (perfil de cliente `BRA`):** botón "⬇ CSV Operadora" en el
detalle de cada relevamiento (vistas cliente y operador), visible si el país tiene perfil.
Endpoint `GET /api/surveys/{id}/export/csv-operadora`. Layout de base de logradouros de
operadora: `COD_OPERADORA` (=858 fijo), `NOME_LOCALIDADE`, `UF`, `BAIRRO`,
`BAIRRO_ABREVIADO` (vacío), `NOME_TIPO_LOGR`/`NOME_TITULO`/`PREPOSICAO`/
`NOME_OFICIAL_LOGR` (descomposición heurística de `calle` —
`agents/logradouro_br.py`), `NOME_LOGR_ABREV` (vacío), `CEP`, `NUMERO`,
`CEP_UNICO` (='N' fijo), `CODIGO_LOGRADOURO` (código municipal del logradouro que
BCIParser extrae del PDF — migración 016; vacío para parcelas parseadas antes),
`COD_LOG_PARA` (vacío), `BASE` (vacío, sin valor definido aún). **Una fila por
dirección completa única** (calle+número+CEP+bairro deduplicados — varias parcelas con
la misma dirección colapsan en un registro), ordenado por calle y número; las parcelas
sin calle se excluyen.

**Cuando el survey tiene baseline, el export usa el layout PROPIO del cliente** (las 65 columnas
de su CSV, en su orden) y completa **todo lo que el relevamiento permite inferir** — el resto
queda en blanco a propósito. Este camino **no es de Brasil**: manda el header del CSV que el
cliente importó, en cualquier país; lo único que sale del perfil es cómo rotular la unidad
(`tipos_uso`) y el respaldo de ciudad/provincia. Los `_set(...)` de columnas `DSC_*`/`COD_*` son
**no-op** si el layout del cliente no las tiene. De 7 columnas con dato se pasó a **24**:
- **Constantes de la base**, derivadas del CSV importado con `_constantes_baseline`: si una
  columna vale lo mismo en las 673 filas del cliente (`COD_OPERADORA`=858, `COD_IBGE`=5108402,
  `DSC_REGIONAL`, `DSC_CLUSTER`, `DSC_SUBCLUSTER`, `COD_CIDADE`, `COD_BASE`, `DSC_HEADEND`) no es
  dato de una dirección sino **identidad de la base**, y se reproduce. **No hay nada hardcodeado**:
  otro cliente/ciudad trae otras constantes y salen solas.
- **Del relevamiento (BCI/catastro):** `DSC_LOGRADOURO_NO` (número, con el estimado — ver arriba),
  `COD_TIPO_LOGRADOURO`/`DSC_TIPO_LOGRADOURO`/`DSC_LOGR_COMPLETO` (de `descomponer_logradouro`; la
  **abreviatura sale del vocabulario del propio cliente** vía `_vocabulario_tipo_logradouro`:
  RUA→R, AVENIDA→AV, TRAVESSA→TV, ROTULA→ROT, BECO→BC), `COD_TIPO_EDIFICACAO` (UNICO/MULTIPLO
  según las unidades que el BCI declara en `parcela_unidades`), y
  `DSC_IMOVEL_TIPO_COMPLEMENTO1..4`/`..._TEXTO_...` (de `partes_unidad`, que parte la unidad del
  complemento en pares tipo/valor con su vocabulario: QD, LT, BL, CASA, SALA, LJ, APT).
- **Se dejan vacías a propósito** (`_OPERADORA_NO_INFERIBLE`) las que afirman **estado** de una
  dirección concreta —de red, técnico o comercial (`DSC_STATUS_*`, `DSC_SITUACAO_*`,
  `QTD_CAPACIDADE_NODE`, `IND_BLOQUEIO_*`)— y las que son **identificadores de la operadora**
  (`COD_HP`, `COD_IMOVEL`, `NUM_CONTRATO`, `COD_BAIRRO`, `COD_LOGRADOURO`, `COD_TIPO_IMOVEL`,
  `COD_NODE`, `COD_CELULA`). Aunque sean constantes en el CSV importado: de una dirección nueva
  no sabemos si su nodo está activo ni si tiene venta liberada, y sus códigos los asigna la
  operadora. Ojo `COD_LOGRADOURO`: el del cliente es **su** código (93503), no el municipal que
  trae el BCI (120) — mismo nombre, otro espacio de códigos. Y `NUM_UTM` **es por nodo, no por
  dirección** (medido: 673 filas comparten 104 valores, uno por nodo), así que tampoco se llena
  con el centroide de la parcela.

**Comparativa con relevamiento anterior (📊):** cada relevamiento tiene en su detalle un
selector **"Comparar con…"** que ofrece (a) los surveys anteriores de la misma región —
incluidos los archivados — y (b) los **baselines importados** (el CSV del relevamiento
anterior del cliente, subido con **columnas de nombre fijo** —ver abajo—; Excel debe guardarse
como CSV antes — no hay openpyxl). El resultado muestra KPIs de delta (UF viv/com antes→ahora,
nuevas/cambiaron/desaparecidas, Δhabitantes estimado por hab/domicilio del censo), pinta
el mapa por estado (verde=nueva, ámbar=cambió, gris=igual; desaparecidas en tabla) y
exporta **CSV Comparativa**. Matching: entre surveys va por `cca_code` (exacto) con
dirección como fallback; contra baseline va por dirección normalizada
(`agents/direccion_norm.py`: tipos de vía/títulos canonicalizados ES+PT, complementos
recortados) exacta + fuzzy difflib (≥0.78, misma altura). Endpoints:
`GET /api/surveys/{id}/comparativa/opciones`, `GET …/comparativa?contra_tipo&contra_id`,
`GET …/export/csv-comparativa`, `POST …/baselines/preview`, `POST …/baselines`,
`DELETE /api/baselines/{id}`. Agente: `comparativa_reporter` (también por RPC).

**Crear como "actualización" (sobre el CSV anterior geocodificado):** el formulario "Nueva
zona" tiene un toggle **⦿ Nueva zona / ◯ Actualización de un relevamiento anterior**. En
modo *actualización* el operador sube el **CSV del relevamiento anterior** (sin coordenadas).
**Ya NO hay mapeo manual de columnas:** el CSV debe traer las columnas con el nombre exacto
del **perfil de su cliente** (case/acento-insensible, `_`≡espacio), y el backend detecta el
perfil por los headers y las resuelve solo (`_resolver_columnas` + `_BASELINE_PERFILES` en
`web/app.py` — ver **entregable por cliente** más arriba). Si falta una **obligatoria**, el
import se **rechaza** nombrándola y nombrando el formato detectado (no crea región ni
baseline). Contrato del perfil **`BRA`** (el `ARG` es el mismo en español —`DIRECCION`,
`LOCALIDAD`, `PROVINCIA`, `CODIGO_POSTAL`, `TIPO_INMUEBLE`— con `BARRIO`/`ESTADO_CONTRATO`/
`NODO` opcionales):
- **Obligatorias:** `DSC_ENDERECO_COMPLETO` (dirección), `DSC_CIDADE` (ciudad), `COD_UF`
  (estado/UF — acepta sigla `MT`, código IBGE `51` o nombre `Mato Grosso` vía `sigla_uf`),
  `NUM_CEP` (CEP — señal de **máxima precisión** en Brasil, va a geocodebr + texto de
  Nominatim/Mapbox/Google), `DSC_TIPO_IMOVEL` (tipo de inmueble → deriva UF viv/com).
- **Opcionales:** `DSC_BAIRRO`, `DSC_STATUS_CONTRATO`, `COD_NODE`.

La **ciudad sale siempre de `DSC_CIDADE`** (ya no hay campo manual): `_aplicar_ciudad_baseline`
rellena las filas vacías con la predominante y rechaza si no hay ninguna. Esa ciudad detecta el
país. El `mapeo_d` interno resuelto se sigue guardando en `baselines.mapeo` (lo usa la
re-exportación del CSV Operadora). El **mismo contrato de columnas** rige el import de baseline
para comparar (`POST …/baselines`). El wizard muestra el contrato y valida ✓/✗ por columna antes
de habilitar el botón. Al confirmar, el backend crea la región + persiste el baseline y
lanza `BaselineGeocoder` en background para **geocodificar cada dirección**
(agregando la ciudad de su fila a cada consulta). **Mientras geocodifica, el wizard muestra
un log en vivo con fecha/hora de cada paso** (panel "🕓 Detalle en vivo"): los logs del
geocoder se taggean al `baseline_id` (thread-local `_thread_job_id`) y el front los pollea
en `GET /api/baselines/{id}/activity?since=` además de la barra de progreso — así el operador
ve qué fuente está usando (geocodebr paso 0, progreso cada 50, interpolación, "listo"), si
quedó trabado o el detalle textual de un error. Cuando termina, el wizard **grafica los puntos en un mapa** — el relevamiento anterior se
dibuja como **cuadrados grises con la cantidad de UF en número** — y el operador **dibuja
in-app** (Leaflet-Geoman) el polígono de la **nueva zona** (sector) sobre ellos, mientras
sigue viendo todo el relevamiento viejo. Ese polígono queda como `regions.zone_geojson` (la
nueva zona a relevar) y se crea el survey en `stopped`, listo para ▶ Iniciar — se comporta
como cualquier relevamiento normal.

**Definir la zona por CALLE + RANGO DE ALTURAS (modo alternativo a dibujar):** tras
geocodificar, el wizard ofrece dos modos: "⬚ Dibujar zona" (el de arriba) y **"🛣️ Por calle +
rango (autodetectado)"**. En el segundo, `GET /api/baselines/{id}/calles`
(`_detectar_calles_baseline`) agrupa el relevamiento anterior por calle normalizada
(`agents/direccion_norm.normalizar_calle`) y saca el **rango de numeración** (min/max), con el
**tope extendido** (+20%, mín +50) para captar obra nueva. El operador edita esa tabla
(rangos, excluir/agregar calles) y **previsualiza** la zona (`POST …/calles/preview`) →
`POST …/crear-survey-calles` construye el **polígono de descarga** (`_poligono_de_calles`).
**Garantiza, por CADA dirección, su CUADRA**: un bloque de **100 m de largo × 40 m de ancho**
(±50 m sobre el eje real de la calle, ±20 m a cada lado) orientado según el eje OSM; la unión
da el corredor (calles densas → segmento continuo; dirección aislada → igual su cuadra).
Reusa el **mismo eje OSM cacheado** que el geocoding (`baseline_interp._osm_geometrias` +
`_stitch`: cosido y sin carriles duplicados; caché `calle_geometria` mig. 041 por ciudad/calle,
clave = `calle_norm` recomputado) → consistente y sin re-consultar Overpass si la ciudad ya está
cacheada. Suma un **blob de garantía** de 20 m por punto (si el geocode cae a >20 m del eje no
queda afuera). SmartGIS baja por **intersección**, así el corredor fino agarra las parcelas de
las dos veredas. Queda como `regions.zone_geojson` y guarda la lista en
**`surveys.scope_calles`** (JSONB, migración 040). **La zona autogenerada es EDITABLE**: el
wizard la muestra en un mapa con Geoman (mover vértices, sumar/quitar polígonos) y `crear-survey-calles`
acepta `zone_geojson` (el polígono ajustado) como override. El relevamiento baja por ese polígono y,
**ya con las direcciones (BCI)**, el agente **`ScopeCallesFilter`** (rpc `scope_calles_filter`,
paso del `VGPipelineRunner` tras BCIParser) **borra las parcelas cuya calle no esté en el scope
o cuyo número quede fuera del rango** (conserva las de calle NULL). Así el alcance es **estricto
por calle+altura, no por polígono dibujado**. Ver memoria [[project_scope_calles]].

**Comparación viejo/nuevo sobre el mapa:** el survey
queda vinculado al baseline (`surveys.baseline_id`, migración 024); el **mapa del survey
grafica el relevamiento anterior por debajo** de las parcelas nuevas (pane z-index 350 < 400)
como **marcadores blancos con borde violeta**: un marcador por ubicación (agrupado por
coordenada). Punto con UNA dirección → cuadrado con su UF; punto con VARIAS direcciones
(el geocoding gratuito colapsa números de la misma calle, o varias unidades de una dirección)
→ círculo con la **cantidad de direcciones**; al clickear, la(s) **dirección(es)
completa(s)** (`direccion_raw`) con su UF. Las columnas del CSV anterior son fijas (ver el
contrato arriba: `DSC_ENDERECO_COMPLETO`/`DSC_CIDADE`/`COD_UF`/`NUM_CEP`/`DSC_TIPO_IMOVEL`).
**La UF se deriva del tipo de inmueble (`DSC_TIPO_IMOVEL`) agregando por dirección**
(`_agregar_por_direccion`): cada entrada residencial cuenta 1 vivienda, el resto
(comercial/otros) 1 comercio — así una dirección con N unidades suma su UF. Endpoint de los puntos:
`GET /api/baselines/{id}/puntos`. El CSV anterior queda
**auto-vinculado como baseline** de la región, así "Comparar con…" lo ofrece sin reimportar.
El país se autodetecta geocodificando unas pocas direcciones (necesario para sesgar el
geocoding); en Brasil se completa `municipio_codigo` del centroide del polígono. Endpoints:
`POST /api/actualizaciones/preview`, `POST /api/actualizaciones/preparar`,
`GET /api/baselines/{id}/geocoding` (poll de progreso),
`POST /api/baselines/{id}/crear-survey`.

**Relevamientos parciales (🔁 Sub-zona):** para re-relevar SOLO una parte de una región
ya relevada, el botón "🔁 Sub-zona" del detalle (operador) sube un polígono GeoJSON y
crea un **survey nuevo sobre la misma región** con `surveys.subzona_geojson` (migración
018; `POST /api/surveys/{id}/parcial`, valida que la sub-zona toque la zona de la
región). **Todos los fetchers que filtran por zona (SmartGIS, VGBCI, SaltaCatastro,
ARBA carto/cadastral, GooglePlaces) prefieren la subzona del survey** vía
`COALESCE(s.subzona_geojson, r.zone_geojson)` — no hay que pasar nada extra, solo el
`survey_id`. Los PDFs BCI compartidos se reutilizan. El survey grande queda intacto y
después se comparan con la comparativa. La tarjeta del parcial lleva badge "sub-zona"
y su mapa muestra el polígono de la sub-zona.

**CSV Consolidado (por región):** botón "⬇ CSV Consolidado" en el detalle
(`GET /api/regions/{region_id}/export/csv-consolidado`): combina TODOS los surveys de
la región (completos, parciales y archivados) tomando **el dato más reciente de cada
parcela** (identidad: `cca_code` → clave de dirección → id). Los surveys nunca se
pisan; la consolidación es una vista de lectura. Columna "Relevado el" con la fecha
del survey que aportó cada fila.

**Los relevamientos NUNCA se borran — se archivan (📦):** requisito del cliente: el
relevamiento anterior siempre debe quedar para comparar. El botón de la tarjeta archiva
(`surveys.archivado`, migración 017; `POST /api/surveys/{id}/archivar`): sale de la lista
(sección plegable "📦 Archivados" del operador) pero sigue en la DB y en el selector de
comparativa. El `DELETE /api/surveys/{id}` físico solo se permite sobre surveys YA
archivados (doble paso, doble confirmación en la UI). El cliente nunca ve archivados.

**UF exacta vs estimada:** la web siempre muestra la cantidad de UF de vivienda y comercio.
Cuando la UF es **estimada** (cualquier `parcelas.uf_fuente` ≠ `bci`) la marca con badge
`est.` y prefijo `≈` en los KPIs, y el popup de cada parcela detalla el origen
(`exacto (BCI)` / `estimado (OSM/proxy/por uso)`). **Al pasar el cursor sobre el KPI de UF
o sobre la línea de origen del popup, un tooltip explica cómo se estimó.** El CSV incluye
la columna **UF Fuente**.
`bci`=exacto (BCIParser, Brasil); `osm`/`proxy`/`uso`=estimado (UnidadesEstimator).

**Establecimientos (1 entidad sobre N parcelas):** cuando una fábrica/colegio/iglesia/galpón
ocupa varias parcelas catastrales, `EstablecimientoAgrupador` las agrupa en la tabla
`establecimientos` y el conteo de UF de la web/CSV/reporter cuenta el establecimiento por la
UF de su **parcela más desarrollada** (no la suma de sus miembros). Así una fábrica sobre 6
lotes de 1 UF cuenta 1, pero una parcela con varias UF reales (`uf_comercio=5`) NO se colapsa.
Las parcelas miembro conservan sus datos y quedan vinculadas por `parcelas.establecimiento_id`;
en el mapa el popup las marca como "parte de establecimiento". El CSV trae las columnas
**Establecimiento (tipo)** y **(nombre)**.

**Origen de los datos (data lineage):** el relevamiento final deja registrado de dónde
salió cada dato, en 4 columnas de origen por parcela (todas exportadas en el CSV de la web):
- `fuente_parcela` (col **Fuente**) — quién aportó la parcela/geometría (smartgis_vg, arba_carto,
  salta_idemsa/idesa, sigef_onr, catastro…).
- `direccion_source` (col **Fuente dirección**) — origen de la dirección (bci_pdf, google_geocode,
  osm, nominatim, ibge, catastro).
- `uf_fuente` (col **UF Fuente**) — origen del conteo de UF (bci/osm/proxy/uso/google).
  `google`=GooglePlacesFetcher (conteo real de comercios; autoritativo para `uf_comercio`).
  `shopping_min`=piso mínimo de `ParcelaCategoria` (ver más abajo, ningún fuente gratuita
  da el conteo real de locales de un shopping).
- `uso_fuente` (col **Uso Fuente**, migración 009) — qué agente clasificó `uso_principal`:
  `bci`=BCIParser, `cpua`=SaltaZonificacionFetcher, `sigsa`=SaltaRegistroFetcher,
  `rentas`=SaltaRentasFetcher, `clasificador`=UsoClassifier, `google`=GooglePlacesFetcher
  (parcela con comercio → comercial/mixto). NULL = sin determinar (datos previos
  a la migración).

**Precedencia de fuentes (obligatorio al escribir `parcelas`):** varias etapas escriben las
MISMAS columnas y **corren más de una vez** (SmartGIS es resumible, BCIParser es la red de
seguridad y se re-corre sobre regiones ya terminadas). Sin guarda explícita gana la última
corrida aunque su dato sea peor, y el `*_fuente` queda **mintiendo** — porque el agente
actualiza el valor pero no siempre el sello. Reglas:
- `COALESCE(:nuevo, viejo)` **NO alcanza**: sólo protege contra el NULL, no contra el dato peor.
  Si tu agente puede correr después de otro que escribe esa columna, poné
  `CASE WHEN <sello> IN (…) THEN <viejo> ELSE … END`.
- **`manual` nunca se pisa** (corrección del operador desde el panel de incidencias: es lo único
  irreconstruible). Para `uf_*` tampoco `cadastur`/`google`/`shopping_min`, que son posteriores
  al BCI y más específicos para su campo.
- El que cambia un valor tiene que actualizar **su sello en la misma sentencia**.
- Para detectar un pisado silencioso, buscar filas donde el sello dice una fuente y el texto
  tiene la huella de otra (erratas, espaciado, formato). Ver memoria
  `project_precedencia_fuentes_parcela`.

**Registro de ingresos:** cada intento de login (OK o fallido) queda en `/opt/scrapitero/logs/ingresos.log` (fecha UTC · IP · rol/`fallido` · user-agent; nunca la contraseña). No rota a propósito: el access log de uvicorn se pierde con journald/syslog. Override: `SCRAPITERO_INGRESOS_LOG`.

**Levantar el servidor:**
```bash
cd /opt/scrapitero
source .venv/bin/activate && export $(cat .env | grep -v DB_HOST | xargs) && export DB_HOST=localhost
uvicorn scrapitero.web.app:app --host 0.0.0.0 --port 8765
```

## Stack
- Python 3.12, venv en `/opt/scrapitero/.venv`
- PostgreSQL+PostGIS en Docker (`scrapitero_db`), accesible en `localhost:5432` desde el host
- Hermes Agent en Docker (orquestador de producción), Python 3.13
- Web: FastAPI + uvicorn en puerto 8765
- Repo: github.com/Meter0r0/Scrapitero
