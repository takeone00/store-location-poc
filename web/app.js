/* 출점·상권분석 POC 프론트엔드. 백엔드: slp.api.server (FastAPI). 지도: MapLibre GL + OSM 래스터 타일. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const UP = '#b3261e', DOWN = '#1f5fa8', INK = '#2b2622', MUTED = '#655c58', ACTION = '#0f7d45', FAINT = '#a29c99';
const FMT_NAME = { 'SSM': 'SSM (기업형 슈퍼)', '슈퍼': '슈퍼 (개인 슈퍼)', '식자재마트': '식자재마트 (개인 중형)', '대형마트': '대형마트', '편의점': '편의점' };
const fmtName = c => FMT_NAME[c] || c;
/* 지도 점 색: 종류마다 색상(hue)이 겹치지 않게 */
const PT = { big: '#e8590c', ssm: '#1971c2', food: '#9c36b5', own: '#2b8a3e', apt: '#f2b705', super: '#6b4226', cvs: '#9aa0a6', analog: '#d6336c' };
const CAT_COLOR = { '대형마트': PT.big, 'SSM': PT.ssm, '식자재마트': PT.food, '슈퍼': PT.super, '편의점': PT.cvs };
const TREND_MODES = { yoy: '전년 같은 기간 대비 증감률', prev: '바로 앞 같은 길이 기간 대비 증감률', rel: '경기도 평균보다 더 성장한 정도 (전년 대비, %p)' };
function quickRange(q) {
  const ms = S.meta.months, end = ms[ms.length - 1];
  const n = q === 'ytd' ? Number(end.slice(5, 7)) : Number(q);
  S.tend = end; S.tstart = ms[Math.max(0, ms.length - n)]; S.tquick = String(q); syncTrendInputs(true);
}
function syncTrendInputs(keepQuick) {
  if (!S.tstart) return;
  if (!keepQuick) S.tquick = null;
  $('#in-tstart').value = S.tstart; $('#in-tend').value = S.tend;
  $$('.quick .chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.q === S.tquick)));
}
const LAYERS = [
  { id: 'consume', label: '동네별 카드매출' },
  { id: 'trend', label: '동네별 매출 증감' },
  { id: 'h3', label: '세대 밀집도' },
  { id: 'stores', label: '경쟁점', on: true, keys: [['대형마트', PT.big], ['SSM', PT.ssm], ['식자재마트', PT.food]] },
  { id: 'own', label: '자사점', on: true, swatch: PT.own, shape: 'own' },
  { id: 'apt', label: '아파트 단지 (상권 안)', swatch: PT.apt },
  { id: 'small', label: '작은 가게 (상권 안)', keys: [['슈퍼', PT.super], ['편의점', PT.cvs]] },
  { id: 'analog', label: '유사점 10곳', on: true, swatch: PT.analog, shape: 'num' },
];

const S = {
  meta: null, cat: 'SSM', area: 1200, brand: '', mode: 'radius', iso: 'car', radii: [1, 2, 3], polygon: null,
  site: null, tool: 'pick', layers: new Set(LAYERS.filter(l => l.on).map(l => l.id)), tmetric: 'yoy',
  tstart: null, tend: null, trend: null, result: null, cadastral: false, draft: [], measure: [], radiusCenter: null, seq: 0,
};
let map, dongsGJ = null, markers = [];

/* ── 형식 ─────────────────────────────────────────────── */
const isNum = v => typeof v === 'number' && Number.isFinite(v);
const eok = v => isNum(v) ? `${(v / 1e8).toLocaleString('ko-KR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}억` : '–';
const num = (v, d = 0) => isNum(v) ? v.toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–';
const pctTxt = (v, d = 1) => isNum(v) ? `${v > 0 ? '+' : ''}${(v * 100).toFixed(d)}%` : '–';
const pct = (v, d = 1) => !isNum(v) ? '<span class="na">데이터 부족</span>'
  : `<span class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${v > 0 ? '▲' : v < 0 ? '▼' : ''}${pctTxt(v, d)}</span>`;
const ppTxt = (v, d = 1) => isNum(v) ? `${v > 0 ? '+' : ''}${(v * 100).toFixed(d)}%p` : '–';
const pp = (v, d = 1) => !isNum(v) ? '<span class="na">데이터 부족</span>'
  : `<span class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${v > 0 ? '▲' : v < 0 ? '▼' : ''}${ppTxt(v, d)}</span>`;
const relWords = v => !isNum(v) ? '데이터 부족' : Math.abs(v) < 0.0005 ? '경기도 평균과 비슷하게 성장' : `경기도 평균보다 ${Math.abs(v * 100).toFixed(1)}%p ${v > 0 ? '더' : '덜'} 성장`;
const man = v => isNum(v) ? `${num(v / 1e4)}만원` : '–';
const tip = (label, body) => `<span class="tip" tabindex="0">${label}<span class="tip__mark" aria-hidden="true">?</span><span class="tip__body" role="tooltip">${body}</span></span>`;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const toast = (msg) => { const t = $('#toast'); t.textContent = msg; t.classList.add('is-on'); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('is-on'), 2600); };
const hint = (msg) => { const h = $('#maphint'); h.textContent = msg || ''; h.classList.toggle('is-on', !!msg); };

async function api(path, body, raw = false) {
  const r = await fetch(path, body ? { method: body === 'DELETE' ? 'DELETE' : 'POST', headers: { 'Content-Type': 'application/json' }, body: body === 'DELETE' ? undefined : JSON.stringify(body) } : {});
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch { /* 본문 없음 */ } throw new Error(m); }
  return raw ? r.blob() : r.json();
}

/* ── 지오메트리 ───────────────────────────────────────── */
const R = 6371.0088;
function distKm(a, b) {
  const [la1, lo1, la2, lo2] = [a[0], a[1], b[0], b[1]].map(x => x * Math.PI / 180);
  const h = Math.sin((la2 - la1) / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin((lo2 - lo1) / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}
function circle(lat, lon, km, n = 96) {
  const pts = [];
  for (let i = 0; i <= n; i++) {
    const t = 2 * Math.PI * i / n;
    pts.push([lon + (km / (111.32 * Math.cos(lat * Math.PI / 180))) * Math.cos(t), lat + (km / 110.574) * Math.sin(t)]);
  }
  return pts;
}
function areaKm2(ll) {   // [[lat, lon], ...] 근사 평면 면적
  const lat0 = ll[0][0] * Math.PI / 180;
  const xy = ll.map(([a, b]) => [b * 111.32 * Math.cos(lat0), a * 110.574]);
  let s = 0; for (let i = 0; i < xy.length; i++) { const [x1, y1] = xy[i], [x2, y2] = xy[(i + 1) % xy.length]; s += x1 * y2 - x2 * y1; }
  return Math.abs(s) / 2;
}
const fc = (features) => ({ type: 'FeatureCollection', features });
const pointF = (lon, lat, props = {}) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: props });

/* ── 초기화 ───────────────────────────────────────────── */
async function init() {
  S.meta = await api('/api/meta');
  const m = S.meta;
  $('#data-mode').textContent = m.data_mode === 'synthetic' ? '합성 데이터 · 실제 상권 아님' : '공공데이터';
  $('#data-period').textContent = `데이터 ${m.period[0]} ~ ${m.period[1]}`;
  $('#in-cat').innerHTML = Object.keys(m.formats).map(c => `<option value="${c}">${fmtName(c)}</option>`).join('');
  $('#in-brand').innerHTML += m.brands.map(b => `<option>${esc(b)}</option>`).join('');
  $('#in-tmetric').innerHTML = Object.entries(TREND_MODES).map(([k, v]) => `<option value="${k}">${v}</option>`).join('');
  $('#in-tmetric').value = S.tmetric;
  for (const id of ['#in-tstart', '#in-tend']) { $(id).min = m.months[0]; $(id).max = m.months[m.months.length - 1]; }
  quickRange(3);
  const sw = (c, shape) => shape === 'num' ? `<i class="swatch swatch--num" style="background:${c}">1</i>` : `<i class="swatch${shape === 'own' ? ' swatch--own' : ''}" style="background:${c}"></i>`;
  $('#layers').innerHTML = LAYERS.map(l => `<div class="layer"><label class="check"><input type="checkbox" value="${l.id}" ${S.layers.has(l.id) ? 'checked' : ''}><span>${l.label}</span>${l.swatch ? sw(l.swatch, l.shape) : ''}</label>${l.keys ? `<div class="layer__keys">${l.keys.map(([n, c]) => `<span>${sw(c)}${esc(n)}</span>`).join('')}</div>` : ''}</div>`).join('');
  readURL();
  syncControls();
  bindControls();
  initMap();
  initTabs();
  initEffect();
}

function readURL() {
  const q = new URLSearchParams(location.search);
  if (q.get('fmt') && S.meta.formats[q.get('fmt')]) S.cat = q.get('fmt');
  S.area = Number(q.get('area')) || S.meta.formats[S.cat];
  S.brand = q.get('brand') || '';
  if (q.get('r')) S.radii = q.get('r').split(',').map(Number).slice(0, 3);
  if (q.get('mode')) S.mode = q.get('mode');
  if (q.get('iso')) S.iso = q.get('iso');
  if (q.get('poly')) { try { S.polygon = JSON.parse(q.get('poly')); S.mode = 'polygon'; } catch { S.polygon = null; } }
  if (q.get('lat') && q.get('lon')) S.site = [Number(q.get('lat')), Number(q.get('lon'))];
}
function writeURL() {
  if (!S.site) return;
  const q = new URLSearchParams({ lat: S.site[0].toFixed(6), lon: S.site[1].toFixed(6), fmt: S.cat, area: String(S.area), mode: S.mode });
  if (S.mode === 'radius') q.set('r', S.radii.join(','));
  if (S.mode === 'iso') q.set('iso', S.iso);
  if (S.brand) q.set('brand', S.brand);
  if (S.mode === 'polygon' && S.polygon) q.set('poly', JSON.stringify(S.polygon.map(p => [+p[0].toFixed(6), +p[1].toFixed(6)])));
  history.replaceState(null, '', `?${q}`);
}

