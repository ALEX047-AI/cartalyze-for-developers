"""Декларативное описание источников Cartalyze Research Dataset 1.0.

Каждая запись — один исходный файл (raw/...). Поля:
  id, kind ('http' | 'overpass' | 's2_window'), url/query, raw (путь относительно корня набора),
  publisher, title, map_date, edition, license, attribution, redistribution
  ('allowed' — можно класть в пакет поставки; 'allowed_with_conditions' — можно при соблюдении
  условий лицензии (атрибуция/share-alike); 'reference_only' — только ссылка на источник), area, notes.
"""
from __future__ import annotations

HTMC = 'https://prd-tnm.s3.amazonaws.com/StagedProducts/Maps/HistoricalTopo/GeoTIFF'
HTMC_LICENSE = 'Public domain (U.S. Government work, USGS)'
HTMC_ATTR = 'Courtesy of the U.S. Geological Survey, Historical Topographic Map Collection (HTMC)'
HTMC_ACCESS = 'https://tnmaccess.nationalmap.gov/api/v1/products?datasets=Historical%20Topographic%20Maps'

# Квадрангл 7,5′ (границы рамки в NAD27, градусы) и целевая CRS (NAD27 / UTM, тот же датум)
AREAS = {
    'tempe': {'title': 'Tempe, AZ (USGS 7.5′ quadrangle)', 'bbox_nad27': [-112.0, 33.375, -111.875, 33.5],
              'epsg_utm_nad27': 26712, 'epsg_utm_wgs84': 32612, 'utm_zone': 12,
              'buildings_bbox': [-111.950, 33.405, -111.915, 33.435]},
    'los_alamitos': {'title': 'Los Alamitos, CA (USGS 7.5′ quadrangle)',
                     'bbox_nad27': [-118.125, 33.75, -118.0, 33.875],
                     'epsg_utm_nad27': 26711, 'epsg_utm_wgs84': 32611, 'utm_zone': 11,
                     'buildings_bbox': [-118.085, 33.790, -118.055, 33.815]},
}


def _htmc(id_, area, state, fname, map_date, edition, notes=''):
    return {'id': id_, 'kind': 'http', 'area': area, 'url': f'{HTMC}/{state}/{fname.replace(" ", "%20")}',
            'raw': f'raw/usgs_htmc/{fname.replace(" ", "_")}', 'publisher': 'U.S. Geological Survey',
            'title': f'USGS 1:24000 topographic quadrangle, {map_date}', 'map_date': map_date,
            'edition': edition, 'format': 'GeoTIFF (JPEG-in-TIFF, YCbCr, tiled)',
            'license': HTMC_LICENSE, 'attribution': HTMC_ATTR, 'redistribution': 'allowed',
            'catalog': HTMC_ACCESS, 'notes': notes}


