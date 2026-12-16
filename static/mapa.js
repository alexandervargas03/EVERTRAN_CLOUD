/* EVERTRAN CLOUD - Mapa de seguimiento (Leaflet + OpenStreetMap) */
(function () {
  const OSRM = "https://router.project-osrm.org/route/v1/driving/";
  const cacheRutas = {};

  function iconoCamion(color) {
    return L.divIcon({
      className: "",
      html: '<div style="font-size:26px;filter:drop-shadow(0 1px 2px #0006);transform:translate(-4px,-6px)">🚛</div>',
      iconSize: [30, 30], iconAnchor: [15, 15],
    });
  }
  function pin(color, texto) {
    return L.divIcon({
      className: "",
      html: '<div style="background:' + color + ';color:#fff;border-radius:50%;width:26px;height:26px;' +
        'display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;' +
        'border:2px solid #fff;box-shadow:0 1px 4px #0006">' + texto + '</div>',
      iconSize: [26, 26], iconAnchor: [13, 13],
    });
  }

  async function obtenerRuta(d) {
    if (cacheRutas[d.id]) return cacheRutas[d.id];
    const a = d.origen, b = d.destino;
    let puntos = [[a.lat, a.lng], [b.lat, b.lng]], real = false;
    try {
      const r = await fetch(OSRM + a.lng + "," + a.lat + ";" + b.lng + "," + b.lat +
        "?overview=full&geometries=geojson");
      const j = await r.json();
      if (j.routes && j.routes[0]) {
        puntos = j.routes[0].geometry.coordinates.map(c => [c[1], c[0]]);
        real = true;
      }
    } catch (e) { /* sin internet al servicio de rutas: línea recta */ }
    return (cacheRutas[d.id] = { puntos, real });
  }

  function distancia(p, q) {
    const R = 6371000, rad = Math.PI / 180;
    const dLat = (q[0] - p[0]) * rad, dLng = (q[1] - p[1]) * rad;
    const h = Math.sin(dLat / 2) ** 2 +
      Math.cos(p[0] * rad) * Math.cos(q[0] * rad) * Math.sin(dLng / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }

  // Punto de la ruta más cercano a una posición real (para dividir recorrido/pendiente)
  function indiceCercano(puntos, pos) {
    let mejor = 0, dmin = Infinity;
    puntos.forEach((p, i) => { const k = distancia(p, pos); if (k < dmin) { dmin = k; mejor = i; } });
    return mejor;
  }

  // Punto de la ruta a una fracción del recorrido total (posición estimada)
  function puntoEnFraccion(puntos, f) {
    const acum = [0];
    for (let i = 1; i < puntos.length; i++) acum.push(acum[i - 1] + distancia(puntos[i - 1], puntos[i]));
    const meta = acum[acum.length - 1] * f;
    for (let i = 1; i < acum.length; i++) {
      if (acum[i] >= meta) {
        const t = (meta - acum[i - 1]) / ((acum[i] - acum[i - 1]) || 1);
        return { idx: i, pos: [
          puntos[i - 1][0] + (puntos[i][0] - puntos[i - 1][0]) * t,
          puntos[i - 1][1] + (puntos[i][1] - puntos[i - 1][1]) * t] };
      }
    }
    return { idx: puntos.length - 1, pos: puntos[puntos.length - 1] };
  }

  function mapaBase(el) {
    const map = L.map(el, { scrollWheelZoom: false }).setView([-11, -75], 6);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18, attribution: "&copy; OpenStreetMap",
      referrerPolicy: "strict-origin-when-cross-origin",
    }).addTo(map);
    return map;
  }

  /* ---------- Mapa de un despacho ---------- */
  window.mapaDespacho = function (el, urlDatos, info, opciones) {
    const map = mapaBase(el);
    const capas = L.layerGroup().addTo(map);
    let primera = true;

    async function pintar() {
      let d;
      try { d = await (await fetch(urlDatos, { credentials: "same-origin" })).json(); }
      catch (e) { info.textContent = "No se pudo cargar el mapa."; return; }
      capas.clearLayers();
      if (!d.destino) {
        info.textContent = "No se reconoce la ciudad de destino para dibujar la ruta.";
        L.marker([d.origen.lat, d.origen.lng], { icon: pin("#0d6efd", "A") }).addTo(capas);
        map.setView([d.origen.lat, d.origen.lng], 8);
        return;
      }
      const ruta = await obtenerRuta(d);
      const pts = ruta.puntos;

      let idx, pos, fuente;
      if (d.estado !== "En Curso") { idx = pts.length - 1; pos = pts[idx]; fuente = "entregado"; }
      else if (d.posicion) { pos = [d.posicion.lat, d.posicion.lng]; idx = indiceCercano(pts, pos); fuente = "gps"; }
      else { const e = puntoEnFraccion(pts, d.fraccion); idx = e.idx; pos = e.pos; fuente = "estimada"; }

      L.polyline(pts.slice(0, idx + 1).concat([pos]), { color: "#198754", weight: 5 }).addTo(capas);
      L.polyline([pos].concat(pts.slice(idx)), { color: "#0d6efd", weight: 4, dashArray: "8 8" }).addTo(capas);
      if (d.historial.length > 1)
        L.polyline(d.historial, { color: "#fd7e14", weight: 3, opacity: .8 }).addTo(capas);

      L.marker([d.origen.lat, d.origen.lng], { icon: pin("#0d6efd", "A") })
        .bindPopup("<b>Origen</b><br>" + d.origen.nombre).addTo(capas);
      L.marker([d.destino.lat, d.destino.lng], { icon: pin("#dc3545", "B") })
        .bindPopup("<b>Destino</b><br>" + d.destino.nombre).addTo(capas);
      L.marker(pos, { icon: iconoCamion(), zIndexOffset: 1000 })
        .bindPopup("<b>" + d.placa + "</b><br>" + d.conductor).addTo(capas);

      const restante = pts.slice(idx).reduce((s, p, i, a) => i ? s + distancia(a[i - 1], p) : 0, 0) / 1000;
      const total = pts.reduce((s, p, i, a) => i ? s + distancia(a[i - 1], p) : 0, 0) / 1000;
      let txt = "<b>" + d.placa + "</b> · " + d.conductor + " · ";
      if (fuente === "entregado") txt += "entrega completada.";
      else {
        txt += "faltan ~" + restante.toFixed(0) + " km de " + total.toFixed(0) + " km";
        if (d.eta) txt += " · ETA " + d.eta;
        txt += fuente === "gps"
          ? '<br><span class="text-success">● GPS en vivo · último reporte ' + d.posicion.fecha +
            (d.posicion.velocidad != null ? " · " + Math.round(d.posicion.velocidad) + " km/h" : "") + "</span>"
          : '<br><span class="text-warning">● Posición estimada por tiempo transcurrido (sin GPS reportado)</span>';
      }
      if (!ruta.real) txt += '<br><small class="text-muted">Ruta aproximada (línea recta).</small>';
      info.innerHTML = txt;

      if (primera) { map.fitBounds(L.latLngBounds(pts), { padding: [30, 30] }); primera = false; }
    }

    pintar();
    if (opciones && opciones.refrescar !== false) setInterval(pintar, 15000);
    setTimeout(() => map.invalidateSize(), 300);
  };

  /* ---------- Compartir ubicación (celular del conductor) ---------- */
  window.compartirUbicacion = function (btn, urlPost, csrf, estado) {
    let watchId = null, ultimo = 0;
    btn.addEventListener("click", function () {
      if (watchId !== null) {
        navigator.geolocation.clearWatch(watchId); watchId = null;
        btn.innerHTML = '<i class="bi bi-geo-alt me-1"></i>Compartir mi ubicación';
        estado.textContent = "Envío detenido."; return;
      }
      if (!navigator.geolocation) { estado.textContent = "Este navegador no tiene GPS."; return; }
      btn.innerHTML = '<i class="bi bi-stop-circle me-1"></i>Detener envío';
      watchId = navigator.geolocation.watchPosition(async function (p) {
        const ahora = Date.now();
        if (ahora - ultimo < 20000) return;   // máximo 1 reporte cada 20 s
        ultimo = ahora;
        try {
          const r = await fetch(urlPost, {
            method: "POST", credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
            body: JSON.stringify({ lat: p.coords.latitude, lng: p.coords.longitude, velocidad: p.coords.speed }),
          });
          const j = await r.json();
          estado.textContent = j.ok ? "Ubicación enviada " + new Date().toLocaleTimeString() : (j.error || "Error al enviar.");
        } catch (e) { estado.textContent = "Sin conexión: se reintentará."; }
      }, function (e) {
        estado.textContent = "No se pudo obtener el GPS (" + e.message + "). Se requiere HTTPS y permiso de ubicación.";
      }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 });
    });
  };

  /* ---------- Mapa de toda la flota en curso ---------- */
  window.mapaFlota = function (el, urlDatos, info) {
    const map = mapaBase(el);
    const capas = L.layerGroup().addTo(map);
    let primera = true;
    async function pintar() {
      let lista;
      try { lista = await (await fetch(urlDatos, { credentials: "same-origin" })).json(); }
      catch (e) { info.textContent = "No se pudo cargar el mapa."; return; }
      capas.clearLayers();
      const todos = [];
      for (const d of lista) {
        if (!d.destino) continue;
        const ruta = await obtenerRuta(d);
        const pts = ruta.puntos;
        let pos;
        if (d.posicion) pos = [d.posicion.lat, d.posicion.lng];
        else pos = puntoEnFraccion(pts, d.fraccion).pos;
        const color = d.plazo === "Atrasado" ? "#dc3545" : "#0d6efd";
        L.polyline(pts, { color: color, weight: 3, opacity: .6, dashArray: "6 6" }).addTo(capas);
        L.marker([d.destino.lat, d.destino.lng], { icon: pin("#6c757d", "B") })
          .bindPopup(d.destino.nombre).addTo(capas);
        L.marker(pos, { icon: iconoCamion() }).bindPopup(
          "<b>" + d.grt + "</b><br>" + d.placa + " · " + d.conductor + "<br>" + d.origen.nombre +
          " → " + d.destino.nombre + "<br>" + d.plazo + (d.eta ? " · ETA " + d.eta : "") +
          '<br><a href="/despacho/' + d.id + '">Ver detalle</a>').addTo(capas);
        todos.push(pos, [d.destino.lat, d.destino.lng]);
      }
      info.textContent = lista.length + " despacho(s) en curso. Rojo = atrasado.";
      if (primera && todos.length) { map.fitBounds(L.latLngBounds(todos), { padding: [30, 30] }); primera = false; }
    }
    pintar();
    setInterval(pintar, 20000);
    setTimeout(() => map.invalidateSize(), 300);
  };
})();