function syncControls() {
  $('#in-cat').value = S.cat; $('#in-area').value = S.area; $('#in-brand').value = S.brand;
  ['r1', 'r2', 'r3'].forEach((k, i) => { $(`#in-${k}`).value = S.radii[i]; $(`#o-${k}`).textContent = `${S.radii[i]}km`; });
  $$('.rail [data-mode]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.mode === S.mode)));
  $$('.rail [data-iso]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.iso === S.iso)));
  $('#radius-ctl').hidden = S.mode !== 'radius';
  $('#iso-ctl').hidden = S.mode !== 'iso';
  $('#poly-ctl').hidden = S.mode !== 'polygon';
  $('#poly-clear').hidden = !S.polygon;
  $('#poly-note').textContent = S.polygon
    ? `그린 다각형을 1차 상권으로 쓰는 중이에요 (${num(areaKm2(S.polygon), 2)}㎢). 2차·3차는 바깥 1km·2km예요.`
    : '지도 툴바의 면적 도구로 상권을 그리세요. 점을 찍고 첫 점을 다시 누르거나 두 번 누르면 닫혀요.';
  $('#trend-ctl').hidden = !S.layers.has('trend');
  syncTrendInputs(true);
}

function effRadii() { return S.mode === 'iso' ? (S.iso === 'car' ? [1, 2, 3] : [0.3, 0.5, 0.7]) : S.radii; }
function req() {
  return { lat: S.site[0], lon: S.site[1], radii: effRadii(), polygon: S.mode === 'polygon' ? S.polygon : null,
           category: S.cat, area: S.area, brand: S.brand || null };
}

function bindControls() {
  const rerun = () => { syncControls(); if (S.site) analyze(); };
  $('#in-cat').addEventListener('change', e => { S.cat = e.target.value; S.area = S.meta.formats[S.cat]; rerun(); });
  $('#in-area').addEventListener('change', e => { S.area = Math.max(50, Number(e.target.value) || S.meta.formats[S.cat]); rerun(); });
  $('#in-brand').addEventListener('change', e => { S.brand = e.target.value; refreshOwn(); rerun(); });
  ['r1', 'r2', 'r3'].forEach((k, i) => {
    $(`#in-${k}`).addEventListener('input', e => { $(`#o-${k}`).textContent = `${e.target.value}km`; });
    $(`#in-${k}`).addEventListener('change', e => {
      S.radii[i] = Number(e.target.value);
      for (let j = 1; j < 3; j++) if (S.radii[j] <= S.radii[j - 1]) S.radii[j] = +(S.radii[j - 1] + 0.1).toFixed(1);
      for (let j = 1; j >= 0; j--) if (S.radii[j] >= S.radii[j + 1]) S.radii[j] = +(S.radii[j + 1] - 0.1).toFixed(1);
      rerun();
    });
  });
  $$('.rail [data-mode]').forEach(b => b.addEventListener('click', () => {
    S.mode = b.dataset.mode;
    if (S.mode === 'polygon' && !S.polygon) setTool('polygon');
    syncControls(); if (S.site && (S.mode !== 'polygon' || S.polygon)) analyze(); else drawSite();
  }));
  $$('.rail [data-iso]').forEach(b => b.addEventListener('click', () => { S.iso = b.dataset.iso; rerun(); }));
  $('#poly-clear').addEventListener('click', () => { S.polygon = null; S.mode = 'radius'; rerun(); });
  $('#layers').addEventListener('change', e => {
    const id = e.target.value; e.target.checked ? S.layers.add(id) : S.layers.delete(id);
    syncControls(); applyLayers();
  });
  $('#in-tmetric').addEventListener('change', e => { S.tmetric = e.target.value; loadTrend(); });
  for (const [id, k] of [['#in-tstart', 'tstart'], ['#in-tend', 'tend']]) $(id).addEventListener('change', e => {
    const v = e.target.value;
    if (!S.meta.months.includes(v)) { toast(`${S.meta.months[0]} ~ ${S.meta.months[S.meta.months.length - 1]} 사이 달을 골라 주세요`); e.target.value = S[k]; return; }
    S[k] = v;
    if (S.tstart > S.tend) { if (k === 'tstart') S.tend = v; else S.tstart = v; }
    syncTrendInputs(); loadTrend();
  });
  $$('.quick .chip').forEach(b => b.addEventListener('click', () => { quickRange(b.dataset.q); loadTrend(); }));
  // 받기·저장 메뉴: 메뉴 밖을 누르면 닫는다
  document.addEventListener('pointerdown', e => {
    const sh = $('#sheet');
    S.swallowClick = false;
    if (!sh.hidden && !sh.contains(e.target) && !e.target.closest('[data-act="download"], [data-act="save"]')) { closeSheet(); S.swallowClick = true; }
  });
  $$('.toolbar [data-tool]').forEach(b => b.addEventListener('click', () => setTool(S.tool === b.dataset.tool && b.dataset.tool !== 'pick' ? 'pick' : b.dataset.tool)));
  $$('.toolbar [data-act]').forEach(b => b.addEventListener('click', () => action(b.dataset.act, b)));
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { setTool('pick'); closeSheet(); } });
  $('#result').addEventListener('click', e => {
    const c = e.target.closest('.coord'); if (!c) return;
    navigator.clipboard?.writeText(c.dataset.copy).then(() => toast(`좌표 ${c.dataset.copy}를 복사했어요`), () => toast(c.dataset.copy));
  });
}

