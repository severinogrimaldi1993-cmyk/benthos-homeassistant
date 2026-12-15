"""Quali prese Benthos puo' accendere, spegnere e mettere in pausa (dalla 0.5).

Di serie: tutte le prese (switch, luci, ventole) tra quelle che Benthos vede, tranne riscaldatori, refrigeratori e le
voci tecniche (LED, blocco bambini...). Si spegne in Configura con "Benthos puo' comandare le prese che vede".
In piu' restano quelle scelte a mano in "Benthos puo' accendere e spegnere"."""
from .const import DOMINI_COMANDABILI, PAROLE_CALDO_FREDDO


def _nome_apparecchio(hass, eid):
    try:
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er
        e = er.async_get(hass).async_get(eid)
        if e is None:
            return "", None
        d = dr.async_get(hass).async_get(e.device_id) if e.device_id else None
        return ((d.name_by_user or d.name or "") if d is not None else ""), e
    except Exception:  # noqa: BLE001
        return "", None


def prese_auto(hass, entita):
    out = set()
    for eid in entita:
        if eid.split(".", 1)[0] not in DOMINI_COMANDABILI:
            continue
        apparecchio, voce = _nome_apparecchio(hass, eid)
        if voce is not None and (voce.entity_category or voce.hidden_by or voce.disabled_by):
            continue
        s = hass.states.get(eid)
        testo = (eid + " " + ((s.name or "") if s is not None else "") + " " + apparecchio).lower()
        if any(p in testo for p in PAROLE_CALDO_FREDDO):
            continue
        out.add(eid)
    return out
