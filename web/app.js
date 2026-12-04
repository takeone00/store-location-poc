/* 출점·상권분석 POC 프론트엔드. 백엔드: slp.api.server (FastAPI). 지도: MapLibre GL + OSM 래스터 타일. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const UP = '#b3261e', DOWN = '#1f5fa8', INK = '#2b2622', MUTED = '#655c58', ACTION = '#0f7d45', FAINT = '#a29c99';
const CAT_COLOR = { '대형마트': INK, 'SSM': DOWN, '식자재마트': ACTION, '슈퍼': '#8a6f5c', '편의점': FAINT };
const LAYERS = [
  { id: 'consume', label: '행정동 소비 단계구분도' },
  { id: 'trend', label: '매출 증감 분포도' },
  { id: 'h3', label: '세대 분포 (H3)' },
  { id: 'stores', label: '경쟁점 (대형 포맷)', on: true, swatch: DOWN },
  { id: 'own', label: '자사점', on: true, swatch: ACTION },
  { id: 'apt', label: '아파트 단지 (상권 안)', swatch: '#6d8f5a' },
  { id: 'small', label: '슈퍼·편의점 (상권 안)', swatch: '#8a6f5c' },
  { id: 'analog', label: '유사점포 TOP10', on: true, swatch: ACTION },
];

const S = {
  meta: null, cat: 'SSM', area: 1200, brand: '', mode: 'radius', iso: 'car', radii: [1, 2, 3], polygon: null,
  site: null, tool: 'pick', layers: new Set(LAYERS.filter(l => l.on).map(l => l.id)), tmetric: 'l3m_yoy',
  tmonth: null, result: null, cadastral: false, draft: [], measure: [], radiusCenter: null, seq: 0,
};
let map, dongsGJ = null, markers = [];

/* ── 형식 ─────────────────────────────────────────────── */
const isNum = v => typeof v === 'number' && Number.isFinite(v);
const eok = v => isNum(v) ? `${(v / 1e8).toLocaleString('ko-KR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}억` : '–';
const num = (v, d = 0) => isNum(v) ? v.toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–';
const pctTxt = (v, d = 1) => isNum(v) ? `${v > 0 ? '+' : ''}${(v * 100).toFixed(d)}%` : '–';
const pct = (v, d = 1) => !isNum(v) ? '<span class="na">데이터 부족</span>'
  : `<span class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${v > 0 ? '▲' : v < 0 ? '▼' : ''}${pctTxt(v, d)}</span>`;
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
  $('#in-cat').innerHTML = Object.keys(m.formats).map(c => `<option>${c}</option>`).join('');
  $('#in-brand').innerHTML += m.brands.map(b => `<option>${esc(b)}</option>`).join('');
  $('#in-tmetric').innerHTML = ['mom', 'l3m_vs_p3m', 'yoy', 'l3m_yoy', 'rel_yoy'].map(k => `<option value="${k}">${esc(m.metric_labels[k])}</option>`).join('');
  $('#in-tmetric').value = S.tmetric;
  const tm = $('#in-tmonth'); tm.max = m.months.length - 13; tm.value = tm.max; S.tmonth = m.months[m.months.length - 1];
  $('#layers').innerHTML = LAYERS.map(l => `<label class="check"><input type="checkbox" value="${l.id}" ${S.layers.has(l.id) ? 'checked' : ''}><span>${l.label}</span>${l.swatch ? `<i class="swatch" style="background:${l.swatch}"></i>` : ''}</label>`).join('');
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
  $('#o-tmonth').textContent = S.tmonth;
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
  $('#in-tmonth').addEventListener('input', e => { S.tmonth = S.meta.months[12 + Number(e.target.value)]; $('#o-tmonth').textContent = S.tmonth; });
  $('#in-tmonth').addEventListener('change', () => loadTrend());
  $$('.toolbar [data-tool]').forEach(b => b.addEventListener('click', () => setTool(S.tool === b.dataset.tool && b.dataset.tool !== 'pick' ? 'pick' : b.dataset.tool)));
  $$('.toolbar [data-act]').forEach(b => b.addEventListener('click', () => action(b.dataset.act, b)));
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { setTool('pick'); closeSheet(); } });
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
    map.addLayer({ id: 'h3', type: 'fill', source: 'h3', layout: { visibility: 'none' }, paint: { 'fill-color': ['interpolate', ['linear'], ['get', 'r'], 0, '#f1ece4', 0.5, '#8fb39a', 1, '#0f5c35'], 'fill-opacity': 0.55 } });
    map.addLayer({ id: 'site-fill', type: 'fill', source: 'site', filter: ['==', ['get', 'tier'], 1], paint: { 'fill-color': INK, 'fill-opacity': 0.05 } });
    map.addLayer({ id: 'site-line', type: 'line', source: 'site', filter: ['<', ['get', 'tier'], 3], paint: { 'line-color': ['match', ['get', 'tier'], 1, INK, MUTED], 'line-width': ['match', ['get', 'tier'], 1, 2.5, 1.6] } });
    map.addLayer({ id: 'site-line3', type: 'line', source: 'site', filter: ['==', ['get', 'tier'], 3], paint: { 'line-color': FAINT, 'line-width': 1.4, 'line-dasharray': [3, 2] } });
    map.addLayer({ id: 'small', type: 'circle', source: 'small', layout: { visibility: 'none' }, paint: { 'circle-radius': 3, 'circle-color': ['match', ['get', 'category'], '편의점', FAINT, '#8a6f5c'], 'circle-stroke-color': '#fff', 'circle-stroke-width': 0.8 } });
    map.addLayer({ id: 'apt', type: 'circle', source: 'apt', layout: { visibility: 'none' }, paint: { 'circle-radius': ['interpolate', ['linear'], ['get', 'households'], 200, 3, 2500, 9], 'circle-color': '#6d8f5a', 'circle-opacity': 0.55, 'circle-stroke-color': '#fff', 'circle-stroke-width': 0.8 } });
    map.addLayer({ id: 'stores', type: 'circle', source: 'stores', paint: {
      'circle-radius': ['match', ['get', 'category'], '대형마트', 7, 'SSM', 5, 4],
      'circle-color': ['match', ['get', 'category'], '대형마트', INK, 'SSM', DOWN, ACTION], 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.2 } });
    map.addLayer({ id: 'own', type: 'circle', source: 'stores', filter: ['==', ['get', 'brand'], '__none__'], paint: { 'circle-radius': 8, 'circle-color': '#fff', 'circle-stroke-color': ACTION, 'circle-stroke-width': 3 } });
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
      if (id === 'consume') html = `<b>${esc(p.name)}</b><br>마트·슈퍼 카드매출 월평균 ${eok(p.sales)}`;
      else if (id === 'trend') html = `<b>${esc(p.name)}</b><br>${esc(S.meta.metric_labels[S.tmetric])} ${isNum(p.tv) ? pctTxt(p.tv) : '데이터 부족'}`;
      else if (id === 'apt') html = `<b>${esc(p.name)}</b><br>${num(p.households)}세대 · ${esc(p.status)} ${p.year}`;
      else html = `<b>${esc(p.name)}</b><br>${esc(p.category)}${p.area ? ` · ${num(p.area)}㎡` : ''}`;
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
  const tv = await api(`/api/layers/trend?metric=${S.tmetric}&month=${S.tmonth}`);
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
    el.innerHTML = `${esc(S.meta.metric_labels[S.tmetric])} · ${S.tmonth}<div class="legend__bar" style="background:linear-gradient(90deg,${DOWN},#f2eeec,${UP})"></div><div class="legend__ticks"><span>${pctTxt(-S.trendLim, 0)}</span><span>0</span><span>${pctTxt(S.trendLim, 0)}</span></div>`;
  } else if (S.layers.has('consume') && S.consumeBins) {
    el.hidden = false;
    el.innerHTML = `마트·슈퍼 카드매출 월평균 (5분위)<div class="legend__bar" style="background:linear-gradient(90deg,#f4efe6,#e2cfb2,#c9a77c,#a87a4b,#7a4f2a)"></div><div class="legend__ticks"><span>${eok(S.consumeBins[0])}</span><span>${eok(S.consumeBins[3])}+</span></div>`;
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
  if (isNum(b.l3m_yoy)) h += `<span class="muted">L3M YoY ${pct(b.l3m_yoy)} · 상대성장 ${pct(b.rel)}</span>`;
  return h;
}