/* ── 지도 ─────────────────────────────────────────────── */
function initMap() {
  const c = S.meta.region.center;
  map = new maplibregl.Map({
    container: 'map', center: S.site ? [S.site[1], S.site[0]] : [c[1], c[0]], zoom: S.site ? 12.5 : S.meta.region.zoom,
    style: { version: 8, sources: { osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256,
      maxzoom: 19, attribution: '© OpenStreetMap contributors' } },
      layers: [{ id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-saturation': -0.55, 'raster-contrast': -0.05, 'raster-opacity': 0.9 } }] },
    attributionControl: { compact: true }, doubleClickZoom: true,
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');
  map.on('load', async () => {
    const empty = fc([]);
    for (const id of ['dongs', 'h3', 'site', 'draft', 'measure', 'apt', 'small']) map.addSource(id, { type: 'geojson', data: empty });
    map.addSource('stores', { type: 'geojson', data: '/api/layers/stores' });
    map.addLayer({ id: 'consume', type: 'fill', source: 'dongs', layout: { visibility: 'none' }, paint: { 'fill-color': ['get', 'cc'], 'fill-opacity': 0.55, 'fill-outline-color': 'rgba(43,38,34,.25)' } });
    map.addLayer({ id: 'trend', type: 'fill', source: 'dongs', layout: { visibility: 'none' }, paint: { 'fill-color': ['coalesce', ['get', 'tc'], '#d9d3d0'], 'fill-opacity': 0.7, 'fill-outline-color': 'rgba(43,38,34,.25)' } });
    map.addLayer({ id: 'h3', type: 'fill', source: 'h3', layout: { visibility: 'none' }, paint: { 'fill-color': ['interpolate', ['linear'], ['get', 'r'], 0, '#eef1f4', 0.5, '#8a97a8', 1, '#2f3b4c'], 'fill-opacity': 0.55 } });
    map.addLayer({ id: 'site-fill', type: 'fill', source: 'site', filter: ['==', ['get', 'tier'], 1], paint: { 'fill-color': INK, 'fill-opacity': 0.05 } });
    map.addLayer({ id: 'site-line', type: 'line', source: 'site', filter: ['<', ['get', 'tier'], 3], paint: { 'line-color': ['match', ['get', 'tier'], 1, INK, MUTED], 'line-width': ['match', ['get', 'tier'], 1, 2.5, 1.6] } });
    map.addLayer({ id: 'site-line3', type: 'line', source: 'site', filter: ['==', ['get', 'tier'], 3], paint: { 'line-color': FAINT, 'line-width': 1.4, 'line-dasharray': [3, 2] } });
    map.addLayer({ id: 'small', type: 'circle', source: 'small', layout: { visibility: 'none' }, paint: { 'circle-radius': 3.5, 'circle-color': ['match', ['get', 'category'], '편의점', PT.cvs, PT.super], 'circle-stroke-color': '#fff', 'circle-stroke-width': 1 } });
    map.addLayer({ id: 'apt', type: 'circle', source: 'apt', layout: { visibility: 'none' }, paint: { 'circle-radius': ['interpolate', ['linear'], ['get', 'households'], 200, 3, 2500, 9], 'circle-color': PT.apt, 'circle-opacity': 0.75, 'circle-stroke-color': '#7a5c00', 'circle-stroke-width': 1 } });
    map.addLayer({ id: 'stores', type: 'circle', source: 'stores', paint: {
      'circle-radius': ['match', ['get', 'category'], '대형마트', 7.5, 'SSM', 5.5, 5],
      'circle-color': ['match', ['get', 'category'], '대형마트', PT.big, 'SSM', PT.ssm, PT.food], 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
    map.addLayer({ id: 'own', type: 'circle', source: 'stores', filter: ['==', ['get', 'brand'], '__none__'], paint: { 'circle-radius': 8, 'circle-color': PT.own, 'circle-stroke-color': '#fff', 'circle-stroke-width': 3 } });
    map.addLayer({ id: 'draft-fill', type: 'fill', source: 'draft', paint: { 'fill-color': ACTION, 'fill-opacity': 0.08 } });
    map.addLayer({ id: 'draft-line', type: 'line', source: 'draft', paint: { 'line-color': ACTION, 'line-width': 2, 'line-dasharray': [2, 1.5] } });
    map.addLayer({ id: 'draft-pt', type: 'circle', source: 'draft', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-radius': 4.5, 'circle-color': '#fff', 'circle-stroke-color': ACTION, 'circle-stroke-width': 2 } });
    map.addLayer({ id: 'measure-line', type: 'line', source: 'measure', paint: { 'line-color': '#c2410c', 'line-width': 2.5 } });
    map.addLayer({ id: 'measure-pt', type: 'circle', source: 'measure', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-radius': 4, 'circle-color': '#fff', 'circle-stroke-color': '#c2410c', 'circle-stroke-width': 2 } });
    bindMapEvents();
    refreshOwn(); applyLayers();
    if (S.site) analyze();
  });
}

const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });
function bindMapEvents() {
  for (const id of ['stores', 'own', 'apt', 'small', 'consume', 'trend']) {
    map.on('mousemove', id, e => {
      if (S.tool !== 'pick') return;
      const p = e.features[0].properties; map.getCanvas().style.cursor = 'pointer';
      let html;
      if (id === 'consume') html = `<b>${esc(p.name)}</b><br>카드매출 월평균 ${eok(p.sales)}`;
      else if (id === 'trend') html = `<b>${esc(p.name)}</b><br>${S.tmetric === 'rel' ? relWords(p.tv) : `${esc(TREND_MODES[S.tmetric])} ${isNum(p.tv) ? pctTxt(p.tv) : '데이터 부족'}`}${S.trend ? `<br><span class="muted">${S.trend.period.join('~')} vs ${S.trend.base.join('~')}</span>` : ''}`;
      else if (id === 'apt') html = `<b>${esc(p.name)}</b><br>${num(p.households)}세대 · ${esc(p.status)} ${p.year}`;
      else html = `<b>${esc(p.name)}</b><br>${esc(fmtName(p.category))}${p.area ? ` · ${num(p.area)}㎡` : ''}`;
      popup.setLngLat(e.lngLat).setHTML(html).addTo(map);
    });
    map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; popup.remove(); });
  }
  map.on('click', onMapClick);
  map.on('dblclick', e => { if (S.tool === 'polygon') { e.preventDefault(); finishPolygon(); } });
  map.on('mousemove', e => {
    const ll = [e.lngLat.lat, e.lngLat.lng];
    if (S.tool === 'radius' && S.radiusCenter) {
      const r = Math.min(distKm(S.radiusCenter, ll), S.meta.trade_area.max_radius_km);
      map.getSource('draft').setData(fc([{ type: 'Feature', geometry: { type: 'Polygon', coordinates: [circle(S.radiusCenter[0], S.radiusCenter[1], r)] }, properties: {} }]));
      hint(`반경 ${num(r, 2)}km · 한 번 더 누르면 1·2·3차 = ⅓·⅔·전체로 정해요`);
    } else if (S.tool === 'polygon' && S.draft.length) {
      drawDraft([...S.draft, ll]);
    } else if (S.tool === 'measure' && S.measure.length) {
      drawMeasure([...S.measure, ll]);
    }
  });
}

function onMapClick(e) {
  if (S.swallowClick) { S.swallowClick = false; return; }   // 메뉴를 닫으려고 누른 클릭은 후보지를 옮기지 않는다
  const ll = [e.lngLat.lat, e.lngLat.lng];
  if (S.tool === 'pick') {
    if (S.mode === 'polygon') { S.mode = 'radius'; S.polygon = null; }
    S.site = ll; syncControls(); analyze();
  } else if (S.tool === 'radius') {
    if (!S.radiusCenter) { S.radiusCenter = ll; hint('바깥으로 움직여 반경을 정하고 한 번 더 누르세요'); return; }
    const r = Math.max(0.3, Math.min(distKm(S.radiusCenter, ll), S.meta.trade_area.max_radius_km));
    S.site = S.radiusCenter; S.mode = 'radius'; S.polygon = null;
    S.radii = [+(r / 3).toFixed(1), +(2 * r / 3).toFixed(1), +r.toFixed(1)];
    if (S.radii[0] < 0.1) S.radii = [0.1, 0.2, 0.3];
    setTool('pick'); syncControls(); analyze();
  } else if (S.tool === 'polygon') {
    if (S.draft.length >= 3) {
      const p0 = map.project([S.draft[0][1], S.draft[0][0]]);
      if (Math.hypot(p0.x - e.point.x, p0.y - e.point.y) < 12) { finishPolygon(); return; }
    }
    S.draft.push(ll); drawDraft(S.draft);
    hint(S.draft.length < 3 ? `점 ${S.draft.length}개 · 3개 이상 찍으세요` : `점 ${S.draft.length}개 · ${num(areaKm2(S.draft), 2)}㎢ · 첫 점을 누르거나 두 번 눌러 닫아요`);
  } else if (S.tool === 'measure') {
    S.measure.push(ll); drawMeasure(S.measure);
  }
}
function drawDraft(pts) {
  const f = pts.map(p => pointF(p[1], p[0]));
  if (pts.length >= 2) f.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: pts.map(p => [p[1], p[0]]) }, properties: {} });
  if (pts.length >= 3) f.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [[...pts, pts[0]].map(p => [p[1], p[0]])] }, properties: {} });
  map.getSource('draft').setData(fc(f));
}
function drawMeasure(pts) {
  const f = pts.map(p => pointF(p[1], p[0]));
  if (pts.length >= 2) f.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: pts.map(p => [p[1], p[0]]) }, properties: {} });
  map.getSource('measure').setData(fc(f));
  let d = 0; for (let i = 1; i < pts.length; i++) d += distKm(pts[i - 1], pts[i]);
  hint(pts.length < 2 ? '다음 점을 누르세요' : `거리 ${d < 1 ? `${num(d * 1000)} m` : `${num(d, 2)} km`} · Esc로 지워요`);
}
function finishPolygon() {
  // dblclick은 click을 두 번 남기므로 마지막 중복 점을 지운다
  const pts = S.draft.filter((p, i, a) => i === 0 || distKm(p, a[i - 1]) > 0.005);
  if (pts.length < 3) { hint('점을 3개 이상 찍어야 다각형이 돼요'); return; }
  S.polygon = pts; S.mode = 'polygon';
  const n = pts.length; S.site = [pts.reduce((s, p) => s + p[0], 0) / n, pts.reduce((s, p) => s + p[1], 0) / n];
  setTool('pick'); syncControls(); analyze();
}
function setTool(t) {
  S.tool = t; S.draft = []; S.radiusCenter = null;
  if (t !== 'measure') { S.measure = []; map?.getSource('measure')?.setData(fc([])); }
  map?.getSource('draft')?.setData(fc([]));
  $$('.toolbar [data-tool]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.tool === t)));
  if (map) { map.doubleClickZoom[t === 'polygon' ? 'disable' : 'enable'](); map.getCanvas().style.cursor = t === 'pick' ? '' : 'crosshair'; }
  hint({ radius: '원의 중심을 누르세요', polygon: '상권 꼭짓점을 차례로 누르세요', measure: '거리를 잴 첫 점을 누르세요' }[t] || '');
}

/* 레이어 */
function vis(id, on) { if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); }
async function ensureDongs() {
  if (dongsGJ) return;
  dongsGJ = await api('/api/layers/dongs');
  const v = dongsGJ.features.map(f => f.properties.sales).filter(x => x > 0).sort((a, b) => a - b);
  const q = [0.2, 0.4, 0.6, 0.8].map(p => v[Math.floor(p * (v.length - 1))]);
  const cols = ['#f4efe6', '#e2cfb2', '#c9a77c', '#a87a4b', '#7a4f2a'];
  for (const f of dongsGJ.features) { const s = f.properties.sales; f.properties.cc = s <= 0 ? '#efebe8' : cols[q.filter(x => s > x).length]; }
  S.consumeBins = q;
}
async function loadTrend() {
  await ensureDongs();
  let r;
  try { r = await api(`/api/layers/trend_range?start=${S.tstart}&end=${S.tend}&mode=${S.tmetric}`); }
  catch (err) { toast(err.message); return; }
  S.trend = r; const tv = r.v;
  $('#trend-base').textContent = `${r.period[0]} ~ ${r.period[1]} 카드매출 합계를 ${r.base[0]} ~ ${r.base[1]}와 비교해요. 같은 기간 경기도 전체는 ${pctTxt(r.market)}.`;
  const vals = Object.values(tv).filter(isNum).map(Math.abs).sort((a, b) => a - b);
  const lim = vals.length ? vals[Math.floor(0.95 * (vals.length - 1))] || 0.05 : 0.05;
  const mix = (a, b, t) => { const p = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)); const [x, y] = [p(a), p(b)]; return `rgb(${x.map((c, i) => Math.round(c + (y[i] - c) * t)).join(',')})`; };
  for (const f of dongsGJ.features) {
    const v = tv[f.properties.adm_cd]; f.properties.tv = isNum(v) ? v : null;
    f.properties.tc = isNum(v) ? (v >= 0 ? mix('#f2eeec', UP, Math.min(1, v / lim)) : mix('#f2eeec', DOWN, Math.min(1, -v / lim))) : null;
  }
  map.getSource('dongs').setData(dongsGJ);
  S.trendLim = lim; legend();
}
async function applyLayers() {
  if (!map?.isStyleLoaded()) return;
  if (S.layers.has('consume') || S.layers.has('trend')) {
    await ensureDongs();
    if (S.layers.has('trend')) await loadTrend(); else map.getSource('dongs').setData(dongsGJ);
  }
  if (S.layers.has('h3') && !S.h3Loaded) {
    const g = await api('/api/layers/h3'); for (const f of g.features) f.properties.r = Math.sqrt(f.properties.hh / g.max);
    map.getSource('h3').setData(g); S.h3Loaded = true;
  }
  for (const l of LAYERS) if (l.id !== 'analog') vis(l.id, S.layers.has(l.id));
  markers.forEach(m => { m.getElement().style.display = S.layers.has('analog') ? '' : 'none'; });
  legend();
}
function legend() {
  const el = $('#legend');
  if (S.layers.has('trend') && S.trendLim) {
    el.hidden = false;
    const rel = S.tmetric === 'rel', f = rel ? ppTxt : pctTxt;
    el.innerHTML = `${esc(TREND_MODES[S.tmetric])}<br><span class="muted">${S.tstart} ~ ${S.tend}</span><div class="legend__bar" style="background:linear-gradient(90deg,${DOWN},#f2eeec,${UP})"></div><div class="legend__ticks"><span>${f(-S.trendLim, 0)}</span><span>0</span><span>${f(S.trendLim, 0)}</span></div>`
      + (rel ? '<p class="rel-note">빨강: 경기도 평균보다 더 많이 성장한 동네<br>파랑: 경기도 평균보다 덜 성장했거나 줄어든 동네<br>전년 같은 달 대비 증감률에서 경기도 전체 증감률을 뺀 값이에요.</p>' : '');
  } else if (S.layers.has('consume') && S.consumeBins) {
    el.hidden = false;
    el.innerHTML = `카드매출 월평균 (5단계)<div class="legend__bar" style="background:linear-gradient(90deg,#f4efe6,#e2cfb2,#c9a77c,#a87a4b,#7a4f2a)"></div><div class="legend__ticks"><span>${eok(S.consumeBins[0])}</span><span>${eok(S.consumeBins[3])}+</span></div><p class="rel-note">동네 안 마트·슈퍼(대형마트·SSM·식자재마트·슈퍼) 카드매출을 합친 값이에요. 현금 결제는 빠져요.</p>`;
  } else el.hidden = true;
}
function refreshOwn() {
  if (!map?.getLayer('own')) return;
  map.setFilter('own', ['==', ['get', 'brand'], S.brand || '__none__']);
  map.setFilter('stores', S.brand ? ['!=', ['get', 'brand'], S.brand] : null);
}
function drawSite() {
  if (!map?.getSource('site')) return;
  const f = [];
  if (S.site) {
    if (S.mode === 'polygon' && S.polygon) {
      f.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [[...S.polygon, S.polygon[0]].map(p => [p[1], p[0]])] }, properties: { tier: 1 } });
    } else {
      effRadii().forEach((r, i) => f.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [circle(S.site[0], S.site[1], r)] }, properties: { tier: i + 1 } }));
    }
  }
  map.getSource('site').setData(fc(f));
  markers.forEach(m => m.remove()); markers = [];
  if (S.site) {
    const el = document.createElement('div'); el.className = 'marker-site'; el.setAttribute('aria-hidden', 'true');
    markers.push(new maplibregl.Marker({ element: el }).setLngLat([S.site[1], S.site[0]]).addTo(map));
  }
}

/* ── 분석 ─────────────────────────────────────────────── */
async function analyze() {
  if (!S.site) return;
  const seq = ++S.seq;
  drawSite(); writeURL();
  $('#panel').classList.add('loading');
  try {
    const r = await api('/api/predict', req());
    if (seq !== S.seq) return;
    S.result = r;
    renderResult(r);
    drawAreaLayers(r);
  } catch (err) {
    toast(`분석하지 못했어요: ${err.message}`);
  } finally { if (seq === S.seq) $('#panel').classList.remove('loading'); }
}
function drawAreaLayers(r) {
  map.getSource('apt').setData(fc(r.apt.map(a => pointF(a.lon, a.lat, a))));
  map.getSource('small').setData(fc(r.competitors.filter(c => c.category === '슈퍼' || c.category === '편의점').map(c => pointF(c.lon, c.lat, c))));
  r.analog.forEach((a, i) => {
    const el = document.createElement('div'); el.className = 'marker-num'; el.textContent = i + 1;
    el.title = `유사점포 ${i + 1}: ${a.category} ${eok(a.label)}/월`;
    if (!S.layers.has('analog')) el.style.display = 'none';
    markers.push(new maplibregl.Marker({ element: el }).setLngLat([a.lon, a.lat]).addTo(map));
  });
}