SOURCES = [
    _htmc('usgs_tempe_1952', 'tempe', 'AZ', 'AZ_Tempe_313677_1952_24000_geo.tif', '1952',
          '1952 (исходное издание), отпечаток с штампом USGS File Copy 12.11.1957',
          'Каталог TNM: «Tempe, AZ 1952», scan id 313677'),
    _htmc('usgs_tempe_1967', 'tempe', 'AZ', 'AZ_Tempe_313679_1958_24000_geo.tif', '1967',
          '1952, photorevised 1967 (в каталоге TNM датирован 1958; дата фотообновления — по зарамочному оформлению)',
          'Каталог TNM: «Tempe, AZ 1958», scan id 313679; изменения фотообновления напечатаны пурпурным'),
    _htmc('usgs_tempe_1982a', 'tempe', 'AZ', 'AZ_Tempe_313682_1952_24000_geo.tif', '1982',
          '1952, photorevised 1982 (отпечаток A)', 'Каталог TNM: «Tempe, AZ 1952», scan id 313682'),
    _htmc('usgs_tempe_1982b', 'tempe', 'AZ', 'AZ_Tempe_313684_1952_24000_geo.tif', '1982',
          '1952, photorevised 1982 (отпечаток B, штамп поступления в архив 31.10.2002)',
          'Каталог TNM: «Tempe, AZ 1952», scan id 313684. То же издание, что 1982a, другой экземпляр/скан — '
          'контрольная пара «без изменений»'),
    _htmc('usgs_losalamitos_1950', 'los_alamitos', 'CA', 'CA_Los Alamitos_292536_1950_24000_geo.tif', '1950',
          'Edition of 1950', 'Каталог TNM: «Los Alamitos, CA 1950», scan id 292536'),
    _htmc('usgs_losalamitos_1964', 'los_alamitos', 'CA', 'CA_Los Alamitos_292538_1964_24000_geo.tif', '1964',
          '1964 (SE/4 Downey 15′ quadrangle)', 'Каталог TNM: «Los Alamitos, CA 1964», scan id 292538'),
    # --- Негеопривязанные сканы (Wikimedia Commons, PCL Map Collection UT Austin) ---
    {'id': 'commons_mesa_1915', 'kind': 'http', 'area': 'tempe',
     'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4b/Mesa_1-62%2C500_1915_-_PCL_Map_Collection_-_pclmaps-topo-az-mesa-1915.jpg',
     'page': 'https://commons.wikimedia.org/wiki/File:Mesa_1-62,500_1915_-_PCL_Map_Collection_-_pclmaps-topo-az-mesa-1915.jpg',
     'raw': 'raw/commons/Mesa_1-62500_1915_PCL.jpg', 'publisher': 'U.S. Geological Survey (скан: Perry-Castañeda Library Map Collection, University of Texas at Austin; размещено на Wikimedia Commons)',
     'title': 'Mesa, Arizona 1:62,500 topographic sheet, 1915', 'map_date': '1915', 'edition': '1915',
     'format': 'JPEG (без геопривязки)', 'license': 'Public domain (U.S. Government work); на Commons: «Public domain»',
     'attribution': 'U.S. Geological Survey; scan courtesy of the University of Texas Libraries (PCL Map Collection), via Wikimedia Commons',
     'redistribution': 'allowed', 'catalog': 'https://maps.lib.utexas.edu/maps/topo/arizona/',
     'notes': 'Лист 15′ Mesa; квадрангл Tempe 7,5′ — его северо-западная четверть'},
    {'id': 'commons_downey_1927', 'kind': 'http', 'area': 'los_alamitos',
     'url': 'https://upload.wikimedia.org/wikipedia/commons/9/93/Downey_1927_1-62%2C500_-_PCL_Map_Collection_-_txu-pclmaps-topo-ca-downey-1927.jpg',
     'page': 'https://commons.wikimedia.org/wiki/File:Downey_1927_1-62,500_-_PCL_Map_Collection_-_txu-pclmaps-topo-ca-downey-1927.jpg',
     'raw': 'raw/commons/Downey_1-62500_1927_PCL.jpg', 'publisher': 'U.S. Army Corps of Engineers / U.S. Geological Survey (скан: Perry-Castañeda Library Map Collection, University of Texas at Austin; размещено на Wikimedia Commons)',
     'title': 'Downey, California 1:62,500 (Corps of Engineers, U.S. Army tactical map; в PCL/Commons — «1927»)',
     'map_date': '1941',
     'edition': 'по зарамочному оформлению: подготовлено 1941, топография USGS 1923, планиметрия обновлена 1941 (WPA); '
                'PCL/Commons датируют лист 1927 — дата карты по содержанию 1941',
     'format': 'JPEG (без геопривязки)', 'license': 'Public domain (U.S. Government work); на Commons: «Public domain»',
     'attribution': 'U.S. Geological Survey; scan courtesy of the University of Texas Libraries (PCL Map Collection), via Wikimedia Commons',
     'redistribution': 'allowed', 'catalog': 'https://maps.lib.utexas.edu/maps/topo/california/',
     'notes': 'Лист 15′ Downey; квадрангл Los Alamitos 7,5′ — его юго-восточная четверть. Идентификатор '
              'commons_downey_1927 сохранён по названию файла источника'},
    # --- Copernicus DEM GLO-30 ---
    {'id': 'copdem_n33w112', 'kind': 'http', 'area': 'tempe',
     'url': 'https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N33_00_W112_00_DEM/Copernicus_DSM_COG_10_N33_00_W112_00_DEM.tif',
     'page': 'https://registry.opendata.aws/copernicus-dem/',
     'raw': 'raw/copernicus_dem/Copernicus_DSM_COG_10_N33_00_W112_00_DEM.tif',
     'publisher': 'European Space Agency / Copernicus Programme (Airbus DS, DLR); AWS Open Data (Sinergise)',
     'title': 'Copernicus DEM GLO-30 Public, tile N33 W112', 'map_date': '2011–2015 (TanDEM-X)', 'edition': 'GLO-30 Public (COG)',
     'format': 'Cloud Optimized GeoTIFF, float32, DEFLATE + predictor 3',
     'license': 'Copernicus DEM licence (GLO-30 Public: free of charge, worldwide, any lawful use, incl. redistribution, with attribution)',
     'attribution': '© DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018 provided under COPERNICUS by the European Union and ESA; all rights reserved',
     'redistribution': 'allowed_with_conditions',
     'notes': 'Цифровая модель поверхности (DSM, с постройками и растительностью); высоты EGM2008'},
    # --- Сетка сдвига датума NAD27 -> NAD83 (NADCON, для точного пересчёта NAD27 <-> WGS 84) ---
    {'id': 'proj_us_noaa_conus', 'kind': 'http', 'area': 'context', 'url': 'https://cdn.proj.org/us_noaa_conus.tif',
     'page': 'https://cdn.proj.org/', 'raw': 'raw/proj_grids/us_noaa_conus.tif',
     'publisher': 'NOAA National Geodetic Survey (NADCON); распространяется проектом PROJ (PROJ-data)',
     'title': 'NADCON conus grid (NAD27 -> NAD83), GeoTIFF', 'map_date': 'NADCON 2.1', 'edition': 'PROJ-data',
     'format': 'GeoTIFF (сетка сдвигов)', 'license': 'Public domain (U.S. Government work); PROJ-data: open licence',
     'attribution': 'NOAA/NGS NADCON grid via PROJ-data (cdn.proj.org)', 'redistribution': 'allowed',
     'notes': 'Служебный файл обработки (не данные для анализа)'},
    # --- Natural Earth (public domain) ---
    *[{'id': f'ne_{n}', 'kind': 'http', 'area': 'context',
       'url': f'https://naciscdn.org/naturalearth/10m/{grp}/ne_10m_{n}.zip',
       'page': 'https://www.naturalearthdata.com/', 'raw': f'raw/natural_earth/ne_10m_{n}.zip',
       'publisher': 'Natural Earth (NACIS)', 'title': f'Natural Earth 1:10m {n}', 'map_date': 'v5.x (текущая версия CDN)',
       'edition': '1:10m', 'format': 'ESRI Shapefile (ZIP)', 'license': 'Public domain',
       'attribution': 'Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com',
       'redistribution': 'allowed', 'notes': ''}
      for grp, n in [('cultural', 'admin_1_states_provinces'), ('cultural', 'populated_places_simple'),
                     ('cultural', 'urban_areas'), ('cultural', 'roads'),
                     ('physical', 'rivers_lake_centerlines'), ('physical', 'coastline')]],
    # --- Sentinel-2 L2A (окно чтением HTTP Range из COG) ---
    {'id': 's2_tempe_20241114', 'kind': 's2_window', 'area': 'tempe',
     'stac': 'https://earth-search.aws.element84.com/v1', 'collection': 'sentinel-2-l2a',
     'items': ['S2C_12SVB_20241114_0_L2A', 'S2C_12SVC_20241114_0_L2A'],
     'bands': {'blue': 'B02', 'green': 'B03', 'red': 'B04', 'nir': 'B08'},
     'raw': 'raw/sentinel2/S2C_20241114_tempe_window_B02_B03_B04_B08.tif',
     'publisher': 'European Space Agency / Copernicus Programme; COG: Element 84 / AWS Open Data (sentinel-cogs)',
     'title': 'Sentinel-2C L2A, 2024-11-14, MGRS 12SVB+12SVC, window over Tempe quadrangle', 'map_date': '2024-11-14',
     'edition': 'L2A (Earth Search v1)', 'format': 'GeoTIFF uint16, 4 band (B02,B03,B04,B08), 10 m',
     'license': 'Copernicus Sentinel Data Terms and Conditions (free, full and open; reproduction and distribution permitted)',
     'attribution': 'Contains modified Copernicus Sentinel data 2024',
     'redistribution': 'allowed_with_conditions',
     'notes': 'Окно по рамке квадрангла Tempe (+250 м); мозаика двух соседних тайлов одной даты и одной сетки UTM 12N'},
    # --- OpenStreetMap (Overpass API) ---
    *[{'id': f'osm_{area}_{layer}', 'kind': 'overpass', 'area': area, 'layer': layer,
       'url': 'https://overpass-api.de/api/interpreter', 'raw': f'raw/osm/{area}_{layer}.json',
       'publisher': 'OpenStreetMap contributors (Overpass API, overpass-api.de)',
       'title': f'OpenStreetMap {layer}, {area}', 'map_date': 'снимок на дату загрузки', 'edition': 'live',
       'format': 'Overpass JSON (out geom)', 'license': 'Open Database License (ODbL) 1.0',
       'attribution': '© OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)',
       'redistribution': 'allowed_with_conditions',
       'notes': 'Распространение — только под ODbL с атрибуцией; производные БД — share-alike'}
      for area in ('tempe', 'los_alamitos') for layer in ('roads', 'water', 'buildings')],
]

OVERPASS_FILTERS = {
    # только улично-дорожная сеть (без тротуаров, проездов, тропинок) — объём ответа в разумных пределах
    'roads': 'way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential)(_link)?$"]',
    'water': 'nwr["natural"="water"];way["waterway"]',
    'buildings': 'way["building"]',
}


def overpass_query(area: str, layer: str) -> str:
    a = AREAS[area]
    w, s, e, n = a['buildings_bbox'] if layer == 'buildings' else a['bbox_nad27']
    bbox = f'{s},{w},{n},{e}'
    parts = ''.join(f'{f}({bbox});' for f in OVERPASS_FILTERS[layer].split(';'))
    return f'[out:json][timeout:120];({parts});out geom;'


def by_id(id_: str) -> dict:
    for s in SOURCES:
        if s['id'] == id_:
            return s
    raise KeyError(id_)
