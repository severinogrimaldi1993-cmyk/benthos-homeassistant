"""Configurazione guidata: scrivi il codice di 6 cifre che mostra Benthos (o incolli una chiave), poi confermi cosa
mandare: gli apparecchi dell'acquario sono gia' scelti, e anche le loro prese tra "Benthos puo' accendere e spegnere"
(tranne riscaldatori e refrigeratori, che restano fuori). Puoi togliere o aggiungere quello che vuoi prima di confermare."""
import asyncio
import re

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_CHIAVE, CONF_CODICE, CONF_COMANDA, CONF_INVIA, CONF_URL, DOMAIN, DOMINI_COMANDABILI, URL_PREDEFINITO

DOMINI_LETTURA = ["sensor", "binary_sensor", "switch", "light", "fan", "input_boolean", "climate", "water_heater"]


def _schema_entita(invia=None, comanda=None):
    return vol.Schema({
        vol.Optional(CONF_INVIA, default=invia or []): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=DOMINI_LETTURA, multiple=True)),
        vol.Optional(CONF_COMANDA, default=comanda or []): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=DOMINI_COMANDABILI, multiple=True)),
    })


PAROLE_ACQUARIO = ("acquar", "aquar", "vasca", "reef", "marin", "sump", "schium", "skimmer", "risalit", "return", "pomp",
                   "pump", "wave", "moviment", "rabbocc", "osmo", "ato", "riscald", "heater", "chiller", "refriger",
                   "inkbird", "dosat", "doser", "jebao", "sicce", "radion", "vortech", "hydra", "kessil", "tunze",
                   "deltec", "salinit", "kh", "ph")


def _sembra_acquario(stato):
    testo = (stato.entity_id + " " + (stato.name or "")).lower()
    parole = re.split(r"[^a-z0-9]+", testo)
    for p in PAROLE_ACQUARIO:
        if len(p) <= 3:
            if p in parole:            # parole corte (ato, kh, ph): solo se intere
                return True
        elif p in testo:
            return True
    return False


CLASSI_UTILI = ("power", "temperature", "ph", "humidity")
DOMINI_UTILI = ("switch", "light", "fan", "climate", "water_heater", "input_boolean")


def _utile(hass, stato):
    """Solo quello che serve davvero: la presa o il termostato e il consumo. Fuori le voci tecniche (LED, blocco bambini,
    segnale, tensione...), che Home Assistant segna come configurazione o diagnostica."""
    try:
        from homeassistant.helpers import entity_registry as er
        e = er.async_get(hass).async_get(stato.entity_id)
    except Exception:  # noqa: BLE001
        e = None
    if e is not None and (e.entity_category or e.hidden_by or e.disabled_by):
        return False
    dominio = stato.entity_id.split(".", 1)[0]
    if dominio in DOMINI_UTILI:
        return True
    if dominio == "sensor":
        return (stato.attributes.get("device_class") or "") in CLASSI_UTILI
    return False


def _nome_completo(hass, stato):
    """Nome dell'entita' piu' nome dell'apparecchio: "Presa 1" di un apparecchio chiamato "Schiumatoio" conta."""
    try:
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er
        e = er.async_get(hass).async_get(stato.entity_id)
        d = dr.async_get(hass).async_get(e.device_id) if e is not None and e.device_id else None
        return (d.name_by_user or d.name or "") if d is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def _proposti(hass, noti):
    """Cosa proporre gia' spuntato: quello che Benthos conosce gia' (se e' utile), piu' quello che sembra della vasca."""
    out = [e for e in noti if hass.states.get(e) is not None and _utile(hass, hass.states.get(e))]
    for s in hass.states.async_all(DOMINI_LETTURA):
        if s.entity_id in out or not _utile(hass, s):
            continue
        if _sembra_acquario(s) or _sembra_acquario(_Finto(s.entity_id, _nome_completo(hass, s))):
            out.append(s.entity_id)
    return out[:150]


PAROLE_CALDO_FREDDO = ("riscald", "heater", "chiller", "refriger", "termostat", "thermostat", "inkbird")


