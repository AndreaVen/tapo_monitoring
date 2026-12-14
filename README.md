# Tapo Monitoring

This project shows a disgustingly simple html page with the energy consumptions of all my Tapo P110 outlets.

The tapo App has no way to have comprehensive informations of all the outlets at once (e.g total power to know if your breaker is going to pop) and this repo tries to fix that.

## Setup

1. Copy `.env.example` to `.env` and fill in your Tapo account credentials and the plugs (`TAPO_DEVICES=Name=IP,...`).
   Give the plugs fixed IPs (DHCP reservation on the router), or the list goes stale.
2. `docker compose up -d --build`, then open `http://<host>:5000`.

For local development (Python 3.11+): `pip install -r requirements.txt` and `python main.py` (`FLASK_DEBUG=1` to enable debug mode).

Plugs on firmware 1.4.x speak TP-Link's new TPAP protocol, which older libraries (PyP100, python-kasa up to 0.13) cannot use.
This project uses the [`tapo`](https://github.com/mihai-dinculescu/tapo) library by mihai-dinculescu, which supports it,
so the "Third-Party Compatibility" switch in the Tapo app can stay off.

Earlier versions used the library by <a href="https://github.com/almottier/TapoP100">almottier</a>.
