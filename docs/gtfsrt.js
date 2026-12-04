// Decodificador mínimo de GTFS-Realtime (solo posiciones de vehículos), sin dependencias.
// Mismo esquema que vigia/gtfsrt.py (gtfs-realtime.proto, números de campo estables).

function leerVarint(buf, i) {
  let res = 0, mult = 1, b;
  do {
    b = buf[i++];
    res += (b & 0x7f) * mult;  // aritmética de Number: sirve para timestamps > 2^31
    mult *= 128;
  } while (b >= 0x80);
  return [res, i];
}

function* campos(buf, ini = 0, fin = buf.length) {
  let i = ini;
  while (i < fin) {
    let clave;
    [clave, i] = leerVarint(buf, i);
    const num = Math.floor(clave / 8), tipo = clave & 7;
    if (tipo === 0) { let v; [v, i] = leerVarint(buf, i); yield [num, tipo, v]; }
    else if (tipo === 1) { yield [num, tipo, [i, i + 8]]; i += 8; }
    else if (tipo === 2) { let ln; [ln, i] = leerVarint(buf, i); yield [num, tipo, [i, i + ln]]; i += ln; }
    else if (tipo === 5) { yield [num, tipo, [i, i + 4]]; i += 4; }
    else throw new Error("tipo protobuf no soportado: " + tipo);
  }
}

const dec = new TextDecoder();
const txt = (buf, [a, b]) => dec.decode(buf.subarray(a, b));
const f32 = (buf, [a]) => new DataView(buf.buffer, buf.byteOffset + a, 4).getFloat32(0, true);

function vehiculo(buf, [a, b]) {
  const out = {};
  for (const [num, tipo, v] of campos(buf, a, b)) {
    if (num === 1 && tipo === 2) {            // trip
      for (const [n2, t2, v2] of campos(buf, v[0], v[1])) if (n2 === 5 && t2 === 2) out.route = txt(buf, v2);
    } else if (num === 2 && tipo === 2) {     // position
      for (const [n2, t2, v2] of campos(buf, v[0], v[1])) {
        if (n2 === 1 && t2 === 5) out.lat = f32(buf, v2);
        else if (n2 === 2 && t2 === 5) out.lon = f32(buf, v2);
      }
    } else if (num === 5 && tipo === 0) out.ts = v;
    else if (num === 8 && tipo === 2) {       // vehicle descriptor
      for (const [n2, t2, v2] of campos(buf, v[0], v[1])) {
        if (n2 === 1 && t2 === 2) out.id = txt(buf, v2);
        else if (n2 === 2 && t2 === 2) out.label = txt(buf, v2);
      }
    }
  }
  return out;
}

export function decodificar(arrayBuffer) {
  const buf = new Uint8Array(arrayBuffer);
  const feed = { ts: null, vehiculos: [] };
  for (const [num, tipo, v] of campos(buf)) {
    if (num === 1 && tipo === 2) {
      for (const [n2, , v2] of campos(buf, v[0], v[1])) if (n2 === 3) feed.ts = v2;
    } else if (num === 2 && tipo === 2) {
      for (const [n2, t2, v2] of campos(buf, v[0], v[1])) if (n2 === 4 && t2 === 2) feed.vehiculos.push(vehiculo(buf, v2));
    }
  }
  return feed;
}
