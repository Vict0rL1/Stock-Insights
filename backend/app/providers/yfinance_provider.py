"""Proveedor yfinance — SOLO como respaldo.

Librería no oficial que raspa Yahoo Finance: puede romperse sin aviso, así
que nunca es fuente primaria (decisión de diseño del proyecto). Sus datos se
marcan como freshness="delayed" porque no hay garantía de tiempo real.
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app import datos
from app import punto_en_el_tiempo as pit
from app.analysis import fx
from app.analysis.decision import clase_del_simbolo, vol_diaria_pct
from app.analysis.options import elegir_vencimientos
from app.formato import ZONA_MERCADO
from app.providers.base import (
    BASIC_FUNDAMENTAL_KEYS,
    DataNotFoundError,
    DataProvider,
    NotSupportedError,
    ProviderError,
    RateLimitError,
    iso_utc,
)
from app.simbolos import con_guion
from app.validacion import FALTAN_COMO_MUCHO

_INFO_MAP = {
    "marketCap": "market_cap",
    "trailingPE": "pe_ttm",
    "priceToBook": "pb",
    "priceToSalesTrailing12Months": "ps_ttm",
    "returnOnEquity": "roe",           # ya viene como fracción
    "grossMargins": "gross_margin",
    "operatingMargins": "operating_margin",
    "profitMargins": "net_margin",
    "debtToEquity": "debt_to_equity",  # viene en % (p.ej. 150.3)
    "currentRatio": "current_ratio",
    "dividendYield": "dividend_yield", # viene en % en versiones recientes
    "beta": "beta",
    "fiftyTwoWeekHigh": "week52_high",
    "fiftyTwoWeekLow": "week52_low",
}

# Cómo se pide la descarga masiva, la primera vez y la segunda.
_MASIVA = {"period": "1y", "interval": "1d", "auto_adjust": True, "progress": False,
           # `actions`: los desdoblamientos del año vienen en la misma respuesta.
           "group_by": "ticker", "threads": True, "actions": True}

_INTERVAL_MAP = {"1day": "1d", "1week": "1wk", "1month": "1mo"}

logger = logging.getLogger(__name__)


# Puntos del minigráfico. Suficientes para que se lea la forma de un año sin
# inflar la respuesta: con 500 empresas, cada punto extra son 500 números más.
SPARK_POINTS = 32


def _price_summary(closes) -> dict | None:
    """Precio, variación, rango de 52 semanas y serie, a partir de los cierres.

    Todo sale de la descarga que el momentum ya hacía. Es best-effort: si la
    serie es demasiado corta para un campo, ese campo queda en None en vez de
    inventarse — un dato ausente no es un cero.
    """
    if closes is None or len(closes) == 0:
        return None
    try:
        valores = [float(v) for v in closes.tolist()]
    except (AttributeError, TypeError, ValueError):
        # Yahoo a veces devuelve un DataFrame (columnas duplicadas) donde se
        # espera una serie. Es un dato raro de una empresa, no un fallo del
        # sistema: esa fila se queda sin precio y las demás siguen.
        return None
    valores = [v for v in valores if v == v and v not in (float("inf"), float("-inf"))]
    if not valores:
        return None

    last = valores[-1]
    prev = valores[-2] if len(valores) >= 2 else None
    low, high = min(valores), max(valores)

    # Muestreo uniforme: conserva la forma de la serie sin mandarla entera.
    if len(valores) <= SPARK_POINTS:
        spark = valores
    else:
        paso = (len(valores) - 1) / (SPARK_POINTS - 1)
        spark = [valores[round(i * paso)] for i in range(SPARK_POINTS)]

    # Los precios con `datos.redondear_precio`, no con `round(x, 2)`: una acción
    # de céntimos que cerraba a 0,003 salía con `last` 0,0, el motor la daba
    # por «sin precio» y su stop no se vigilaba (auditoría del 19 oct).
    precio = datos.redondear_precio

    # Las medias, enteras como `last`: con ellas decide el motor. Redondeada a dos
    # decimales, la de 1,0054 salía 1,01 y el umbral de entrada (media + 2 %)
    # pasaba de 1,0255 a 1,03, lo que cambiaba comprar por vigilar (revisión 3).
    # La pantalla las escribe con `fmtPrecio`.
    def media(n: int) -> float | None:
        return datos.numero(sum(valores[-n:]) / n) if len(valores) >= n else None

    sma50, sma200 = media(50), media(200)

    # Volatilidad diaria de los últimos ~3 meses: es lo que dimensiona el stop.
    # Un stop igual para una utility y para una biotech no protege de nada.
    vol_diaria = vol_diaria_pct(valores)

    return {
        # El cierre tal cual, sin redondear: es lo que el motor compara con el
        # stop. Redondeado a dos decimales, un stop de 1,8165 con el cierre en
        # 1,8155 se comparaba con 1,82 y la venta no salía (revisión de A1). La
        # pantalla lo escribe con `fmtPrecio`.
        "last": datos.numero(last),
        "change_pct": round((last / prev - 1) * 100, 2) if prev else None,
        "low_52w": precio(low),
        "high_52w": precio(high),
        # Dónde está el precio dentro de su rango anual: 0 = mínimo, 1 = máximo.
        "range_position": round((last - low) / (high - low), 3) if high > low else None,
        "sma50": sma50,
        "sma200": sma200,
        # La media de 200 sesiones separa tendencia alcista de bajista. Es el
        # filtro que evita comprar una empresa barata que sigue cayendo.
        "above_sma200": (last > sma200) if sma200 else None,
        "daily_vol_pct": vol_diaria,
        "drawdown_pct": round((last / high - 1) * 100, 2) if high else None,
        "spark": [precio(v) for v in spark],
        "points": len(valores),
    }


def _lista_de_splits(columna) -> list[dict]:
    """La columna «Stock Splits» (0 los días normales) como la espera `app/desdoblamientos.py`."""
    return [{"fecha": ts.strftime("%Y-%m-%d"), "factor": float(v)} for ts, v in columna.items() if v and v == v]


def _clean(value):
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def _yf():
    """yfinance, con los errores a la vista.

    Import perezoso: la librería es pesada. Por defecto se TRAGA los fallos de red
    y contesta como si el símbolo no existiera: con Yahoo devolviendo 401 a una
    ráfaga, Disney y Comcast salían «sin fundamentales en ninguna fuente» y la
    lista del día las daba por perdidas en vez de reintentarlas (24 dic)."""
    import yfinance as yf

    yf.config.debug.hide_exceptions = False
    return yf


def _traducir(exc: Exception, symbol: str, que: str) -> Exception:
    """Lo que lanza yfinance, en los términos de la app: «no existe», «límite del
    API» o «la fuente falló». Lo que no se reconoce es un fallo, nunca un «no
    existe»: solo un «no existe» permite callar un dato sin reintentarlo."""
    if isinstance(exc, (DataNotFoundError, ProviderError)):
        return exc
    from yfinance.exceptions import YFRateLimitError, YFTickerMissingError, YFTzMissingError

    estado = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(exc, YFRateLimitError) or estado == 429:
        return RateLimitError(f"yfinance: Yahoo pide esperar ({exc})")
    if estado == 404:
        return DataNotFoundError(f"yfinance: sin {que} para {symbol}")
    if isinstance(exc, YFTickerMissingError) and not isinstance(exc, YFTzMissingError):
        # yfinance usa el mismo error para «no existe» y para un 500 de Yahoo; lo
        # que los separa es el motivo que dio Yahoo («No data found, symbol may be
        # delisted» frente a «Internal Server Error»).
        motivo = getattr(exc, "yahoo_reason", None)
        if motivo is None or "not found" in motivo.lower() or "no data found" in motivo.lower():
            return DataNotFoundError(f"yfinance: sin {que} para {symbol}")
    return ProviderError(f"yfinance: {exc}")


def _sin_datos_de_fondo() -> type[Exception]:
    from yfinance.exceptions import YFDataException

    return YFDataException


# Un P/B de 0,001 no existe: es Yahoo dividiendo el precio de una clase entre el
# valor contable de otra (BRK-B: 585 $ entre los 536.413 $ de la clase A).
PB_MINIMO_CREIBLE = 0.02
# Precio/valor contable = (precio/beneficio) × (beneficio/valor contable): el P/B
# tiene que parecerse al PER por el ROE. Entre las que cotizan en una moneda y
# publican en otra, las que Yahoo lee bien quedan a menos del doble (Sony, NVO, RY,
# SHOP, UL) y las que lee mal, a cinco veces o más (ASML 53, Toyota 15, SAP 14).
PB_FACTOR_COHERENTE = 3


def _misma_moneda(info: dict) -> bool:
    """Si las cuentas están en la moneda del precio. Los peniques cuentan como
    libras: ahí Yahoo ya pone la capitalización en libras. Sin saber alguna de las
    dos no se puede afirmar que difieran, y se queda como estaba."""
    precio, cuentas = fx.codigo(info.get("currency")), fx.codigo(info.get("financialCurrency"))
    if precio is None or cuentas is None:
        return True
    return fx.SUBUNIDADES.get(precio, precio) == fx.SUBUNIDADES.get(cuentas, cuentas)


def _multiplos_creibles(metrics: dict, info: dict) -> dict:
    """Quita los múltiplos que Yahoo calcula mal. Falta el dato, y se ve que falta.

    - El P/S de una empresa que cotiza en una moneda y publica en otra: Yahoo divide
      dólares entre yenes. Con datos reales (24 dic), Sony salía con un P/S de 0,012
      y Toyota de 0,005, los más baratos de cualquier lista.
    - El P/B de una empresa extranjera, solo si no cuadra con su PER y su ROE. El valor
      contable sí lo convierte Yahoo, pero no siempre tiene en cuenta cuántas acciones
      hay en cada ADR: ASML salía con un P/B de 1.172, TSM con 67 y HSBC (en dólares
      las dos cosas) con 6,2 en vez de 1,6. Quitarlo en todas borraba el bueno de TD y
      Shopify.
    - Un P/B por debajo de `PB_MINIMO_CREIBLE`.
    - Un margen bruto de exactamente 0: es como Yahoo escribe «no aplica» en los
      bancos (JPM, RY, TD), y se leía como que no ganan nada antes de gastos.
    """
    limpias = dict(metrics)
    pb = limpias.get("pb")
    otra_moneda = not _misma_moneda(info)
    if otra_moneda:
        limpias["ps_ttm"] = None
    if pb is not None and (otra_moneda or info.get("country") not in (None, "United States")):
        per, roe = limpias.get("pe_ttm"), limpias.get("roe")
        esperado = per * roe if per is not None and roe is not None else None
        if esperado is not None and esperado > 0:
            cuadra = esperado / PB_FACTOR_COHERENTE <= pb <= esperado * PB_FACTOR_COHERENTE
        else:
            cuadra = not otra_moneda  # nada con qué cotejarlo: solo se duda si hay dos monedas
        if not cuadra:
            pb = limpias["pb"] = None
    if pb is not None and 0 < pb < PB_MINIMO_CREIBLE:
        limpias["pb"] = None
    if limpias.get("gross_margin") == 0:
        limpias["gross_margin"] = None
    return limpias


class YFinanceProvider(DataProvider):
    name = "yfinance"
    capabilities = frozenset(
        {
            "quote",
            "price_history",
            "price_history_long",
            "splits",
            "macro",
            "options_chain",
            "profile",
            "fundamentals",
            "etf_data",
            "bulk_momentum",
        }
    )

    def _ticker(self, symbol: str):
        return _yf().Ticker(con_guion(symbol))

    @staticmethod
    def _fallo_del_historico(ticker, exc: Exception, symbol: str, que: str) -> Exception:
        """Pidiendo el histórico entero, yfinance dice lo mismo («no timezone found»)
        de un símbolo que no existe y de Yahoo caído. Un histórico corto los separa."""
        from yfinance.exceptions import YFTzMissingError

        if isinstance(exc, YFTzMissingError):
            try:
                if ticker.history(period="5d", interval="1d").empty:
                    return DataNotFoundError(f"yfinance: sin {que} para {symbol}")
            except Exception as otro:  # noqa: BLE001 — su motivo es el bueno
                return _traducir(otro, symbol, que)
        return _traducir(exc, symbol, que)

    def _info(self, symbol: str, que: str) -> dict:
        """El bloque `info` de Yahoo, o el motivo real por el que no llega.

        Hace falta una credencial que Yahoo cambia y raciona: a un símbolo que no
        existe le contesta 404 unas veces y 401 otras, y a uno que sí existe,
        también 401 si la credencial caducó. El histórico no la necesita, así que
        ante la duda decide él si el símbolo existe."""
        ticker = self._ticker(symbol)
        try:
            return ticker.info or {}
        except Exception as exc:  # yfinance lanza de todo; lo acotamos aquí
            traducido = _traducir(exc, symbol, que)
            if not isinstance(traducido, (DataNotFoundError, RateLimitError)):
                try:
                    existe = not ticker.history(period="1mo", interval="1d").empty
                except Exception as otro:
                    existe = not isinstance(_traducir(otro, symbol, que), DataNotFoundError)
                if not existe:
                    raise DataNotFoundError(f"yfinance: sin {que} para {symbol}") from exc
            raise traducido from exc

    def get_quote(self, symbol: str) -> dict:
        """La última cotización, de las barras diarias y su cabecera.

        Antes salía de `fast_info`, que yfinance ya da por obsoleto y que fallaba
        de tres maneras (comprobado con Yahoo real, 24 dic):

        - su cierre anterior es el último precio de FUERA de horario de la víspera,
          no el cierre: el día de SPY salía +0,74 % y fue +0,79 %;
        - un símbolo que no existe daba `KeyError`, o sea «la fuente falló», y la
          pantalla ofrecía «Reintentar» en vez de decir que no existe;
        - no traía la hora del precio, así que se fechaba con la de la descarga: el
          cierre del viernes se leía el domingo como de ese mismo minuto.
        """
        ticker = self._ticker(symbol)
        try:
            # Un mes y no cinco días: el cierre anterior de un valor que apenas
            # cruza puede estar a más de una semana. Sin ajustar por dividendos,
            # que es como se publica la variación del día.
            barras = ticker.history(period="1mo", interval="1d", auto_adjust=False)
            meta = ticker.history_metadata or {}
        except Exception as exc:
            raise _traducir(exc, symbol, "cotización") from exc
        price = _clean(meta.get("regularMarketPrice"))
        cierres = barras["Close"].dropna() if barras is not None and not barras.empty else None
        if price is None and cierres is not None and len(cierres):
            price = float(cierres.iloc[-1])
        if price is None:
            raise DataNotFoundError(f"yfinance: sin cotización para {symbol}")

        momento = meta.get("regularMarketTime")  # con la zona de su bolsa
        prev = apertura = None
        if cierres is not None and len(cierres):
            dia = momento.date() if hasattr(momento, "date") else cierres.index[-1].date()
            anteriores = cierres[[ts.date() < dia for ts in cierres.index]]
            prev = float(anteriores.iloc[-1]) if len(anteriores) else None
            if barras.index[-1].date() == dia:
                apertura = _clean(float(barras["Open"].iloc[-1]))
        change = price - prev if prev else None
        return {
            "symbol": symbol.upper(),
            "price": price,
            "change": change,
            "change_pct": (change / prev * 100) if change is not None and prev else None,
            "prev_close": prev,
            "day_high": _clean(meta.get("regularMarketDayHigh")),
            "day_low": _clean(meta.get("regularMarketDayLow")),
            "day_open": apertura,
            "currency": meta.get("currency"),
            "as_of": iso_utc(momento.to_pydatetime()) if hasattr(momento, "to_pydatetime") else iso_utc(),
            "freshness": "delayed",
        }

    def get_price_history(self, symbol: str, interval: str, outputsize: int) -> dict:
        yf_interval = _INTERVAL_MAP.get(interval, "1d")
        ticker = self._ticker(symbol)
        try:
            # Sin ajustar, que trae las dos versiones en la misma descarga: `Close` (solo
            # desdoblamientos) y `Adj Close` (también dividendos).
            df = ticker.history(
                period="max", interval=yf_interval, auto_adjust=False
            )
        except Exception as exc:
            raise self._fallo_del_historico(ticker, exc, symbol, "histórico") from exc
        if df is None or df.empty:
            raise DataNotFoundError(f"yfinance: sin histórico para {symbol}")
        # Los desdoblamientos vienen en la misma respuesta. Van todos, no solo los de las
        # barras que se sirven: dicen en qué escala está el histórico. Pedirlos aparte
        # gastaba otra de las 60 llamadas por minuto por empresa y, con las cuentas ya en
        # la caché, el backtest de 110 se quedaba en 72 (revisión del motor, 24 dic).
        # Solo en diario: en semanal se fechan con el lunes de su semana.
        splits = (_lista_de_splits(df["Stock Splits"])
                  if yf_interval == "1d" and "Stock Splits" in df.columns else None)
        df = df.tail(outputsize)
        # Las velas, el rendimiento, la volatilidad y la beta van con el ajustado, como
        # con `auto_adjust=True`. El cierre sin restarle los dividendos va aparte, para
        # los múltiplos: Verizon cerró a 56,96 el 1 mar 2019 y su PER de ese día salía
        # con 36,76, así que hoy parecía cara frente a su historia (revisión del 24 dic).
        ajustados = df["Adj Close"] if "Adj Close" in df.columns else df["Close"]
        escalas = ajustados / df["Close"]
        bars = [
            {
                "ts": ts.to_pydatetime().strftime("%Y-%m-%d %H:%M:%S"),
                "open": float(row["Open"] * escala),
                "high": float(row["High"] * escala),
                "low": float(row["Low"] * escala),
                "close": float(ajustado),
                "close_sin_dividendos": float(row["Close"]),
                "volume": float(row["Volume"]) if not math.isnan(row["Volume"]) else None,
            }
            for (ts, row), ajustado, escala in zip(df.iterrows(), ajustados, escalas)
        ]
        return {
            "symbol": symbol.upper(),
            "interval": interval,
            "currency": None,
            "bars": bars,
            # Sin la clave, no se sabe: hay que preguntarlo (`splits`).
            **({} if splits is None else {"splits": splits}),
            "as_of": iso_utc(),
        }

    def get_price_history_long(self, symbol: str) -> dict:
        """Todo el histórico diario que exista, sin recortar.

        `get_price_history` ya pide `period="max"` y luego recorta: aquí
        simplemente no se recorta. Para una empresa cotizada desde los noventa
        son ~8000 barras; para una salida a bolsa de 2021, unas 1000 — y esa
        diferencia ES el dato que necesita el estrés de 2008.

        Dos cierres por barra. `close`, el de siempre: descuenta dividendos y
        desdoblamientos, que es el rendimiento total que miden el estrés y Opciones.
        `close_sin_dividendos`, solo desdoblamientos: el que se compara con un precio o un
        stop guardados (con el otro, MO «tocaba» un stop de 42,31 sin haber bajado de
        43,42). Los desdoblamientos van en la misma respuesta porque su escala es la
        de ESTA descarga: los de otra copia, de antes o de después de un split, la
        multiplicarían mal.
        """
        ticker = self._ticker(symbol)
        try:
            df = ticker.history(
                period="max", interval="1d", auto_adjust=False, actions=True
            )
        except Exception as exc:
            raise self._fallo_del_historico(ticker, exc, symbol, "histórico") from exc
        if df is None or df.empty:
            raise DataNotFoundError(f"yfinance: sin histórico para {symbol}")
        # «Adj Close» es el mismo cierre que daba `auto_adjust=True` (yfinance solo lo
        # renombra; comprobado con NFLX y MO, 24 dic).
        ajustado = "Adj Close" if "Adj Close" in df.columns else "Close"
        bars = [
            {"ts": ts.to_pydatetime().strftime("%Y-%m-%d"), "close": float(row[ajustado]),
             "close_sin_dividendos": _clean(float(row["Close"]))}
            for ts, row in df.iterrows()
        ]
        return {
            "symbol": symbol.upper(),
            "interval": "1day",
            "bars": bars,
            "splits": _lista_de_splits(df["Stock Splits"]) if "Stock Splits" in df.columns else [],
            "desde": bars[0]["ts"],
            "hasta": bars[-1]["ts"],
            "as_of": iso_utc(),
        }

    def get_splits(self, symbol: str) -> dict:
        ticker = self._ticker(symbol)
        try:
            df = ticker.history(period="max", interval="1d", auto_adjust=False, actions=True)
        except Exception as exc:
            raise self._fallo_del_historico(ticker, exc, symbol, "desdoblamientos") from exc
        return {
            "symbol": symbol.upper(),
            "splits": _lista_de_splits(df["Stock Splits"]) if "Stock Splits" in getattr(df, "columns", []) else [],
            "as_of": iso_utc(),
        }

    def get_macro(self, series_id: str, start: str) -> dict:
        """Solo los tipos de cambio, con la forma y la DIRECCIÓN de la serie de FRED
        que sustituyen: «CAD=X» son dólares canadienses por uno de EE. UU., como
        DEXCAUS; «EURUSD=X», dólares por euro, como DEXUSEU (`fx.SERIES`). La banda de
        cordura los comprueba igual en la frontera (`validacion._macro`)."""
        moneda = fx.moneda_de_serie(series_id)
        if moneda is None:
            raise NotSupportedError(f"yfinance: {series_id} no es un tipo de cambio")
        par = f"{moneda}=X" if fx.SERIES[moneda]["por_usd"] else f"{moneda}USD=X"
        try:
            df = self._ticker(par).history(start=start, interval="1d", auto_adjust=False)
        except Exception as exc:
            raise _traducir(exc, par, "tipo de cambio") from exc
        cierres = df["Close"].dropna() if df is not None and not df.empty else []
        if len(cierres) == 0:
            raise DataNotFoundError(f"yfinance: sin tipo de cambio para {moneda}")
        return {
            "series_id": series_id,
            "points": [{"ts": ts.strftime("%Y-%m-%d"), "value": float(v)} for ts, v in cierres.items()],
            "as_of": iso_utc(),
        }

    def get_options_chain(self, symbol: str, max_expiraciones: int = 6, resultados: str | None = None) -> dict:
        """Cadena de opciones de Yahoo, acotada a los vencimientos que hacen falta.

        yfinance hace UNA petición HTTP por vencimiento, y una empresa líquida
        cotiza treinta y pico: traerlos todos costaría medio minuto para
        calcular exactamente lo mismo. Cuáles se piden lo decide
        `options.elegir_vencimientos`, por plazo: los seis primeros no cubrían ni
        un mes. `resultados` (AAAA-MM-DD) es la fecha de los próximos, si se sabe.
        """
        ticker = self._ticker(symbol)
        try:
            expiraciones = list(ticker.options or [])
        except Exception as exc:
            raise _traducir(exc, symbol, "opciones") from exc
        if not expiraciones:
            # Que no cotice lo dice Yahoo devolviendo la ficha del valor sin fechas. Cuando
            # raciona contesta un 401 sin nada, yfinance lo da por una lista vacía, y se
            # leía «KO no cotiza opciones» (24 dic, 5:35 ET): una ausencia afirmada, sin
            # «Reintentar» y sin enseñar la última copia, que solo se rescata de un fallo.
            # Como un límite, para no insistir tres veces a quien está racionando.
            if not getattr(ticker, "_underlying", None):
                raise RateLimitError(f"yfinance: no ha dado los vencimientos de {symbol} (puede estar racionando)")
            raise DataNotFoundError(f"yfinance: {symbol} no cotiza opciones")

        contratos: list[dict] = []
        spot: float | None = None
        usadas: list[str] = []
        fallidos: list[str] = []
        elegidas = elegir_vencimientos(
            [date.fromisoformat(v) for v in expiraciones],
            datetime.now(ZoneInfo(ZONA_MERCADO)).date(),
            max_expiraciones,
            date.fromisoformat(resultados) if resultados else None,
        )
        for venc in (v.isoformat() for v in elegidas):
            try:
                cadena = ticker.option_chain(venc)
            except Exception as exc:  # noqa: BLE001 — yfinance lanza de todo
                # Un vencimiento que falla no tumba los demás, pero se CUENTA y se
                # dice. Antes era un `continue` mudo: una cadena con la mitad de
                # vencimientos perdidos se leía como una cadena corta.
                fallidos.append(venc)
                logger.warning("yfinance: vencimiento %s de %s falló: %s", venc, symbol, exc)
                continue
            if cadena.calls is None and cadena.puts is None:
                # Lo mismo que arriba, en un vencimiento: contestó sin nada. No es «leído».
                fallidos.append(venc)
                continue
            if spot is None:
                sub = getattr(cadena, "underlying", None) or {}
                spot = _clean(sub.get("regularMarketPrice")) if isinstance(sub, dict) else None
            usadas.append(venc)
            for tipo, df in (("call", cadena.calls), ("put", cadena.puts)):
                if df is None:
                    continue
                for _, row in df.iterrows():
                    ultimo = row.get("lastTradeDate")
                    contratos.append(
                        {
                            "tipo": tipo,
                            "strike": _clean(row.get("strike")),
                            "vencimiento": venc,
                            "iv": _clean(row.get("impliedVolatility")),
                            "bid": _clean(row.get("bid")),
                            "ask": _clean(row.get("ask")),
                            "volumen": _clean(row.get("volume")) or 0,
                            "oi": _clean(row.get("openInterest")) or 0,
                            # NaT, como NaN, no es igual a sí mismo: eso lo
                            # descarta sin tener que importar pandas aquí solo
                            # para preguntarlo.
                            "ultimo_cruce": (
                                ultimo.strftime("%Y-%m-%d")
                                if ultimo is not None
                                and ultimo == ultimo
                                and hasattr(ultimo, "strftime")
                                else None
                            ),
                        }
                    )

        if not contratos:
            # Hay vencimientos listados y ninguno trajo un contrato: eso es un
            # fallo (un 429 a mitad, una respuesta vacía), no «no cotiza
            # opciones». Antes era DataNotFoundError, y la ficha decía «AAPL no
            # cotiza opciones» sin «Reintentar» (segunda revisión del 2.1). Lo
            # que no cotiza opciones ya salió arriba: sin vencimientos.
            raise ProviderError(
                f"yfinance: {symbol} tiene {len(expiraciones)} vencimientos y no llegó ningún contrato "
                f"({len(fallidos)} {'falló' if len(fallidos) == 1 else 'fallaron'})"
            )
        if spot is None:
            # El bloque `underlying` no siempre viene; la cotización sí. Si
            # tampoco, el spot queda desconocido y la ruta responde 502: antes
            # ese «sin cotización» subía como «no cotiza opciones».
            try:
                spot = self.get_quote(symbol).get("price")
            except DataNotFoundError:
                spot = None

        return {
            "symbol": symbol.upper(),
            "spot": spot,
            "contratos": contratos,
            "expiraciones": usadas,
            "vencimientos_fallidos": fallidos,
            "expiraciones_totales": len(expiraciones),
            # Todas las que cotizan, leídas o no: sin la lista, el panel decía «no
            # cotiza» de las que solo no había pedido.
            "expiraciones_listadas": expiraciones,
            # Con qué fecha de resultados se eligieron (`options.falta_el_de_resultados`).
            "resultados": resultados,
            "as_of": iso_utc(),
        }

    def get_profile(self, symbol: str) -> dict:
        info = self._info(symbol, "perfil")
        if not info.get("longName") and not info.get("shortName"):
            raise DataNotFoundError(f"yfinance: sin perfil para {symbol}")
        return {
            "symbol": symbol.upper(),
            "name": info.get("longName") or info.get("shortName"),
            "exchange": info.get("exchange"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "market_cap": _clean(info.get("marketCap")),
            "currency": info.get("currency"),
            "country": info.get("country"),
            "ipo": None,
            "website": info.get("website"),
            "as_of": iso_utc(),
        }

    def get_fundamentals(self, symbol: str) -> dict:
        info = self._info(symbol, "fundamentales")
        metrics: dict[str, float | None] = {k: None for k in BASIC_FUNDAMENTAL_KEYS}
        for yf_key, our_key in _INFO_MAP.items():
            value = _clean(info.get(yf_key))
            if value is None:
                continue
            # Normalización a fracción, igual que el resto de proveedores.
            if our_key in {"debt_to_equity", "dividend_yield"}:
                value = value / 100.0
            metrics[our_key] = value
        # De un símbolo que no existe, yfinance devuelve un `info` con una clave
        # vacía, no uno vacío: se servía, y se guardaba en caché, una ficha entera
        # sin una sola cifra como si fuera la respuesta.
        if all(v is None for v in metrics.values()):
            raise DataNotFoundError(f"yfinance: sin fundamentales para {symbol}")
        return {
            "symbol": symbol.upper(),
            "period": "ttm",
            "metrics": _multiplos_creibles(metrics, info),
            "as_of": iso_utc(),
        }

    def get_bulk_momentum(self, symbols: list[str]) -> dict:
        """Momentum 12-1 de muchos símbolos en UNA sola descarga.

        Clave para el escaneo automático: pedir el histórico de 30 empresas a
        Twelve Data costaría 30 créditos y ~4 minutos por su límite de 8/min.
        yfinance descarga todo el bloque de golpe y gratis. Para momentum (un
        cociente entre dos precios pasados) su precisión sobra.

        Devuelve además `prices`: la descarga ya trae un año de cierres diarios
        por empresa y el momentum solo usa dos puntos. Sacar de ahí el último
        cierre, la variación, el rango de 52 semanas y una serie para el
        minigráfico **no cuesta ninguna llamada adicional** — es aprovechar
        datos que ya estaban pagados.
        """
        if not symbols:
            return {"momentum": {}, "prices": {}, "as_of": iso_utc()}
        # La de antes de pedir: una descarga que empieza a las 16:09 no trae el cierre.
        pedida = datetime.now(timezone.utc)
        try:
            data = _yf().download(" ".join(con_guion(s) for s in symbols), **_MASIVA)
        except Exception as exc:
            raise ProviderError(f"yfinance: descarga masiva falló: {exc}") from exc
        if data is None or data.empty:
            if len(symbols) > 1:
                # Que no exista NINGUNA empresa de un grupo no es creíble: Yahoo no
                # contestó. Como «no existe» no se podía servir la copia de hace un rato.
                raise ProviderError("yfinance: la descarga masiva llegó vacía")
            if self._fallidos(symbols, 1):
                raise ProviderError(f"yfinance: Yahoo no dio los precios de {symbols[0]}")
            raise DataNotFoundError(f"yfinance: sin datos para {symbols[0]}")

        out, prices, splits = self._leer_masiva(data, symbols, pedida)
        # Las que llegaron vacías se piden una vez más: con Yahoo racionando, la mitad
        # de un sector volvía sin precio y al segundo intento estaba.
        faltan = [s for s in symbols if prices[s] is None]
        if faltan and len(faltan) < len(symbols):
            try:
                segunda = _yf().download(" ".join(con_guion(s) for s in faltan), **_MASIVA)
            except Exception as exc:  # noqa: BLE001 — la primera ya vale por sí sola
                logger.warning("yfinance: el segundo intento de %d símbolos falló: %s", len(faltan), exc)
            else:
                if segunda is not None and not segunda.empty:
                    otras, otros_precios, otros_splits = self._leer_masiva(segunda, faltan, pedida)
                    out.update(otras)
                    prices.update(otros_precios)
                    splits.update(otros_splits)
        # `splits`: solo los que tuvieron alguno en el año; el resto, «ninguno».
        # `fallidos`: las que Yahoo no pudo dar esta vez, que no son las que no tiene.
        return {"momentum": out, "prices": prices, "splits": splits,
                "fallidos": self._fallidos([s for s in symbols if prices[s] is None], len(symbols)),
                "as_of": iso_utc()}

    def _fallidos(self, faltan: list[str], pedidas: int) -> list[str]:
        """De las que se quedaron sin precio, las que Yahoo no pudo dar.

        `download` se traga el error de cada símbolo y los deja vacíos por igual:
        Microsoft con un 429 y una empresa que ya no existe eran la misma columna
        sin datos, la lista las daba a las dos por «sin fundamentales en ninguna
        fuente» y se congelaba completa sin Microsoft (24 dic). Se pregunta por
        cada una, que es donde yfinance sí dice el motivo.

        Con más de las que admite `validacion.FALTAN_COMO_MUCHO` no se pregunta —Yahoo
        cortó a mitad, y serían más llamadas a quien no está contestando— y ninguna se
        da por inexistente. El router rechaza esa descarga entera, pero no todos pasan
        por él: `scripts/refresh_universes.py` leía «ninguna falló» y sacaba del archivo
        a cuatro empresas vivas (ADP, ADSK, AEIS y AEP) por «Yahoo no la tiene»."""
        if pedidas >= 3 and len(faltan) > pedidas * FALTAN_COMO_MUCHO:
            return list(faltan)
        fallidos: list[str] = []
        for i, symbol in enumerate(faltan):
            try:
                llega = not self._ticker(symbol).history(period="5d", interval="1d").empty
            except Exception as exc:  # noqa: BLE001 — se traduce: no existe, límite o fallo
                motivo = _traducir(exc, symbol, "precio")
                if isinstance(motivo, RateLimitError):
                    return fallidos + faltan[i:]  # preguntar por el resto solo alarga el límite
                llega = not isinstance(motivo, DataNotFoundError)
            if llega:  # existe, y en la descarga del grupo no vino
                fallidos.append(symbol)
        return fallidos

    @staticmethod
    def _leer_masiva(
        data, symbols: list[str], pedida: datetime
    ) -> tuple[dict[str, float | None], dict[str, dict | None], dict[str, list]]:
        out: dict[str, float | None] = {}
        prices: dict[str, dict | None] = {}
        splits: dict[str, list] = {}
        for symbol in symbols:
            # Una descarga de 500 empresas contra un scraper no oficial trae
            # rarezas: tickers ausentes, columnas duplicadas, series vacías.
            # Cada símbolo se aísla — que una empresa venga rara no puede
            # dejar sin lista a las otras 499.
            try:
                # yfinance agrupa por ticker también con uno solo (desde la 0.2.51);
                # antes no, y se leía `data["Close"]`: el símbolo que se pedía
                # suelto se quedaba sin precio ni momentum. Se mira la forma que
                # llega, no cuántos se pidieron.
                agrupado = getattr(data.columns, "nlevels", 1) > 1
                closes = (data[con_guion(symbol)]["Close"] if agrupado else data["Close"]).dropna()

                prices[symbol] = _price_summary(closes)
                if prices[symbol] is not None:
                    # De qué día es ese cierre: la descarga lo fecha todo con su propia
                    # hora, también el último de una empresa comprada hace dos meses. Y si
                    # ese día había acabado: si no, no es un cierre sino el precio de entonces.
                    prices[symbol]["fecha_cierre"] = closes.index[-1].strftime("%Y-%m-%d")
                    prices[symbol]["sesion_cerrada"] = pit.sesion_cerrada(
                        prices[symbol]["fecha_cierre"], pedida, todo_el_dia=clase_del_simbolo(symbol) == "cripto")
                hoja = data[con_guion(symbol)] if agrupado else data
                if "Stock Splits" in hoja and (suyos := _lista_de_splits(hoja["Stock Splits"])):
                    splits[symbol] = suyos

                # ~252 sesiones/año, ~21/mes: de t−12m a t−1m (se excluye el
                # último mes para evitar la reversión de corto plazo).
                if len(closes) < 200:
                    out[symbol] = None
                    continue
                start, end = closes.iloc[0], closes.iloc[-21]
                out[symbol] = float(end / start - 1) if start else None
            except Exception:  # noqa: BLE001 — se aísla la fila, no se traga
                logger.warning("yfinance: datos inesperados para %s", symbol)
                out[symbol] = None
                prices[symbol] = None
        return out, prices, splits

    def get_etf_data(self, symbol: str) -> dict:
        """Composición de ETF vía Yahoo. Es la única fuente gratuita razonable
        (los endpoints de ETF de Finnhub son de pago), con dos límites que la
        UI debe dejar claros: solo llegan los ~10 mayores holdings y los datos
        pueden traer retraso. Todo es best-effort: lo que falte queda en None.
        """
        info = self._info(symbol, "ficha")
        if not info.get("quoteType"):
            # Una ficha sin tipo no dice que no sea un ETF: dice que no llegó.
            raise ProviderError(f"yfinance: la ficha de {symbol} llegó sin decir qué es")
        if info.get("quoteType") != "ETF":
            raise DataNotFoundError(f"yfinance: {symbol} no es un ETF según Yahoo")

        top_holdings: list[dict] = []
        sector_weights: dict[str, float] = {}
        composicion_error: str | None = None
        try:
            funds = self._ticker(symbol).funds_data
            holdings_df = funds.top_holdings
            if holdings_df is not None:
                for sym, row in holdings_df.iterrows():
                    top_holdings.append(
                        {
                            "symbol": str(sym),
                            "name": row.get("Name"),
                            "weight": _clean(row.get("Holding Percent")),
                        }
                    )
            sector_weights = {
                k: v for k, v in (funds.sector_weightings or {}).items() if v
            }
        except (KeyError, IndexError, _sin_datos_de_fondo()):
            # Yahoo no la publica (el oro de GLD, los bonos de BND). Es una respuesta,
            # y se dice; el solapamiento con él es desconocido, no 0 %.
            composicion_error = "Yahoo no publica la composición de este fondo"
        except Exception as exc:
            # Un fallo no es «sin composición»: guardado así, un 429 de un minuto
            # dejaba a SPY siete días sin composición (revisión del 24 dic). Como
            # fallo, no se guarda y se sirve la última copia buena.
            raise _traducir(exc, symbol, "composición") from exc

        expense = _clean(info.get("netExpenseRatio"))
        return {
            "symbol": symbol.upper(),
            "name": info.get("longName") or info.get("shortName"),
            "category": info.get("category"),
            # Yahoo reporta el expense ratio en puntos porcentuales (0.09 = 0.09 %).
            "expense_ratio": expense / 100.0 if expense is not None else None,
            "aum": _clean(info.get("totalAssets")),
            "dividend_yield": _clean(info.get("yield")),
            "currency": info.get("currency"),
            "top_holdings": top_holdings,
            "sector_weights": sector_weights,
            "composicion_error": composicion_error,
            "as_of": iso_utc(),
        }
