"""Чтение публичных выпусков Docami. Токен GitHub не требуется."""
from contextlib import contextmanager
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from . import NAME, __version__

REPOSITORY_ID = 1517774053
LOOKUP = f"repositories/{REPOSITORY_ID}"
API = "https://api.github.com/"
MAX_RESPONSE = 2 * 1024**2


class UpdateError(ValueError):
    pass


class AssetRedirect(HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                "github-releases.githubusercontent.com"}:
            raise UpdateError("GitHub вернул недопустимый адрес загрузки.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def open_url(url):
    request = Request(url, headers={"User-Agent": f"{NAME}/{__version__}",
                                    "Accept": "application/vnd.github+json" if url.startswith(API)
                                    else "application/octet-stream"})
    try:
        with build_opener(AssetRedirect()).open(request, timeout=20) as response:
            if response.status != 200:
                raise UpdateError("GitHub вернул неполный ответ.")
            yield response
    except HTTPError as exc:
        exc.close()
        if exc.code in (403, 429):
            raise UpdateError("GitHub ограничил запросы. Повторите проверку позже.") from exc
        if exc.code == 404:
            raise UpdateError("Выпуск или его файлы пока недоступны на GitHub.") from exc
        raise UpdateError(f"GitHub недоступен (HTTP {exc.code}). Попробуйте позже.") from exc
    except (URLError, TimeoutError) as exc:
        raise UpdateError("Нет ответа от GitHub. Проверьте подключение к интернету.") from exc


def read_url(url, limit):
    with open_url(url) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("Слишком большой ответ GitHub.")
    return data


def repository_name(data):
    """Имя разрешается заново перед каждой проверкой, владелец и ID закреплены."""
    if isinstance(data, dict) and data.get("id") == REPOSITORY_ID:
        name = data.get("full_name")
        if isinstance(name, str) and re.fullmatch(r"eweyone/[a-zA-Z0-9._-]+", name) and name.split("/")[1] not in (".", ".."):
            return name
    raise UpdateError("GitHub вернул неверные данные репозитория Docami.")


def latest(beta):
    """Бета-сборки также получают обычные выпуски. Черновики пропускаем."""
    try:
        repo = repository_name(json.loads(read_url(API + LOOKUP, MAX_RESPONSE)))
        url = API + f"repos/{repo}/releases" + ("?per_page=20" if beta else "/latest")
        data = json.loads(read_url(url, MAX_RESPONSE))
        items = data if beta else [data]
        if not isinstance(items, list):
            raise TypeError
        eligible = [item for item in items if item["draft"] is False and
                    (beta or item["prerelease"] is False) and item["published_at"]]
        if not eligible:
            return None
        release = max(eligible, key=lambda item: item["published_at"])
        tag = release["tag_name"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", tag):
            raise ValueError
        base = f"https://github.com/{repo}/releases/download/{tag}/"
        urls = {}
        for item in release["assets"]:
            name = item["name"]
            if item["state"] == "uploaded" and item["browser_download_url"] == base + name:
                if name in urls:
                    raise ValueError
                urls[name] = base + name
        return urls
    except UpdateError:
        raise
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise UpdateError("Не удалось прочитать описание выпуска GitHub.") from exc


class GitHub:
    """Сохраняем адрес EXE из того же выпуска, что и подписанные метаданные."""
    exe_url = None

    def open_exe(self, name):
        if not self.exe_url or not self.exe_url.endswith("/" + name):
            raise UpdateError("Выпуск изменился. Повторите проверку.")
        return open_url(self.exe_url)