const PCT_ROWS = new Set(['1인가구 비율', '30~50대 비율', '최근 3년 세대 증감', '아파트 세대 비중']);
function cellFmt(row, v) {
  if (PCT_ROWS.has(row)) return isNum(v) ? `${(v * 100).toFixed(1)}%` : '–';
  if (row.startsWith('식료품 카드소비')) return eok(v);
  if (row === '세대당 소비(월)') return isNum(v) ? `${num(v / 1e4, 1)}만원` : '–';
  return num(v);
}
const SUMMARY_ROWS = ['총세대수', '총인구', '1인가구 비율', '30~50대 비율', '최근 3년 세대 증감', '아파트 세대 비중', '향후 입주 예정 세대',
  '아파트 중위가격(만원)', '세대당 소비(월)', '종사자 수', '대형마트 수', 'SSM 수', '식자재마트 수', '슈퍼 수', '편의점 수'];

function kpi(label, value, unit, range, extra = '') {
  return `<div class="kpi"><span class="kpi__label">${label}</span><span class="kpi__value">${value}${unit ? `<small>${unit}</small>` : ''}</span><span class="kpi__range">${range}</span>${extra}</div>`;
}
function badgeHtml(b) {
  const cls = { '성장': 'pill--up', '쇠퇴': 'pill--down' }[b.badge] || 'pill--flat';
  let h = `<span class="pill ${cls}">${esc(b.badge)}</span>`;
  (b.flags || []).forEach(f => { h += `<span class="pill pill--warn">${esc(f)}</span>`; });
  if (isNum(b.l3m_yoy)) h += `<span class="muted">최근 3개월 전년 대비 ${pct(b.l3m_yoy)} · ${relWords(b.rel)}</span>`;
  return h;
}

function renderResult(r) {
  $('#empty').hidden = true;
  const el = $('#result'); el.hidden = false;
  const s = r.site, sm = r.sales_m, b = r.basket, t = r.txn_d, sd = r.sales_d, od = r.open_days || 28;
  const an0 = r.analog[0], h = r.huff;
  const areaDesc = S.mode === 'polygon' ? '그린 다각형 (+1km/+2km)' : effRadii().map(x => `${x}km`).join(' / ');
  const idx = Object.fromEntries(r.summary.rows.map((k, i) => [k, i]));
  const nb = r.nearest_big[0];
  el.innerHTML = `
    <div class="r-head">
      <h1 class="r-title">${esc(r.address)}</h1>
      <button type="button" class="coord" data-copy="${s.lat.toFixed(5)}, ${s.lon.toFixed(5)}" title="눌러서 좌표 복사">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>
        <span class="coord__k">위도</span><b>${s.lat.toFixed(5)}</b><span class="coord__k">경도</span><b>${s.lon.toFixed(5)}</b><span class="coord__copy">복사</span></button>
      <p class="r-sub"><span>용도지역 <b>${esc(r.zoning)}</b></span><span>상권 ${areaDesc}</span>
        <a class="link" href="https://map.kakao.com/link/roadview/${s.lat},${s.lon}" target="_blank" rel="noopener">카카오 로드뷰</a>
        <a class="link" href="https://map.naver.com/p?c=${s.lon},${s.lat},17,0,0,0,dh" target="_blank" rel="noopener">네이버 지도</a></p>
      <div class="r-badges">${badgeHtml(r.badge)}</div>
    </div>
    <div class="kpis">
      ${kpi(tip('예상 매출 (월)', `AI 예측 모델 결과예요.<br><b>기준값 ${eok(sm.p50)}</b>: 가장 그럴듯한 값<br><b>보수 ${eok(sm.p10)}</b>: 10번 중 9번은 이보다 많아요<br><b>낙관 ${eok(sm.p90)}</b>: 10번 중 9번은 이보다 적어요<br><b>일매출 ${man(sd.p50)}</b> = 월매출 ÷ 영업일 ${od}일 (30일 − 정기휴무 2일)`),
            eok(sm.p50), '', `<span class="kpi__day">하루 ${man(sd.p50)}</span> (영업일 ${od}일 기준)<br>보수 ${eok(sm.p10)} ~ 낙관 ${eok(sm.p90)}<br>연 ${eok(r.sales_y.p50)} · 1년 뒤 추세대로면 ${eok(r.trend_1y_p50)}`)}
      ${kpi(tip('예상 객수 (일)', `<b>일 객수 ${num(t.p50)}명</b> = 월 객수 ${num(r.txn_m.p50)}명 ÷ 영업일 ${od}일<br>월 객수 = 월매출 ${eok(sm.p50)} ÷ 객단가 ${num(b.p50)}원<br>카드 결제 건수 기준이라 현금 결제는 빠져요.`),
            num(t.p50), '명', `보수 ${num(t.p10)} ~ 낙관 ${num(t.p90)}<br>월 ${num(r.txn_m.p50)}명 · 카드 결제 건수 기준`)}
      ${kpi(tip('객단가', `주변 1·2차 상권 동네에서 마트·슈퍼 카드 결제 1건당 평균 금액이에요. 가까운 동네일수록 무게를 더 줬어요.`),
            num(b.p50), '원', `보수 ${num(b.p10)} ~ 낙관 ${num(b.p90)}`)}
      ${s.brand ? kpi(tip('잠식 후 순증 (월)', `새 점포 매출 ${eok(sm.p50)} 중 근처 ${esc(s.brand)} 기존 점포에서 넘어올 매출(잠식) ${eok(r.cannibal_m)}(${pctTxt(h.cannibal_rate).replace('+', '')})를 뺀 값이에요. 회사 전체로 늘어나는 매출이에요.`),
            eok(r.net_m), '', `자사점 잠식 ${eok(r.cannibal_m)} (${pctTxt(h.cannibal_rate).replace('+', '')}) · ${esc(s.brand)}`)
                : kpi('잠식 후 순증', '–', '', '왼쪽에서 자사 브랜드를 고르면 계산해요')}
    </div>
    <table class="t"><thead><tr><th>계산 방법 <span class="muted">(마우스를 올리면 설명)</span></th><th class="n">기준값 (월)</th><th class="n">보수 ~ 낙관</th></tr></thead><tbody>
      <tr class="is-strong"><td>${tip('AI 예측 모델', `경기도 기존 마트·슈퍼 점포들의 상권(세대수, 인구, 주변 소비, 경쟁점, 면적 등 54가지)과 매출의 관계를 학습했어요. 이 후보지의 상권 값을 넣으면 매출 범위가 나와요.<br><b>이 후보지: 기준값 ${eok(r.methods.ml.p50)}</b>, 보수 ${eok(r.methods.ml.p10)} ~ 낙관 ${eok(r.methods.ml.p90)}. 화면 맨 위 예상 매출이 이 값이에요.`)}</td><td class="n">${eok(r.methods.ml.p50)}</td><td class="n">${eok(r.methods.ml.p10)} ~ ${eok(r.methods.ml.p90)}</td></tr>
      <tr><td>${tip('유사점 비교', `같은 ${esc(fmtName(s.category))} 점포 중 주변 세대수·소비·경쟁·면적이 이 후보지와 가장 비슷한 10곳을 골라, 더 비슷한 곳에 무게를 더 줘서 매출을 평균했어요. 면적이 다르면 그만큼 보정했어요.${an0 ? `<br><b>가장 비슷한 곳</b>: ${esc(an0.brand)} ${num(an0.area)}㎡, 매출 ${eok(an0.label)}` : ''}<br>결과 <b>${eok(r.methods.analog.p50)}</b>`)}</td><td class="n">${eok(r.methods.analog.p50)}</td><td class="n">${eok(r.methods.analog.p10)} ~ ${eok(r.methods.analog.p90)}</td></tr>
      <tr><td>${tip('상권 흡인력 모델', `주민은 <b>가까운 매장, 큰 매장</b>에 더 많이 간다는 규칙으로 동네별 장보기 금액을 주변 매장들에 나눠요. 이 후보지로 오는 몫을 모두 더하면 <b>${eok(h.new_sales)}</b>예요.<br>거리 민감도 ${num(h.lambda, 2)}, 면적 민감도 ${num(h.alpha, 2)}는 실제 동네 매출에 맞춰 정한 값이에요.`)}</td><td class="n">${eok(r.methods.huff.p50)}</td><td class="n">–</td></tr></tbody></table>
    <div class="block"><h2 class="block__title">상권 요약 <span class="muted">1차 / 2차 / 3차</span></h2>
      <table class="t"><thead><tr><th></th>${r.summary.cols.map(c => `<th class="n">${c}</th>`).join('')}</tr></thead><tbody>
      ${SUMMARY_ROWS.filter(k => k in idx).map(k => `<tr><td>${k}</td>${r.summary.values[idx[k]].map(v => `<td class="n">${cellFmt(k, v)}</td>`).join('')}</tr>`).join('')}
      </tbody></table>
      ${nb ? `<p class="note" style="margin-top:8px">가장 가까운 대형 경쟁점: <b>${esc(nb.name)}</b> (${esc(nb.category)}, ${num(nb.area)}㎡, ${num(nb.dist, 2)}km)</p>` : ''}
    </div>
    <div class="block"><h2 class="block__title">아파트 단지 TOP5 <span class="muted">세대수 순</span></h2>${aptTable(r.apt.slice(0, 5))}</div>
    <div class="subtabs" role="tablist" aria-label="상세">
      ${['추세', '시간대·요일', '영향 요인', '유사점', '잠식', '경쟁점·단지'].map((n, i) => `<button class="subtab" role="tab" aria-selected="${i === 0}" data-sub="${i}">${n}</button>`).join('')}
    </div>
    <div id="sub"></div>
    <div class="actions">
      <button class="btn btn--primary" data-act="save">후보지 저장</button>
      <button class="btn btn--secondary" data-act="pdf">PDF 받기</button>
      <button class="btn btn--secondary" data-act="xlsx">Excel 받기</button>
      <button class="btn btn--secondary" data-act="share">링크 복사</button>
    </div>
    <p class="notice">공공데이터·카드매출 기반 추정치예요. 일매출·일 객수은 한 달 영업일 28일(정기휴무 2일) 기준이에요. 현금·일부 간편결제는 빠질 수 있어요. 데이터 기준 기간 ${r.meta.data_period[0]}~${r.meta.data_period[1]} · 모델 타깃 기간 ${r.meta.label_period[0]}~${r.meta.label_period[1]} · 학습 범위 ${esc(r.meta.training_scope)} · 계산 ${r.meta.elapsed_sec.toFixed(2)}초.${r.meta.data_mode === 'synthetic' ? ' <b>합성(가짜) 데이터 결과예요.</b>' : ''}</p>`;
  $$('.subtab', el).forEach(b => b.addEventListener('click', () => { $$('.subtab', el).forEach(x => x.setAttribute('aria-selected', String(x === b))); renderSub(Number(b.dataset.sub)); }));
  $$('.actions [data-act]', el).forEach(b => b.addEventListener('click', () => action(b.dataset.act, b)));
  bindRowFly(el);
  renderSub(0);
}
function aptTable(rows) {
  if (!rows.length) return '<p class="note">상권 안에 단지가 없어요.</p>';
  return `<table class="t"><thead><tr><th>단지명</th><th class="n">세대수</th><th class="n">입주</th><th>상태</th><th class="n">차수</th><th class="n">거리</th></tr></thead><tbody>
    ${rows.map(a => `<tr data-lat="${a.lat}" data-lon="${a.lon}"><td>${esc(a.name)}</td><td class="n">${num(a.households)}</td><td class="n">${a.year}</td><td>${esc(a.status)}</td><td class="n">${a.tier}차</td><td class="n">${num(a.dist, 2)}km</td></tr>`).join('')}</tbody></table>`;
}
function bindRowFly(root) {
  $$('tr[data-lat]', root).forEach(tr => tr.addEventListener('click', () => map.flyTo({ center: [Number(tr.dataset.lon), Number(tr.dataset.lat)], zoom: 15 })));
}

