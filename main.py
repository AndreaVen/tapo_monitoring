"""Pagina web con il consumo istantaneo di tutte le prese Tapo P110.

Un solo thread in background legge le prese a intervalli regolari e tiene aperta una sessione
per presa; la pagina mostra l'ultima lettura. Così le visite alla pagina non generano login:
le prese con firmware TPAP rifiutano login contemporanei e si bloccano dopo troppi tentativi falliti.

Configurazione (variabili d'ambiente o file .env):
  tapo_mail, tapo_psw   credenziali dell'account Tapo
  TAPO_DEVICES          elenco separato da virgole di "Nome=IP" oppure solo "IP"
                        (senza nome viene usato il nickname impostato nell'app Tapo)
  TAPO_TIMEOUT          secondi di attesa per ogni presa (default 8)
  TAPO_POLL_INTERVAL    secondi tra una lettura e l'altra (default 15)
"""
import asyncio
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template
from tapo import ApiClient

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tapo")

AUTH_BACKOFF_S = 600  # dopo credenziali rifiutate, non riprovare per 10 minuti


@dataclass
class Reading:
    name: str
    host: str
    power: int | None = None  # watt, None se la presa non ha risposto
    error: str | None = None


def parse_devices(spec: str) -> list[tuple[str | None, str]]:
    """'Forno=192.168.1.51, 192.168.1.54' -> [('Forno', '192.168.1.51'), (None, '192.168.1.54')]"""
    devices = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        name, sep, host = item.rpartition("=")
        devices.append((name.strip() or None, host.strip()) if sep else (None, item))
    return devices


class Poller:
    def __init__(self, devices, mail: str, password: str, timeout: float, interval: float):
        self.devices = devices
        self.mail, self.password = mail, password
        self.timeout, self.interval = timeout, interval
        self._lock = threading.Lock()
        self._readings = {h: Reading(n or h, h, error="in attesa della prima lettura") for n, h in devices}
        self._updated: datetime | None = None
        self._handlers = {}  # host -> handler con sessione aperta
        self._retry_at = {}  # host -> time.monotonic() prima del quale non riprovare

    def snapshot(self) -> tuple[list[Reading], datetime | None]:
        with self._lock:
            return [replace(r) for r in self._readings.values()], self._updated

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._run()), name="tapo-poller", daemon=True).start()

    async def _run(self):
        client = ApiClient(self.mail, self.password, timeout_s=int(self.timeout))
        while True:
            # Prese diverse in parallelo; la stessa presa mai due volte insieme.
            await asyncio.gather(*(self._poll(client, n, h) for n, h in self.devices))
            with self._lock:
                self._updated = datetime.now()
            await asyncio.sleep(self.interval)

    async def _poll(self, client: ApiClient, name: str | None, host: str):
        if time.monotonic() < self._retry_at.get(host, 0):
            return
        label = self._readings[host].name
        try:
            async with asyncio.timeout(self.timeout):
                device = self._handlers.get(host)
                if device is None:
                    device = await client.p110(host)
                    self._handlers[host] = device
                    if name is None:
                        label = (await device.get_device_info()).nickname or host
                power = (await device.get_current_power()).current_power
            reading = Reading(label, host, power=power)
        except Exception as e:  # la libreria solleva Exception generiche per errori di rete/login
            self._handlers.pop(host, None)  # sessione da rifare al prossimo giro
            if isinstance(e, TimeoutError):
                error = "non raggiungibile"
                log.warning("%s (%s): timeout dopo %ss", label, host, self.timeout)
            elif "Unauthorized" in str(e):
                self._retry_at[host] = time.monotonic() + AUTH_BACKOFF_S
                error = f"login rifiutato, nuovo tentativo tra {AUTH_BACKOFF_S // 60} min"
                log.error("%s (%s): login rifiutato, pausa di %ss: %s", label, host, AUTH_BACKOFF_S, e)
            else:
                error = "errore"
                log.warning("%s (%s): %s: %s", label, host, type(e).__name__, e)
            reading = Reading(label, host, error=error)
        with self._lock:
            self._readings[host] = reading


app = Flask(__name__)

DEVICES = parse_devices(os.environ.get("TAPO_DEVICES", ""))
POLL_INTERVAL = float(os.environ.get("TAPO_POLL_INTERVAL", "15"))
poller = None
if DEVICES:
    poller = Poller(
        DEVICES,
        os.environ["tapo_mail"],
        os.environ["tapo_psw"],
        timeout=float(os.environ.get("TAPO_TIMEOUT", "8")),
        interval=POLL_INTERVAL,
    )
    poller.start()


def current_state() -> dict:
    """Ultima lettura di tutte le prese, nel formato usato dalla pagina e da /api/readings."""
    readings, updated = poller.snapshot() if poller else ([], None)
    return {
        "configured": poller is not None,
        "total": sum(r.power for r in readings if r.power is not None),
        "failed": sum(1 for r in readings if r.power is None),
        "updated": updated.strftime("%H:%M:%S") if updated else None,
        # età calcolata qui, così l'orologio del browser non conta
        "age_s": round((datetime.now() - updated).total_seconds()) if updated else None,
        "interval_s": POLL_INTERVAL,
        "readings": [asdict(r) for r in readings],
    }


@app.route("/")
def index():
    return render_template("index.html", state=current_state())


@app.route("/api/readings")
def api_readings():
    return jsonify(current_state())


if __name__ == "__main__":
    # Solo per sviluppo locale: in Docker l'app gira con gunicorn (vedi Dockerfile).
    # Il reloader di debug importerebbe il modulo due volte (due poller): resta spento.
    app.run(
        host=os.environ.get("FLASK_HOST", "127.0.0.1"),
        port=int(os.environ.get("FLASK_PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
        use_reloader=False,
    )