def _comandabili_proposti(hass, entita):
    """Tra le entita' scelte, le prese che Benthos potra' accendere, spegnere e mettere in pausa: pompe, schiumatoio,
    luci, rabbocco. Riscaldatori e refrigeratori no: la temperatura si governa dal termostato."""
    out = []
    for eid in entita:
        if eid.split(".", 1)[0] not in DOMINI_COMANDABILI:
            continue
        s = hass.states.get(eid)
        testo = (eid + " " + ((s.name or "") if s is not None else "") + " "
                 + (_nome_completo(hass, s) if s is not None else "")).lower()
        if any(p in testo for p in PAROLE_CALDO_FREDDO):
            continue
        out.append(eid)
    return out


class _Finto:
    def __init__(self, entity_id, name):
        self.entity_id, self.name = entity_id, name


async def _abbina(hass, url, codice):
    """(dati, None) con la chiave nuova, oppure (None, codice d'errore)."""
    try:
        async with async_get_clientsession(hass).post(
                url.rstrip("/") + "/ha/abbina", json={"codice": codice},
                timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status == 200:
                return await r.json(), None
            if r.status in (400, 401):
                return None, "codice_errato"
            if r.status == 429:
                return None, "troppi_tentativi"
            return None, "non_raggiungibile"
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None, "non_raggiungibile"


async def _prova(hass, url, chiave):
    """None se va bene, altrimenti il codice d'errore da mostrare."""
    try:
        async with async_get_clientsession(hass).post(
                url.rstrip("/") + "/ha/ping", json={}, headers={"Authorization": "Bearer " + chiave},
                timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status == 200:
                return None
            if r.status in (401, 403):
                return "chiave_errata"
            return "non_raggiungibile"
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return "non_raggiungibile"


class BenthosConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._dati = {}
        self._noti = []

    async def async_step_user(self, user_input=None):
        errori = {}
        if user_input is not None:
            testo = (user_input.get(CONF_CODICE) or "").strip()
            url = (user_input.get(CONF_URL) or URL_PREDEFINITO).strip()
            cifre = re.sub(r"\D", "", testo)
            if len(cifre) == 6 and len(testo) <= 9:          # il codice di 6 cifre (anche scritto "483 920")
                risposta, errore = await _abbina(self.hass, url, cifre)
                if risposta:
                    chiave, uid, self._noti = risposta.get("chiave"), risposta.get("utente"), risposta.get("noti") or []
            else:                                            # una chiave intera, come prima
                chiave, uid = testo, testo[-12:]
                errore = await _prova(self.hass, url, chiave) if chiave else "codice_errato"
            if errore:
                errori["base"] = errore
            else:
                await self.async_set_unique_id(uid or chiave[-12:])
                self._abort_if_unique_id_configured(updates={CONF_URL: url, CONF_CHIAVE: chiave})
                self._dati = {CONF_URL: url, CONF_CHIAVE: chiave}
                return await self.async_step_entita()
        campi = {vol.Required(CONF_CODICE): str}
        if self.show_advanced_options:
            campi[vol.Optional(CONF_URL, default=URL_PREDEFINITO)] = str
        return self.async_show_form(step_id="user", data_schema=vol.Schema(campi), errors=errori)

    async def async_step_entita(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="Benthos", data=self._dati, options={
                CONF_INVIA: user_input.get(CONF_INVIA, []), CONF_COMANDA: user_input.get(CONF_COMANDA, [])})
        proposti = _proposti(self.hass, self._noti)
        return self.async_show_form(step_id="entita", data_schema=_schema_entita(
                                        invia=proposti, comanda=_comandabili_proposti(self.hass, proposti)),
                                    description_placeholders={"n": str(len(proposti))})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BenthosOptionsFlow()


class BenthosOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data={
                CONF_INVIA: user_input.get(CONF_INVIA, []), CONF_COMANDA: user_input.get(CONF_COMANDA, [])})
        o = self.config_entry.options
        comanda = o.get(CONF_COMANDA) or []
        if not comanda:      # mai scelto niente: propone gia' spuntate le prese (basta premere Invia)
            comanda = _comandabili_proposti(self.hass, o.get(CONF_INVIA) or [])
        return self.async_show_form(step_id="init", data_schema=_schema_entita(o.get(CONF_INVIA), comanda))