function renderSub(i) {
  const r = S.result, el = $('#sub');
  if (i === 0) {
    const s = r.trend.series['전체'];
    const cols = ['mom', 'mom2', 'l3m_vs_p3m', 'yoy', 'l3m_yoy', 'rel_yoy'];
    const head = ['전월 대비', '2개월 전 대비', '최근 3개월 vs 직전 3개월', '전년 같은 달 대비', '최근 3개월 전년 대비', '경기도보다'];
    el.innerHTML = (s ? `<h2 class="block__title">상권 카드매출 <span class="muted">억원/월</span></h2>${lineChart(s.months, [
      { values: s.prev.map(v => isNum(v) ? v / 1e8 : null), color: FAINT, width: 1.4, dash: '4 3', label: '전년 동월' },
      { values: s.value.map(v => v / 1e8), color: '#b9b0ac', width: 1.4, label: '월 매출' },
      { values: s.ma3.map(v => isNum(v) ? v / 1e8 : null), color: INK, width: 2.4, label: '3개월 이동평균' }])}` : '') +
      `<div class="tscroll"><table class="t"><thead><tr><th>상권</th><th>지표</th>${head.map(h => `<th class="n">${h}</th>`).join('')}</tr></thead><tbody>
      ${r.trend.table.map(row => row['지표'].startsWith('경쟁점')
        ? `<tr><td>${row['상권']}</td><td>${row['지표']}</td><td class="n" colspan="6">${row.yoy > 0 ? '+' : ''}${row.yoy}개 (개점 ${r.competitors_12m.open} / 폐점 ${r.competitors_12m.close})</td></tr>`
        : `<tr><td>${row['상권']}</td><td>${row['지표']}</td>${cols.map(c => `<td class="n">${c === 'rel_yoy' ? (row['지표'] !== '매출' ? '–' : pp(row[c])) : pct(row[c])}</td>`).join('')}</tr>`).join('')}
      </tbody></table></div><p class="note" style="margin-top:8px">전월 대비는 명절·영업일수 영향이 커서 참고만 해요. 판단은 <b>최근 3개월 전년 대비</b>와 <b>경기도보다</b>(경기도 전체 최근 3개월 전년 대비 ${pctTxt(r.market_l3m_yoy)}와의 차이, %p)로 해요. 경기도보다 +면 이 상권이 경기도 평균보다 빨리 크고 있다는 뜻이에요. 객수·객단가는 카드 소비 패턴 데이터가 2년치뿐이라 전년 비교가 짧아요. 물가 상승분이 빠지지 않은 금액 기준이에요.</p>`;
  } else if (i === 1) {
    const p = r.profile;
    if (!p.hour) { el.innerHTML = '<p class="note">주변 행정동에 카드 소비 패턴 데이터가 없어요.</p>'; return; }
    const p50 = r.sales_m.p50;
    const hours = Object.keys(p.hour).sort();
    const wd = ['월', '화', '수', '목', '금', '토', '일'];
    el.innerHTML = `<h2 class="block__title">시간대별 예상 매출 <span class="muted">억원/월</span></h2>${barChart(hours, hours.map(h => p.hour[h] * p50 / 1e8), INK, hours.map(h => `${(p.hour[h] * 100).toFixed(0)}%`))}
      <h2 class="block__title" style="margin-top:16px">요일별 예상 매출 <span class="muted">억원/월</span></h2>${barChart(wd, wd.map(d => (p.weekday[d] || 0) * p50 / 1e8), ACTION, wd.map(d => `${((p.weekday[d] || 0) * 100).toFixed(0)}%`))}
      <p class="note">카드 소비 패턴 데이터(${p.period[0]}~${p.period[1]})에서 1·2차 상권 동네의 시간대·요일별 비중을 구해 예상 매출 기준값에 곱했어요. 인력 운영과 영업시간 검토용이에요.</p>`;
  } else if (i === 2) {
    el.innerHTML = `<h2 class="block__title">예상 매출을 올리고 내린 요인 <span class="muted">빨강 올림 · 파랑 내림</span></h2>${hbar(r.shap)}<p class="note">막대가 길수록 이 후보지의 예상 매출에 크게 영향을 준 요인이에요. 매장 면적이 클수록 매출이 커지는 기본 효과는 처음부터 반영돼 있어서 여기엔 빠져 있어요.</p>`;
  } else if (i === 3) {
    el.innerHTML = `<table class="t"><thead><tr><th class="n">#</th><th>포맷·브랜드</th><th class="n">면적</th><th class="n">유사도</th><th class="n">추정매출</th><th class="n">면적보정</th></tr></thead><tbody>
      ${r.analog.map((a, k) => `<tr data-lat="${a.lat}" data-lon="${a.lon}"><td class="n">${k + 1}</td><td>${esc(fmtName(a.category))} · ${esc(a.brand)}</td><td class="n">${num(a.area)}㎡</td><td class="n">${num(a.similarity, 3)}</td><td class="n">${eok(a.label)}</td><td class="n">${eok(a.adj_sales)}</td></tr>`).join('')}
      </tbody></table><p class="note" style="margin-top:8px">지도의 초록 번호가 유사점 위치예요. 행을 누르면 그 점포로 가요. 같은 포맷 점포 중 주변 세대수·소비·경쟁·면적이 가장 비슷한 곳을 골랐어요. 면적 보정은 후보지 면적으로 바꿨을 때의 매출이에요.</p>`;
  } else if (i === 4) {
    const h = r.huff;
    el.innerHTML = `<div class="kpis">${kpi('새 점포 매출 (흡인력 모델, 월)', eok(h.new_sales), '', `거리 민감도 ${num(h.lambda, 2)} · 면적 민감도 ${num(h.alpha, 2)}`)}${kpi('자사점 잠식액 (월)', eok(h.own_cannibal), '', S.brand ? esc(S.brand) : '자사 브랜드 미지정')}${kpi('순증 (흡인력 모델, 월)', eok(h.net_gain), '', '새 점포 매출 − 자사점 잠식액')}${kpi('잠식률', S.brand ? pctTxt(h.cannibal_rate).replace('+', '') : '–', '', '위 결과의 잠식액 = 잠식률 × 예상 매출 기준값')}</div>
      ${h.table.length ? `<table class="t"><thead><tr><th>${S.brand ? '자사점' : '영향받는 점포'}</th><th class="n">거리</th><th class="n">기존 추정매출</th><th class="n">감소액</th><th class="n">감소율</th></tr></thead><tbody>
      ${h.table.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${num(x.dist, 2)}km</td><td class="n">${eok(x.base_sales)}</td><td class="n">${eok(x.loss)}</td><td class="n">${isNum(x.loss_rate) ? (x.loss_rate * 100).toFixed(1) + '%' : '–'}</td></tr>`).join('')}</tbody></table>` : '<p class="note">영향받는 점포가 없어요.</p>'}`;
  } else {
    const comp = r.competitors;
    el.innerHTML = `<h2 class="block__title">경쟁점 <span class="muted">${comp.length}개, 가까운 순</span></h2>
      <table class="t"><thead><tr><th>점포</th><th>포맷</th><th class="n">면적</th><th class="n">차수</th><th class="n">거리</th></tr></thead><tbody>
      ${comp.slice(0, 60).map(c => `<tr data-lat="${c.lat}" data-lon="${c.lon}"><td>${esc(c.name)}</td><td>${esc(fmtName(c.category))}</td><td class="n">${num(c.area)}㎡</td><td class="n">${c.tier}차</td><td class="n">${num(c.dist, 2)}km</td></tr>`).join('')}</tbody></table>
      <h2 class="block__title" style="margin-top:16px">아파트 단지 <span class="muted">${r.apt.length}개</span></h2>${aptTable(r.apt.slice(0, 40))}`;
  }
  bindRowFly(el);
}

/* ── SVG 차트 ─────────────────────────────────────────── */
function scale(d0, d1, r0, r1) { return v => r0 + (v - d0) / ((d1 - d0) || 1) * (r1 - r0); }
function lineChart(xs, series, opt = {}) {
  const W = opt.w || 420, H = opt.h || 200, L = 36, Rr = 8, T = 10, B = 24;
  const all = series.flatMap(s => s.values).filter(isNum);
  let lo = Math.min(...all), hi = Math.max(...all); const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
  const x = scale(0, xs.length - 1, L, W - Rr), y = scale(lo, hi, H - B, T);
  const ticks = [0, 1, 2, 3].map(i => lo + (hi - lo) * i / 3);
  const years = xs.map((m, i) => [m, i]).filter(([m]) => String(m).endsWith('-01'));
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opt.label || '시계열 차트')}">`;
  ticks.forEach(v => { svg += `<line class="grid" x1="${L}" x2="${W - Rr}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${num(v, v < 10 ? 1 : 0)}</text>`; });
  years.forEach(([m, i]) => { svg += `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${String(m).slice(0, 4)}</text>`; });
  (opt.vline !== undefined) && (svg += `<line x1="${x(opt.vline)}" x2="${x(opt.vline)}" y1="${T}" y2="${H - B}" stroke="${UP}" stroke-dasharray="3 3"/>`);
  for (const s of series) {
    let d = '', pen = false;
    s.values.forEach((v, i) => { if (isNum(v)) { d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true; } else pen = false; });
    svg += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.width || 1.6}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} stroke-linejoin="round"/>`;
  }
  svg += '</svg>';
  return svg + `<div class="chart-legend">${series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.label)}</span>`).join('')}</div>`;
}
function barChart(labels, values, color, tops) {
  const W = 420, H = 170, L = 8, Rr = 8, T = 18, B = 22, n = labels.length, bw = (W - L - Rr) / n;
  const hi = Math.max(...values) * 1.1 || 1, y = scale(0, hi, H - B, T);
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="막대 차트">`;
  labels.forEach((lab, i) => {
    const x0 = L + i * bw + bw * 0.18, w = bw * 0.64;
    svg += `<rect x="${x0}" y="${y(values[i])}" width="${w}" height="${H - B - y(values[i])}" fill="${color}" rx="2"><title>${esc(lab)} ${num(values[i], 2)}억</title></rect>`;
    svg += `<text x="${x0 + w / 2}" y="${H - 6}" text-anchor="middle">${esc(lab)}</text><text x="${x0 + w / 2}" y="${y(values[i]) - 4}" text-anchor="middle">${esc(tops[i])}</text>`;
  });
  return svg + `<line class="axis" x1="${L}" x2="${W - Rr}" y1="${H - B}" y2="${H - B}"/></svg>`;
}
function hbar(items) {
  const W = 420, rowH = 24, LW = 170, H = items.length * rowH + 8;
  const m = Math.max(...items.map(d => Math.abs(d.value))) || 1, x = scale(-m, m, LW, W - 8);
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="영향 요인">`;
  items.forEach((d, i) => {
    const y0 = 4 + i * rowH, x0 = Math.min(x(0), x(d.value)), w = Math.abs(x(d.value) - x(0));
    svg += `<text x="${LW - 8}" y="${y0 + 15}" text-anchor="end">${esc(d.feature)}</text><rect x="${x0}" y="${y0 + 4}" width="${Math.max(w, 1)}" height="${rowH - 9}" fill="${d.value >= 0 ? UP : DOWN}" rx="2"><title>${d.value.toFixed(3)}</title></rect>`;
  });
  return svg + `<line class="axis" x1="${x(0)}" x2="${x(0)}" y1="0" y2="${H}"/></svg>`;
}

