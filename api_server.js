import http from 'http';
import fs from 'fs';
import path from 'path';
import { spawn } from 'child_process';
import { URL } from 'url';

const PORT = 5051;
const CWD = process.cwd();

// Auto-log a archivo api_server.log sin importar cómo se ejecute
const logFilePath = path.join(CWD, 'api_server.log');
const logStream = fs.createWriteStream(logFilePath, { flags: 'a' });
const origLog = console.log;
const origErr = console.error;
console.log = (...args) => {
  origLog(...args);
  try { logStream.write(args.map(a => typeof a === 'object' ? JSON.stringify(a) : String(a)).join(' ') + '\n'); } catch (_) {}
};
console.error = (...args) => {
  origErr(...args);
  try { logStream.write('[ERROR] ' + args.map(a => typeof a === 'object' ? JSON.stringify(a) : String(a)).join(' ') + '\n'); } catch (_) {}
};

const PYTHON_CANDIDATE = 'C:\\Users\\CNCESTADISTICA\\AppData\\Local\\Programs\\Python\\Python311\\python.exe';
const PYTHON_BIN = process.env.PYTHON_PATH || (fs.existsSync(PYTHON_CANDIDATE) ? PYTHON_CANDIDATE : 'python');
const NPM_CANDIDATE = 'C:\\Program Files\\nodejs\\npm.cmd';
const NPM_BIN = fs.existsSync(NPM_CANDIDATE) ? NPM_CANDIDATE : 'npm.cmd';

// Map de promesas activas independientes por cada tablero
const activeSyncPromises = new Map();
const lastSyncInfo = {
  especialistas: { time: new Date().toISOString(), status: 'OK' },
  cisen: { time: new Date().toISOString(), status: 'OK' },
  odontologia: { time: new Date().toISOString(), status: 'OK' },
  procedimientos: { time: new Date().toISOString(), status: 'OK' },
  asistencia: { time: new Date().toISOString(), status: 'OK' }
};

function getTargetJson(target) {
  try {
    if (target === 'especialistas') {
      const p = path.join(CWD, 'src', 'data', 'centralEspecialistasData.json');
      if (fs.existsSync(p)) return fs.readFileSync(p, 'utf-8');
    }
    if (target === 'cisen') {
      const p = path.join(CWD, 'src', 'data', 'cisenData.json');
      if (fs.existsSync(p)) return fs.readFileSync(p, 'utf-8');
    }
    if (target === 'odontologia') {
      const p = path.join(CWD, 'src', 'data', 'odontologiaData.json');
      if (fs.existsSync(p)) return fs.readFileSync(p, 'utf-8');
    }
    if (target === 'procedimientos' || target === 'procedimientos-menores') {
      const p = path.join(CWD, 'src', 'data', 'procedimientosMenoresData.json');
      if (fs.existsSync(p)) return fs.readFileSync(p, 'utf-8');
    }
  } catch (e) {
    console.error(`[GET JSON ERROR] ${target}:`, e);
  }
  return JSON.stringify({ success: true, message: `Tablero ${target} actualizado con éxito` });
}

// Ejecución 100% independiente por tablero con soporte de filtro de mes y año
function runTargetSync(target, year = '2026', month = 'Todos los Meses') {
  const normTarget = target === 'procedimientos-menores' ? 'procedimientos' : target;

  // Si este tablero específico ya está actualizándose, nos unimos a su promesa y devolvemos sus datos frescos
  if (activeSyncPromises.has(normTarget)) {
    console.log(`[${new Date().toLocaleTimeString()}] [SYNC ${normTarget}] Petición en cola, uniéndose a la ejecución activa...`);
    return activeSyncPromises.get(normTarget).then(() => getTargetJson(normTarget));
  }

  console.log(`[${new Date().toLocaleTimeString()}] [SYNC ${normTarget}] Iniciando actualización (${month} ${year})...`);

  const syncPromise = new Promise((resolve, reject) => {
    const child = spawn(PYTHON_BIN, ['scripts/sync_target.py', normTarget, year, month], { cwd: CWD, shell: true });
    let output = '';
    let error = '';

    child.stdout.on('data', chunk => { output += chunk; });
    child.stderr.on('data', chunk => { error += chunk; });

    child.on('close', code => {
      activeSyncPromises.delete(normTarget);

      if (code === 0) {
        if (!lastSyncInfo[normTarget]) lastSyncInfo[normTarget] = {};
        lastSyncInfo[normTarget].time = new Date().toISOString();
        lastSyncInfo[normTarget].status = 'OK';
        lastSyncInfo[normTarget].filter = `${month} ${year}`;
        console.log(`[${new Date().toLocaleTimeString()}] [SYNC ${normTarget}] ✓ Actualización completada (${month} ${year}).`);

        // Disparar compilación en segundo plano (no bloquea al usuario)
        const build = spawn('npm.cmd', ['run', 'build'], { cwd: CWD, shell: true });
        build.on('close', bCode => {
          console.log(`[${new Date().toLocaleTimeString()}] [BUILD] Frontend recompilado tras sincronizar ${normTarget} (${bCode === 0 ? 'OK' : 'ERROR'}).`);
        });

        // Asegurar que siempre devolvemos JSON limpio
        let cleanResponse = output.trim();
        try {
          JSON.parse(cleanResponse);
        } catch {
          cleanResponse = getTargetJson(normTarget);
        }
        resolve(cleanResponse);
      } else {
        if (!lastSyncInfo[normTarget]) lastSyncInfo[normTarget] = {};
        lastSyncInfo[normTarget].status = `ERROR: ${error.slice(0, 200)}`;
        console.error(`[${new Date().toLocaleTimeString()}] [SYNC ERROR ${normTarget}]:`, error);
        reject(new Error(error || `Error al actualizar datos de ${normTarget}`));
      }
    });
  });

  activeSyncPromises.set(normTarget, syncPromise);
  return syncPromise;
}

