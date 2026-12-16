/* EVERTRAN CLOUD - Simulador de viaje (motor + interfaz) */
(function (root) {
  "use strict";

  /* ================= MOTOR (sin DOM, probado con node) ================= */
  function dist(p, q) {
    const R = 6371000, rad = Math.PI / 180;
    const dLat = (q[0] - p[0]) * rad, dLng = (q[1] - p[1]) * rad;
    const h = Math.sin(dLat / 2) ** 2 +
      Math.cos(p[0] * rad) * Math.cos(q[0] * rad) * Math.sin(dLng / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }

  function acumular(puntos) {
    const a = [0];
    for (let i = 1; i < puntos.length; i++) a.push(a[i - 1] + dist(puntos[i - 1], puntos[i]));
    return a;
  }

  function posEn(puntos, acum, d) {
    let lo = 0, hi = acum.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (acum[m] < d) lo = m + 1; else hi = m; }
    const i = Math.max(1, lo);
    const t = (d - acum[i - 1]) / ((acum[i] - acum[i - 1]) || 1);
    return {
      idx: i,
      pos: [puntos[i - 1][0] + (puntos[i][0] - puntos[i - 1][0]) * t,
            puntos[i - 1][1] + (puntos[i][1] - puntos[i - 1][1]) * t],
    };
  }

  const INCIDENCIAS = [
    { texto: "Tráfico denso en la vía: velocidad reducida.", factor: 0.5, dur: 1800 },
    { texto: "Neblina / poca visibilidad: se reduce la velocidad.", factor: 0.6, dur: 2400 },
    { texto: "Neumático pinchado: cambio de llanta en berma.", parada: 1500 },
    { texto: "Control de tránsito / inspección en ruta.", parada: 900 },
    { texto: "Vía en mantenimiento: tránsito alternado.", parada: 1200 },
  ];

  function crearMotor(cfg) {
    const puntos = cfg.puntos, acum = acumular(puntos), total = acum[acum.length - 1];
    const rng = cfg.rng || Math.random;
    const v = cfg.velKmh / 3.6;                       // m/s
    const autonomiaM = (cfg.autonomiaKm || 900) * 1000;
    const st = {
      t: 0, d: 0, movSeg: 0, ultDescanso: 0, combustible: 100,
      parado: 0, motivo: "", factor: 1, factorHasta: 0, terminado: false,
      paradas: 0, incidencias: 0, segParado: 0,
    };
    const planificados = [];

    (cfg.ciudades || []).forEach(function (c) {
      let mejor = Infinity, bi = 0;
      puntos.forEach(function (p, i) { const k = dist(p, [c.lat, c.lng]); if (k < mejor) { mejor = k; bi = i; } });
      const dd = acum[bi];
      if (mejor <= 25000 && dd > 15000 && dd < total - 15000)
        planificados.push({ d: dd, tipo: "control", texto: "Punto de control: pasando por " + c.nombre + "." });
    });

    if (cfg.incidencias) {
      const n = total > 200000 ? 1 + Math.floor(rng() * 3) : 1;
      for (let i = 0; i < n; i++) {
        const inc = INCIDENCIAS[Math.floor(rng() * INCIDENCIAS.length)];
        planificados.push(Object.assign({ d: total * (0.1 + 0.8 * rng()), tipo: "incidencia" }, inc));
      }
    }
    planificados.sort(function (a, b) { return a.d - b.d; });

    function ev(tipo, texto) { return { tipo: tipo, texto: texto, t: st.t, d: st.d }; }

    function paso(dtSim) {
      const out = [];
      let resto = dtSim;
      while (resto > 0 && !st.terminado) {
        const h = Math.min(resto, 30); resto -= h; st.t += h;

        if (st.parado > 0) {
          st.parado -= h; st.segParado += h;
          if (st.parado <= 0) { st.parado = 0; st.motivo = ""; out.push(ev("reanuda", "Reanuda la marcha.")); }
          continue;
        }
        if (st.factor !== 1 && st.t >= st.factorHasta) {
          st.factor = 1; out.push(ev("info", "Condiciones normalizadas: velocidad habitual."));
        }
        const dd = v * st.factor * h;
        st.d = Math.min(total, st.d + dd);
        st.movSeg += h;
        st.combustible = Math.max(0, st.combustible - dd / autonomiaM * 100);

        while (planificados.length && planificados[0].d <= st.d) {
          const e = planificados.shift();
          out.push(ev(e.tipo, e.texto));
          if (e.tipo === "incidencia") st.incidencias++;
          if (e.parada) { st.parado = e.parada; st.motivo = e.texto; st.paradas++; }
          if (e.factor) { st.factor = e.factor; st.factorHasta = st.t + e.dur; }
        }
        if (st.parado > 0) continue;

        const falta = total - st.d;
        if (st.d >= total) {
          st.terminado = true;
          out.push(ev("llegada", "Llegada al destino: " + cfg.destinoNombre + "."));
          out.push(ev("entrega", "Entrega confirmada: " + (cfg.vehiculos || 1) +
            " vehículo(s) recibido(s) por el concesionario."));
          break;
        }
        if (cfg.descanso && falta > 20000 && st.movSeg - st.ultDescanso >= 4 * 3600) {
          st.ultDescanso = st.movSeg; st.parado = 1800; st.paradas++;
          st.motivo = "Descanso del conductor";
          out.push(ev("descanso", "Descanso obligatorio del conductor (30 min) tras 4 h de conducción."));
        } else if (cfg.combustible && falta > 20000 && st.combustible <= 20) {
          st.combustible = 100; st.parado = 1200; st.paradas++;
          st.motivo = "Abastecimiento de combustible";
          out.push(ev("combustible", "Parada en grifo: abastecimiento de combustible (20 min)."));
        }
      }
      return out;
    }

    return {
      paso: paso, total: total, puntos: puntos, acum: acum, st: st,
      idealSeg: total / v,
      pos: function (d) { return posEn(puntos, acum, d === undefined ? st.d : d); },
      velActualKmh: function () { return st.terminado || st.parado > 0 ? 0 : v * st.factor * 3.6; },
      salida: function () {
        return ev("salida", "Salida de " + cfg.origenNombre + " con " + (cfg.vehiculos || 1) +
          " vehículo(s). Despacho confirmado.");
      },
    };
  }

  if (typeof module !== "undefined" && module.exports) { module.exports = { crearMotor: crearMotor, dist: dist }; return; }
  root.EvertranSim = { crearMotor: crearMotor };

  /* ================= INTERFAZ ================= */
  const OSRM = "https://router.project-osrm.org/route/v1/driving/";
  const ICONOS = {
    salida: ["bi-box-arrow-up-right", "primary"], control: ["bi-pin-map-fill", "secondary"],
    incidencia: ["bi-exclamation-triangle-fill", "danger"], descanso: ["bi-cup-hot-fill", "info"],
    combustible: ["bi-fuel-pump-fill", "warning"], reanuda: ["bi-play-circle-fill", "success"],
    info: ["bi-info-circle-fill", "secondary"], llegada: ["bi-flag-fill", "success"],
    entrega: ["bi-check-circle-fill", "success"],
  };
  const COLORES = { primary: "#0d6efd", secondary: "#6c757d", danger: "#dc3545", info: "#0dcaf0",
    warning: "#ffc107", success: "#198754" };

  function pin(color, txt) {
    return L.divIcon({ className: "", iconSize: [26, 26], iconAnchor: [13, 13],
      html: '<div style="background:' + color + ';color:#fff;border-radius:50%;width:26px;height:26px;display:flex;' +
        'align-items:center;justify-content:center;font-weight:700;font-size:13px;border:2px solid #fff;' +
        'box-shadow:0 1px 4px #0006">' + txt + "</div>" });
  }
  const camion = L.divIcon({ className: "", iconSize: [30, 30], iconAnchor: [15, 15],
    html: '<div style="font-size:26px;filter:drop-shadow(0 1px 2px #0006)">🚛</div>' });

  function hm(seg) {
    seg = Math.round(seg); const h = Math.floor(seg / 3600), m = Math.floor(seg % 3600 / 60);
    return h + " h " + String(m).padStart(2, "0") + " min";
  }

  root.iniciarSimulador = function (ui, datos) {
    const map = L.map(ui.mapa, { scrollWheelZoom: false }).setView([-11, -75], 6);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18, attribution: "&copy; OpenStreetMap", referrerPolicy: "strict-origin-when-cross-origin",
    }).addTo(map);
    const capaRuta = L.layerGroup().addTo(map), capaEv = L.layerGroup().addTo(map);

    let motor = null, timer = null, ultimo = 0, marcador = null, hecho = null, pendiente = null;
    let dib = [], paso = 1, inicio = new Date(), seguir = true, cfg = null;

    function leer() {
      const o = datos.ciudades.find(c => c.clave === ui.origen.value);
      const d = datos.ciudades.find(c => c.clave === ui.destino.value);
      return {
        o: o, d: d,
        velKmh: Math.max(20, Math.min(120, parseFloat(ui.vel.value) || 70)),
        vehiculos: Math.max(1, parseInt(ui.vehiculos.value) || 1),
        placa: ui.placa.value || "—", conductor: ui.conductor.value || "—",
        descanso: ui.descanso.checked, combustible: ui.combustible.checked,
        incidencias: ui.incidencias.checked,
        salida: ui.salida.value ? new Date(ui.salida.value) : new Date(),
      };
    }

    async function ruta(o, d) {
      try {
        const r = await fetch(OSRM + o.lng + "," + o.lat + ";" + d.lng + "," + d.lat +
          "?overview=full&geometries=geojson");
        const j = await r.json();
        if (j.routes && j.routes[0]) return { pts: j.routes[0].geometry.coordinates.map(c => [c[1], c[0]]), real: true };
      } catch (e) { /* sin servicio */ }
      return { pts: [[o.lat, o.lng], [d.lat, d.lng]], real: false };
    }

    function fechaSim(t) { return new Date(inicio.getTime() + t * 1000).toLocaleString("es-PE",
      { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }); }

    function agregarLog(e) {
      const [ic, col] = ICONOS[e.tipo] || ICONOS.info;
      const li = document.createElement("div");
      li.className = "d-flex gap-2 py-2 border-bottom";
      li.innerHTML = '<i class="bi ' + ic + ' text-' + col + ' fs-5"></i><div class="flex-grow-1">' +
        '<div class="small fw-semibold">' + e.texto + '</div><div class="text-muted" style="font-size:11px">' +
        fechaSim(e.t) + " · km " + (e.d / 1000).toFixed(0) + "</div></div>";
      ui.log.prepend(li);
      if (e.tipo !== "reanuda" && e.tipo !== "info") {
        const p = motor.pos(e.d).pos;
        L.circleMarker(p, { radius: 6, color: "#fff", weight: 2, fillColor: COLORES[col], fillOpacity: 1 })
          .bindPopup(e.texto).addTo(capaEv);
      }
    }

    function pintar() {
      const e = motor.pos(), s = motor.st;
      marcador.setLatLng(e.pos);
      const k = Math.min(dib.length, Math.floor(e.idx / paso));
      hecho.setLatLngs(dib.slice(0, k).concat([e.pos]));
      pendiente.setLatLngs([e.pos].concat(dib.slice(k)));
      if (seguir) map.panTo(e.pos, { animate: false });
      const pct = s.d / motor.total * 100;
      ui.barra.style.width = pct.toFixed(1) + "%";
      ui.barra.textContent = pct.toFixed(0) + "%";
      ui.km.textContent = (s.d / 1000).toFixed(0) + " / " + (motor.total / 1000).toFixed(0) + " km";
      ui.vact.textContent = Math.round(motor.velActualKmh()) + " km/h";
      ui.reloj.textContent = fechaSim(s.t);
      ui.comb.textContent = s.combustible.toFixed(0) + " %";
      ui.comb.className = "fw-bold " + (s.combustible <= 25 ? "text-danger" : "");
      ui.estado.innerHTML = s.terminado ? '<span class="badge bg-success">Entregado</span>'
        : s.parado > 0 ? '<span class="badge bg-warning text-dark">Detenido: ' + s.motivo + "</span>"
        : s.factor !== 1 ? '<span class="badge bg-info text-dark">En ruta (velocidad reducida)</span>'
        : '<span class="badge bg-primary">En ruta</span>';
      const restM = motor.total - s.d, vm = cfg.velKmh / 3.6;
      ui.eta.textContent = s.terminado ? "—" : fechaSim(s.t + restM / vm + s.parado);
    }

    function resumen() {
      const s = motor.st, dif = s.t - motor.idealSeg;
      ui.resumen.innerHTML = "<b>Viaje terminado.</b> Duración total " + hm(s.t) + " (ideal " + hm(motor.idealSeg) +
        "). " + s.paradas + " parada(s), " + s.incidencias + " incidencia(s). " +
        (dif > 600 ? '<span class="text-danger fw-semibold">Con retraso de ' + hm(dif) + ".</span>"
                   : '<span class="text-success fw-semibold">Dentro del plazo ideal.</span>');
      ui.resumen.classList.remove("d-none");
    }

    function tick() {
      const ahora = performance.now(), dtReal = Math.min(0.5, (ahora - ultimo) / 1000); ultimo = ahora;
      const evs = motor.paso(dtReal * parseFloat(ui.factor.value));
      evs.forEach(agregarLog);
      pintar();
      if (motor.st.terminado) { detener(); ui.btnIniciar.disabled = true; resumen(); }
    }
    function detener() { clearInterval(timer); timer = null; ui.btnIniciar.innerHTML = '<i class="bi bi-play-fill me-1"></i>Continuar'; }

    async function preparar() {
      cfg = leer();
      if (!cfg.o || !cfg.d || cfg.o.clave === cfg.d.clave) { alert("Elige un origen y un destino distintos."); return false; }
      ui.btnIniciar.disabled = true; ui.estado.textContent = "Calculando ruta…";
      const r = await ruta(cfg.o, cfg.d);
      ui.btnIniciar.disabled = false;
      capaRuta.clearLayers(); capaEv.clearLayers(); ui.log.innerHTML = ""; ui.resumen.classList.add("d-none");
      inicio = cfg.salida;
      motor = crearMotor({
        puntos: r.pts, velKmh: cfg.velKmh, vehiculos: cfg.vehiculos, descanso: cfg.descanso,
        combustible: cfg.combustible, incidencias: cfg.incidencias,
        origenNombre: cfg.o.nombre, destinoNombre: cfg.d.nombre,
        ciudades: datos.ciudades.filter(c => c.clave !== cfg.o.clave && c.clave !== cfg.d.clave),
      });
      paso = Math.max(1, Math.floor(r.pts.length / 1500));
      dib = r.pts.filter((_, i) => i % paso === 0);
      hecho = L.polyline([], { color: "#198754", weight: 5 }).addTo(capaRuta);
      pendiente = L.polyline(dib, { color: "#0d6efd", weight: 4, dashArray: "8 8" }).addTo(capaRuta);
      L.marker([cfg.o.lat, cfg.o.lng], { icon: pin("#0d6efd", "A") }).bindPopup(cfg.o.nombre).addTo(capaRuta);
      L.marker([cfg.d.lat, cfg.d.lng], { icon: pin("#dc3545", "B") }).bindPopup(cfg.d.nombre).addTo(capaRuta);
      marcador = L.marker([cfg.o.lat, cfg.o.lng], { icon: camion, zIndexOffset: 1000 })
        .bindPopup(cfg.placa + " · " + cfg.conductor).addTo(capaRuta);
      map.fitBounds(L.latLngBounds(r.pts), { padding: [30, 30] });
      ui.aviso.textContent = r.real ? "" : "Sin servicio de rutas: se usa línea recta.";
      agregarLog(motor.salida());
      pintar();
      return true;
    }

    ui.btnIniciar.addEventListener("click", async function () {
      if (timer) { detener(); ui.btnIniciar.innerHTML = '<i class="bi bi-play-fill me-1"></i>Continuar'; return; }
      if (!motor || motor.st.terminado) { if (!(await preparar())) return; }
      ultimo = performance.now();
      timer = setInterval(tick, 100);
      ui.btnIniciar.innerHTML = '<i class="bi bi-pause-fill me-1"></i>Pausar';
    });
    ui.btnReiniciar.addEventListener("click", async function () {
      if (timer) { clearInterval(timer); timer = null; }
      motor = null; ui.btnIniciar.disabled = false;
      ui.btnIniciar.innerHTML = '<i class="bi bi-play-fill me-1"></i>Iniciar simulación';
      await preparar();
      ui.btnIniciar.innerHTML = '<i class="bi bi-play-fill me-1"></i>Iniciar simulación';
    });
    ui.seguir.addEventListener("change", function () { seguir = ui.seguir.checked; });
    setTimeout(() => map.invalidateSize(), 300);
  };
})(typeof window !== "undefined" ? window : globalThis);
