"""Costanti dell'integrazione Benthos."""
DOMAIN = "benthos"
URL_PREDEFINITO = "https://benthos.me/manutenzione/tecnica"
CONF_URL = "url"
CONF_CHIAVE = "chiave"
CONF_CODICE = "codice"
CONF_INVIA = "invia"
CONF_COMANDA = "comanda"
DOMINI_COMANDABILI = ["switch", "light", "fan", "input_boolean"]
PAUSA_MAX_MIN = 120
CONF_DA_BENTHOS = "da_benthos"
VERSIONE = "0.5.0"
# prese che Benthos non comanda da sola: la temperatura si governa dal termostato
PAROLE_CALDO_FREDDO = ("riscald", "heater", "chiller", "refriger", "termostat", "thermostat", "inkbird")
