"""Benthos per Home Assistant.

Manda a Benthos lo stato delle entita' scelte (subito quando cambiano, e un riepilogo ogni minuto) e ascolta i comandi
di Benthos con un'attesa lunga: un comando dato dall'app arriva in casa in meno di un secondo.
Esegue SOLO i comandi sulle entita' scelte come "comandabili". La pausa la gestisce questa integrazione:
spegne, e allo scadere riaccende; l'orario di riaccensione e' salvato, quindi sopravvive a un riavvio di Home Assistant.
Nessuna porta da aprire in casa: tutte le connessioni partono da Home Assistant verso Benthos.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import CONF_CHIAVE, CONF_COMANDA, CONF_DA_BENTHOS, CONF_INVIA, CONF_URL, DOMAIN, PAUSA_MAX_MIN, URL_PREDEFINITO, VERSIONE
from .permessi import prese_auto

_LOGGER = logging.getLogger(__name__)
INVIO_MIN_S = 5          # al massimo un invio ogni 5 secondi (i sensori di potenza cambiano di continuo)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    cli = BenthosClient(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = cli
    await cli.avvia()
    entry.async_on_unload(entry.add_update_listener(_ricarica))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    cli = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if cli:
        await cli.ferma()
    return True


async def _ricarica(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


class BenthosClient:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        self.hass = hass
        self.entry = entry
        self.base = (entry.data.get(CONF_URL) or URL_PREDEFINITO).rstrip("/")
        self.intestazioni = {"Authorization": "Bearer " + entry.data[CONF_CHIAVE]}
        self.comanda = set(entry.options.get(CONF_COMANDA, []))
        self.entita = sorted(set(entry.options.get(CONF_INVIA, [])) | self.comanda)
        self.da_benthos = entry.options.get(CONF_DA_BENTHOS, True)
        self.sessione = async_get_clientsession(hass)
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.pause")
        self.pause = {}            # entity_id -> orario ISO di riaccensione
        self._annulla = []
        self._timer_pausa = {}
        self._invio_in_attesa = None
        self._ultimo_invio = 0.0
        self._attivo = True

    def permesse(self):
        """Le prese che Benthos puo' comandare: quelle scelte a mano piu', di serie, le prese che vede."""
        return self.comanda | (prese_auto(self.hass, self.entita) if self.da_benthos else set())

    # ---------------------------------------------------------------- avvio / arresto
    async def avvia(self):
        self.pause = (await self.store.async_load()) or {}
        for eid, quando in list(self.pause.items()):
            self._programma_riaccensione(eid, quando)
        if self.entita:
            self._annulla.append(async_track_state_change_event(self.hass, self.entita, self._cambiato))
        self._annulla.append(async_track_time_interval(self.hass, self._riepilogo, timedelta(seconds=60)))
        self.entry.async_create_background_task(self.hass, self._invia(), "benthos_primo_invio")
        self.entry.async_create_background_task(self.hass, self._ascolta(), "benthos_comandi")

    async def ferma(self):
        self._attivo = False
        for a in self._annulla:
            a()
        for a in self._timer_pausa.values():
            a()
        if self._invio_in_attesa:
            self._invio_in_attesa()

    # ---------------------------------------------------------------- stati verso Benthos
    @callback
    def _cambiato(self, _evento):
        if self._invio_in_attesa:
            return
        attesa = max(1.0, INVIO_MIN_S - (self.hass.loop.time() - self._ultimo_invio))
        self._invio_in_attesa = async_call_later(self.hass, attesa, self._invio_programmato)

    async def _invio_programmato(self, _ora):
        self._invio_in_attesa = None
        await self._invia()

    async def _riepilogo(self, _ora):
        await self._invia()

    async def _invia(self):
        self._ultimo_invio = self.hass.loop.time()
        stati = []
        reg_e, reg_d = er.async_get(self.hass), dr.async_get(self.hass)
        permesse = self.permesse()
        for eid in self.entita:
            s = self.hass.states.get(eid)
            if s is None:
                continue
            voce = {"entity_id": eid, "state": s.state, "nome": s.name,
                    "unita": s.attributes.get("unit_of_measurement") or "", "classe": s.attributes.get("device_class") or "",
                    "comandabile": eid in permesse}
            # l'apparecchio a cui appartiene (una presa ha tante entita'): Benthos le mostra in una riga sola
            e = reg_e.async_get(eid)
            if e is not None:
                if e.entity_category:
                    voce["categoria"] = str(e.entity_category.value if hasattr(e.entity_category, "value") else e.entity_category)
                if e.device_id:
                    voce["dispositivo_id"] = e.device_id
                    d = reg_d.async_get(e.device_id)
                    if d is not None:
                        voce["dispositivo"] = d.name_by_user or d.name or ""
            stati.append(voce)
        if not stati:
            return
        try:
            async with self.sessione.post(self.base + "/ha", json={"stati": stati, "versione": VERSIONE}, headers=self.intestazioni,
                                          timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    _LOGGER.warning("Benthos: invio stati rifiutato (%s)", r.status)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            _LOGGER.debug("Benthos: invio stati non riuscito: %s", e)

    # ---------------------------------------------------------------- comandi da Benthos
    async def _ascolta(self):
        attesa_errore = 5
        while self._attivo:
            try:
                async with self.sessione.post(self.base + "/ha/attendi", json={}, headers=self.intestazioni,
                                              timeout=aiohttp.ClientTimeout(total=40)) as r:
                    if r.status == 200:
                        dati = await r.json()
                        attesa_errore = 5
                        for c in dati.get("comandi") or []:
                            await self._esegui(c)
                        continue
                    if r.status in (401, 403):
                        _LOGGER.error("Benthos: chiave non valida o scollegata. Riconfigura l'integrazione.")
                        attesa_errore = 300
                    else:
                        _LOGGER.debug("Benthos: risposta %s", r.status)
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                _LOGGER.debug("Benthos: connessione comandi persa: %s", e)
            await asyncio.sleep(attesa_errore)
            attesa_errore = min(attesa_errore * 2, 300)

    async def _esegui(self, c):
        eid, azione = c.get("entity_id"), c.get("azione")
        if eid not in self.permesse():
            _LOGGER.warning("Benthos: comando ignorato su %s (non è tra le entità comandabili)", eid)
            return
        if azione == "accendi":
            self._togli_pausa(eid)
            await self._servizio("turn_on", eid)
        elif azione == "spegni":
            self._togli_pausa(eid)
            await self._servizio("turn_off", eid)
        elif azione == "pausa":
            minuti = max(1, min(int(c.get("minuti") or 0), PAUSA_MAX_MIN))
            quando = (datetime.now(timezone.utc) + timedelta(minutes=minuti)).isoformat()
            await self._servizio("turn_off", eid)
            self.pause[eid] = quando
            await self.store.async_save(self.pause)
            self._programma_riaccensione(eid, quando)
        await self._invia()

    async def _servizio(self, nome, eid):
        await self.hass.services.async_call("homeassistant", nome, {"entity_id": eid}, blocking=True)

    def _programma_riaccensione(self, eid, quando):
        try:
            fra = (datetime.fromisoformat(quando) - datetime.now(timezone.utc)).total_seconds()
        except ValueError:
            fra = 0
        if eid in self._timer_pausa:
            self._timer_pausa.pop(eid)()

        async def riaccendi(_ora):
            self._timer_pausa.pop(eid, None)
            self.pause.pop(eid, None)
            await self.store.async_save(self.pause)
            await self._servizio("turn_on", eid)
            await self._invia()

        self._timer_pausa[eid] = async_call_later(self.hass, max(1.0, fra), riaccendi)

    def _togli_pausa(self, eid):
        if eid in self._timer_pausa:
            self._timer_pausa.pop(eid)()
        if self.pause.pop(eid, None) is not None:
            self.hass.async_create_task(self.store.async_save(self.pause))
