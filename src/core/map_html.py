"""Keep MapLibre workers usable in opaque-origin result iframes.

Upstream issue: https://github.com/maplibre/maplibre-gl-js/issues/8909
Only the exported document changes; iframe permissions remain unchanged.
"""

WORKER_COMPAT = r'''<script>
// Inline the local module-worker body for browsers with opaque blob-worker origins.
if (globalThis.origin === 'null' && globalThis.Worker) {
  const NativeWorker = globalThis.Worker;
  const readBlob = url => {
    const request = new XMLHttpRequest();
    request.open('GET', url, false);
    request.send();
    if (request.status !== 0 && request.status !== 200) throw new Error('Cannot read local map worker');
    return request.responseText;
  };
  globalThis.Worker = class extends NativeWorker {
    constructor(url, options) {
      if (options?.type === 'module' && String(url).startsWith('blob:')) {
        const body = readBlob(String(url));
        const nested = body.match(/^\s*import\s+['"](blob:[^'"\s]+)['"]\s*;?\s*$/);
        const source = nested ? readBlob(nested[1]) : body;
        url = 'data:text/javascript;charset=utf-8,' + encodeURIComponent(source);
      }
      super(url, options);
    }
  };
}
</script>'''

TILE_BRIDGE = r'''<script>
// The parent fetches public raster pixels with its real web origin. The plot
// remains opaque: it never receives cookies, API credentials or parent DOM access.
if (window.parent !== window) {
  const nativeFetch = window.fetch.bind(window);
  const failures = new Set(); let provider = null;
  window.fetch = (input, options) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (!['tile.openstreetmap.org', 'api.mapbox.com'].includes(url.hostname)) return nativeFetch(input, options);
    if(provider !== url.hostname){provider=url.hostname;failures.clear();document.getElementById('waterway-map-error')?.remove();}
    return new Promise((resolve, reject) => {
      const channel = new MessageChannel();
      const timeout = setTimeout(() => {channel.port1.close(); reject(Error('Kartenquelle antwortet nicht.'));}, 20000);
      channel.port1.onmessage = event => {
        clearTimeout(timeout); channel.port1.close();
        if (event.data.error) {
          failures.add(url.href);
          let notice = document.getElementById('waterway-map-error');
          if (!notice) {notice = document.createElement('p'); notice.id = 'waterway-map-error'; notice.style.cssText = 'position:fixed;bottom:0;left:0;right:0;background:#fff3cd;color:#513c00;padding:8px;z-index:10000;font:13px sans-serif';document.body.append(notice);}
          notice.textContent = event.data.error + ' Die Route bleibt erhalten; Kartenquelle wechseln oder Ohne Hintergrund wählen.';
          // A transparent tile keeps valid route features renderable even if
          // Plotly treats a raster-source rejection as a fatal map error.
          const blank=document.createElement('canvas');blank.width=blank.height=256;
          blank.toBlob(blob=>resolve(new Response(blob,{status:200,headers:{'Content-Type':'image/png'}})));
        } else {
          failures.delete(url.href);if(!failures.size)document.getElementById('waterway-map-error')?.remove();
          resolve(new Response(event.data.data, {status:200, headers:{'Content-Type':event.data.type}}));
        }
      };
      window.parent.postMessage({type:'waterway-raster-tile-v1',url:url.href}, '*', [channel.port2]);
    });
  };
}
</script>'''


def export_html(figure, destination):
    # Preserve the selected background. Network failures are reported separately
    # and must not silently turn a requested map into a white page.
    map_traces = {'scattermap', 'choroplethmap', 'densitymap'}
    mapbox_traces = {'scattermapbox', 'choroplethmapbox', 'densitymapbox'}
    html = figure.to_html(include_plotlyjs=True, full_html=True,
        config=dict(responsive=True,toImageButtonOptions=dict(format='png',filename=destination.stem,scale=2)))
    if any(trace.type in map_traces | mapbox_traces for trace in figure.data):
        html = html.replace('<head>', '<head><style>html,body{margin:0;width:100%;height:100%;overflow:hidden}'
            'body>div:first-child,.plotly-graph-div{width:100%;height:100%}'
            '@media(max-width:600px){.modebar{top:44px!important}}</style>'+TILE_BRIDGE, 1)
    if any(trace.type in map_traces for trace in figure.data):
        html = html.replace('<head>', '<head>'+WORKER_COMPAT, 1)
    destination.write_text(html, encoding='utf-8')