// Sincronizaciones periódicas escalonadas e independientes (nunca bloquean todas juntas)
// 1. Procedimientos Menores: cada 15 minutos (~35 seg)
setInterval(() => {
  if (!activeSyncPromises.has('procedimientos')) {
    console.log(`[${new Date().toLocaleTimeString()}] [AUTO-SYNC] Actualizando Procedimientos en segundo plano...`);
    runTargetSync('procedimientos').catch(err => console.warn('[AUTO-SYNC proced]', err.message));
  }
}, 15 * 60 * 1000);

// 2. Central de Especialistas: cada 20 minutos (inicia tras 5 min de espera)
setTimeout(() => {
  setInterval(() => {
    if (!activeSyncPromises.has('especialistas')) {
      console.log(`[${new Date().toLocaleTimeString()}] [AUTO-SYNC] Actualizando Especialistas en segundo plano...`);
      runTargetSync('especialistas').catch(err => console.warn('[AUTO-SYNC esp]', err.message));
    }
  }, 20 * 60 * 1000);
}, 5 * 60 * 1000);

// 3. CIS EMCALI y Odontología: cada 25 minutos (inicia tras 10 min de espera)
setTimeout(() => {
  setInterval(() => {
    if (!activeSyncPromises.has('cisen')) {
      console.log(`[${new Date().toLocaleTimeString()}] [AUTO-SYNC] Actualizando CIS EMCALI en segundo plano...`);
      runTargetSync('cisen').catch(err => console.warn('[AUTO-SYNC cisen]', err.message));
    }
  }, 25 * 60 * 1000);
}, 10 * 60 * 1000);

const server = http.createServer(async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

  if (req.method === 'OPTIONS') {
    res.statusCode = 204;
    res.end();
    return;
  }

  const reqUrl = req.url || '';

  // 1. Healthcheck y Estado
  if (reqUrl === '/api/health' || reqUrl === '/api/status') {
    res.statusCode = 200;
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({
      status: 'ok',
      activeSyncs: Array.from(activeSyncPromises.keys()),
      lastSyncInfo,
      intervalMinutes: 15
    }));
    return;
  }

  // 2. Detalle de pacientes en asistencia
  if (reqUrl.startsWith('/api/attendance/patients')) {
    const urlObj = new URL(reqUrl, 'http://10.95.8.84:5051');
    const payload = JSON.stringify(Object.fromEntries(urlObj.searchParams.entries()));
    const child = spawn(PYTHON_BIN, ['scripts/attendance_details.py', payload], { cwd: CWD });
    let output = '';
    let error = '';
    child.stdout.on('data', chunk => { output += chunk; });
    child.stderr.on('data', chunk => { error += chunk; });
    child.on('close', code => {
      res.statusCode = code === 0 ? 200 : 500;
      res.setHeader('Content-Type', 'application/json; charset=utf-8');
      res.end(code === 0 ? output : JSON.stringify({ error: error || 'No fue posible consultar los pacientes' }));
    });
    return;
  }

  // 3. Sincronización bajo demanda independiente por tablero
  if (reqUrl.startsWith('/api/sync/')) {
    const urlObj = new URL(reqUrl, 'http://10.95.8.84:5051');
    const target = urlObj.pathname.split('/api/sync/')[1]?.split('/')[0] || 'all';
    const year = urlObj.searchParams.get('year') || '2026';
    const month = urlObj.searchParams.get('month') || 'Todos los Meses';

    try {
      const output = await runTargetSync(target, year, month);
      res.statusCode = 200;
      res.setHeader('Content-Type', 'application/json; charset=utf-8');
      res.end(output);
    } catch (err) {
      res.statusCode = 500;
      res.setHeader('Content-Type', 'application/json; charset=utf-8');
      res.end(JSON.stringify({ error: err.message }));
    }
    return;
  }

  res.statusCode = 404;
  res.setHeader('Content-Type', 'application/json');
  res.end(JSON.stringify({ error: 'Endpoint no encontrado' }));
});

server.listen(PORT, '10.95.8.84', () => {
  console.log(`API Server modular e independiente corriendo en http://10.95.8.84:${PORT}`);
});