/* ── 툴바 동작 ────────────────────────────────────────── */
function closeSheet() { $('#sheet').hidden = true; }
function openSheet(html, kind) { const s = $('#sheet'); s.innerHTML = html; s.hidden = false; s.dataset.kind = kind || ''; return s; }
async function download(kind) {
  if (!S.result) { toast('먼저 지도에서 후보지를 누르세요'); return; }
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
  let blob, name;
  if (kind === 'csv') {
    const r = S.result; const lines = [['항목', ...r.summary.cols].join(',')];
    r.summary.rows.forEach((k, i) => lines.push([k, ...r.summary.values[i].map(v => isNum(v) ? v : '')].join(',')));
    blob = new Blob(['﻿' + lines.join('\n')], { type: 'text/csv' }); name = `상권요약_${stamp}.csv`;
  } else {
    toast('리포트를 만드는 중이에요');
    blob = await api(`/api/report.${kind}`, req(), true); name = `후보지_${stamp}.${kind}`;
  }
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; a.click(); URL.revokeObjectURL(a.href);
}
function action(act, btn) {
  const sheetOpen = !$('#sheet').hidden;
  closeSheet();
  if (sheetOpen && (act === 'download' || act === 'save') && $('#sheet').dataset.kind === act) return;
  if (act === 'cadastral') {
    if (!S.meta.vworld_key) { toast('.env에 VWORLD_KEY가 없어 지적편집도를 켤 수 없어요'); return; }
    S.cadastral = !S.cadastral; btn.setAttribute('aria-pressed', String(S.cadastral));
    if (!map.getSource('vworld')) {
      map.addSource('vworld', { type: 'raster', tileSize: 256, tiles: [`https://api.vworld.kr/req/wms?SERVICE=WMS&REQUEST=GetMap&VERSION=1.3.0&LAYERS=lp_pa_cbnd_bubun,lp_pa_cbnd_bonbun&STYLES=lp_pa_cbnd_bubun_line,lp_pa_cbnd_bonbun_line&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=256&HEIGHT=256&FORMAT=image/png&TRANSPARENT=true&KEY=${S.meta.vworld_key}&DOMAIN=${S.meta.vworld_domain}`] });
      map.addLayer({ id: 'vworld', type: 'raster', source: 'vworld' }, 'consume');
    }
    vis('vworld', S.cadastral); return;
  }
  if (act === 'roadview') { if (!S.site) { toast('먼저 지도에서 후보지를 누르세요'); return; } window.open(`https://map.kakao.com/link/roadview/${S.site[0]},${S.site[1]}`, '_blank', 'noopener'); return; }
  if (act === 'print') { if (!S.result) { toast('먼저 지도에서 후보지를 누르세요'); return; } window.print(); return; }
  if (act === 'share') { if (!S.site) { toast('먼저 지도에서 후보지를 누르세요'); return; } writeURL(); navigator.clipboard?.writeText(location.href).then(() => toast('공유 링크를 복사했어요'), () => toast(location.href)); return; }
  if (act === 'pdf' || act === 'xlsx') { download(act).catch(e => toast(e.message)); return; }
  if (act === 'download') {
    const s = openSheet(`<button class="btn btn--secondary btn--sm" data-k="pdf">PDF 리포트 받기</button><button class="btn btn--secondary btn--sm" data-k="xlsx">Excel 받기</button><button class="btn btn--secondary btn--sm" data-k="csv">상권요약 CSV 받기</button>`, 'download');
    $$('[data-k]', s).forEach(b => b.addEventListener('click', () => { closeSheet(); download(b.dataset.k).catch(e => toast(e.message)); }));
    return;
  }
  if (act === 'save') {
    if (!S.result) { toast('먼저 지도에서 후보지를 누르세요'); return; }
    const s = openSheet(`<form id="saveform" class="rail__group" style="gap:10px">
      <label class="field"><span class="field__label">후보지 이름</span><input type="text" id="sv-name" value="${esc(`${S.result.address} ${S.cat}`)}" required></label>
      <label class="field"><span class="field__label">메모</span><input type="text" id="sv-memo"></label>
      <button class="btn btn--primary btn--sm" type="submit">후보지 저장</button></form>`, 'save');
    $('#sv-name', s).focus();
    $('#saveform', s).addEventListener('submit', async e => {
      e.preventDefault();
      try { await api('/api/sites', { ...req(), name: $('#sv-name').value || S.result.address, memo: $('#sv-memo').value }); closeSheet(); toast('저장했어요. 후보지 비교에서 볼 수 있어요'); }
      catch (err) { toast(`저장하지 못했어요: ${err.message}`); }
    });
  }
}

/* ── 탭 ───────────────────────────────────────────────── */
function initTabs() {
  const tabs = $$('.bar .tab');
  const show = (t) => {
    tabs.forEach(x => { const on = x === t; x.setAttribute('aria-selected', String(on)); x.tabIndex = on ? 0 : -1; $(`#${x.getAttribute('aria-controls')}`).hidden = !on; });
    const v = t.dataset.view;
    if (v === 'map') setTimeout(() => map.resize(), 0);
    if (v === 'cmp') renderCompare();
    if (v === 'info') renderInfo();
    if (v === 'ev') setTimeout(() => S.evmap?.resize(), 0);
  };
  tabs.forEach((t, i) => {
    t.addEventListener('click', () => show(t));
    t.addEventListener('keydown', e => {
      const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (d) { const n = tabs[(i + d + tabs.length) % tabs.length]; n.focus(); show(n); }
    });
  });
}

