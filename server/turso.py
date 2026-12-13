"""Минимальный клиент Turso (libSQL) по HTTP — без внешних зависимостей."""

import http.client
import json
import threading
import urllib.error
import urllib.parse
import urllib.request


def _encode(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "real", "value": value}
    return {"type": "text", "value": str(value)}


def _decode(value):
    if value is None:
        return None
    if isinstance(value, dict):
        kind = value.get("type")
        if kind == "null":
            return None
        if kind == "integer":
            return int(value.get("value") or 0)
        if kind == "real":
            return float(value.get("value") or 0)
        return value.get("value")
    return value


class TursoError(RuntimeError):
    pass


class TursoClient:
    def __init__(self, url, token, timeout=25):
        self.url = (url or "").strip().rstrip("/")
        if self.url.startswith("libsql://"):
            self.url = "https://" + self.url[len("libsql://"):]
        self.token = (token or "").strip()
        self.timeout = timeout
        parts = urllib.parse.urlsplit(self.url)
        self._host = parts.hostname
        self._port = parts.port or 443
        self._path = (parts.path or "") + "/v2/pipeline"
        self._local = threading.local()

    def _conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None and conn.sock is None:
            self._drop()
            conn = None
        if conn is None:
            conn = http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout)
            self._local.conn = conn
        return conn

    def _drop(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._local.conn = None

    def _post(self, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + self.token,
            "Content-Type": "application/json",
        }
        for attempt in (0, 1):
            try:
                conn = self._conn()
                conn.request("POST", self._path, body=body, headers=headers)
                response = conn.getresponse()
                raw = response.read()
                if response.will_close:
                    self._drop()
                if response.status >= 400:
                    raise TursoError("turso http {}: {}".format(response.status, raw.decode("utf-8", "replace")[:300]))
                return json.loads(raw.decode("utf-8"))
            except TursoError:
                raise
            except Exception as exc:
                self._drop()
                # повторяем только если сервер закрыл простаивающее соединение
                stale = isinstance(exc, http.client.RemoteDisconnected)
                if attempt or not stale:
                    raise TursoError("turso network: {}".format(exc))

    def _parse(self, item):
        if item.get("type") != "ok":
            error = item.get("error") or {}
            raise TursoError("turso: {} {}".format(error.get("code"), error.get("message")))
        response = item.get("response") or {}
        result = response.get("result") or {}
        columns = [column.get("name") for column in (result.get("cols") or [])]
        rows = []
        for raw in (result.get("rows") or []):
            rows.append({
                columns[i] if i < len(columns) else str(i): _decode(value)
                for i, value in enumerate(raw)
            })
        return rows

    def _send(self, statements):
        requests = [
            {"type": "execute", "stmt": {"sql": sql, "args": [_encode(p) for p in (params or ())]}}
            for sql, params in statements
        ]
        requests.append({"type": "close"})
        data = self._post({"requests": requests})
        results = data.get("results") or []
        if len(results) < len(statements):
            raise TursoError("turso: неполный ответ")
        return [self._parse(item) for item in results[:len(statements)]]

    def execute(self, sql, params=()):
        return self._send([(sql, params)])[0]

    def batch(self, statements):
        """Несколько запросов за один HTTP-вызов."""
        return self._send(list(statements))