function renderResult(r) {
  $('#empty').hidden = true;
  const el = $('#result'); el.hidden = false;
  const s = r.site, sm = r.sales_m, b = r.basket, t = r.txn_d;
  const areaDesc = S.mode === 'polygon' ? '그린 다각형 (+1km/+2km)' : effRadii().map(x => `${x}km`).join(' / ');
  const idx = Object.fromEntries(r.summary.rows.map((k, i) => [k, i]));
  const nb = r.nearest_big[0];
  el.innerHTML = `
    <div class="r-head">
      <h1 class="r-title">${esc(r.address)}</h1>
      <p class="r-sub"><span>용도지역 <b>${esc(r.zoning)}</b></span><span>${s.lat.toFixed(5)}, ${s.lon.toFixed(5)}</span><span>상권 ${areaDesc}</span>
        <a class="link" href="https://map.kakao.com/link/roadview/${s.lat},${s.lon}" target="_blank" rel="noopener">카카오 로드뷰</a>
        <a class="link" href="https://map.naver.com/p?c=${s.lon},${s.lat},17,0,0,0,dh" target="_blank" rel="noopener">네이버 지도</a></p>
      <div class="r-badges">${badgeHtml(r.badge)}</div>
    </div>
    <div class="kpis">
      ${kpi('예상 매출 (월)', eok(sm.p50), '', `P10 ${eok(sm.p10)} ~ P90 ${eok(sm.p90)}<br>연 ${eok(r.sales_y.p50)} · 1년 후(추세 연장) ${eok(r.trend_1y_p50)}`)}
      ${kpi('예상 객수 (일)', num(t.p50), '명', `P10 ${num(t.p10)} ~ P90 ${num(t.p90)}<br>월 ${num(r.txn_m.p50)}명 · 카드 결제건수 기반`)}
      ${kpi('객단가', num(b.p50), '원', `P10 ${num(b.p10)} ~ P90 ${num(b.p90)}`)}
      ${s.brand ? kpi('잠식 후 순증 (월)', eok(r.net_m), '', `잠식 ${eok(r.cannibal_m)} (${pctTxt(r.huff.cannibal_rate).replace('+', '')}) · ${esc(s.brand)}`)
                : kpi('잠식 후 순증', '–', '', '왼쪽에서 자사 브랜드를 고르면 계산해요')}
    </div>
    <table class="t"><thead><tr><th>방법</th><th class="n">P50 (월)</th><th class="n">범위</th></tr></thead><tbody>
      <tr class="is-strong"><td>ML (LightGBM 분위수)</td><td class="n">${eok(r.methods.ml.p50)}</td><td class="n">${eok(r.methods.ml.p10)} ~ ${eok(r.methods.ml.p90)}</td></tr>
      <tr><td>유사점포법 (TOP10)</td><td class="n">${eok(r.methods.analog.p50)}</td><td class="n">${eok(r.methods.analog.p10)} ~ ${eok(r.methods.analog.p90)}</td></tr>
      <tr><td>Huff 모델</td><td class="n">${eok(r.methods.huff.p50)}</td><td class="n">–</td></tr></tbody></table>
    <div class="block"><h2 class="block__title">상권 요약 <span class="muted">1차 / 2차 / 3차</span></h2>
      <table class="t"><thead><tr><th></th>${r.summary.cols.map(c => `<th class="n">${c}</th>`).join('')}</tr></thead><tbody>
      ${SUMMARY_ROWS.filter(k => k in idx).map(k => `<tr><td>${k}</td>${r.summary.values[idx[k]].map(v => `<td class="n">${cellFmt(k, v)}</td>`).join('')}</tr>`).join('')}
      </tbody></table>
      ${nb ? `<p class="note" style="margin-top:8px">가장 가까운 대형 경쟁점: <b>${esc(nb.name)}</b> (${esc(nb.category)}, ${num(nb.area)}㎡, ${num(nb.dist, 2)}km)</p>` : ''}
    </div>
    <div class="block"><h2 class="block__title">아파트 단지 TOP5 <span class="muted">세대수 순</span></h2>${aptTable(r.apt.slice(0, 5))}</div>
    <div class="subtabs" role="tablist" aria-label="상세">
      ${['추세', '시간대·요일', 'SHAP', '유사점포', '잠식', '경쟁점·단지'].map((n, i) => `<button class="subtab" role="tab" aria-selected="${i === 0}" data-sub="${i}">${n}</button>`).join('')}
    </div>
    <div id="sub"></div>
    <div class="actions">
      <button class="btn btn--primary" data-act="save">후보지 저장</button>
      <button class="btn btn--secondary" data-act="pdf">PDF 받기</button>
      <button class="btn btn--secondary" data-act="xlsx">Excel 받기</button>
      <button class="btn btn--secondary" data-act="share">링크 복사</button>
    </div>
    <p class="notice">공공데이터·카드매출 기반 추정치예요. 현금·일부 간편결제는 빠질 수 있어요. 데이터 기준 기간 ${r.meta.data_period[0]}~${r.meta.data_period[1]} · 모델 타깃 기간 ${r.meta.label_period[0]}~${r.meta.label_period[1]} · 학습 범위 ${esc(r.meta.training_scope)} · 계산 ${r.meta.elapsed_sec.toFixed(2)}초.${r.meta.data_mode === 'synthetic' ? ' <b>합성(가짜) 데이터 결과예요.</b>' : ''}</p>`;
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
    const head = ['MoM', 'MoM-2', 'L3M vs P3M', 'YoY', 'L3M YoY', '상대성장'];
    el.innerHTML = (s ? `<h2 class="block__title">상권 마트·슈퍼 매출 <span class="muted">행정동 안분 합, 억원/월</span></h2>${lineChart(s.months, [
      { values: s.prev.map(v => isNum(v) ? v / 1e8 : null), color: FAINT, width: 1.4, dash: '4 3', label: '전년 동월' },
      { values: s.value.map(v => v / 1e8), color: '#b9b0ac', width: 1.4, label: '월 매출' },
      { values: s.ma3.map(v => isNum(v) ? v / 1e8 : null), color: INK, width: 2.4, label: '3개월 이동평균' }])}` : '') +
      `<div class="tscroll"><table class="t"><thead><tr><th>상권</th><th>지표</th>${head.map(h => `<th class="n">${h}</th>`).join('')}</tr></thead><tbody>
      ${r.trend.table.map(row => row['지표'].startsWith('경쟁점')
        ? `<tr><td>${row['상권']}</td><td>${row['지표']}</td><td class="n" colspan="6">${row.yoy > 0 ? '+' : ''}${row.yoy}개 (개점 ${r.competitors_12m.open} / 폐점 ${r.competitors_12m.close})</td></tr>`
        : `<tr><td>${row['상권']}</td><td>${row['지표']}</td>${cols.map(c => `<td class="n">${c === 'rel_yoy' && row['지표'] !== '매출' ? '–' : pct(row[c])}</td>`).join('')}</tr>`).join('')}
      </tbody></table></div><p class="note" style="margin-top:8px">MoM은 명절·일수 영향이 커서 참고만 해요. 판단은 L3M YoY와 상대성장(경기도 L3M YoY ${pctTxt(r.market_l3m_yoy)} 대비)으로 해요. 객수·객단가는 S3 기간만 있어 YoY가 짧아요. 명목 기준이에요.</p>`;
  } else if (i === 1) {
    const p = r.profile;
    if (!p.hour) { el.innerHTML = '<p class="note">주변 행정동에 S3 데이터가 없어요.</p>'; return; }
    const p50 = r.sales_m.p50;
    const hours = Object.keys(p.hour).sort();
    const wd = ['월', '화', '수', '목', '금', '토', '일'];
    el.innerHTML = `<h2 class="block__title">시간대별 예상 매출 <span class="muted">억원/월</span></h2>${barChart(hours, hours.map(h => p.hour[h] * p50 / 1e8), INK, hours.map(h => `${(p.hour[h] * 100).toFixed(0)}%`))}
      <h2 class="block__title" style="margin-top:16px">요일별 예상 매출 <span class="muted">억원/월</span></h2>${barChart(wd, wd.map(d => (p.weekday[d] || 0) * p50 / 1e8), ACTION, wd.map(d => `${((p.weekday[d] || 0) * 100).toFixed(0)}%`))}
      <p class="note">S3 카드 소비 ${p.period[0]}~${p.period[1]}, 1·2차 상권 행정동 가중 비중 × P50 매출이에요. 인력 운영과 영업시간 검토용이에요.</p>`;
  } else if (i === 2) {
    el.innerHTML = `<h2 class="block__title">P50 예측 기여도 <span class="muted">log 매출 기준</span></h2>${hbar(r.shap)}<p class="note">+면 예상 매출을 올린 변수, −면 낮춘 변수예요. 매장면적의 기본 효과(α·log 면적)는 모델 타깃 오프셋에 들어가서 여기엔 나머지만 보여요.</p>`;
  } else if (i === 3) {
    el.innerHTML = `<table class="t"><thead><tr><th class="n">#</th><th>포맷·브랜드</th><th class="n">면적</th><th class="n">유사도</th><th class="n">추정매출</th><th class="n">면적보정</th></tr></thead><tbody>
      ${r.analog.map((a, k) => `<tr data-lat="${a.lat}" data-lon="${a.lon}"><td class="n">${k + 1}</td><td>${esc(a.category)} · ${esc(a.brand)}</td><td class="n">${num(a.area)}㎡</td><td class="n">${num(a.similarity, 3)}</td><td class="n">${eok(a.label)}</td><td class="n">${eok(a.adj_sales)}</td></tr>`).join('')}
      </tbody></table><p class="note" style="margin-top:8px">지도의 초록 번호가 유사점포 위치예요. 행을 누르면 그 점포로 가요. 같은 포맷 점포를 세대·수요·경쟁·면적 피처의 표준화 거리로 골랐어요.</p>`;
  } else if (i === 4) {
    const h = r.huff;
    el.innerHTML = `<div class="kpis">${kpi('신규점 매출 (Huff, 월)', eok(h.new_sales), '', `λ ${num(h.lambda, 2)} · α ${num(h.alpha, 2)}`)}${kpi('자사점 잠식액 (월)', eok(h.own_cannibal), '', S.brand ? esc(S.brand) : '자사 브랜드 미지정')}${kpi('순증 (Huff, 월)', eok(h.net_gain), '', '총매출 − 자사점 잠식액')}${kpi('잠식률', S.brand ? pctTxt(h.cannibal_rate).replace('+', '') : '–', '', '결과 패널 잠식액 = 잠식률 × ML P50')}</div>
      ${h.table.length ? `<table class="t"><thead><tr><th>${S.brand ? '자사점' : '영향받는 점포'}</th><th class="n">거리</th><th class="n">기존 추정매출</th><th class="n">감소액</th><th class="n">감소율</th></tr></thead><tbody>
      ${h.table.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${num(x.dist, 2)}km</td><td class="n">${eok(x.base_sales)}</td><td class="n">${eok(x.loss)}</td><td class="n">${isNum(x.loss_rate) ? (x.loss_rate * 100).toFixed(1) + '%' : '–'}</td></tr>`).join('')}</tbody></table>` : '<p class="note">영향받는 점포가 없어요.</p>'}`;
  } else {
    const comp = r.competitors;
    el.innerHTML = `<h2 class="block__title">경쟁점 <span class="muted">${comp.length}개, 가까운 순</span></h2>
      <table class="t"><thead><tr><th>점포</th><th>포맷</th><th class="n">면적</th><th class="n">차수</th><th class="n">거리</th></tr></thead><tbody>
      ${comp.slice(0, 60).map(c => `<tr data-lat="${c.lat}" data-lon="${c.lon}"><td>${esc(c.name)}</td><td>${esc(c.category)}</td><td class="n">${num(c.area)}㎡</td><td class="n">${c.tier}차</td><td class="n">${num(c.dist, 2)}km</td></tr>`).join('')}</tbody></table>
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
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="SHAP 기여도">`;
  items.forEach((d, i) => {
    const y0 = 4 + i * rowH, x0 = Math.min(x(0), x(d.value)), w = Math.abs(x(d.value) - x(0));
    svg += `<text x="${LW - 8}" y="${y0 + 15}" text-anchor="end">${esc(d.feature)}</text><rect x="${x0}" y="${y0 + 4}" width="${Math.max(w, 1)}" height="${rowH - 9}" fill="${d.value >= 0 ? UP : DOWN}" rx="2"><title>${d.value.toFixed(3)}</title></rect>`;
  });
  return svg + `<line class="axis" x1="${x(0)}" x2="${x(0)}" y1="0" y2="${H}"/></svg>`;
}

/* ── 툴바 동작 ────────────────────────────────────────── */
function closeSheet() { $('#sheet').hidden = true; }
function openSheet(html) { const s = $('#sheet'); s.innerHTML = html; s.hidden = false; return s; }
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
    const s = openSheet(`<button class="btn btn--secondary btn--sm" data-k="pdf">PDF 리포트 받기</button><button class="btn btn--secondary btn--sm" data-k="xlsx">Excel 받기</button><button class="btn btn--secondary btn--sm" data-k="csv">상권요약 CSV 받기</button>`);
    $$('[data-k]', s).forEach(b => b.addEventListener('click', () => { closeSheet(); download(b.dataset.k).catch(e => toast(e.message)); }));
    return;
  }
  if (act === 'save') {
    if (!S.result) { toast('먼저 지도에서 후보지를 누르세요'); return; }
    const s = openSheet(`<form id="saveform" class="rail__group" style="gap:10px">
      <label class="field"><span class="field__label">후보지 이름</span><input type="text" id="sv-name" value="${esc(`${S.result.address} ${S.cat}`)}" required></label>
      <label class="field"><span class="field__label">메모</span><input type="text" id="sv-memo"></label>
      <button class="btn btn--primary btn--sm" type="submit">후보지 저장</button></form>`);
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
  el.innerHTML = `<div class="card-p" style="overflow-x:auto"><table class="t"><thead><tr><th>이름</th><th>포맷</th><th class="n">면적</th><th class="n">예상매출 P50</th><th class="n">P10~P90</th><th class="n">객수/일</th><th class="n">객단가</th><th class="n">순증</th><th class="n">잠식률</th><th class="n">1차 세대</th><th class="n">대형 경쟁</th><th>추세</th><th>상권</th><th>메모</th><th></th></tr></thead><tbody>
    ${sites.map(s => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(s.category)}</td><td class="n">${num(s.area)}㎡</td><td class="n">${eok(s.sales_p50)}</td><td class="n">${eok(s.sales_p10)} ~ ${eok(s.sales_p90)}</td><td class="n">${num(s.txn_d)}</td><td class="n">${num(s.basket)}</td><td class="n">${eok(s.net)}</td><td class="n">${isNum(s.cannibal_rate) ? (s.cannibal_rate * 100).toFixed(1) + '%' : '–'}</td><td class="n">${num(s.hh_t1)}</td><td class="n">${num(s.big_comp_t3)}</td><td>${esc(s.badge || '–')}</td><td>${esc(s.area_desc || '–')}</td><td>${esc(s.memo || '')}</td>
      <td style="white-space:nowrap"><button class="btn btn--secondary btn--sm" data-open="${s.site_id}">지도에서 열기</button> <button class="btn btn--secondary btn--sm" data-del="${s.site_id}" aria-label="${esc(s.name)} 삭제">삭제</button></td></tr>`).join('')}
    </tbody></table></div>
    <div class="card-p" style="margin-top:16px"><h2>후보지별 예상 매출 <span class="muted">점 = P50, 막대 = P10~P90, 월</span></h2>${chart}</div>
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
    const st = $('#ev-status'); st.textContent = 'DiD 이벤트 스터디, 합성통제, 위약검정을 계산하는 중이에요';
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
    { values: s.map(o => o.synthetic / 1e8), color: MUTED, width: 2, dash: '5 3', label: '합성통제 (반사실)' },
    { values: s.map(o => o.treated / 1e8), color: UP, width: 2.2, label: '처치군 실제' }], { w: 560, h: 260, vline: s.findIndex(o => o.rel === 0) - 0.5, label: '처치군과 반사실' });
  const ci = (a) => `${pctTxt(a[0])} ~ ${pctTxt(a[1])}`;
  $('#ev-out').innerHTML = `
    <div class="cards4">
      ${kpi('DiD 순효과', pctTxt(d.effect_pct), '', `95% CI ${ci(d.ci_pct)} · p ${num(d.pvalue, 3)}`)}
      ${kpi('합성통제 효과', pctTxt(sc.effect_pct), '', `근사 CI ${ci(sc.ci_pct)}`)}
      ${kpi('평행추세 사전검정', pt.pass ? '통과' : '기각', '', `사전 추세 기울기 p ${num(pt.pvalue, 3)} · 결합 F p ${num(pt.joint_F_pvalue_hc1, 3)}`)}
      ${kpi('위약검정 p값', num(sc.pvalue, 3), '', `대조 행정동 위약 ${sc.n_placebo}개`)}
    </div>
    ${r.warning ? `<p class="callout">${esc(r.warning)}</p>` : ''}
    ${!pt.pass ? '<p class="callout">사전기간에 처치군과 대조군 추세가 달라요. 신도시 입주처럼 인구가 급변한 지역이면 DiD 결과를 그대로 믿기 어려워요. 합성통제의 사전 적합도와 함께 보세요.</p>' : ''}
    <div class="cards2" style="margin-top:16px">
      <div class="card-p"><h2>DiD 이벤트 스터디 <span class="muted">월별 동적 효과, 기준 −1개월</span></h2>${ev}</div>
      <div class="card-p"><h2>처치군 vs 반사실 <span class="muted">억원/월, 이벤트 기준 개월</span></h2>${synthChart}</div>
      <div class="card-p"><h2>처치·대조 행정동 <span class="muted">빨강 처치 · 진파랑 합성통제 가중 · 연파랑 DiD 대조</span></h2><div id="evmap" class="evmap"></div></div>
      <div class="card-p"><h2>합성통제 가중치 TOP10</h2><table class="t"><thead><tr><th>대조 행정동</th><th class="n">가중치</th></tr></thead><tbody>
        ${sc.weights.map(w => `<tr><td>${esc(w.name)}</td><td class="n">${num(w.w, 3)}</td></tr>`).join('')}</tbody></table>
        <p class="note" style="margin-top:8px">처치 ${d.n_treated}개 · DiD 대조 ${d.n_control}개 (후보 ${r.pool_size}개 중 사전 추세가 비슷한 순) · 다른 이벤트 근처 ${r.excluded}개 제외</p></div>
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
async function renderInfo() {
  const r = await api('/api/info'); const q = r.quality;
  const kv = (o) => `<dl class="kv">${Object.entries(o).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v && typeof v === 'object' ? (Array.isArray(v) ? v.map(esc).join('<br>') : Object.entries(v).map(([a, b]) => `${esc(a)}: ${esc(b)}`).join('<br>')) : esc(v)}</dd>`).join('')}</dl>`;
  $('#info').innerHTML = `<header class="page__head"><h1 class="page__title">데이터와 모델</h1><p class="muted">Phase 1 품질 리포트, 어댑터 구성, 학습 결과예요.</p></header>
    <div class="cards2"><div class="card-p"><h2>데이터 품질 (Phase 1)</h2>${kv({ '지역': q.region, '데이터': q.data_mode, '기간': `${q.period_start} ~ ${q.period_end}`, 'S3 기간': q.s3_period.join(' ~ '), '시군': q.n_sigungu, '행정동': q.n_adm_dong, 'H3 셀': q.n_h3_cells, '월 수': q.n_months, '점포': q.n_stores, '이벤트': q.n_events, '셀 결측률': q.missing_rate_dim_h3, '매출 결측률': q.missing_rate_fact_dong_sales, '안분 합계 보존': q.dasymetric_sum_preserved })}
      <h2 style="margin-top:16px">어댑터 (config/sources.yaml)</h2>${kv({ '타깃': r.adapters.target, '피처': r.adapters.features, '참조': r.adapters.reference })}</div>
      <div class="card-p md">${md(r.model_report)}</div></div>`;
}

init().catch(err => { document.body.insertAdjacentHTML('beforeend', `<p class="callout" style="position:fixed;top:70px;left:20px">앱을 시작하지 못했어요: ${esc(err.message)}. 서버(uv run slp-api)가 켜져 있는지 확인하세요.</p>`); });