/* ── 후보지 비교 ──────────────────────────────────────── */
async function renderCompare() {
  const el = $('#cmp');
  const sites = await api('/api/sites');
  if (!sites.length) { el.innerHTML = '<div class="card-p"><h2>저장한 후보지가 없어요</h2><p class="note">출점 분석에서 후보지를 찍고 저장 도구를 누르세요.</p></div>'; return; }
  const max = Math.max(...sites.map(s => s.sales_p90 || 0)) || 1;
  const W = 1180, rowH = 34, LW = 300, H = sites.length * rowH + 30, x = scale(0, max * 1.05, LW, W - 20);
  let chart = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="후보지별 예상 매출 범위">`;
  [0, 0.25, 0.5, 0.75, 1].forEach(f => { const v = max * 1.05 * f; chart += `<line class="grid" x1="${x(v)}" x2="${x(v)}" y1="0" y2="${H - 22}"/><text x="${x(v)}" y="${H - 6}" text-anchor="middle">${eok(v)}</text>`; });
  sites.forEach((s, i) => {
    const y0 = 8 + i * rowH + rowH / 2;
    chart += `<text x="${LW - 12}" y="${y0 + 4}" text-anchor="end" style="fill:var(--ink);font-size:13px">${esc(s.name)}</text>`;
    if (isNum(s.sales_p10)) chart += `<line x1="${x(s.sales_p10)}" x2="${x(s.sales_p90)}" y1="${y0}" y2="${y0}" stroke="${FAINT}" stroke-width="8" stroke-linecap="round"/>`;
    if (isNum(s.sales_p50)) chart += `<circle cx="${x(s.sales_p50)}" cy="${y0}" r="6" fill="${INK}"/><text x="${x(s.sales_p50)}" y="${y0 - 10}" text-anchor="middle" style="fill:var(--ink)">${eok(s.sales_p50)}</text>`;
  });
  chart += '</svg>';
  el.innerHTML = `<div class="card-p" style="overflow-x:auto"><table class="t"><thead><tr><th>이름</th><th>포맷</th><th class="n">면적</th><th class="n">예상 매출 기준값</th><th class="n">보수 ~ 낙관</th><th class="n">객수/일</th><th class="n">객단가</th><th class="n">순증</th><th class="n">잠식률</th><th class="n">1차 세대</th><th class="n">대형 경쟁</th><th>추세</th><th>상권</th><th>메모</th><th></th></tr></thead><tbody>
    ${sites.map(s => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(fmtName(s.category))}</td><td class="n">${num(s.area)}㎡</td><td class="n">${eok(s.sales_p50)}</td><td class="n">${eok(s.sales_p10)} ~ ${eok(s.sales_p90)}</td><td class="n">${num(s.txn_d)}</td><td class="n">${num(s.basket)}</td><td class="n">${eok(s.net)}</td><td class="n">${isNum(s.cannibal_rate) ? (s.cannibal_rate * 100).toFixed(1) + '%' : '–'}</td><td class="n">${num(s.hh_t1)}</td><td class="n">${num(s.big_comp_t3)}</td><td>${esc(s.badge || '–')}</td><td>${esc(s.area_desc || '–')}</td><td>${esc(s.memo || '')}</td>
      <td style="white-space:nowrap"><button class="btn btn--secondary btn--sm" data-open="${s.site_id}">지도에서 열기</button> <button class="btn btn--secondary btn--sm" data-del="${s.site_id}" aria-label="${esc(s.name)} 삭제">삭제</button></td></tr>`).join('')}
    </tbody></table></div>
    <div class="card-p" style="margin-top:16px"><h2>후보지별 예상 매출 <span class="muted">점 = 기준값, 막대 = 보수 ~ 낙관, 월</span></h2>${chart}</div>
    <div class="actions"><button class="btn btn--secondary" id="cmp-csv">비교표 CSV 받기</button></div>`;
  $$('[data-open]', el).forEach(b => b.addEventListener('click', () => {
    const s = sites.find(x => x.site_id === b.dataset.open);
    Object.assign(S, { site: [s.lat, s.lon], cat: s.category, area: s.area, brand: s.brand || '', radii: s.radii, polygon: s.polygon, mode: s.polygon ? 'polygon' : 'radius' });
    syncControls(); $('#tab-map').click(); map.flyTo({ center: [s.lon, s.lat], zoom: 12.5 }); analyze();
  }));
  $$('[data-del]', el).forEach(b => b.addEventListener('click', async () => { await api(`/api/sites/${b.dataset.del}`, 'DELETE'); renderCompare(); toast('삭제했어요'); }));
  $('#cmp-csv').addEventListener('click', () => {
    const cols = ['name', 'category', 'area', 'sales_p50', 'sales_p10', 'sales_p90', 'txn_d', 'basket', 'net', 'cannibal_rate', 'hh_t1', 'big_comp_t3', 'badge', 'area_desc', 'memo'];
    const csv = [cols.join(','), ...sites.map(s => cols.map(c => `"${String(s[c] ?? '').replace(/"/g, '""')}"`).join(','))].join('\n');
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv' })); a.download = '후보지_비교.csv'; a.click();
  });
}

/* ── 효과 측정 ────────────────────────────────────────── */
function initEffect() {
  const m = S.meta, c = m.causal;
  $('#ev-id').innerHTML = m.events.map(e => `<option value="${e.event_id}">${e.date} · ${e.type === 'open' ? '개점' : '폐점'} · ${esc(e.category)} · ${esc(e.name)} (${esc(e.area)})</option>`).join('');
  $('#ev-r').value = c.treat_radius_km; $('#ev-b').value = c.control_buffer_km; $('#ev-pre').value = c.pre_months; $('#ev-post').value = c.post_months;
  $$('#evform [data-host]').forEach(b => b.addEventListener('click', () => $$('#evform [data-host]').forEach(x => x.setAttribute('aria-checked', String(x === b)))));
  $('#evform').addEventListener('submit', async e => {
    e.preventDefault();
    const st = $('#ev-status'); st.textContent = '이중차분, 합성통제, 우연 여부 검정을 계산하는 중이에요';
    try {
      const r = await api('/api/effect', { event_id: $('#ev-id').value, host_only: $('#evform [data-host="1"]').getAttribute('aria-checked') === 'true',
        treat_radius: Number($('#ev-r').value), control_buffer: Number($('#ev-b').value), pre: Number($('#ev-pre').value), post: Number($('#ev-post').value) });
      st.textContent = `${r.event.date} ${r.event.type === 'open' ? '개점' : '폐점'} · ${r.event.name} 결과예요`;
      renderEffect(r);
    } catch (err) { st.textContent = `분석할 수 없어요: ${err.message}`; }
  });
}
function renderEffect(r) {
  const d = r.did, sc = r.synth, pt = r.pretrend;
  const es = r.event_study;
  const W = 560, H = 260, L = 40, Rr = 10, T = 12, B = 30;
  const xs = es.map(o => o.rel), ys = es.flatMap(o => [Math.exp(o.lo) - 1, Math.exp(o.hi) - 1]);
  const lo = Math.min(...ys, 0) * 1.1, hi = Math.max(...ys, 0) * 1.1;
  const x = scale(Math.min(...xs), Math.max(...xs), L, W - Rr), y = scale(lo, hi, H - B, T);
  let ev = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="이벤트 스터디">`;
  [lo, (lo + hi) / 2, hi].forEach(v => { ev += `<line class="grid" x1="${L}" x2="${W - Rr}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${(v * 100).toFixed(0)}%</text>`; });
  ev += `<line x1="${L}" x2="${W - Rr}" y1="${y(0)}" y2="${y(0)}" stroke="${MUTED}" stroke-dasharray="3 3"/><line x1="${x(-0.5)}" x2="${x(-0.5)}" y1="${T}" y2="${H - B}" stroke="${UP}" stroke-dasharray="4 3"/>`;
  xs.filter(v => v % 3 === 0).forEach(v => { ev += `<text x="${x(v)}" y="${H - 10}" text-anchor="middle">${v}</text>`; });
  es.forEach(o => { const c = o.rel >= 0 ? INK : MUTED; ev += `<line x1="${x(o.rel)}" x2="${x(o.rel)}" y1="${y(Math.exp(o.lo) - 1)}" y2="${y(Math.exp(o.hi) - 1)}" stroke="${c}" stroke-width="1.2"/><circle cx="${x(o.rel)}" cy="${y(Math.exp(o.coef) - 1)}" r="3.2" fill="${c}"/>`; });
  ev += '</svg>';
  const s = sc.series;
  const synthChart = lineChart(s.map(o => o.rel), [
    { values: s.map(o => o.synthetic / 1e8), color: MUTED, width: 2, dash: '5 3', label: '이벤트가 없었다면 (가상의 동네)' },
    { values: s.map(o => o.treated / 1e8), color: UP, width: 2.2, label: '이벤트 동네 실제' }], { w: 560, h: 260, vline: s.findIndex(o => o.rel === 0) - 0.5, label: '처치군과 반사실' });
  const ci = (a) => `${pctTxt(a[0])} ~ ${pctTxt(a[1])}`;
  $('#ev-out').innerHTML = `
    <div class="cards4">
      ${kpi(tip('이중차분 순효과', '이벤트가 난 동네(처치)와 비슷한 다른 동네(대조)의 매출 변화를 이벤트 전후로 비교해, 이벤트 때문에 달라진 부분만 뽑아요.'), pctTxt(d.effect_pct), '', `95% 신뢰구간 ${ci(d.ci_pct)} · 우연일 확률 ${num(d.pvalue, 3)}`)}
      ${kpi(tip('합성통제 효과', '다른 동네들을 섞어 이벤트 전 매출 흐름이 처치 동네와 똑같은 가상의 동네를 만들고, 이벤트 뒤 실제와 가상의 차이를 효과로 봐요.'), pctTxt(sc.effect_pct), '', `대략 신뢰구간 ${ci(sc.ci_pct)}`)}
      ${kpi(tip('사전 추세 비교', '이벤트 전에 처치 동네와 대조 동네의 매출 흐름이 비슷했는지 봐요. 달랐다면 이중차분 결과를 그대로 믿기 어려워요.'), pt.pass ? '비슷함' : '다름', '', `추세 기울기 차이가 우연일 확률 ${num(pt.pvalue, 3)}`)}
      ${kpi(tip('우연 여부 검정', `이벤트가 없던 대조 동네 ${sc.n_placebo}곳에도 똑같이 계산해서, 이 효과가 그보다 큰지 봐요. 값이 작을수록(0.1 미만) 우연이 아닐 가능성이 커요.`), num(sc.pvalue, 3), '', `대조 동네 ${sc.n_placebo}곳과 비교`)}
    </div>
    ${r.warning ? `<p class="callout">${esc(r.warning)}</p>` : ''}
    ${!pt.pass ? '<p class="callout">이벤트 전부터 이벤트 동네와 비교 동네의 매출 흐름이 달랐어요. 신도시 입주처럼 인구가 급변한 곳이면 이중차분 결과를 그대로 믿기 어려워요. 오른쪽 "이벤트가 없었다면" 그래프가 이벤트 전에 실제와 잘 겹치는지 함께 보세요.</p>' : ''}
    <div class="cards2" style="margin-top:16px">
      <div class="card-p"><h2>이중차분 월별 효과 <span class="muted">이벤트 전후 달마다, 이벤트 직전 달 기준</span></h2>${ev}</div>
      <div class="card-p"><h2>실제 매출 vs 이벤트가 없었다면 <span class="muted">억원/월, 가로축은 이벤트 기준 개월</span></h2>${synthChart}</div>
      <div class="card-p"><h2>비교에 쓴 동네 <span class="muted">빨강 이벤트 동네 · 진파랑 가상의 동네 재료 · 연파랑 이중차분 비교 동네</span></h2><div id="evmap" class="evmap"></div></div>
      <div class="card-p"><h2>가상의 동네를 만든 재료 상위 10곳</h2><table class="t"><thead><tr><th>대조 동네</th><th class="n">섞은 비율</th></tr></thead><tbody>
        ${sc.weights.map(w => `<tr><td>${esc(w.name)}</td><td class="n">${num(w.w, 3)}</td></tr>`).join('')}</tbody></table>
        <p class="note" style="margin-top:8px">이벤트 동네 ${d.n_treated}곳 · 비교 동네 ${d.n_control}곳 (후보 ${r.pool_size}곳 중 이벤트 전 흐름이 비슷한 순) · 다른 개폐점 근처 ${r.excluded}곳 제외</p></div>
    </div>
    <div class="card-p" style="margin-top:16px"><h2>해석할 때 주의할 점</h2><ul class="caveats">${r.caveats.map(c => `<li>${esc(c)}</li>`).join('')}</ul></div>`;
  drawEvMap(r);
}
async function drawEvMap(r) {
  await ensureDongs();
  const tset = new Set(r.treated), wset = new Set(r.synth.weights.map(w => w.adm_cd)), cset = new Set(r.controls);
  const feats = dongsGJ.features.filter(f => tset.has(f.properties.adm_cd) || cset.has(f.properties.adm_cd)).map(f => ({ ...f, properties: { ...f.properties, k: tset.has(f.properties.adm_cd) ? 't' : wset.has(f.properties.adm_cd) ? 'w' : 'c' } }));
  S.evmap?.remove();
  S.evmap = new maplibregl.Map({ container: 'evmap', center: [r.event.lon, r.event.lat], zoom: 9.6, attributionControl: { compact: true },
    style: { version: 8, sources: { osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256, attribution: '© OpenStreetMap contributors' } },
      layers: [{ id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-saturation': -0.6 } }] } });
  S.evmap.on('load', () => {
    S.evmap.addSource('d', { type: 'geojson', data: fc(feats) });
    S.evmap.addLayer({ id: 'd', type: 'fill', source: 'd', paint: { 'fill-color': ['match', ['get', 'k'], 't', UP, 'w', DOWN, '#9cbbe0'], 'fill-opacity': 0.6, 'fill-outline-color': '#555' } });
    const el = document.createElement('div'); el.className = 'marker-site';
    new maplibregl.Marker({ element: el }).setLngLat([r.event.lon, r.event.lat]).addTo(S.evmap);
    const b = new maplibregl.LngLatBounds([r.event.lon, r.event.lat], [r.event.lon, r.event.lat]);
    const walk = c => (typeof c[0] === 'number' ? b.extend(c) : c.forEach(walk));
    feats.forEach(f => walk(f.geometry.coordinates));
    S.evmap.fitBounds(b, { padding: 24, duration: 0 });
  });
}

/* ── 데이터·모델 ──────────────────────────────────────── */
function md(text) {
  const out = []; let list = false, table = [];
  const flushT = () => { if (table.length) { const rows = table.filter(r => !/^\|[-| ]+\|$/.test(r)).map(r => r.split('|').slice(1, -1).map(c => c.trim())); out.push(`<table class="t"><thead><tr>${rows[0].map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.slice(1).map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`); table = []; } };
  for (const line of text.split('\n')) {
    if (line.startsWith('|')) { table.push(line); continue; } flushT();
    if (line.startsWith('- ')) { if (!list) { out.push('<ul>'); list = true; } out.push(`<li>${esc(line.slice(2))}</li>`); continue; }
    if (list) { out.push('</ul>'); list = false; }
    if (line.startsWith('## ')) out.push(`<h2>${esc(line.slice(3))}</h2>`);
    else if (line.startsWith('# ')) out.push(`<h1>${esc(line.slice(2))}</h1>`);
    else if (line.trim()) out.push(`<p>${esc(line)}</p>`);
  }
  flushT(); if (list) out.push('</ul>');
  return out.join('');
}
function methodsExplainer(m) {
  const lam = m.huff.lambda, al = m.huff.alpha, f1 = (x, d = 1) => x.toFixed(d);
  const distX = 2 ** lam, areaX = 2 ** al;
  // 흡인력 예시: 칸의 장보기 1억원, X=1,000㎡·1km, Y=2,000㎡·2km
  const ax = 1, ay = (2 ** al) / (2 ** lam), px = ax / (ax + ay), py = ay / (ax + ay);
  // 유사점 예시: 유사점 1,000㎡ 월 5억 → 후보 1,200㎡
  const adj = 5 * (1.2 ** al);
  const reach = Object.entries(m.reach_km).map(([k, v]) => `${fmtName(k)} ${v}km`).join(' · ');
  const step = (n, t, b) => `<li><span class="ex-step__n">${n}</span><div><b>${t}</b><p>${b}</p></div></li>`;
  return `
  <section class="ex">
    <h2 class="ex__h">예상 매출은 세 가지 방법으로 계산해요</h2>
    <p class="ex__lead">화면의 <b>예상 매출 기준값</b>은 <b>AI 예측 모델</b> 값이에요. <b>유사점 비교</b>와 <b>상권 흡인력 모델</b>은 같은 자리를 다른 방식으로 계산해 AI 값이 상식에 맞는지 확인하는 용도예요. 세 값이 비슷하면 믿을 만하고, 크게 다르면 원인을 살펴봐야 해요.</p>
    <div class="ex__grid">
      <article class="ex-card">
        <p class="ex-card__tag">방법 1 · 화면 기준값</p>
        <h3>AI 예측 모델</h3>
        <p class="ex-card__one">경기도 마트·슈퍼 <b>${num(m.n_stores)}곳</b>의 매출과 주변 조건을 보고 “이런 자리면 매출이 이 정도”라는 규칙을 스스로 배운 모델이에요.</p>
        <ol class="ex-step">
          ${step(1, '후보지 주변을 숫자로 바꿔요', `1·2·3차 상권마다 세대수, 인구, 직장인 수, 장보기 수요, 아파트 가격, 1인 가구·고령 비율, 3년 세대 증가, 새 아파트 입주, 경쟁점 수와 면적 등 <b>${m.n_features}개 요인</b>을 계산해요.`)}
          ${step(2, '배운 규칙에 넣어요', `“세대수가 8천 넘나? 경쟁 SSM이 2곳 이하인가?” 같은 질문 나무 수백 개의 답을 더해 매출을 내요. 배울 때는 <b>${m.feature_as_of}</b> 상권 조건으로 <b>${m.label_period.join(' ~ ')}</b> 매출을 맞히게 해서, 미래 정보가 섞이지 않게 했어요.`)}
          ${step(3, '범위로 보여 줘요', '기준값은 가장 그럴듯한 값이에요. <b>보수</b>는 10번 중 9번은 이보다 많을 값, <b>낙관</b>은 10번 중 9번은 이보다 적을 값이에요.')}
        </ol>
        <dl class="ex-num"><div><dt>평균 오차율</dt><dd>${f1(m.wape * 100)}%</dd></div><div><dt>실제가 보수~낙관 사이에 든 비율</dt><dd>${f1(m.coverage * 100, 0)}%</dd></div></dl>
        <p class="ex-card__note">시험 방법: 시군 하나를 통째로 빼고 나머지로 배운 뒤 빠진 시군 점포를 맞혀 봤어요. 처음 보는 지역에서도 맞는지 보려는 방식이에요. 어떤 요인이 매출을 올리고 내렸는지는 결과 화면의 <b>영향 요인</b> 탭에 나와요.</p>
        <p class="ex-card__warn">조심할 점: 학습한 점포와 많이 다른 자리(아주 큰 신도시 한복판, 외곽 농촌)는 오차가 커요.</p>
      </article>

      <article class="ex-card">
        <p class="ex-card__tag">방법 2 · 확인용</p>
        <h3>유사점 비교</h3>
        <p class="ex-card__one">점포개발팀이 하던 방식 그대로예요. 상권 조건이 가장 비슷한 <b>같은 업태 점포 10곳</b>의 매출을 가져와 평균해요.</p>
        <ol class="ex-step">
          ${step(1, '조건이 비슷한 점포를 찾아요', `면적, 1·2·3차 세대수, 장보기 수요, 아파트 가격 등 ${m.n_analog_feats}개 조건의 차이가 가장 작은 같은 업태 점포 10곳을 골라요. 지도에 분홍 번호(1~10)로 나와요.`)}
          ${step(2, '면적 차이를 맞춰요', `유사점 매출 × (후보 면적 ÷ 유사점 면적)<sup>${f1(al, 2)}</sup><br>예: 1,000㎡ 유사점이 월 5억이면, 1,200㎡ 후보는 5억 × 1.2<sup>${f1(al, 2)}</sup> = <b>${f1(adj, 2)}억</b>`)}
          ${step(3, '더 비슷한 점포에 무게를 더 줘요', '10곳을 그냥 평균하지 않고, 조건이 더 비슷한 점포일수록 크게 반영해 평균해요.')}
        </ol>
        <p class="ex-card__note">좋은 점: 어느 점포와 비교했는지 이름과 매출을 바로 확인할 수 있어 품의 근거로 쓰기 쉬워요 (결과 화면 <b>유사점</b> 탭).</p>
        <p class="ex-card__warn">조심할 점: 비슷한 점포가 적은 지역은 덜 비슷한 점포까지 끌어와 오차가 커져요. 상권 조건이 같아도 점포 운영 차이(주차, 신선 품질)는 반영 못 해요.</p>
      </article>

      <article class="ex-card">
        <p class="ex-card__tag">방법 3 · 확인용 + 잠식 계산</p>
        <h3>상권 흡인력 모델</h3>
        <p class="ex-card__one">“손님은 <b>가까운</b> 가게, <b>큰</b> 가게에 더 간다”는 원리로, 동네마다 장보기 돈이 주변 가게들에 어떻게 나뉘는지 계산해요.</p>
        <ol class="ex-step">
          ${step(1, '가게마다 끌어당기는 힘을 매겨요', `끌림 = 면적<sup>${f1(al, 2)}</sup> ÷ 거리<sup>${f1(lam, 2)}</sup><br>거리가 2배 멀어지면 끌림은 <b>${f1(distX)}분의 1</b>, 면적이 2배 넓으면 끌림은 <b>${f1(areaX)}배</b>예요.`)}
          ${step(2, '끌림 비율대로 돈을 나눠요', `예: 장보기 돈 1억원인 동네 옆에 X(1,000㎡, 1km)와 Y(2,000㎡, 2km)가 있으면 X가 <b>${f1(px * 100, 0)}%(${num(Math.round(px * 10000))}만원)</b>, Y가 <b>${f1(py * 100, 0)}%(${num(Math.round(py * 10000))}만원)</b>를 가져가요.`)}
          ${step(3, '후보 점포를 넣고 다시 나눠요', '후보 점포가 가져오는 돈이 예상 매출이에요. 이때 자사점에서 빠져나가는 돈이 <b>자사점 잠식</b>, 예상 매출에서 잠식을 뺀 값이 <b>잠식 후 순증</b>이에요.')}
        </ol>
        <dl class="ex-num"><div><dt>거리 민감도</dt><dd>${f1(lam, 2)}</dd></div><div><dt>면적 민감도</dt><dd>${f1(al, 2)}</dd></div></dl>
        <p class="ex-card__note">두 민감도는 경기도 행정동 ${num(m.huff.n_dongs)}곳의 실제 카드매출과 가장 잘 맞는 값으로 정했어요. 손님이 오는 최대 거리는 ${reach}로 잡았어요. 공공데이터에는 점포별 매출이 없어서, AI 모델이 배우는 점포 매출도 이 방법으로 동네 카드매출을 나눠 만들었어요.</p>
        <p class="ex-card__warn">조심할 점: 도로·하천·주차 같은 실제 접근성은 모르고 직선거리만 봐요. 브랜드 선호도도 반영 못 해요.</p>
      </article>
    </div>

    <h2 class="ex__h">데이터는 이렇게 흘러가요</h2>
    <ol class="ex-flow">
      <li><b>공공데이터</b><span>동네별 카드매출, 인구·세대, 아파트, 점포 위치</span></li>
      <li><b>육각 격자로 쪼개기</b><span>동네 값을 약 0.1㎢ 칸으로 세대수 비례 배분</span></li>
      <li><b>점포 매출 만들기</b><span>흡인력 모델로 동네 카드매출을 점포별로 나눔</span></li>
      <li><b>AI 학습</b><span>${num(m.n_stores)}개 점포, 시군 단위로 나눠 시험</span></li>
      <li><b>후보지 예측</b><span>AI 기준값 + 유사점·흡인력으로 확인</span></li>
    </ol>
  </section>`;
}
async function renderInfo() {
  const r = await api('/api/info'); const q = r.quality;
  const kv = (o) => `<dl class="kv">${Object.entries(o).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v && typeof v === 'object' ? (Array.isArray(v) ? v.map(esc).join('<br>') : Object.entries(v).map(([a, b]) => `${esc(a)}: ${esc(b)}`).join('<br>')) : esc(v)}</dd>`).join('')}</dl>`;
  $('#info').innerHTML = `<header class="page__head"><h1 class="page__title">데이터와 모델</h1><p class="muted">예상 매출을 어떻게 계산하는지, 어떤 데이터로 얼마나 맞는지 정리했어요. 데이터 기간 ${q.period_start} ~ ${q.period_end} · 학습 범위 ${esc(r.model.training_scope)}</p></header>
    ${methodsExplainer(r.model)}
    <details class="ex-more"><summary>자세한 데이터 품질과 검증 수치</summary>
    <div class="cards2"><div class="card-p"><h2>데이터 품질 </h2>${kv({ '지역': q.region, '데이터': q.data_mode, '기간': `${q.period_start} ~ ${q.period_end}`, '카드 소비 패턴 기간': q.s3_period.join(' ~ '), '시군': q.n_sigungu, '행정동': q.n_adm_dong, '육각 격자 칸 수': q.n_h3_cells, '월 수': q.n_months, '점포': q.n_stores, '이벤트': q.n_events, '셀 결측률': q.missing_rate_dim_h3, '매출 결측률': q.missing_rate_fact_dong_sales, '안분 합계 보존': q.dasymetric_sum_preserved })}
      <h2 style="margin-top:16px">어댑터 (config/sources.yaml)</h2>${kv({ '타깃': r.adapters.target, '피처': r.adapters.features, '참조': r.adapters.reference })}</div>
      <div class="card-p md">${md(r.model_report)}</div></div></details>`;
}

init().catch(err => { document.body.insertAdjacentHTML('beforeend', `<p class="callout" style="position:fixed;top:70px;left:20px">앱을 시작하지 못했어요: ${esc(err.message)}. 서버(uv run slp-api)가 켜져 있는지 확인하세요.</p>`); });
