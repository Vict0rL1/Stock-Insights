"""Configuración central de la aplicación.

Todas las API keys viven en el archivo .env (ver .env.example). Los TTLs de
caché y los límites de cada proveedor se definen aquí para que haya una sola
fuente de verdad que comparten la capa de caché, el router de fuentes y el
endpoint de uso de APIs.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


HOSTS_DE_ESTA_MAQUINA = ("localhost", "127.0.0.1", "[::1]")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    finnhub_api_key: str = ""
    twelvedata_api_key: str = ""
    fred_api_key: str = ""
    anthropic_api_key: str = ""
    # El modelo de Claude (ítem 1.11). Sonnet 5.5 basta para extraer con forma
    # fija y cuesta la mitad que Opus 5.5, que es la alternativa
    # (CLAUDE_MODEL=claude-opus-5-5). Antes estaba escrito «claude-opus-5» en
    # dos sitios del código. ANTHROPIC_MODEL, el nombre anterior, se sigue
    # leyendo para no ignorar en silencio un .env que ya lo tenga.
    claude_model: str = Field("claude-sonnet-5-5", validation_alias=AliasChoices("CLAUDE_MODEL", "ANTHROPIC_MODEL"))
    edgar_user_agent: str = ""

    database_path: str = str(BACKEND_DIR / "data" / "app.db")

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Los nombres con que se puede llamar al backend (cabecera `Host`), sin
    # puerto. Escuchar solo en 127.0.0.1 no basta: una web cualquiera puede
    # hacer que su dominio resuelva a 127.0.0.1 (DNS rebinding) y llamar a la
    # API con `Host: su-dominio`, y el backend la atendía (auditoría del 19 oct).
    # En .env, como lista JSON, los nombres que se AÑADEN a los de esta máquina
    # (`HOSTS_DE_ESTA_MAQUINA` se unen siempre: el proxy de Vite llama como
    # `localhost:8000`, y con ALLOWED_HOSTS='["mi-mac.local"]' toda la interfaz
    # recibía un 400; revisión de A6).
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "[::1]"]

    # Avisos por correo de la vigilancia con la app cerrada (`app/correo.py`). Todo
    # vacío por defecto: sin configurar, el aviso lo dice y sigue llegando al
    # escritorio. El puerto va como texto a propósito: un «CORREO_SMTP_PUERTO=abc»
    # en .env tumbaría la app entera al importar esto; así el que lo dice es el
    # correo, que no se envía y explica por qué.
    correo_para: str = ""
    correo_smtp_servidor: str = ""
    correo_smtp_puerto: str = ""
    correo_smtp_usuario: str = ""
    # `SecretStr`: no sale en ningún `repr` ni volcado de la configuración. Solo
    # `correo.enviar` la lee, para entregársela al servidor.
    correo_smtp_contrasena: SecretStr = SecretStr("")
    # Opcional: por defecto, el usuario. Gmail e iCloud solo dejan mandar desde
    # la cuenta con que se entra (o un alias suyo).
    correo_de: str = ""


# TTL de caché en segundos, por tipo de dato. El caché es parte del diseño
# central: los tiers gratuitos no sobreviven sin él. Los TTL largos en datos
# que cambian poco son la principal palanca para minimizar créditos de API.
CACHE_TTL_SECONDS: dict[str, int] = {
    "quote": 60,                 # cotizaciones: ~1 min
    # Velas DIARIAS: cambian una vez al día. Con 15 min, cada backtest
    # volvía a descargar el histórico entero contra un tier de 800
    # créditos/día. Se alinea con bulk_momentum (6 h): la última vela puede
    # ir hasta 6 h desfasada intradía, y para un sistema que decide sobre
    # cierres eso no cambia ninguna decisión.
    "price_history": 6 * 3600,
    # Histórico completo (décadas) para el estrés de cartera. Lo que pasó en
    # 2008 no se revisa: solo cambia la cola. Refrescarlo cada 6 h como el
    # corto sería descargar veinte años para enterarse del cierre de ayer.
    "price_history_long": 7 * 24 * 3600,
    # Desdoblamientos: 24 h. El día que ocurre uno, el precio cambia de escala.
    "splits": 24 * 3600,
    "profile": 24 * 3600,        # perfil de la empresa: 24 h
    "fundamentals": 24 * 3600,   # fundamentales TTM: 24 h
    "financials": 24 * 3600,     # estados financieros EDGAR: 24 h
    # «Ninguna fuente tiene fundamentales de esta empresa» (EDGAR y Finnhub lo
    # dijeron): lo mismo que vive lo que sí se descarga. Sin esta entrada, la
    # caché le daría el TTL por defecto (5 min) y la lista diaria la volvería a
    # pagar en cada pasada (`signals.SIN_FUNDAMENTALES`).
    "sin_fundamentales": 24 * 3600,
    "filings": 24 * 3600,        # lista de filings EDGAR: 24 h
    # Un filing presentado NO cambia nunca: la SEC no reescribe documentos,
    # publica enmiendas con su propio número de acceso. Cachearlo 30 días es
    # conservador; podría ser para siempre.
    "filing_document": 30 * 24 * 3600,
    "macro": 24 * 3600,          # FRED: 1 día
    "news": 15 * 60,             # noticias: 15 min
    "earnings_calendar": 12 * 3600,  # calendario de resultados: 12 h
    "peers": 7 * 24 * 3600,      # pares del sector: cambian rarísimo — 7 días
    "etf_data": 7 * 24 * 3600,   # composición de ETFs: 7 días
    # Cadena de opciones: 1 h. La IV se mueve durante la sesión, pero cada
    # consulta son seis peticiones HTTP a Yahoo y refrescarla por minuto no
    # cambiaría ninguna lectura de las que hace este panel. La del mercado cerrado,
    # sin horquillas, no se guarda (`validacion._cadena_opciones`).
    "options_chain": 3600,
    # «Yahoo no da horquillas de este símbolo», para no volver a pedir la cadena en cada
    # visita. Hasta cuándo vale lo dice la propia fila (la próxima apertura, o unos
    # minutos en sesión: `routers/options.py`); esto solo tiene que cubrir el cierre más
    # largo, del viernes por la tarde al lunes a las 9:30.
    "opciones_sin_horquillas": 3 * 24 * 3600,
    "bulk_momentum": 6 * 3600,   # momentum de un universo entero: 6 h
    "daily_picks": 6 * 3600,     # lista diaria ya puntuada: 6 h
}

# Límites del tier gratuito por proveedor: lista de ventanas
# (máx. llamadas, ventana en segundos) — un proveedor puede tener límite por
# minuto Y por día (p. ej. Twelve Data). Verificados contra la documentación
# vigente; si un proveedor cambia su tier, solo se ajusta aquí.
PROVIDER_RATE_LIMITS: dict[str, tuple[tuple[int, int], ...]] = {
    "finnhub": ((60, 60),),                       # 60 llamadas / minuto
    "twelvedata": ((8, 60), (800, 24 * 3600)),    # 8/min y 800 créditos/día
    "fred": ((120, 60),),                         # generoso; límite nominal
    "edgar": ((300, 60),),                        # SEC pide <=10 req/s; margen amplio
    "yfinance": ((60, 60),),                      # no oficial: autolimitación prudente
}

settings = Settings()
